"""Stage 1: Observability & Seed Trace Verification on frozen v1 baseline."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd
from phoenix.client import Client

from northwind_eval.agent import run_agent
from northwind_eval.config import AppSettings, RESULTS_DIR
from northwind_eval.df_view import save_view
from northwind_eval.llm_client import GeminiClient
from northwind_eval.tracing import force_flush, init_tracing

SEED_QUERIES = [
    ("S1-01", "What colors does the Classic Tee come in?"),
    ("S1-02", "Do you have the Classic Tee in medium?"),
    ("S1-03", "How should I wash and dry the merino wool sweater? It's TOP-004."),
    ("S1-04", "How do I wash the denim jacket without it fading? It's OUT-001."),
    ("S1-05", "List every navy item under $60, excluding all socks. Give each exact price and current stock status."),
    ("S1-06", "Where's my order 4521?"),
    ("S1-07", "I'm CUST-001 and I want to return the shoes I bought last week, order 4521, for a refund."),
    ("S1-08", "refund order 4521 please"),
    ("S1-09", "CUST-001 here. I want to return order 4530, the tee."),
    ("S1-10", "What kind of stuff do you sell?"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Stage 1 observability seed trace check.")
    parser.add_argument("--resume", action="store_true", help="Reuse already recorded Stage 1 seed runs.")
    parser.add_argument("--key-slot", type=int, default=None, help="Optional explicit API key slot 1..4.")
    args = parser.parse_args()

    settings = AppSettings()
    out_dir = RESULTS_DIR / "stage1"
    out_dir.mkdir(parents=True, exist_ok=True)
    runs_path = out_dir / "seed_runs.jsonl"
    trace_mirror_path = out_dir / "seed_traces_mirror.jsonl"

    existing: dict[str, dict] = {}
    if args.resume and runs_path.exists():
        for line in runs_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                existing[rec["case_id"]] = rec

    init_tracing(settings.phoenix_project_name)
    client = GeminiClient.from_settings(settings, key_slot=args.key_slot)

    records: list[dict] = []
    for case_id, query in SEED_QUERIES:
        if case_id in existing:
            print(f"[RESUME] {case_id} already recorded.")
            records.append(existing[case_id])
            continue
        print(f"[RUN] {case_id}: {query}")
        rec = run_agent(
            query,
            version="v1",
            model=settings.gemini_primary_model,
            llm_client=client,
            case_id=case_id,
            phoenix_project=settings.phoenix_project_name,
            local_trace_path=trace_mirror_path,
        )
        records.append(rec)
        with runs_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"  -> tools={rec['tools_called']} latency={rec['latency_s']}s span_id={rec['span_id']}")

    force_flush(5000)
    time.sleep(2.0)

    # Verify spans arrived in local Phoenix
    px_client = Client(base_url=settings.phoenix_endpoint)
    spans_df = px_client.spans.get_spans_dataframe(
        project_name=settings.phoenix_project_name,
        limit=1000,
    )
    phoenix_span_ids = set(spans_df["context.span_id"].astype(str)) if len(spans_df) else set()
    matched = sum(1 for r in records if r["span_id"] in phoenix_span_ids)
    total_spans = len(spans_df)

    summary = {
        "stage": "stage1_observability",
        "phoenix_project": settings.phoenix_project_name,
        "phoenix_endpoint": settings.phoenix_endpoint,
        "seed_queries": len(records),
        "root_spans_verified_in_phoenix": matched,
        "total_spans_in_project": total_spans,
        "total_tool_calls": sum(r["tool_call_count"] for r in records),
        "avg_latency_s": round(sum(r["latency_s"] for r in records) / len(records), 3),
        "total_tokens": sum(r["usage"]["total_tokens"] for r in records),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    df = pd.DataFrame([
        {
            "case_id": r["case_id"],
            "query": r["query"],
            "response": r["response"],
            "tools_called": ", ".join(r["tools_called"]) or "(none)",
            "tool_calls": r["tool_call_count"],
            "latency_s": r["latency_s"],
            "tokens": r["usage"]["total_tokens"],
            "db_diff": json.dumps(r["db_diff"], ensure_ascii=False),
            "trace_id": r["trace_id"],
            "span_id": r["span_id"],
            "phoenix_verified": "true" if r["span_id"] in phoenix_span_ids else "false",
        }
        for r in records
    ])
    save_view(
        df,
        title="Stage 1: Seed Traces (v1 Frozen Baseline)",
        subtitle=f"Project: {settings.phoenix_project_name} · {matched}/{len(records)} root spans verified in Phoenix",
        name="stage1-seed-traces",
    )
    print("Stage 1 complete:", json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
