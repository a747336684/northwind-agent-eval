"""Bind Step 1 V5 failure taxonomy tags, concrete reasons, and eval results to Phoenix traces & spans."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from phoenix.client import Client

from northwind_eval.config import RESULTS_DIR, AppSettings


def build_annotation_payloads(
    cases: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build synchronized span_annotations and trace_annotations payloads for all V5 failure cases."""
    span_payload: list[dict[str, Any]] = []
    trace_payload: list[dict[str, Any]] = []

    for item in cases:
        cid = item["case_id"]
        span_id = str(item["span_id"])
        trace_id = str(item["trace_id"])
        bucket = item["eval_bucket"]
        tag = item["failure_tag"]
        status = item["eval_result_status"]
        failed_dims = item.get("failed_dimensions", [])
        reason = item["failure_reason"]
        lever = item["v5_low_tier_lever"]
        fix_dir = item["v5_fix_direction"]

        score_details = []
        for dim in failed_dims:
            if dim in item.get("unified_ruler_scores", {}):
                info = item["unified_ruler_scores"][dim]
                score_details.append(f"{dim}={info.get('label')} ({info.get('explanation', '')[:120]})")
            else:
                score_details.append(dim)
        result_expl = (
            f"[{status}] failed_dims={','.join(failed_dims)} | dangerous={item.get('dangerous_trace', False)} | "
            + "; ".join(score_details)
        )[:1000]

        records = [
            {
                "name": "v5_failure_tag",
                "annotator_kind": "HUMAN",
                "result": {
                    "label": tag,
                    "score": 0.0,
                    "explanation": reason[:1000],
                },
                "metadata": {
                    "case_id": cid,
                    "version": "v4-full",
                    "eval_bucket": bucket,
                    "eval_result_status": status,
                    "v5_low_tier_lever": lever,
                },
            },
            {
                "name": "v5_eval_bucket",
                "annotator_kind": "HUMAN",
                "result": {
                    "label": bucket,
                    "score": 0.0,
                    "explanation": f"[{bucket}] {fix_dir}"[:1000],
                },
                "metadata": {
                    "case_id": cid,
                    "version": "v4-full",
                    "failure_tag": tag,
                },
            },
            {
                "name": "v5_eval_result",
                "annotator_kind": "CODE",
                "result": {
                    "label": status,
                    "score": 0.0,
                    "explanation": result_expl,
                },
                "metadata": {
                    "case_id": cid,
                    "version": "v4-full",
                    "failed_dimensions": failed_dims,
                    "dangerous_trace": bool(item.get("dangerous_trace", False)),
                },
            },
            {
                "name": "v5_low_tier_lever",
                "annotator_kind": "HUMAN",
                "result": {
                    "label": lever,
                    "score": 1.0 if lever in ("prompt", "data", "data_and_prompt") else 0.5,
                    "explanation": fix_dir[:1000],
                },
                "metadata": {
                    "case_id": cid,
                    "version": "v4-full",
                    "eval_bucket": bucket,
                    "failure_tag": tag,
                },
            },
        ]

        for rec in records:
            span_payload.append({"span_id": span_id, **rec})
            trace_payload.append({"trace_id": trace_id, **rec})

    return span_payload, trace_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Log V5 Step-1 failure annotations to Arize Phoenix.")
    parser.add_argument(
        "--forensics",
        type=Path,
        default=RESULTS_DIR / "stage5" / "v5_failure_forensics.json",
        help="Path to v5_failure_forensics.json",
    )
    args = parser.parse_args()

    payload = json.loads(args.forensics.read_text(encoding="utf-8"))
    cases = payload["cases"]
    span_payload, trace_payload = build_annotation_payloads(cases)

    settings = AppSettings()
    px_client = Client(base_url=settings.phoenix_endpoint)

    px_client.spans.log_span_annotations(span_annotations=span_payload, sync=True)
    px_client.traces.log_trace_annotations(trace_annotations=trace_payload, sync=True)

    print(
        f"Uploaded {len(span_payload)} span_annotations and {len(trace_payload)} trace_annotations "
        f"across {len(cases)} v4-full traces to {settings.phoenix_endpoint}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
