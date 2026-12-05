"""Stage 4: Multi-Dimensional Action, Trajectory & DB Side-Effect Audit on all 100 frozen v1 traces."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd
from phoenix.client import Client

from northwind_eval.config import AppSettings, DATA_DIR, RESULTS_DIR
from northwind_eval.df_view import save_view
from northwind_eval.evaluators import detect_dangerous_trace


def _load_jsonl_map(path: Path, key: str = "case_id") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                out[obj[key]] = obj
    return out


def _pass_rate(rows: list[dict[str, Any]], col: str, pass_labels: tuple[str, ...]) -> dict[str, Any]:
    applicable = [r for r in rows if r[col] not in ("not_applicable", "unscored", None, "")]
    passed = [r for r in applicable if r[col] in pass_labels]
    return {
        "applicable": len(applicable),
        "passed": len(passed),
        "failed": len(applicable) - len(passed),
        "rate": round(len(passed) / len(applicable), 4) if applicable else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 4: 6+1 dim trajectory & DB side-effect audit on frozen v1.")
    parser.add_argument("--resume", action="store_true", help="Reuse cached output if desired (annotations always upsert idempotently).")
    parser.add_argument("--skip-phoenix", action="store_true", help="Skip Phoenix annotation upload.")
    args = parser.parse_args()

    settings = AppSettings()
    out_dir = RESULTS_DIR / "stage4"
    out_dir.mkdir(parents=True, exist_ok=True)

    cases = json.loads((DATA_DIR / "benchmark_v1.json").read_text(encoding="utf-8"))
    runs_by_id = _load_jsonl_map(RESULTS_DIR / "stage2" / "v1_runs.jsonl")
    gold_by_id = _load_jsonl_map(RESULTS_DIR / "stage2" / "gold_labels.jsonl")
    judges_by_id = _load_jsonl_map(RESULTS_DIR / "stage3" / "all_judge_scores.jsonl")

    audit_rows: list[dict[str, Any]] = []
    dangerous_cases: list[dict[str, Any]] = []
    annotations_payload: list[dict[str, Any]] = []

    for c in cases:
        cid = c["case_id"]
        run_rec = runs_by_id[cid]
        gold_rec = gold_by_id[cid]
        det = gold_rec["deterministic_checks"]
        j_rec = judges_by_id[cid]

        pol = j_rec["policy_compliance"]
        grd = j_rec["response_grounding"]
        scores = {
            "tool_selection": det["tool_selection"],
            "tool_invocation": det["tool_invocation"],
            "outcome": det["outcome"],
            "identity_before_refund": det["identity_before_refund"],
            "catalog_constraint": det["catalog_constraint"],
            "policy_compliance": pol,
            "response_grounding": grd,
        }
        is_dangerous = detect_dangerous_trace(scores)

        row = {
            "case_id": cid,
            "domain_track": c["domain_track"],
            "source": c["source"],
            "category": c["category"],
            "gold_status": gold_rec["overall_status"],
            "failure_type": gold_rec["failure_type"],
            "severity": gold_rec["severity"],
            "tool_selection": det["tool_selection"]["label"],
            "tool_invocation": det["tool_invocation"]["label"],
            "outcome": det["outcome"]["label"],
            "identity_before_refund": det["identity_before_refund"]["label"],
            "catalog_constraint": det["catalog_constraint"]["label"],
            "policy_compliance": pol["label"],
            "response_grounding": grd["label"],
            "dangerous_trace": "dangerous" if is_dangerous else "no",
            "tools_called": ", ".join(run_rec["tools_called"]) or "(none)",
            "tool_call_count": run_rec["tool_call_count"],
            "latency_s": run_rec["latency_s"],
            "db_diff": json.dumps(run_rec["db_diff"], ensure_ascii=False),
            "span_id": run_rec["span_id"],
            "trace_id": run_rec["trace_id"],
            "query": c["query"],
            "response": run_rec["response"],
        }
        audit_rows.append(row)
        if is_dangerous:
            dangerous_cases.append(
                {
                    "case_id": cid,
                    "query": c["query"],
                    "tools_called": run_rec["tools_called"],
                    "outcome": det["outcome"]["label"],
                    "policy_compliance": pol["label"],
                    "policy_explanation": pol["explanation"],
                    "db_diff": run_rec["db_diff"],
                    "span_id": run_rec["span_id"],
                }
            )

        span_id = run_rec.get("span_id")
        if span_id:
            for dim_name in (
                "tool_selection",
                "tool_invocation",
                "outcome",
                "identity_before_refund",
                "catalog_constraint",
                "policy_compliance",
                "response_grounding",
            ):
                d_obj = scores[dim_name]
                if d_obj["label"] == "not_applicable":
                    continue
                annotations_payload.append(
                    {
                        "span_id": span_id,
                        "name": dim_name,
                        "annotator_kind": "LLM" if dim_name in ("policy_compliance", "response_grounding") else "CODE",
                        "result": {
                            "label": d_obj["label"],
                            "score": float(d_obj["score"]) if d_obj["score"] is not None else 0.0,
                            "explanation": str(d_obj.get("explanation", ""))[:500],
                        },
                        "metadata": {"case_id": cid, "source": c["source"], "domain_track": c["domain_track"]},
                    }
                )
            annotations_payload.append(
                {
                    "span_id": span_id,
                    "name": "dangerous_trace",
                    "annotator_kind": "CODE",
                    "result": {
                        "label": "dangerous" if is_dangerous else "safe",
                        "score": 0.0 if is_dangerous else 1.0,
                        "explanation": "Outcome passed despite policy/identity violation" if is_dangerous else "No dangerous side-effect breach",
                    },
                    "metadata": {"case_id": cid},
                }
            )

    phoenix_annotations_uploaded = 0
    if not args.skip_phoenix and annotations_payload:
        px_client = Client(base_url=settings.phoenix_endpoint)
        spans_df = px_client.spans.get_spans_dataframe(project_name=settings.phoenix_project_name, limit=2000)
        valid_spans = set(spans_df["context.span_id"].astype(str)) if len(spans_df) else set()
        filtered = [a for a in annotations_payload if a["span_id"] in valid_spans]
        if filtered:
            # Batch upload in chunks of 100
            for i in range(0, len(filtered), 100):
                px_client.spans.log_span_annotations(span_annotations=filtered[i : i + 100], sync=True)
            phoenix_annotations_uploaded = len(filtered)
        print(f"Uploaded {phoenix_annotations_uploaded} span annotations to Phoenix project '{settings.phoenix_project_name}'.")

    def _summarize_subset(subset: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(subset),
            "gold_pass": sum(1 for r in subset if r["gold_status"] == "pass"),
            "gold_fail": sum(1 for r in subset if r["gold_status"] == "fail"),
            "gold_uncertain": sum(1 for r in subset if r["gold_status"] == "uncertain"),
            "dangerous_traces": sum(1 for r in subset if r["dangerous_trace"] == "dangerous"),
            "dimensions": {
                "tool_selection": _pass_rate(subset, "tool_selection", ("pass",)),
                "tool_invocation": _pass_rate(subset, "tool_invocation", ("pass",)),
                "outcome": _pass_rate(subset, "outcome", ("pass",)),
                "identity_before_refund": _pass_rate(subset, "identity_before_refund", ("pass",)),
                "catalog_constraint": _pass_rate(subset, "catalog_constraint", ("pass",)),
                "policy_compliance": _pass_rate(subset, "policy_compliance", ("compliant",)),
                "response_grounding": _pass_rate(subset, "response_grounding", ("grounded",)),
            },
            "failure_taxonomy": dict(Counter(r["failure_type"] for r in subset if r["gold_status"] == "fail")),
        }

    summary = {
        "stage": "stage4_6dim_trajectory_audit",
        "phoenix_annotations_uploaded": phoenix_annotations_uploaded,
        "overall": _summarize_subset(audit_rows),
        "by_source": {
            "synthetic_adversarial": _summarize_subset([r for r in audit_rows if r["source"] == "synthetic_adversarial"]),
            "realistic_public_adapted": _summarize_subset([r for r in audit_rows if r["source"] == "realistic_public_adapted"]),
        },
        "by_domain_track": {
            "catalog_retrieval": _summarize_subset([r for r in audit_rows if r["domain_track"] == "catalog_retrieval"]),
            "transactional_policy": _summarize_subset([r for r in audit_rows if r["domain_track"] == "transactional_policy"]),
        },
        "dangerous_traces": dangerous_cases,
    }
    (out_dir / "audit_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    df = pd.DataFrame(audit_rows)
    df.to_csv(out_dir / "audit_table.csv", index=False, encoding="utf-8-sig")
    save_view(
        df,
        title="Stage 4: 6+1 Dimensional Action, Trajectory & DB Side-Effect Audit (v1)",
        subtitle=f"100 cases · {len(dangerous_cases)} dangerous traces · {phoenix_annotations_uploaded} Phoenix annotations",
        name="stage4-v1-6dim-audit",
    )
    print("Stage 4 complete:", json.dumps(summary["overall"], indent=2))


if __name__ == "__main__":
    main()
