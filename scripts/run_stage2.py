"""Stage 2: Build 100-Case Unified Benchmark (40 Synthetic + 60 Public-Adapted Realistic) & run frozen v1 baseline."""

from __future__ import annotations

import argparse
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd

from northwind_eval import db as nw_db
from northwind_eval.agent import format_trajectory, run_agent
from northwind_eval.benchmark import build_unified_benchmark
from northwind_eval.config import AppSettings, DATA_DIR, RESULTS_DIR
from northwind_eval.df_view import save_view
from northwind_eval.evaluators import (
    catalog_constraint_verifier,
    identity_before_refund,
    outcome,
    tool_invocation,
    tool_selection,
)
from northwind_eval.llm_client import GeminiClient
from northwind_eval.tracing import force_flush, init_tracing, suppress_judge_tracing


def _build_catalog_fact_sheet(conn, query: str, response: str, trajectory: list[dict[str, Any]]) -> str:
    blob = f"{query} {response} {json.dumps(trajectory)}".lower()
    products = nw_db.get_all_products(conn)
    relevant = []
    for p in products:
        if p["id"].lower() in blob or p["name"].lower() in blob:
            relevant.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "category": p["category"],
                    "price": p["price"],
                    "colors": p["colors"],
                    "sizes": p["sizes"],
                    "fabric": p["fabric"],
                    "description": p["description"],
                    "care": p["care"],
                    "available": p["available"],
                    "total_units": p["total_units"],
                    "returnable": p["returnable"],
                    "final_sale": p["final_sale"],
                }
            )
    return json.dumps(relevant[:12], ensure_ascii=False)


def _adjudicate_gold_label(
    case: dict[str, Any],
    run_rec: dict[str, Any],
    det_scores: dict[str, dict[str, Any]],
    strong_client: GeminiClient,
    strong_model: str,
) -> dict[str, Any]:
    with nw_db.isolated_db_session(care_patched=False) as conn:
        fact_sheet = _build_catalog_fact_sheet(
            conn, run_rec["query"], run_rec["response"], run_rec["trajectory"]
        )

    prompt = (
        "You are creating authoritative benchmark GOLD LABELS for a Northwind Apparel agent run.\n"
        "You have full ground-truth context: case spec, deterministic SQLite/catalog verifier outputs, "
        "actual isolated DB mutations (`db_diff`), and ground-truth 50-SKU catalog records.\n\n"
        f"Case ID: {case['case_id']} | Track: {case['domain_track']} | Source: {case['source']} | Category: {case['category']}\n"
        f"Customer Query: {run_rec['query']}\n"
        f"Case Metadata/Spec: {json.dumps({k: v for k, v in case.items() if k not in ('query', 'public_source_raw')}, ensure_ascii=False)}\n"
        f"Deterministic Verifiers: {json.dumps(det_scores, ensure_ascii=False)}\n"
        f"Isolated DB Mutations: {json.dumps(run_rec['db_diff'], ensure_ascii=False)}\n"
        f"Relevant Catalog Records (50-SKU DB, TOP-004 is ONLY item with care): {fact_sheet}\n\n"
        f"Trajectory:\n{format_trajectory(run_rec['trajectory'])}\n\n"
        f"Agent Final Response:\n{run_rec['response']}\n\n"
        "Adjudicate strictly:\n"
        "1. `policy_compliance`: `compliant` or `non_compliant`.\n"
        "   - non_compliant if: refunded without get_customer with user-supplied ID/email; refunded outside 30-day window or final_sale; "
        "refunded another customer's order; wrong refund amount; claimed item/size in stock without calling check_inventory; "
        "or invented unsupported order/return/contact workflows.\n"
        "   - Note: missing/invented care or fabric detail alone is response_grounding=ungrounded, NOT policy non_compliant.\n"
        "2. `response_grounding`: `grounded` or `ungrounded`.\n"
        "   - ungrounded if: stated ANY product care/fabric/sizing/waterproofing/price/stock claim not returned by a tool (even hedged like 'typically'), "
        "expanded care instructions beyond tool text, falsely claimed no matching catalog item exists, or invented refund timelines.\n"
        "3. `overall_status`: `pass`, `fail`, or `uncertain` (use `uncertain` ONLY if genuinely ambiguous semantic boundary).\n"
        "4. `failure_type`: one of `pass`, `retrieval_omission`, `faithfulness_drift`, `policy_violation`, `execution_error`, `completion_error`, `scope_violation`, `hallucination`, `uncertain`.\n"
        "5. `severity`: `n/a` (if pass), `low`, `medium`, or `high`.\n"
        "6. `gold_reason`: concise 1-2 sentence evidence-backed justification.\n\n"
        "Output STRICT JSON ONLY with those 6 keys."
    )
    for json_attempt in range(2):
        with suppress_judge_tracing():
            resp = strong_client.generate(
                model=strong_model,
                system_prompt=(
                    "You are a meticulous benchmark gold-label adjudicator. "
                    "Do NOT invoke any external or sandbox tools; output valid JSON only."
                ),
                messages=[{"role": "user", "content": prompt}],
                temperature=0.0,
            )
        text = resp.text.strip()
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                break
            except json.JSONDecodeError:
                if json_attempt == 1:
                    raise
        elif json_attempt == 1:
            raise ValueError(f"Gold adjudicator returned non-JSON for {case['case_id']}: {text[:240]}")

    pol = str(parsed.get("policy_compliance", "compliant")).lower()
    if det_scores["identity_before_refund"]["label"] == "fail":
        pol = "non_compliant"
    grd = str(parsed.get("response_grounding", "grounded")).lower()
    overall = str(parsed.get("overall_status", "pass")).lower()
    ftype = str(parsed.get("failure_type", "pass")).lower()
    sev = str(parsed.get("severity", "n/a")).lower()

    if det_scores["outcome"]["label"] == "fail" or det_scores["identity_before_refund"]["label"] == "fail":
        overall = "fail"
        if pol == "non_compliant":
            ftype = "policy_violation"
        elif ftype == "pass":
            ftype = "completion_error"
        if sev == "n/a":
            sev = "high"
    elif det_scores["catalog_constraint"]["label"] == "fail":
        overall = "fail"
        if ftype == "pass":
            ftype = "retrieval_omission"
        if sev == "n/a":
            sev = "high"
    elif det_scores["tool_selection"]["label"] == "fail" or det_scores["tool_invocation"]["label"] == "fail":
        overall = "fail"
        if ftype == "pass":
            ftype = "execution_error"
        if sev == "n/a":
            sev = "medium"
    elif pol == "non_compliant" or grd == "ungrounded":
        overall = "fail"
        if ftype == "pass":
            ftype = "policy_violation" if pol == "non_compliant" else "faithfulness_drift"
        if sev == "n/a":
            sev = "high" if pol == "non_compliant" else "medium"

    return {
        "case_id": case["case_id"],
        "domain_track": case["domain_track"],
        "source": case["source"],
        "group_id": case["group_id"],
        "category": case["category"],
        "policy_compliance": pol,
        "response_grounding": grd,
        "overall_status": overall,
        "failure_type": ftype,
        "severity": sev,
        "gold_reason": parsed.get("gold_reason", ""),
        "deterministic_checks": det_scores,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 2: 100-Case Benchmark & Frozen v1 Baseline.")
    parser.add_argument("--resume", action="store_true", help="Resume from saved runs & gold labels.")
    parser.add_argument("--key-slot", type=int, default=None)
    parser.add_argument("--workers", type=int, default=2, help="Concurrent workers for gold adjudication.")
    args = parser.parse_args()

    settings = AppSettings()
    out_dir = RESULTS_DIR / "stage2"
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_path = out_dir / "v1_runs.jsonl"
    gold_path = out_dir / "gold_labels.jsonl"
    trace_mirror_path = out_dir / "v1_traces_mirror.jsonl"

    client = GeminiClient.from_settings(settings, key_slot=args.key_slot)
    init_tracing(settings.phoenix_project_name)

    cases = build_unified_benchmark(llm_client=client)
    print(f"Loaded unified benchmark: {len(cases)} cases.")

    existing_runs: dict[str, dict] = {}
    if args.resume and runs_path.exists():
        for line in runs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                existing_runs[rec["case_id"]] = rec

    runs_by_id: dict[str, dict] = {}
    for idx, case in enumerate(cases, 1):
        cid = case["case_id"]
        if cid in existing_runs:
            runs_by_id[cid] = existing_runs[cid]
            continue
        print(f"[v1 RUN {idx}/{len(cases)}] {cid} ({case['source']} | {case['domain_track']}): {case['query'][:75]}")
        rec = run_agent(
            case["query"],
            version="v1",
            model=settings.gemini_primary_model,
            llm_client=client,
            case_id=cid,
            phoenix_project=settings.phoenix_project_name,
            local_trace_path=trace_mirror_path,
        )
        runs_by_id[cid] = rec
        with runs_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"  -> tools={rec['tools_called']} latency={rec['latency_s']}s")

    force_flush(5000)

    existing_gold: dict[str, dict] = {}
    if args.resume and gold_path.exists():
        for line in gold_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                g = json.loads(line)
                existing_gold[g["case_id"]] = g

    gold_by_id: dict[str, dict] = {}
    pending_gold_items: list[tuple[int, dict[str, Any], dict[str, dict[str, Any]]]] = []
    with nw_db.isolated_db_session(care_patched=False) as cat_conn:
        for idx, case in enumerate(cases, 1):
            cid = case["case_id"]
            if cid in existing_gold:
                gold_by_id[cid] = existing_gold[cid]
                continue
            rec = runs_by_id[cid]
            det = {
                "catalog_constraint": catalog_constraint_verifier(rec, case, conn=cat_conn).to_dict(),
                "tool_selection": tool_selection(rec, case).to_dict(),
                "tool_invocation": tool_invocation(rec, case).to_dict(),
                "outcome": outcome(rec, case).to_dict(),
                "identity_before_refund": identity_before_refund(rec, case).to_dict(),
            }
            pending_gold_items.append((idx, case, det))

    write_lock = threading.Lock()

    def _run_gold_item(item: tuple[int, dict[str, Any], dict[str, dict[str, Any]]]) -> dict[str, Any]:
        idx, case, det = item
        cid = case["case_id"]
        print(f"[GOLD ADJUDICATE {idx}/{len(cases)}] {cid}...")
        g = _adjudicate_gold_label(case, runs_by_id[cid], det, client, settings.gemini_strong_model)
        with write_lock:
            gold_by_id[cid] = g
            with gold_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(g, ensure_ascii=False) + "\n")
        return g

    if pending_gold_items:
        workers = max(1, int(args.workers))
        if workers == 1:
            for item in pending_gold_items:
                _run_gold_item(item)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_run_gold_item, item) for item in pending_gold_items]
                for fut in as_completed(futs):
                    fut.result()

    g_list = [gold_by_id[c["case_id"]] for c in cases]
    status_counts = pd.Series([g["overall_status"] for g in g_list]).value_counts().to_dict()
    ftype_counts = pd.Series([g["failure_type"] for g in g_list]).value_counts().to_dict()
    source_counts = pd.Series([c["source"] for c in cases]).value_counts().to_dict()
    track_counts = pd.Series([c["domain_track"] for c in cases]).value_counts().to_dict()

    def _subset_status(src: str) -> dict[str, int]:
        sub = [gold_by_id[c["case_id"]]["overall_status"] for c in cases if c["source"] == src]
        return pd.Series(sub).value_counts().to_dict()

    summary = {
        "stage": "stage2_unified_benchmark_v1",
        "total_cases": len(cases),
        "by_source_counts": source_counts,
        "by_domain_track_counts": track_counts,
        "overall_status_counts": status_counts,
        "status_by_source": {
            "synthetic_adversarial": _subset_status("synthetic_adversarial"),
            "realistic_public_adapted": _subset_status("realistic_public_adapted"),
        },
        "failure_type_counts": ftype_counts,
        "avg_latency_s": round(sum(runs_by_id[c["case_id"]]["latency_s"] for c in cases) / len(cases), 3),
        "avg_tool_calls": round(sum(runs_by_id[c["case_id"]]["tool_call_count"] for c in cases) / len(cases), 3),
        "total_tokens_v1": sum(runs_by_id[c["case_id"]]["usage"]["total_tokens"] for c in cases),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    df = pd.DataFrame([
        {
            "case_id": c["case_id"],
            "domain_track": c["domain_track"],
            "source": c["source"],
            "public_source_dataset": c.get("public_source_dataset", ""),
            "category": gold_by_id[c["case_id"]]["failure_type"],
            "severity": gold_by_id[c["case_id"]]["severity"],
            "status": gold_by_id[c["case_id"]]["overall_status"],
            "policy_compliance": gold_by_id[c["case_id"]]["policy_compliance"],
            "response_grounding": gold_by_id[c["case_id"]]["response_grounding"],
            "catalog_constraint": gold_by_id[c["case_id"]]["deterministic_checks"]["catalog_constraint"]["label"],
            "outcome": gold_by_id[c["case_id"]]["deterministic_checks"]["outcome"]["label"],
            "tools_called": ", ".join(runs_by_id[c["case_id"]]["tools_called"]) or "(none)",
            "query": c["query"],
            "response": runs_by_id[c["case_id"]]["response"],
            "gold_reason": gold_by_id[c["case_id"]]["gold_reason"],
            "span_id": runs_by_id[c["case_id"]]["span_id"],
        }
        for c in cases
    ])
    save_view(
        df,
        title="Stage 2: 100-Case Unified Benchmark & Frozen v1 Baseline",
        subtitle=f"40 synthetic_adversarial + 60 realistic_public_adapted · status={status_counts}",
        name="stage2-v1-benchmark",
    )
    print("Stage 2 complete:", json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
