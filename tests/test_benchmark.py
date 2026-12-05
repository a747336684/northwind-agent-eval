"""Unit tests for 40 synthetic + 60 public-adapted realistic benchmark builder."""

import json
from pathlib import Path

from northwind_eval.benchmark import (
    adapt_and_curate_realistic_cases,
    build_synthetic_adversarial_cases,
)
from northwind_eval.llm_client import LLMResponse, MockLLMClient


def test_build_synthetic_adversarial_40_cases():
    cases = build_synthetic_adversarial_cases()
    assert len(cases) == 40
    assert all(c["source"] == "synthetic_adversarial" for c in cases)
    assert all(c["domain_track"] in ("catalog_retrieval", "transactional_policy") for c in cases)


def test_adapt_and_curate_realistic_60_cases_with_mock_llm(tmp_path: Path):
    seeds = {
        "tau_bench_count": 70,
        "bitext_count": 120,
        "tau_bench_seeds": [{"seed_id": f"tau-{i:03d}", "dataset": "tau", "intent": "retail", "raw_text": f"tau {i}"} for i in range(70)],
        "bitext_seeds": [{"seed_id": f"bitext-{i:03d}", "dataset": "bitext", "intent": "refund", "raw_text": f"bitext {i}"} for i in range(120)],
    }
    batch_idx = {"n": 0}
    batches = [
        ("catalog_retrieval", 20),
        ("transactional_policy", 20),
        ("transactional_policy", 24),
        ("transactional_policy", 16),
    ]

    def handler(sys_prompt, messages, tool_schemas):
        track, count = batches[batch_idx["n"]]
        bnum = batch_idx["n"]
        batch_idx["n"] += 1
        arr = []
        for i in range(count):
            arr.append({
                "seed_id": f"tau-{bnum*20+i:03d}",
                "public_source_dataset": "tau-bench",
                "public_source_raw": "raw",
                "domain_track": track,
                "category": "test_cat",
                "group_id": f"grp_{bnum}_{i}",
                "primary_risk": "policy_violation",
                "query": f"Hi I need help with batch {bnum} scenario number {i} for order 4521 please!",
                "expected_outcome": {"refund": None},
            })
        return LLMResponse(text=json.dumps(arr))

    raw_p = tmp_path / "raw.json"
    log_p = tmp_path / "log.md"
    curated = adapt_and_curate_realistic_cases(
        seeds,
        llm_client=MockLLMClient(handler),
        raw_candidates_path=raw_p,
        curation_log_path=log_p,
    )
    assert len(curated) == 60
    assert all(c["source"] == "realistic_public_adapted" for c in curated)
    assert log_p.exists()
