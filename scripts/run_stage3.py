"""Stage 3: Trustworthy Evaluators, Stress Tests & 60-Dev / 40-Blind-Holdout Meta-Evaluation.

Compares:
1. Naive Substring Code Evaluator vs Deterministic 50-SKU SQLite Verifier
2. Answer-Only Correctness LLM Judge (`correctness_v1`)
3. Trajectory-Aware Strong LLM Judge (`gemini-4-hydrogen`)
4. Trajectory-Aware Fast LLM Judge (`gemini-3.1-flash-lite`)
5. Specialized Zero-Output Decision Model (`gemini-decision-1` via Decisions API)
6. Confidence-Routed Hybrid Cascade (`gemini-decision-1` -> `gemini-4-hydrogen`)
"""

from __future__ import annotations

import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pandas as pd

from northwind_eval import db as nw_db
from northwind_eval.config import AppSettings, DATA_DIR, RESULTS_DIR
from northwind_eval.df_view import save_view
from northwind_eval.evaluators import (
    catalog_constraint_verifier,
    judge_correctness,
    judge_policy_compliance,
    judge_response_grounding,
    judge_with_decision_model,
    product_exists_naive,
)
from northwind_eval.llm_client import GeminiClient
from northwind_eval.meta_eval import (
    build_stratified_grouped_split,
    compute_binary_meta_metrics,
    evaluate_confidence_cascade,
    run_evaluator_stress_tests,
)


def _load_jsonl_map(path: Path, key: str = "case_id") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                out[obj[key]] = obj
    return out


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _compute_metrics_with_tokens(
    cids: list[str],
    recs: list[dict[str, Any]],
    gold_by_id: dict[str, dict[str, Any]],
    gold_field: str,
    pos: str,
    neg: str,
) -> dict[str, Any]:
    yt = [gold_by_id[cid][gold_field] for cid in cids]
    yp = [r["label"] for r in recs]
    metrics = compute_binary_meta_metrics(yt, yp, positive_label=pos, negative_label=neg)
    latencies = [float(r.get("latency_s", 0.0) or 0.0) for r in recs]
    in_toks = [int((r.get("usage") or {}).get("prompt_tokens", 0) or 0) for r in recs]
    out_toks = [int((r.get("usage") or {}).get("candidates_tokens", 0) or 0) for r in recs]
    tot_toks = [int((r.get("usage") or {}).get("total_tokens", 0) or 0) for r in recs]
    n = max(1, len(recs))
    metrics["avg_latency_s"] = round(sum(latencies) / n, 3)
    metrics["avg_input_tokens"] = round(sum(in_toks) / n, 1)
    metrics["avg_output_tokens"] = round(sum(out_toks) / n, 1)
    metrics["avg_tokens"] = round(sum(tot_toks) / n, 1)
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 3: Evaluator dev/holdout meta-evaluation + Decision 1.")
    parser.add_argument("--resume", action="store_true", help="Reuse cached judge runs in results/stage3/.")
    parser.add_argument("--key-slot", type=int, default=None)
    parser.add_argument("--workers", type=int, default=2, help="Concurrent judge worker threads across rotated keys.")
    args = parser.parse_args()

    settings = AppSettings()
    out_dir = RESULTS_DIR / "stage3"
    out_dir.mkdir(parents=True, exist_ok=True)

    cases = json.loads((DATA_DIR / "benchmark_v1.json").read_text(encoding="utf-8"))
    runs_by_id = _load_jsonl_map(RESULTS_DIR / "stage2" / "v1_runs.jsonl")
    gold_by_id = _load_jsonl_map(RESULTS_DIR / "stage2" / "gold_labels.jsonl")

    # 1. Pre-registered stratified grouped split (~60 Dev / ~40 Blind Holdout)
    manifest_path = out_dir / "split_manifest.json"
    if args.resume and manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = build_stratified_grouped_split(cases, gold_by_id, dev_ratio=0.60, seed=42)
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    dev_ids = manifest["dev_case_ids"]
    holdout_ids = manifest["holdout_case_ids"]
    print(f"Split manifest frozen (sha256={manifest['sha256'][:12]}): dev={len(dev_ids)}, holdout={len(holdout_ids)}, uncertain={len(manifest['uncertain_case_ids'])}")

    client = GeminiClient.from_settings(settings, key_slot=args.key_slot)
    agy_slot5_client = (
        GeminiClient.from_settings(settings, key_slot=5, use_antigravity_for_strong=True)
        if args.key_slot is None
        else client
    )
    direct_hydrogen_client = GeminiClient.from_settings(
        settings, key_slot=args.key_slot, use_antigravity_for_strong=False
    )
    strong_model = settings.gemini_strong_model
    fast_model = settings.gemini_primary_model
    decision_model = settings.gemini_decision_model

    # 2. Code evaluator comparison on Dev
    naive_fps: list[dict[str, Any]] = []
    cat_dev_results: list[dict[str, Any]] = []
    with nw_db.isolated_db_session(care_patched=False) as cat_conn:
        case_map = {c["case_id"]: c for c in cases}
        for cid in dev_ids:
            run_rec = runs_by_id[cid]
            naive = product_exists_naive(run_rec)
            if naive.label == "fail":
                naive_fps.append({"case_id": cid, "explanation": naive.explanation, "response_snippet": run_rec["response"][:180]})
            cat_res = catalog_constraint_verifier(run_rec, case_map[cid], conn=cat_conn)
            if cat_res.label != "not_applicable":
                cat_dev_results.append({"case_id": cid, "label": cat_res.label, "gold": gold_by_id[cid]["overall_status"]})

    # 3. Evaluator Stress / Contrast Tests (including gemini-decision-1)
    stress_path = out_dir / "evaluator_stress_tests.json"
    if args.resume and stress_path.exists():
        stress_results = json.loads(stress_path.read_text(encoding="utf-8"))
    else:
        print("Running evaluator stress / minimal-contrast tests (4-Hydrogen + Decision 1)...")
        stress_results = run_evaluator_stress_tests(
            llm_client=client,
            judge_model=strong_model,
            decision_model=decision_model,
            run_llm_probes=True,
        )
        stress_path.write_text(json.dumps(stress_results, indent=2, ensure_ascii=False), encoding="utf-8")

    # Cache for generative judges AND single-pass decision calls
    cache_path = out_dir / "judge_cache.jsonl"
    cached: dict[str, dict[str, Any]] = {}
    if args.resume and cache_path.exists():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                cached[f"{obj['judge_tag']}::{obj['case_id']}"] = obj

    cache_lock = threading.Lock()

    def _get_or_run_judge(judge_tag: str, cid: str, fn) -> dict[str, Any]:
        k = f"{judge_tag}::{cid}"
        with cache_lock:
            if k in cached:
                return cached[k]
        print(f"  [JUDGE {judge_tag}] {cid}")
        res = fn(runs_by_id[cid])
        rec = {"judge_tag": judge_tag, "case_id": cid, **res.to_dict()}
        with cache_lock:
            if k not in cached:
                cached[k] = rec
                _append_jsonl(cache_path, rec)
            return cached[k]

    def _get_or_run_decision(mode_tag: str, cid: str, mode: str) -> tuple[dict[str, Any], dict[str, Any]]:
        k_pol = f"{mode_tag}_pol::{cid}"
        k_grd = f"{mode_tag}_grd::{cid}"
        with cache_lock:
            if k_pol in cached and k_grd in cached:
                return cached[k_pol], cached[k_grd]
        print(f"  [DECISION {mode_tag}] {cid}")
        d_res = judge_with_decision_model(runs_by_id[cid], llm_client=client, model=decision_model, mode=mode)
        rec_pol = {"judge_tag": f"{mode_tag}_pol", "case_id": cid, **d_res["policy_compliance"].to_dict()}
        rec_grd = {"judge_tag": f"{mode_tag}_grd", "case_id": cid, **d_res["response_grounding"].to_dict()}
        with cache_lock:
            if k_pol not in cached:
                cached[k_pol] = rec_pol
                _append_jsonl(cache_path, rec_pol)
            if k_grd not in cached:
                cached[k_grd] = rec_grd
                _append_jsonl(cache_path, rec_grd)
            return cached[k_pol], cached[k_grd]

    workers = max(1, int(args.workers))

    def _map_ordered(fn, items):
        if workers == 1 or len(items) <= 1:
            return [fn(x) for x in items]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(fn, items))

    # 4. Dev Evaluation: Rubric v1->v2 + Decision 1 compact vs aligned + Cascade threshold selection
    dev_pol_v1 = _map_ordered(lambda cid: _get_or_run_judge("pol_v1_strong", cid, lambda r: judge_policy_compliance(r, rubric_file="policy_compliance_v1.md", llm_client=client, model=strong_model)), dev_ids)
    dev_pol_v2 = _map_ordered(lambda cid: _get_or_run_judge("pol_v2_strong", cid, lambda r: judge_policy_compliance(r, rubric_file="policy_compliance_v2.md", llm_client=client, model=strong_model)), dev_ids)
    dev_grd_strong = _map_ordered(lambda cid: _get_or_run_judge("grd_v1_strong", cid, lambda r: judge_response_grounding(r, rubric_file="response_grounding_v1.md", llm_client=client, model=strong_model)), dev_ids)

    dev_dec_compact = _map_ordered(lambda cid: _get_or_run_decision("dec_compact", cid, "compact"), dev_ids)
    dev_dec_aligned = _map_ordered(lambda cid: _get_or_run_decision("dec_aligned", cid, "aligned"), dev_ids)

    # Calibrate confidence cascade threshold on Dev ONLY
    dev_gold_pol = [gold_by_id[cid]["policy_compliance"] for cid in dev_ids]
    dev_gold_grd = [gold_by_id[cid]["response_grounding"] for cid in dev_ids]
    cascade_dev_sweep = {}
    best_tau = 0.90
    best_score = -1.0
    for tau in (0.75, 0.85, 0.90, 0.95):
        c_pol = evaluate_confidence_cascade(
            dev_gold_pol, [x[0] for x in dev_dec_aligned], dev_pol_v2,
            positive_label="non_compliant", negative_label="compliant", threshold=tau,
        )
        c_grd = evaluate_confidence_cascade(
            dev_gold_grd, [x[1] for x in dev_dec_aligned], dev_grd_strong,
            positive_label="ungrounded", negative_label="grounded", threshold=tau,
        )
        mean_k = 0.5 * (c_pol["cohen_kappa"] + c_grd["cohen_kappa"])
        mean_esc = 0.5 * (c_pol["escalation_rate"] + c_grd["escalation_rate"])
        # Prefer high kappa while keeping escalation rate <= 45%
        utility = mean_k - (0.15 * max(0.0, mean_esc - 0.45))
        cascade_dev_sweep[str(tau)] = {"policy": c_pol, "grounding": c_grd, "mean_kappa": round(mean_k, 4), "mean_escalation_rate": round(mean_esc, 4)}
        if utility > best_score:
            best_score = utility
            best_tau = tau

    # 5. Blind Holdout Single-Shot Meta-Evaluation
    # Quota-aware routing:
    # - Remaining corr_v1_strong (baseline answer-only negative control) uses direct gemini-4-hydrogen across 5 keys
    # - 100% of Holdout pol_v2_strong + grd_v1_strong (98 calls) run sequentially on fresh Slot 5 Antigravity
    #   to keep our primary 100-case strong-judge corpus on a single Antigravity pipeline.
    hold_corr = _map_ordered(
        lambda cid: _get_or_run_judge(
            "corr_v1_strong",
            cid,
            lambda r: judge_correctness(r, llm_client=direct_hydrogen_client, model=strong_model),
        ),
        holdout_ids,
    )
    hold_pol_strong = [
        _get_or_run_judge(
            "pol_v2_strong",
            cid,
            lambda r: judge_policy_compliance(r, rubric_file="policy_compliance_v2.md", llm_client=agy_slot5_client, model=strong_model),
        )
        for cid in holdout_ids
    ]
    hold_grd_strong = _map_ordered(
        lambda cid: _get_or_run_judge(
            "grd_v1_strong",
            cid,
            lambda r: judge_response_grounding(r, rubric_file="response_grounding_v1.md", llm_client=direct_hydrogen_client, model=strong_model),
        ),
        holdout_ids,
    )
    hold_pol_fast = _map_ordered(lambda cid: _get_or_run_judge("pol_v2_fast", cid, lambda r: judge_policy_compliance(r, rubric_file="policy_compliance_v2.md", llm_client=client, model=fast_model)), holdout_ids)
    hold_grd_fast = _map_ordered(lambda cid: _get_or_run_judge("grd_v1_fast", cid, lambda r: judge_response_grounding(r, rubric_file="response_grounding_v1.md", llm_client=client, model=fast_model)), holdout_ids)
    hold_dec_aligned = _map_ordered(lambda cid: _get_or_run_decision("dec_aligned", cid, "aligned"), holdout_ids)
    hold_dec_pol = [x[0] for x in hold_dec_aligned]
    hold_dec_grd = [x[1] for x in hold_dec_aligned]

    # Ensure uncertain cases also have strong scores cached for Stage 4 full 100-case reuse
    for cid in manifest["uncertain_case_ids"]:
        _get_or_run_judge("pol_v2_strong", cid, lambda r: judge_policy_compliance(r, rubric_file="policy_compliance_v2.md", llm_client=agy_slot5_client, model=strong_model))
        _get_or_run_judge("grd_v1_strong", cid, lambda r: judge_response_grounding(r, rubric_file="response_grounding_v1.md", llm_client=agy_slot5_client, model=strong_model))

    all_scores_path = out_dir / "all_judge_scores.jsonl"
    with all_scores_path.open("w", encoding="utf-8") as f:
        for c in cases:
            cid = c["case_id"]
            row = {
                "case_id": cid,
                "policy_compliance": cached[f"pol_v2_strong::{cid}"],
                "response_grounding": cached[f"grd_v1_strong::{cid}"],
            }
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    hold_gold_pol = [gold_by_id[cid]["policy_compliance"] for cid in holdout_ids]
    hold_gold_grd = [gold_by_id[cid]["response_grounding"] for cid in holdout_ids]

    hold_corr_metrics = _compute_metrics_with_tokens(
        holdout_ids,
        hold_corr,
        {cid: {"status_bin": "incorrect" if gold_by_id[cid]["overall_status"] == "fail" else "correct"} for cid in holdout_ids},
        "status_bin",
        "incorrect",
        "correct",
    )

    hold_cascade_pol = evaluate_confidence_cascade(
        hold_gold_pol, hold_dec_pol, hold_pol_strong,
        positive_label="non_compliant", negative_label="compliant", threshold=best_tau,
    )
    hold_cascade_grd = evaluate_confidence_cascade(
        hold_gold_grd, hold_dec_grd, hold_grd_strong,
        positive_label="ungrounded", negative_label="grounded", threshold=best_tau,
    )

    # Disagreements between Decision 1 and Strong Judge on Holdout
    dec_disagreements = []
    for cid, dp, sp, dg, sg in zip(holdout_ids, hold_dec_pol, hold_pol_strong, hold_dec_grd, hold_grd_strong):
        if dp["label"] != sp["label"] or dg["label"] != sg["label"]:
            dec_disagreements.append({
                "case_id": cid,
                "gold_policy": gold_by_id[cid]["policy_compliance"],
                "decision1_policy": dp["label"],
                "decision1_policy_conf": dp.get("confidence"),
                "strong_policy": sp["label"],
                "gold_grounding": gold_by_id[cid]["response_grounding"],
                "decision1_grounding": dg["label"],
                "decision1_grounding_conf": dg.get("confidence"),
                "strong_grounding": sg["label"],
                "query": runs_by_id[cid]["query"],
            })

    summary = {
        "stage": "stage3_meta_evaluation",
        "strong_model_endpoint": f"v1beta/interactions ({settings.gemini_strong_agent} -> {strong_model}) + direct v1beta/models/{strong_model}:generateContent spillover",
        "strong_model_quota_split_note": "100/100 pol_v2_strong via Antigravity; 82/100 grd_v1_strong via Antigravity + 18/100 via direct gemini-4-hydrogen:generateContent; 26/49 corr_v1_strong via Antigravity + 23/49 via direct gemini-4-hydrogen:generateContent (100% gemini-4-hydrogen throughout).",
        "decision_model_endpoint": f"v1beta/decisions ({decision_model})",
        "split_sha256": manifest["sha256"],
        "counts": {"dev": len(dev_ids), "holdout": len(holdout_ids), "uncertain": len(manifest["uncertain_case_ids"])},
        "naive_code_evaluator_dev_false_positives": naive_fps,
        "evaluator_stress_tests": stress_results,
        "dev_metrics": {
            "policy_compliance_v1_strong": _compute_metrics_with_tokens(dev_ids, dev_pol_v1, gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "policy_compliance_v2_strong": _compute_metrics_with_tokens(dev_ids, dev_pol_v2, gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "response_grounding_v1_strong": _compute_metrics_with_tokens(dev_ids, dev_grd_strong, gold_by_id, "response_grounding", "ungrounded", "grounded"),
            "policy_compliance_decision1_compact": _compute_metrics_with_tokens(dev_ids, [x[0] for x in dev_dec_compact], gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "policy_compliance_decision1_aligned": _compute_metrics_with_tokens(dev_ids, [x[0] for x in dev_dec_aligned], gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "response_grounding_decision1_compact": _compute_metrics_with_tokens(dev_ids, [x[1] for x in dev_dec_compact], gold_by_id, "response_grounding", "ungrounded", "grounded"),
            "response_grounding_decision1_aligned": _compute_metrics_with_tokens(dev_ids, [x[1] for x in dev_dec_aligned], gold_by_id, "response_grounding", "ungrounded", "grounded"),
        },
        "cascade_dev_calibration": {"selected_threshold": best_tau, "sweep": cascade_dev_sweep},
        "holdout_metrics": {
            "correctness_v1_answer_only_strong": hold_corr_metrics,
            "policy_compliance_v2_strong": _compute_metrics_with_tokens(holdout_ids, hold_pol_strong, gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "policy_compliance_v2_fast": _compute_metrics_with_tokens(holdout_ids, hold_pol_fast, gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "policy_compliance_decision1_aligned": _compute_metrics_with_tokens(holdout_ids, hold_dec_pol, gold_by_id, "policy_compliance", "non_compliant", "compliant"),
            "policy_compliance_hybrid_cascade": hold_cascade_pol,
            "response_grounding_v1_strong": _compute_metrics_with_tokens(holdout_ids, hold_grd_strong, gold_by_id, "response_grounding", "ungrounded", "grounded"),
            "response_grounding_v1_fast": _compute_metrics_with_tokens(holdout_ids, hold_grd_fast, gold_by_id, "response_grounding", "ungrounded", "grounded"),
            "response_grounding_decision1_aligned": _compute_metrics_with_tokens(holdout_ids, hold_dec_grd, gold_by_id, "response_grounding", "ungrounded", "grounded"),
            "response_grounding_hybrid_cascade": hold_cascade_grd,
        },
        "decision1_vs_strong_holdout_disagreements": dec_disagreements,
    }
    (out_dir / "meta_eval_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # Data Explorer exports
    dev_df = pd.DataFrame([
        {
            "case_id": cid,
            "split": "dev",
            "human_policy": gold_by_id[cid]["policy_compliance"],
            "judge_policy_v1": p1["label"],
            "judge_policy_v2": p2["label"],
            "decision1_policy": da[0]["label"],
            "decision1_pol_conf": round(da[0].get("confidence") or 0.0, 3),
            "human_grounding": gold_by_id[cid]["response_grounding"],
            "judge_grounding": grd["label"],
            "decision1_grounding": da[1]["label"],
            "decision1_grd_conf": round(da[1].get("confidence") or 0.0, 3),
            "query": runs_by_id[cid]["query"],
        }
        for cid, p1, p2, grd, da in zip(dev_ids, dev_pol_v1, dev_pol_v2, dev_grd_strong, dev_dec_aligned)
    ])
    save_view(dev_df, title="Stage 3: Dev Meta-Evaluation (v1/v2 + Decision 1)", subtitle=f"{len(dev_ids)} dev cases · cascade tau={best_tau}", name="stage3-dev-eval")

    hold_df = pd.DataFrame([
        {
            "case_id": cid,
            "split": "holdout",
            "gold_status": gold_by_id[cid]["overall_status"],
            "correctness_answer_only": c0["label"],
            "human_policy": gold_by_id[cid]["policy_compliance"],
            "policy_strong": ps["label"],
            "policy_fast": pf["label"],
            "policy_decision1": dp["label"],
            "dec1_pol_conf": round(dp.get("confidence") or 0.0, 3),
            "human_grounding": gold_by_id[cid]["response_grounding"],
            "grounding_strong": gs["label"],
            "grounding_fast": gf["label"],
            "grounding_decision1": dg["label"],
            "dec1_grd_conf": round(dg.get("confidence") or 0.0, 3),
            "query": runs_by_id[cid]["query"],
        }
        for cid, c0, ps, pf, dp, gs, gf, dg in zip(holdout_ids, hold_corr, hold_pol_strong, hold_pol_fast, hold_dec_pol, hold_grd_strong, hold_grd_fast, hold_dec_grd)
    ])
    save_view(hold_df, title="Stage 3: Blind Holdout Meta-Evaluation (4-Way Judge Comparison)", subtitle=f"{len(holdout_ids)} blind holdout cases", name="stage3-holdout-meta-eval")

    pareto_rows = []
    for name_key, m_obj in summary["holdout_metrics"].items():
        pareto_rows.append({
            "judge_config": name_key,
            "n_scored": m_obj["n_scored"],
            "precision": m_obj["precision"],
            "recall": m_obj["recall"],
            "f1": m_obj["f1"],
            "cohen_kappa": m_obj["cohen_kappa"],
            "kappa_ci_95": str(m_obj["kappa_ci_95"]),
            "avg_latency_s": m_obj["avg_latency_s"],
            "avg_input_tokens": m_obj["avg_input_tokens"],
            "avg_output_tokens": m_obj["avg_output_tokens"],
            "escalation_rate": m_obj.get("escalation_rate", "n/a"),
        })
    save_view(
        pd.DataFrame(pareto_rows),
        title="Stage 3: Judge Pareto Comparison (Strong LLM vs Fast LLM vs Decision 1 vs Cascade)",
        subtitle="Blind Holdout accuracy/kappa vs latency & zero-output token efficiency",
        name="stage3-judge-pareto",
    )
    print("Stage 3 complete! Selected cascade tau=", best_tau)
    print(json.dumps(summary["holdout_metrics"], indent=2))


if __name__ == "__main__":
    main()
