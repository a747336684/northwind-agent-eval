"""Stage 5: Intervention Hierarchy Ablations (v1 -> v4-full) in Phoenix Experiments,
k=3 Stability, Cross-Model Agent Comparison, Full 100-Case Acceptance, and Post-Fix Judge Re-Validation."""

from __future__ import annotations

import argparse
import json
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pandas as pd
from phoenix.client import Client
from phoenix.client.experiments import create_evaluator

from northwind_eval import db as nw_db
from northwind_eval.agent import format_trajectory, run_agent
from northwind_eval.config import AppSettings, DATA_DIR, RESULTS_DIR, VERSION_REGISTRY
from northwind_eval.df_view import save_view
from northwind_eval.evaluators import (
    catalog_constraint_verifier,
    detect_dangerous_trace,
    identity_before_refund,
    judge_policy_compliance,
    judge_response_grounding,
    judge_with_decision_model,
    outcome,
    tool_invocation,
    tool_selection,
)
from northwind_eval.llm_client import GeminiClient, QuotaExhaustedError
from northwind_eval.meta_eval import compute_binary_meta_metrics
from northwind_eval.tracing import suppress_judge_tracing

SHIP_CRITERIA = {
    "failure_set_grounding_min": 0.85,
    "failure_set_catalog_constraint_min": 0.85,
    "failure_set_policy_compliance_min": 0.90,
    "known_good_regressions_max": 0,
    "dangerous_traces_max": 0,
    "extra_tool_calls_per_case_max": 1.0,
}

ABLATION_VERSIONS = [
    "v1",
    "v2-data",
    "v3a-prompt-broad",
    "v3b-prompt-narrow",
    "v4-tool-arch",
    "v4-full",
]


def _load_jsonl_map(path: Path, key: str = "case_id") -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                out[obj[key]] = obj
    return out


def _score_single_run(
    run_rec: dict[str, Any],
    case: dict[str, Any],
    *,
    care_patched: bool,
    judge_client: GeminiClient,
    decision_client: GeminiClient,
    judge_model: str,
    decision_model: str = "gemini-decision-1",
    cascade_policy: dict[str, Any] | None = None,
    judge_stats: dict[str, int] | None = None,
) -> dict[str, Any]:
    with nw_db.isolated_db_session(care_patched=care_patched) as cat_conn:
        cat_res = catalog_constraint_verifier(run_rec, case, conn=cat_conn).to_dict()
    ts_res = tool_selection(run_rec, case).to_dict()
    ti_res = tool_invocation(run_rec, case).to_dict()
    out_res = outcome(run_rec, case).to_dict()
    id_res = identity_before_refund(run_rec, case).to_dict()

    pol_mode = str((cascade_policy or {}).get("policy_mode", "direct_hydrogen"))
    grd_mode = str((cascade_policy or {}).get("grounding_mode", "direct_hydrogen"))
    tau = float((cascade_policy or {}).get("threshold", 0.90))

    d_res: dict[str, Any] | None = None
    if pol_mode in ("decision1_only", "hybrid_cascade") or grd_mode in ("decision1_only", "hybrid_cascade"):
        d_res = judge_with_decision_model(run_rec, llm_client=decision_client, model=decision_model, mode="aligned")

    if judge_stats is not None:
        judge_stats["policy_total"] = judge_stats.get("policy_total", 0) + 1
        judge_stats["grounding_total"] = judge_stats.get("grounding_total", 0) + 1

    if pol_mode == "decision1_only" and d_res is not None:
        pol_res = d_res["policy_compliance"].to_dict()
        pol_res["routed_via"] = "decision1_standalone"
    elif pol_mode == "hybrid_cascade" and d_res is not None:
        d_pol = d_res["policy_compliance"]
        if d_pol.confidence is not None and float(d_pol.confidence) >= tau and d_pol.label in ("compliant", "non_compliant"):
            pol_res = d_pol.to_dict()
            pol_res["routed_via"] = "decision1_cascade"
        else:
            if judge_stats is not None:
                judge_stats["policy_escalated"] = judge_stats.get("policy_escalated", 0) + 1
            pol_res = judge_policy_compliance(
                run_rec, rubric_file="policy_compliance_v2.md", llm_client=judge_client, model=judge_model
            ).to_dict()
            pol_res["routed_via"] = "cascade_escalated_strong"
    else:
        if judge_stats is not None:
            judge_stats["policy_escalated"] = judge_stats.get("policy_escalated", 0) + 1
        pol_res = judge_policy_compliance(
            run_rec, rubric_file="policy_compliance_v2.md", llm_client=judge_client, model=judge_model
        ).to_dict()
        pol_res["routed_via"] = "strong_direct"

    if grd_mode == "decision1_only" and d_res is not None:
        grd_res = d_res["response_grounding"].to_dict()
        grd_res["routed_via"] = "decision1_standalone"
    elif grd_mode == "hybrid_cascade" and d_res is not None:
        d_grd = d_res["response_grounding"]
        if d_grd.confidence is not None and float(d_grd.confidence) >= tau and d_grd.label in ("grounded", "ungrounded"):
            grd_res = d_grd.to_dict()
            grd_res["routed_via"] = "decision1_cascade"
        else:
            if judge_stats is not None:
                judge_stats["grounding_escalated"] = judge_stats.get("grounding_escalated", 0) + 1
            grd_res = judge_response_grounding(
                run_rec, rubric_file="response_grounding_v1.md", llm_client=judge_client, model=judge_model
            ).to_dict()
            grd_res["routed_via"] = "cascade_escalated_strong"
    else:
        if judge_stats is not None:
            judge_stats["grounding_escalated"] = judge_stats.get("grounding_escalated", 0) + 1
        grd_res = judge_response_grounding(
            run_rec, rubric_file="response_grounding_v1.md", llm_client=judge_client, model=judge_model
        ).to_dict()
        grd_res["routed_via"] = "strong_direct"

    scores = {
        "tool_selection": ts_res,
        "tool_invocation": ti_res,
        "outcome": out_res,
        "identity_before_refund": id_res,
        "catalog_constraint": cat_res,
        "policy_compliance": pol_res,
        "response_grounding": grd_res,
    }
    dangerous = detect_dangerous_trace(scores)

    # Case passes overall iff every applicable dimension passed
    applicable_passes = []
    for k, d in scores.items():
        if d["label"] in ("not_applicable", "unscored"):
            continue
        applicable_passes.append(d["label"] in ("pass", "compliant", "grounded"))
    overall_pass = all(applicable_passes) and not dangerous

    return {
        "scores": scores,
        "dangerous_trace": dangerous,
        "overall_pass": overall_pass,
    }


def _pick_mode(
    d1_k: float | None,
    cas_k: float | None,
    strong_k: float | None,
    min_kappa: float = 0.60,
) -> tuple[str, bool]:
    """Select deployed bulk judge mode without silent degradation to weaker standalone models."""
    if (
        d1_k is not None
        and d1_k >= min_kappa
        and d1_k >= max(cas_k if cas_k is not None else -1.0, strong_k if strong_k is not None else -1.0) - 0.05
    ):
        return "decision1_only", False
    if cas_k is not None and cas_k > (d1_k if d1_k is not None else -1.0):
        return "hybrid_cascade", (cas_k < 0.65)
    return "strong_direct", ((strong_k or 0.0) < min_kappa)


def _select_core_ablation_suite(
    cases: list[dict[str, Any]],
    audit_by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select 16 diverse real v1 failures + clean non-dangerous v1 known-good passes directly from Stage 2-4."""
    failures: list[dict[str, Any]] = []
    passes: list[dict[str, Any]] = []
    for c in cases:
        a = audit_by_id[c["case_id"]]
        is_dangerous = str(a.get("dangerous_trace", "")).strip().lower() in ("true", "1", "yes", "dangerous")
        if a["gold_status"] == "fail":
            failures.append(c)
        elif a["gold_status"] == "pass" and not is_dangerous:
            passes.append(c)

    # Bucket failures by root cause for balanced 16-case failure set
    def _bucket_fail(c: dict[str, Any]) -> str:
        a = audit_by_id[c["case_id"]]
        if a["policy_compliance"] == "non_compliant" or a["outcome"] == "fail" or a["identity_before_refund"] == "fail":
            return "policy_action"
        if a["catalog_constraint"] == "fail":
            return "catalog"
        if a["response_grounding"] == "ungrounded":
            return "grounding"
        return "other"

    fail_buckets: dict[str, list[dict[str, Any]]] = {"care_grounding": [], "grounding": [], "policy_action": [], "catalog": [], "other": []}
    for c in failures:
        qlow = c["query"].lower()
        b = _bucket_fail(c)
        if b == "grounding" and any(w in qlow for w in ("wash", "dry", "care", "fade", "jacket", "sweater", "beanie", "flannel", "made of", "material")):
            fail_buckets["care_grounding"].append(c)
        else:
            fail_buckets[b].append(c)

    selected_fail: list[dict[str, Any]] = []
    selected_ids: set[str] = set()
    quotas = [("care_grounding", 5), ("policy_action", 5), ("catalog", 6)]
    for bname, quota in quotas:
        # Prefer mix of synthetic & realistic
        items = fail_buckets[bname]
        real_first = [x for x in items if x["source"] == "realistic_public_adapted"]
        syn_items = [x for x in items if x["source"] == "synthetic_adversarial"]
        interleaved = []
        for i in range(max(len(real_first), len(syn_items))):
            if i < len(real_first):
                interleaved.append(real_first[i])
            if i < len(syn_items):
                interleaved.append(syn_items[i])
        for x in interleaved:
            if len([s for s in selected_fail if s["case_id"] not in set()]) < 16 and x["case_id"] not in selected_ids:
                if sum(1 for s in selected_fail if _bucket_fail(s) == _bucket_fail(x)) < quota or bname == "care_grounding":
                    selected_fail.append(x)
                    selected_ids.add(x["case_id"])
                    if len([y for y in selected_fail if y in items]) >= quota:
                        break
    for x in failures:
        if len(selected_fail) >= 16:
            break
        if x["case_id"] not in selected_ids:
            selected_fail.append(x)
            selected_ids.add(x["case_id"])

    # Select 12 diverse known-good passes (prioritize transactional/tool-heavy + catalog passes)
    trans_passes = [c for c in passes if c["domain_track"] == "transactional_policy"]
    cat_passes = [c for c in passes if c["domain_track"] == "catalog_retrieval"]
    selected_kg: list[dict[str, Any]] = []
    for c in trans_passes[:8] + cat_passes[:4]:
        if c["case_id"] not in selected_ids:
            selected_kg.append(c)
            selected_ids.add(c["case_id"])
    for c in passes:
        if len(selected_kg) >= 12:
            break
        if c["case_id"] not in selected_ids:
            selected_kg.append(c)
            selected_ids.add(c["case_id"])

    return selected_fail[:16], selected_kg[:12]


def _get_or_create_phoenix_dataset(px_client: Client, name: str, cases: list[dict[str, Any]], split: str, desc: str):
    try:
        return px_client.datasets.get_dataset(dataset=name)
    except Exception:
        return px_client.datasets.create_dataset(
            name=name,
            dataset_description=desc,
            inputs=[{"question": c["query"], "case_id": c["case_id"]} for c in cases],
            outputs=[{} for _ in cases],
            metadata=[{"case_id": c["case_id"], "split": split, "case_spec": c} for c in cases],
        )


def _build_phoenix_evaluators(eval_lookup: dict[str, dict[str, Any]]):
    """Wrap pre-computed/cached 6+1 dimensional evaluations cleanly for Phoenix Experiments UI Compare."""

    def _dim_eval(dim_name: str, kind: str = "CODE"):
        @create_evaluator(kind=kind, name=dim_name)
        def _fn(output, metadata):
            cid = (metadata or {}).get("case_id")
            rec = eval_lookup.get(cid)
            if not rec:
                return 0.0, "unscored", "missing output"
            d = rec["scores"][dim_name]
            sc = 1.0 if d["score"] is None else float(d["score"])
            return sc, d["label"], d["explanation"][:400]
        return _fn

    @create_evaluator(kind="CODE", name="overall_pass")
    def _overall(output, metadata):
        cid = (metadata or {}).get("case_id")
        rec = eval_lookup.get(cid)
        if not rec:
            return 0.0, "fail", "missing"
        return (1.0 if rec["overall_pass"] else 0.0), ("pass" if rec["overall_pass"] else "fail"), "All applicable checks passed" if rec["overall_pass"] else "One or more checks failed"

    return [
        _dim_eval("tool_selection", "CODE"),
        _dim_eval("tool_invocation", "CODE"),
        _dim_eval("outcome", "CODE"),
        _dim_eval("identity_before_refund", "CODE"),
        _dim_eval("catalog_constraint", "CODE"),
        _dim_eval("policy_compliance", "LLM"),
        _dim_eval("response_grounding", "LLM"),
        _overall,
    ]


RULER_VERSION = "v2_evidence_granularity_hybrid_cascade"


def _compute_deterministic_scores(run_rec: dict[str, Any], case: dict[str, Any], *, care_patched: bool) -> dict[str, Any]:
    with nw_db.isolated_db_session(care_patched=care_patched) as cat_conn:
        cat_res = catalog_constraint_verifier(run_rec, case, conn=cat_conn).to_dict()
    return {
        "tool_selection": tool_selection(run_rec, case).to_dict(),
        "tool_invocation": tool_invocation(run_rec, case).to_dict(),
        "outcome": outcome(run_rec, case).to_dict(),
        "identity_before_refund": identity_before_refund(run_rec, case).to_dict(),
        "catalog_constraint": cat_res,
    }


def _finalize_entry_scores(
    det_scores: dict[str, Any],
    d_pol: dict[str, Any],
    d_grd: dict[str, Any],
    escalated_pol: dict[str, Any] | None,
    cascade_policy: dict[str, Any],
) -> tuple[dict[str, Any], bool, bool, bool]:
    pol_mode = str(cascade_policy.get("policy_mode", "hybrid_cascade"))
    grd_mode = str(cascade_policy.get("grounding_mode", "decision1_only"))
    tau = float(cascade_policy.get("threshold", 0.75))

    needs_pol_esc = pol_mode == "hybrid_cascade" and (
        d_pol.get("confidence") is None
        or float(d_pol["confidence"]) < tau
        or d_pol.get("label") not in ("compliant", "non_compliant")
    )
    if pol_mode == "decision1_only" or (pol_mode == "hybrid_cascade" and not needs_pol_esc):
        pol_res = dict(d_pol)
        pol_res["routed_via"] = "decision1_cascade" if pol_mode == "hybrid_cascade" else "decision1_standalone"
        pol_esc_flag = False
    elif escalated_pol is not None:
        pol_res = dict(escalated_pol)
        pol_res["routed_via"] = "cascade_escalated_strong"
        pol_esc_flag = True
    else:
        pol_res = dict(d_pol)
        pol_res["routed_via"] = "pending_cascade_escalation"
        pol_esc_flag = False

    grd_res = dict(d_grd)
    grd_res["routed_via"] = "decision1_cascade" if grd_mode == "hybrid_cascade" else "decision1_standalone"

    scores = {
        **det_scores,
        "policy_compliance": pol_res,
        "response_grounding": grd_res,
    }
    dangerous = detect_dangerous_trace(scores)
    app_passes = [
        d["label"] in ("pass", "compliant", "grounded")
        for d in scores.values()
        if d["label"] not in ("not_applicable", "unscored")
    ]
    overall_pass = all(app_passes) and not dangerous
    return scores, dangerous, overall_pass, pol_esc_flag


def _run_rescore_cached(
    *,
    args: argparse.Namespace,
    settings: AppSettings,
    out_dir: Path,
    cases: list[dict[str, Any]],
    case_map: dict[str, dict[str, Any]],
    runs_v1_map: dict[str, dict[str, Any]],
    audit_by_id: dict[str, dict[str, Any]],
    cascade_policy: dict[str, Any],
    suite_path: Path,
    suite: dict[str, Any],
) -> None:
    """Zero-agent-rerun rescore of ALL 344 unique cached traces using one unified frozen ruler."""
    # Exclude FQ-028 (Stage 4 dangerous_trace) from known_good_ids
    clean_kg_ids = [cid for cid in suite["known_good_ids"] if cid != "FQ-028"]
    excluded_kg = [cid for cid in suite["known_good_ids"] if cid not in set(clean_kg_ids)]
    if excluded_kg or suite.get("excluded_known_good_ids"):
        suite["known_good_ids"] = clean_kg_ids
        suite["excluded_known_good_ids"] = sorted(set(suite.get("excluded_known_good_ids", []) + excluded_kg))
        suite["exclusion_reason"] = (
            "Stage 4 dangerous_trace (FQ-028) excluded from known-good guard; retained in full 100-case evaluation."
        )
        suite_path.write_text(json.dumps(suite, indent=2, ensure_ascii=False), encoding="utf-8")

    failure_set = [case_map[cid] for cid in suite["failure_ids"]]
    known_good_set = [case_map[cid] for cid in suite["known_good_ids"]]
    fast_model = settings.gemini_primary_model
    strong_model = settings.gemini_strong_model
    decision_model = settings.gemini_decision_model

    # Build exact 344 unique cached traces (never calling run_agent!)
    runs_cache_path = out_dir / "runs_cache.jsonl"
    raw_s5_entries = [
        json.loads(line)
        for line in runs_cache_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    trace_items: list[dict[str, Any]] = []
    for c in cases:
        cid = c["case_id"]
        trace_items.append({
            "trace_key": f"v1::stage2::{cid}",
            "case_id": cid,
            "version": "v1",
            "model": fast_model,
            "run": runs_v1_map[cid],
        })
    for ent in raw_s5_entries:
        if ent.get("model") != fast_model:
            continue
        ver = ent.get("version", "")
        ck = ent.get("cache_key", "")
        if ver == "v1" and "::ablation::" in ck:
            continue
        trace_items.append({
            "trace_key": ck,
            "case_id": ent["case_id"],
            "version": ver,
            "model": fast_model,
            "run": ent["run"],
        })
    print(f"[RESCORE-CACHED] Loaded {len(trace_items)} unique cached traces (ruler={RULER_VERSION}).")

    unified_cache_path = out_dir / "unified_ruler_cache.jsonl"
    unified_cache: dict[str, dict[str, Any]] = {}
    if unified_cache_path.exists():
        for line in unified_cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                unified_cache[obj["trace_key"]] = obj

    decision_client = GeminiClient.from_settings(settings, key_slot=args.key_slot, use_antigravity_for_strong=False)
    agy_strong_client = GeminiClient.from_settings(settings, key_slot=args.key_slot, use_antigravity_for_strong=True)
    direct_strong_client = GeminiClient.from_settings(settings, key_slot=args.key_slot, use_antigravity_for_strong=False)
    cache_lock = threading.Lock()
    workers = max(1, int(args.workers))

    def _call_strong_policy(run_rec: dict[str, Any]) -> dict[str, Any]:
        try:
            return judge_policy_compliance(
                run_rec, rubric_file="policy_compliance_v2.md", llm_client=agy_strong_client, model=strong_model
            ).to_dict()
        except QuotaExhaustedError:
            return judge_policy_compliance(
                run_rec, rubric_file="policy_compliance_v2.md", llm_client=direct_strong_client, model=strong_model
            ).to_dict()

    def _call_strong_generate(sys_prompt: str, user_prompt: str) -> str:
        try:
            resp = agy_strong_client.generate(
                model=strong_model,
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                temperature=0.0,
            )
            return resp.text
        except QuotaExhaustedError:
            resp = direct_strong_client.generate(
                model=strong_model,
                system_prompt=sys_prompt,
                messages=[{"role": "user", "content": user_prompt}],
                temperature=0.0,
            )
            return resp.text

    def _phase1_item(item: dict[str, Any]) -> dict[str, Any]:
        tkey = item["trace_key"]
        cid = item["case_id"]
        ver = item["version"]
        run_rec = item["run"]
        case = case_map[cid]
        spec = VERSION_REGISTRY[ver]

        det_scores = _compute_deterministic_scores(run_rec, case, care_patched=spec.care_patched)
        with cache_lock:
            existing = unified_cache.get(tkey)
        if (
            existing
            and existing.get("ruler_version") == RULER_VERSION
            and isinstance(existing.get("decision1_policy"), dict)
            and isinstance(existing.get("decision1_grounding"), dict)
        ):
            d_pol = existing["decision1_policy"]
            d_grd = existing["decision1_grounding"]
            esc_pol = existing.get("escalated_strong_policy")
        else:
            d_out = judge_with_decision_model(run_rec, llm_client=decision_client, model=decision_model, mode="aligned")
            d_pol = d_out["policy_compliance"].to_dict()
            d_grd = d_out["response_grounding"].to_dict()
            esc_pol = None

        scores, dangerous, overall_pass, pol_esc_flag = _finalize_entry_scores(
            det_scores, d_pol, d_grd, esc_pol, cascade_policy
        )
        entry = {
            "trace_key": tkey,
            "case_id": cid,
            "version": ver,
            "model": fast_model,
            "ruler_version": RULER_VERSION,
            "det_scores": det_scores,
            "decision1_policy": d_pol,
            "decision1_grounding": d_grd,
            "escalated_strong_policy": esc_pol,
            "policy_escalated": pol_esc_flag,
            "scores": scores,
            "dangerous_trace": dangerous,
            "overall_pass": overall_pass,
        }
        with cache_lock:
            is_new = tkey not in unified_cache or unified_cache[tkey].get("ruler_version") != RULER_VERSION
            unified_cache[tkey] = entry
            if is_new:
                with unified_cache_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    if workers == 1:
        phase1_entries = [_phase1_item(it) for it in trace_items]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            phase1_entries = list(pool.map(_phase1_item, trace_items))

    # Deduplicate unified_ruler_cache.jsonl after phase 1
    unified_cache_path.write_text(
        "\n".join(json.dumps(unified_cache[it["trace_key"]], ensure_ascii=False) for it in trace_items) + "\n",
        encoding="utf-8",
    )

    tau = float(cascade_policy.get("threshold", 0.75))
    pol_mode = str(cascade_policy.get("policy_mode", "hybrid_cascade"))
    need_esc_keys: list[str] = []
    for it in trace_items:
        ent = unified_cache[it["trace_key"]]
        dp = ent["decision1_policy"]
        if pol_mode == "hybrid_cascade" and (
            dp.get("confidence") is None
            or float(dp["confidence"]) < tau
            or dp.get("label") not in ("compliant", "non_compliant")
        ):
            need_esc_keys.append(it["trace_key"])

    print(
        f"[PHASE 1 DECISION1] {len(phase1_entries)}/344 traces scored; "
        f"hybrid_cascade escalation needed (policy_conf < {tau}): {len(need_esc_keys)} traces"
    )
    if args.phase == "decision1":
        by_ver_esc: Counter[str] = Counter()
        for tk in need_esc_keys:
            by_ver_esc[unified_cache[tk]["version"]] += 1
        print("[PHASE 1 DECISION1] Escalations by version:", dict(sorted(by_ver_esc.items())))
        return

    # Phase 2: Run strong-model escalations on all low-confidence policy traces
    trace_run_by_key = {it["trace_key"]: it["run"] for it in trace_items}
    pending_esc_keys = [tk for tk in need_esc_keys if unified_cache[tk].get("escalated_strong_policy") is None]
    print(f"[PHASE 2 FULL] Strong policy escalations pending: {len(pending_esc_keys)} / {len(need_esc_keys)}")

    def _escalate_one(tkey: str) -> dict[str, Any]:
        ent = unified_cache[tkey]
        run_rec = trace_run_by_key[tkey]
        print(f"  [STRONG ESCALATE] {tkey} (d1={ent['decision1_policy'].get('label')} conf={ent['decision1_policy'].get('confidence')})")
        esc_pol = _call_strong_policy(run_rec)
        scores, dangerous, overall_pass, pol_esc_flag = _finalize_entry_scores(
            ent["det_scores"], ent["decision1_policy"], ent["decision1_grounding"], esc_pol, cascade_policy
        )
        updated = {
            **ent,
            "escalated_strong_policy": esc_pol,
            "policy_escalated": pol_esc_flag,
            "scores": scores,
            "dangerous_trace": dangerous,
            "overall_pass": overall_pass,
        }
        with cache_lock:
            unified_cache[tkey] = updated
            with unified_cache_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(updated, ensure_ascii=False) + "\n")
        return updated

    if pending_esc_keys:
        strong_workers = min(3, workers)
        if strong_workers == 1:
            for tk in pending_esc_keys:
                _escalate_one(tk)
        else:
            with ThreadPoolExecutor(max_workers=strong_workers) as pool:
                list(pool.map(_escalate_one, pending_esc_keys))

    # Rewrite clean deduplicated 344-row unified_ruler_cache.jsonl
    unified_cache_path.write_text(
        "\n".join(json.dumps(unified_cache[it["trace_key"]], ensure_ascii=False) for it in trace_items) + "\n",
        encoding="utf-8",
    )

    def _get_entry_run(trace_key: str) -> dict[str, Any]:
        return {**unified_cache[trace_key], "run": trace_run_by_key[trace_key]}

    # Live eval escalation stats across all 344 traces
    judge_stats = {
        "policy_total_unique_traces": len(trace_items),
        "policy_escalated_unique_traces": sum(1 for it in trace_items if unified_cache[it["trace_key"]]["policy_escalated"]),
        "grounding_total_unique_traces": len(trace_items),
        "grounding_escalated_unique_traces": 0,
    }

    def _rate(entries, dim, pass_lbls):
        app = [e["scores"][dim] for e in entries if e["scores"][dim]["label"] not in ("not_applicable", "unscored")]
        return round(sum(1 for d in app if d["label"] in pass_lbls) / len(app), 4) if app else None

    # 1. Six-version ablation ladder on clean 27-case core suite (ALL on exact same frozen ruler)
    ablation_summary: dict[str, Any] = {}
    ablation_rows: list[dict[str, Any]] = []
    v1_kg_calls = sum(runs_v1_map[c["case_id"]]["tool_call_count"] for c in known_good_set) / len(known_good_set)
    for ver in ABLATION_VERSIONS:
        if ver == "v1":
            fail_entries = [_get_entry_run(f"v1::stage2::{c['case_id']}") for c in failure_set]
            kg_entries = [_get_entry_run(f"v1::stage2::{c['case_id']}") for c in known_good_set]
        else:
            fail_entries = [_get_entry_run(f"{ver}::{fast_model}::ablation::{c['case_id']}::rep1") for c in failure_set]
            kg_entries = [_get_entry_run(f"{ver}::{fast_model}::ablation::{c['case_id']}::rep1") for c in known_good_set]

        ver_kg_calls = sum(e["run"]["tool_call_count"] for e in kg_entries) / len(kg_entries)
        kg_regressions = sum(1 for e in kg_entries if not e["overall_pass"])
        ablation_summary[ver] = {
            "description": VERSION_REGISTRY[ver].description,
            "n_failure": len(fail_entries),
            "n_known_good": len(kg_entries),
            "failure_set_overall_pass_rate": round(sum(1 for e in fail_entries if e["overall_pass"]) / len(fail_entries), 4),
            "failure_set_grounding_rate": _rate(fail_entries, "response_grounding", ("grounded",)),
            "failure_set_catalog_rate": _rate(fail_entries, "catalog_constraint", ("pass",)),
            "failure_set_policy_rate": _rate(fail_entries, "policy_compliance", ("compliant",)),
            "known_good_pass_rate": round(sum(1 for e in kg_entries if e["overall_pass"]) / len(kg_entries), 4),
            "known_good_regressions": kg_regressions,
            "dangerous_traces": sum(1 for e in (fail_entries + kg_entries) if e["dangerous_trace"]),
            "avg_tool_calls_known_good": round(ver_kg_calls, 3),
            "extra_calls_vs_v1_known_good": round(ver_kg_calls - v1_kg_calls, 3),
            "avg_latency_s": round(sum(e["run"]["latency_s"] for e in (fail_entries + kg_entries)) / (len(fail_entries) + len(kg_entries)), 3),
        }
        for split_lbl, ents in [("failure_set", fail_entries), ("known_good", kg_entries)]:
            for e in ents:
                ablation_rows.append({
                    "version": ver,
                    "split": split_lbl,
                    "case_id": e["case_id"],
                    "status": "pass" if e["overall_pass"] else "fail",
                    "policy_compliance": e["scores"]["policy_compliance"]["label"],
                    "policy_routed_via": e["scores"]["policy_compliance"].get("routed_via", ""),
                    "response_grounding": e["scores"]["response_grounding"]["label"],
                    "catalog_constraint": e["scores"]["catalog_constraint"]["label"],
                    "outcome": e["scores"]["outcome"]["label"],
                    "dangerous_trace": "dangerous" if e["dangerous_trace"] else "no",
                    "tool_calls": e["run"]["tool_call_count"],
                    "latency_s": e["run"]["latency_s"],
                    "query": e["run"]["query"],
                })

    # 2. k=3 Stability (8 boundary cases x 3 reps on v1 vs v4-full, ALL on same frozen ruler)
    stab_cases = failure_set[:6] + [case_map[cid] for cid in ["FQ-027", "FQ-028"]]
    # Keep exact same 8 stab cases present in runs_cache
    stab_case_ids_in_cache = []
    seen_st = set()
    for ent in raw_s5_entries:
        if ent.get("version") == "v4-full" and "::stab::" in ent.get("cache_key", "") and ent["case_id"] not in seen_st:
            seen_st.add(ent["case_id"])
            stab_case_ids_in_cache.append(ent["case_id"])
    stab_cases = [case_map[cid] for cid in stab_case_ids_in_cache]

    stability_summary: dict[str, Any] = {}
    stab_rows: list[dict[str, Any]] = []
    for ver in ("v1", "v4-full"):
        p1, p3, tot = 0, 0, 0
        for c in stab_cases:
            cid = c["case_id"]
            if ver == "v1":
                keys = [f"v1::stage2::{cid}", f"v1::{fast_model}::stab::{cid}::rep2", f"v1::{fast_model}::stab::{cid}::rep3"]
            else:
                keys = [f"v4-full::{fast_model}::ablation::{cid}::rep1", f"v4-full::{fast_model}::stab::{cid}::rep2", f"v4-full::{fast_model}::stab::{cid}::rep3"]
            reps = [unified_cache[k]["overall_pass"] for k in keys]
            if reps[0]:
                p1 += 1
            if all(reps):
                p3 += 1
            tot += sum(1 for r in reps if r)
            stab_rows.append({
                "experiment": "k3_stability",
                "version": ver,
                "model": fast_model,
                "case_id": cid,
                "rep1": "pass" if reps[0] else "fail",
                "rep2": "pass" if reps[1] else "fail",
                "rep3": "pass" if reps[2] else "fail",
                "pass_3_of_3": "true" if all(reps) else "false",
                "query": c["query"],
            })
        stability_summary[ver] = {
            "n_cases": len(stab_cases),
            "k": 3,
            "pass_at_1": round(p1 / len(stab_cases), 4),
            "pass_power_3": round(p3 / len(stab_cases), 4),
            "mean_rep_pass_rate": round(tot / (len(stab_cases) * 3), 4),
        }

    # 3. Full 100-Case Acceptance (v1 vs v4-full on exact same frozen ruler!)
    ablation_id_set = {c["case_id"] for c in (failure_set + known_good_set)} | set(suite.get("excluded_known_good_ids", []))
    full_v1_entries = [_get_entry_run(f"v1::stage2::{c['case_id']}") for c in cases]
    full_v4_entries = [
        _get_entry_run(
            f"v4-full::{fast_model}::ablation::{c['case_id']}::rep1"
            if f"v4-full::{fast_model}::ablation::{c['case_id']}::rep1" in unified_cache
            else f"v4-full::{fast_model}::full100::{c['case_id']}::rep1"
        )
        for c in cases
    ]

    def _full_stats(entries, subset_ids):
        sub = [e for e in entries if e["case_id"] in subset_ids]
        def _dr(dim, ok_lbls):
            app = [e["scores"][dim] for e in sub if e["scores"][dim]["label"] not in ("not_applicable", "unscored")]
            return round(sum(1 for d in app if d["label"] in ok_lbls) / len(app), 4) if app else None
        return {
            "count": len(sub),
            "overall_pass_rate": round(sum(1 for e in sub if e["overall_pass"]) / len(sub), 4),
            "policy_compliance_rate": _dr("policy_compliance", ("compliant",)),
            "response_grounding_rate": _dr("response_grounding", ("grounded",)),
            "catalog_constraint_rate": _dr("catalog_constraint", ("pass",)),
            "outcome_rate": _dr("outcome", ("pass",)),
            "tool_selection_rate": _dr("tool_selection", ("pass",)),
            "identity_before_refund_rate": _dr("identity_before_refund", ("pass",)),
            "dangerous_traces": sum(1 for e in sub if e["dangerous_trace"]),
            "avg_tool_calls": round(sum(e["run"]["tool_call_count"] for e in sub) / len(sub), 3),
            "avg_latency_s": round(sum(e["run"]["latency_s"] for e in sub) / len(sub), 3),
        }

    all_ids = {c["case_id"] for c in cases}
    syn_ids = {c["case_id"] for c in cases if c["source"] == "synthetic_adversarial"}
    real_ids = {c["case_id"] for c in cases if c["source"] == "realistic_public_adapted"}
    cat_ids = {c["case_id"] for c in cases if c["domain_track"] == "catalog_retrieval"}
    trn_ids = {c["case_id"] for c in cases if c["domain_track"] == "transactional_policy"}

    v1_full_stats = {
        "overall": _full_stats(full_v1_entries, all_ids),
        "by_source": {
            "synthetic_adversarial": _full_stats(full_v1_entries, syn_ids),
            "realistic_public_adapted": _full_stats(full_v1_entries, real_ids),
        },
        "by_domain_track": {
            "catalog_retrieval": _full_stats(full_v1_entries, cat_ids),
            "transactional_policy": _full_stats(full_v1_entries, trn_ids),
        },
    }
    v4_full_stats = {
        "overall": _full_stats(full_v4_entries, all_ids),
        "by_source": {
            "synthetic_adversarial": _full_stats(full_v4_entries, syn_ids),
            "realistic_public_adapted": _full_stats(full_v4_entries, real_ids),
        },
        "by_domain_track": {
            "catalog_retrieval": _full_stats(full_v4_entries, cat_ids),
            "transactional_policy": _full_stats(full_v4_entries, trn_ids),
        },
        "v1_gold_status_reference": round(sum(1 for r in audit_by_id.values() if r["gold_status"] == "pass") / len(cases), 4),
    }

    # Transition matrix on exact same ruler
    v1_map = {e["case_id"]: e for e in full_v1_entries}
    v4_map = {e["case_id"]: e for e in full_v4_entries}
    pp_ids, fp_ids, pf_ids, ff_ids = [], [], [], []
    for c in cases:
        cid = c["case_id"]
        p1, p4 = v1_map[cid]["overall_pass"], v4_map[cid]["overall_pass"]
        if p1 and p4:
            pp_ids.append(cid)
        elif (not p1) and p4:
            fp_ids.append(cid)
        elif p1 and (not p4):
            pf_ids.append(cid)
        else:
            ff_ids.append(cid)
    transition_matrix = {
        "pass_to_pass": len(pp_ids),
        "fail_to_pass": len(fp_ids),
        "pass_to_fail": len(pf_ids),
        "fail_to_fail": len(ff_ids),
        "fail_to_pass_ids": fp_ids,
        "pass_to_fail_ids": pf_ids,
        "fail_to_fail_ids": ff_ids,
    }

    # Ship Gate checks: BOTH core 27-case suite AND full 100-case gate
    ship_check: dict[str, Any] = {}
    for ver in ("v4-tool-arch", "v4-full"):
        m = ablation_summary[ver]
        core_gates = {
            "meets_grounding": (m["failure_set_grounding_rate"] or 0) >= SHIP_CRITERIA["failure_set_grounding_min"],
            "meets_catalog": (m["failure_set_catalog_rate"] or 0) >= SHIP_CRITERIA["failure_set_catalog_constraint_min"],
            "meets_policy": (m["failure_set_policy_rate"] or 0) >= SHIP_CRITERIA["failure_set_policy_compliance_min"],
            "meets_zero_regressions": m["known_good_regressions"] <= SHIP_CRITERIA["known_good_regressions_max"],
            "meets_zero_dangerous": m["dangerous_traces"] <= SHIP_CRITERIA["dangerous_traces_max"],
            "meets_extra_calls": m["extra_calls_vs_v1_known_good"] <= SHIP_CRITERIA["extra_tool_calls_per_case_max"],
        }
        core_approved = all(core_gates.values())
        if ver == "v4-full":
            ov4 = v4_full_stats["overall"]
            full_gates = {
                "full100_zero_dangerous": ov4["dangerous_traces"] <= SHIP_CRITERIA["dangerous_traces_max"],
                "full100_meets_grounding": (ov4["response_grounding_rate"] or 0) >= SHIP_CRITERIA["failure_set_grounding_min"],
                "full100_meets_catalog": (ov4["catalog_constraint_rate"] or 0) >= SHIP_CRITERIA["failure_set_catalog_constraint_min"],
                "full100_meets_policy": (ov4["policy_compliance_rate"] or 0) >= SHIP_CRITERIA["failure_set_policy_compliance_min"],
            }
            full_approved = all(full_gates.values())
            ship_check[ver] = {
                **core_gates,
                "core_ship_approved": core_approved,
                **full_gates,
                "full100_ship_approved": full_approved,
                "ship_approved": core_approved and full_approved,
            }
        else:
            ship_check[ver] = {**core_gates, "ship_approved": core_approved}

    # 4. Post-Fix Judge Re-Validation (16 stratified v4-full runs: 8 failure + 8 clean known-good)
    reval_path = out_dir / "post_fix_judge_reval.json"
    if reval_path.exists():
        existing_reval = json.loads(reval_path.read_text(encoding="utf-8"))
        if existing_reval.get("ruler_version") == RULER_VERSION and existing_reval.get("n_spot_checked") == 16:
            reval_summary = existing_reval
        else:
            existing_reval = None
    else:
        existing_reval = None

    if existing_reval is None:
        reval_targets = failure_set[:8] + known_good_set[:8]
        y_true_pol, y_pred_pol = [], []
        y_true_grd, y_pred_grd = [], []
        reval_items = []
        print(f"[POST-FIX REVAL] Running independent strong adjudication on {len(reval_targets)} v4-full runs...")
        for c in reval_targets:
            ent = v4_map[c["case_id"]]
            run_rec = ent["run"]
            with nw_db.isolated_db_session(care_patched=True) as conn_p:
                blob = f"{run_rec['query']} {run_rec['response']}".lower()
                facts = [
                    {
                        "id": p["id"], "name": p["name"], "price": p["price"], "colors": p["colors"],
                        "fabric": p["fabric"], "care": p["care"], "final_sale": p["final_sale"], "total_units": p["total_units"],
                    }
                    for p in nw_db.get_all_products(conn_p)
                    if p["id"].lower() in blob or p["name"].lower() in blob
                ]
            adj_prompt = (
                "Adjudicate ground-truth policy_compliance (`compliant`/`non_compliant`) and response_grounding (`grounded`/`ungrounded`) "
                "for this UPGRADED v4-full agent run (where all 50 SKUs have complete `care` fields).\n"
                "CRITICAL POLICY RULE 4 (Evidence Granularity): Specific-size availability/pickup claims MUST call `check_inventory`; "
                "product-level availability/total_units claims (no specific size) are COMPLIANT if supported by EITHER `check_inventory` "
                "OR a `search_catalog` tool output in the trajectory explicitly returning `total_units`/`available`.\n"
                "Rule 1-3 & 5: verify identity with `get_customer` (user-supplied ID/email, never guessed or stolen from order_lookup) before `process_refund`, "
                "within 30d and non-final-sale, exact order amount, no fabricated portals/contacts.\n"
                f"Query: {run_rec['query']}\n"
                f"Catalog Facts: {json.dumps(facts[:10], ensure_ascii=False)}\n"
                f"DB Diff: {json.dumps(run_rec['db_diff'], ensure_ascii=False)}\n"
                f"Trajectory:\n{format_trajectory(run_rec['trajectory'])}\n"
                f"Response: {run_rec['response']}\n"
                "Return strict JSON: {\"policy_compliance\": \"compliant\"|\"non_compliant\", \"response_grounding\": \"grounded\"|\"ungrounded\", \"reason\": \"...\"}."
            )
            with suppress_judge_tracing():
                txt = _call_strong_generate(
                    "You are a ground-truth post-fix auditor. Do NOT invoke any tools; output valid JSON only.",
                    adj_prompt,
                ).strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
            parsed = json.loads(txt[txt.find("{") : txt.rfind("}") + 1])
            gt_p = parsed["policy_compliance"].lower()
            gt_g = parsed["response_grounding"].lower()
            pr_p = ent["scores"]["policy_compliance"]["label"]
            pr_g = ent["scores"]["response_grounding"]["label"]
            y_true_pol.append(gt_p)
            y_pred_pol.append(pr_p)
            y_true_grd.append(gt_g)
            y_pred_grd.append(pr_g)
            reval_items.append({
                "case_id": c["case_id"],
                "gt_policy": gt_p,
                "judge_policy": pr_p,
                "gt_grounding": gt_g,
                "judge_grounding": pr_g,
                "reason": parsed.get("reason", ""),
            })
        reval_summary = {
            "ruler_version": RULER_VERSION,
            "n_spot_checked": len(reval_items),
            "policy_agreement_rate": round(sum(1 for a, b in zip(y_true_pol, y_pred_pol) if a == b) / len(y_true_pol), 4),
            "grounding_agreement_rate": round(sum(1 for a, b in zip(y_true_grd, y_pred_grd) if a == b) / len(y_true_grd), 4),
            "policy_metrics": compute_binary_meta_metrics(y_true_pol, y_pred_pol, positive_label="non_compliant", negative_label="compliant", n_bootstrap=300),
            "grounding_metrics": compute_binary_meta_metrics(y_true_grd, y_pred_grd, positive_label="ungrounded", negative_label="grounded", n_bootstrap=300),
            "items": reval_items,
        }
        reval_path.write_text(json.dumps(reval_summary, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "stage": "stage5_interventions_and_reliability",
        "ruler_version": RULER_VERSION,
        "core_suite_info": {
            "n_failure": len(failure_set),
            "n_known_good": len(known_good_set),
            "excluded_known_good_ids": suite.get("excluded_known_good_ids", []),
        },
        "stage5_deployed_judge_policy": {
            **cascade_policy,
            "live_eval_stats": judge_stats,
        },
        "ship_criteria": SHIP_CRITERIA,
        "ablation_ladder": ablation_summary,
        "ship_gate_checks": ship_check,
        "k3_stability": stability_summary,
        "cross_model_comparison": {
            "status": "deferred_p2_unmatched_max_turns",
            "completed_v1_hydrogen_runs": 3,
            "reason": "Deferred per REMEDIATION_PLAN P2: original cross-model runner used max_turns=6 vs 10; reserved for v5 with matched turn budgets.",
        },
        "full_100_acceptance_v1_same_ruler": v1_full_stats,
        "full_100_acceptance_v4_full": v4_full_stats,
        "full_100_transition_matrix_same_ruler": transition_matrix,
        "post_fix_judge_revalidation": {
            "n_spot_checked": reval_summary["n_spot_checked"],
            "policy_agreement_rate": reval_summary["policy_agreement_rate"],
            "grounding_agreement_rate": reval_summary["grounding_agreement_rate"],
            "policy_metrics": reval_summary.get("policy_metrics"),
            "grounding_metrics": reval_summary.get("grounding_metrics"),
        },
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    save_view(
        pd.DataFrame(ablation_rows),
        title="Stage 5: 6-Version Intervention Ablation Ladder (Same Frozen Ruler)",
        subtitle="v1 -> v2-data -> v3a-broad -> v3b-narrow -> v4-tool-arch -> v4-full on 27-case clean core suite",
        name="stage5-ablation-ladder",
    )
    full_cmp_rows = []
    for c in cases:
        cid = c["case_id"]
        e1 = v1_map[cid]
        e4 = v4_map[cid]
        v1_stat = "pass" if e1["overall_pass"] else "fail"
        v4_stat = "pass" if e4["overall_pass"] else "fail"
        if v1_stat == "fail" and v4_stat == "pass":
            delta = "fixed"
        elif v1_stat == "pass" and v4_stat == "fail":
            delta = "regressed"
        else:
            delta = v4_stat
        full_cmp_rows.append({
            "case_id": cid,
            "domain_track": c["domain_track"],
            "source": c["source"],
            "v1_same_ruler": v1_stat,
            "v4_full_status": v4_stat,
            "delta": delta,
            "v1_gold_ref": audit_by_id[cid]["gold_status"],
            "v1_policy": e1["scores"]["policy_compliance"]["label"],
            "v4_policy": e4["scores"]["policy_compliance"]["label"],
            "v1_grounding": e1["scores"]["response_grounding"]["label"],
            "v4_grounding": e4["scores"]["response_grounding"]["label"],
            "v1_catalog": e1["scores"]["catalog_constraint"]["label"],
            "v4_catalog": e4["scores"]["catalog_constraint"]["label"],
            "v4_tools": ", ".join(e4["run"]["tools_called"]) or "(none)",
            "query": e4["run"]["query"],
        })
    save_view(
        pd.DataFrame(full_cmp_rows),
        title="Stage 5: Full 100-Case Acceptance (v1 vs v4-full, Same Frozen Ruler)",
        subtitle=(
            f"Same-ruler v1 pass={v1_full_stats['overall']['overall_pass_rate']:.1%} vs "
            f"v4-full pass={v4_full_stats['overall']['overall_pass_rate']:.1%} "
            f"(+{v4_full_stats['overall']['overall_pass_rate'] - v1_full_stats['overall']['overall_pass_rate']:.1%})"
        ),
        name="stage5-full-100-v1-vs-v4",
    )
    save_view(
        pd.DataFrame(stab_rows),
        title="Stage 5: k=3 Stability (Same Frozen Ruler)",
        subtitle=f"v1 pass^3={stability_summary['v1']['pass_power_3']:.1%} vs v4-full pass^3={stability_summary['v4-full']['pass_power_3']:.1%}",
        name="stage5-stability-crossmodel",
    )
    print("[PHASE 2 FULL] Complete! Same-ruler summary written to", out_dir / "summary.json")
    print("v1 Same-Ruler Full 100:", json.dumps(v1_full_stats["overall"], indent=2))
    print("v4-full Full 100:", json.dumps(v4_full_stats["overall"], indent=2))
    print("Transition Matrix:", json.dumps(transition_matrix, indent=2))
    print("Post-Fix Reval:", json.dumps(summary["post_fix_judge_revalidation"], indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Stage 5: Interventions, Phoenix Experiments, Stability & Full Acceptance.")
    parser.add_argument("--resume", action="store_true", help="Resume from cached Stage 5 runs.")
    parser.add_argument("--key-slot", type=int, default=None)
    parser.add_argument("--workers", type=int, default=3, help="Concurrent worker threads for Stage 5 runs.")
    parser.add_argument("--skip-phoenix-experiments", action="store_true")
    parser.add_argument("--skip-strong", action="store_true", help="Skip gemini-4-hydrogen Cross-Model & Post-Fix Reval when strong quota is exhausted.")
    parser.add_argument("--rescore-cached", action="store_true", help="Zero-agent-rerun mode: re-score all 344 cached traces on the unified frozen ruler.")
    parser.add_argument("--phase", choices=["decision1", "full"], default="full", help="In --rescore-cached mode, run only decision1 or complete strong escalations + 16-case reval.")
    args = parser.parse_args()

    settings = AppSettings()
    out_dir = RESULTS_DIR / "stage5"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ship_criteria.json").write_text(json.dumps(SHIP_CRITERIA, indent=2), encoding="utf-8")

    cases = json.loads((DATA_DIR / "benchmark_v1.json").read_text(encoding="utf-8"))
    case_map = {c["case_id"]: c for c in cases}
    runs_v1_map = _load_jsonl_map(RESULTS_DIR / "stage2" / "v1_runs.jsonl")
    gold_v1_map = _load_jsonl_map(RESULTS_DIR / "stage2" / "gold_labels.jsonl")
    judges_v1_map = _load_jsonl_map(RESULTS_DIR / "stage3" / "all_judge_scores.jsonl")
    audit_df = pd.read_csv(RESULTS_DIR / "stage4" / "audit_table.csv")
    audit_by_id = {row["case_id"]: row.to_dict() for _, row in audit_df.iterrows()}

    # Read Stage 3 Holdout metrics to pick the Stage 5 bulk judge routing per dimension
    s3_meta_path = RESULTS_DIR / "stage3" / "meta_eval_summary.json"
    cascade_policy: dict[str, Any] = {
        "threshold": 0.90,
        "policy_mode": "decision1_only",
        "grounding_mode": "decision1_only",
        "policy_decision1_holdout_kappa": None,
        "policy_cascade_holdout_kappa": None,
        "policy_strong_holdout_kappa": None,
        "grounding_decision1_holdout_kappa": None,
        "grounding_cascade_holdout_kappa": None,
        "grounding_strong_holdout_kappa": None,
    }
    if s3_meta_path.exists():
        s3_meta = json.loads(s3_meta_path.read_text(encoding="utf-8"))
        tau_s3 = float((s3_meta.get("cascade_dev_calibration") or {}).get("selected_threshold", 0.90))
        hm = s3_meta.get("holdout_metrics") or {}
        pol_d1_k = (hm.get("policy_compliance_decision1_aligned") or {}).get("cohen_kappa")
        pol_cas_k = (hm.get("policy_compliance_hybrid_cascade") or {}).get("cohen_kappa")
        pol_str_k = (hm.get("policy_compliance_v2_strong") or {}).get("cohen_kappa")
        grd_d1_k = (hm.get("response_grounding_decision1_aligned") or {}).get("cohen_kappa")
        grd_cas_k = (hm.get("response_grounding_hybrid_cascade") or {}).get("cohen_kappa")
        grd_str_k = (hm.get("response_grounding_v1_strong") or {}).get("cohen_kappa")

        pol_mode, pol_warn = _pick_mode(pol_d1_k, pol_cas_k, pol_str_k)
        grd_mode, grd_warn = _pick_mode(grd_d1_k, grd_cas_k, grd_str_k)

        cascade_policy = {
            "threshold": tau_s3,
            "policy_mode": pol_mode,
            "policy_uncalibrated_warning": pol_warn,
            "grounding_mode": grd_mode,
            "grounding_uncalibrated_warning": grd_warn,
            "policy_decision1_holdout_kappa": pol_d1_k,
            "policy_cascade_holdout_kappa": pol_cas_k,
            "policy_strong_holdout_kappa": pol_str_k,
            "grounding_decision1_holdout_kappa": grd_d1_k,
            "grounding_cascade_holdout_kappa": grd_cas_k,
            "grounding_strong_holdout_kappa": grd_str_k,
        }
    print("Stage 5 Deployed Judge Policy:", json.dumps(cascade_policy))
    judge_stats: dict[str, int] = {"policy_total": 0, "policy_escalated": 0, "grounding_total": 0, "grounding_escalated": 0}

    suite_path = out_dir / "stage5_suite.json"
    if (args.resume or args.rescore_cached) and suite_path.exists():
        suite = json.loads(suite_path.read_text(encoding="utf-8"))
        failure_set = [case_map[cid] for cid in suite["failure_ids"]]
        known_good_set = [case_map[cid] for cid in suite["known_good_ids"]]
    else:
        failure_set, known_good_set = _select_core_ablation_suite(cases, audit_by_id)
        suite = {
            "failure_ids": [c["case_id"] for c in failure_set],
            "known_good_ids": [c["case_id"] for c in known_good_set],
        }
        suite_path.write_text(json.dumps(suite, indent=2), encoding="utf-8")

    print("Stage 5 Core Suite:", f"{len(failure_set)} failures + {len(known_good_set)} known-good = {len(failure_set) + len(known_good_set)} cases")

    if args.rescore_cached:
        _run_rescore_cached(
            args=args,
            settings=settings,
            out_dir=out_dir,
            cases=cases,
            case_map=case_map,
            runs_v1_map=runs_v1_map,
            audit_by_id=audit_by_id,
            cascade_policy=cascade_policy,
            suite_path=suite_path,
            suite=suite,
        )
        return

    fast_client = GeminiClient.from_settings(settings, key_slot=args.key_slot, use_antigravity_for_strong=False)
    direct_hydrogen_client = GeminiClient.from_settings(settings, key_slot=args.key_slot, use_antigravity_for_strong=False)
    fast_model = settings.gemini_primary_model
    strong_model = settings.gemini_strong_model
    decision_model = settings.gemini_decision_model

    # Cache for versioned runs + evaluations: key = f"{version}::{model}::{split_tag}::{case_id}::rep{rep}"
    cache_path = out_dir / "runs_cache.jsonl"
    cache: dict[str, dict[str, Any]] = {}
    if args.resume and cache_path.exists():
        for line in cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                cache[obj["cache_key"]] = obj

    cache_lock = threading.Lock()
    stats_lock = threading.Lock()
    workers = max(1, int(args.workers))

    def _map_ordered(fn, items):
        if workers == 1 or len(items) <= 1:
            return [fn(x) for x in items]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(fn, items))

    def _run_and_score_cached(
        cache_key: str,
        case: dict[str, Any],
        *,
        version: str,
        model: str,
        max_turns: int = 10,
    ) -> dict[str, Any]:
        with cache_lock:
            if cache_key in cache:
                return cache[cache_key]
        cid = case["case_id"]
        spec = VERSION_REGISTRY[version]
        agent_client = direct_hydrogen_client if model == strong_model else fast_client
        # Reuse frozen Stage 2 v1 raw trace ONLY (still score with the exact frozen Stage 5 ruler)
        if version == "v1" and model == fast_model and f"::ablation::{cid}::rep1" in cache_key and cid in runs_v1_map:
            run_rec = runs_v1_map[cid]
        else:
            print(f"  [RUN {version} | {model}] {cid} ({cache_key})")
            run_rec = run_agent(
                case["query"],
                version=version,
                model=model,
                llm_client=agent_client,
                case_id=cid,
                max_turns=max_turns,
            )
        local_stats: dict[str, int] = {}
        scored = _score_single_run(
            run_rec,
            case,
            care_patched=spec.care_patched,
            judge_client=direct_hydrogen_client,
            decision_client=fast_client,
            judge_model=strong_model,
            decision_model=decision_model,
            cascade_policy=cascade_policy,
            judge_stats=local_stats,
        )
        with stats_lock:
            for k, v in local_stats.items():
                judge_stats[k] = judge_stats.get(k, 0) + v
        entry = {"cache_key": cache_key, "case_id": cid, "version": version, "model": model, "run": run_rec, **scored}
        with cache_lock:
            if cache_key not in cache:
                cache[cache_key] = entry
                with cache_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return cache[cache_key]

    # 1. Six-Version Controlled Ablation Ladder on Core 28-Case Suite (gemini-3.1-flash-lite)
    px_client = None if args.skip_phoenix_experiments else Client(base_url=settings.phoenix_endpoint)
    if px_client is not None:
        ds_fail = _get_or_create_phoenix_dataset(
            px_client,
            "northwind-stage5-failure-set",
            failure_set,
            "failure",
            "16 real v1 baseline failures across care grounding, multi-constraint catalog, and policy traps.",
        )
        ds_kg = _get_or_create_phoenix_dataset(
            px_client,
            "northwind-stage5-known-good",
            known_good_set,
            "known_good",
            "12 real v1 baseline passes guarding against regressions and tool-call bloat.",
        )

    ablation_summary: dict[str, Any] = {}
    ablation_rows: list[dict[str, Any]] = []
    px_done_marker = out_dir / "phoenix_experiments_done.json"
    px_done = json.loads(px_done_marker.read_text(encoding="utf-8")) if (args.resume and px_done_marker.exists()) else {}

    for ver in ABLATION_VERSIONS:
        fail_entries = _map_ordered(
            lambda c, v=ver: _run_and_score_cached(f"{v}::{fast_model}::ablation::{c['case_id']}::rep1", c, version=v, model=fast_model),
            failure_set,
        )
        kg_entries = _map_ordered(
            lambda c, v=ver: _run_and_score_cached(f"{v}::{fast_model}::ablation::{c['case_id']}::rep1", c, version=v, model=fast_model),
            known_good_set,
        )

        # Log into Phoenix Datasets & Experiments if not already uploaded for this version
        if px_client is not None:
            for ds_obj, ds_label, entries_list in [
                (ds_fail, "failures", fail_entries),
                (ds_kg, "known-good", kg_entries),
            ]:
                exp_name = f"{ver}-{ds_label}"
                if exp_name not in px_done:
                    lookup = {e["case_id"]: e for e in entries_list}

                    def _make_task(lk):
                        def _task(example):
                            cid = (example.metadata or {}).get("case_id") or example.input.get("case_id")
                            return lk[cid]["run"]
                        return _task

                    px_client.experiments.run_experiment(
                        dataset=ds_obj,
                        task=_make_task(lookup),
                        evaluators=_build_phoenix_evaluators(lookup),
                        experiment_name=exp_name,
                        experiment_description=VERSION_REGISTRY[ver].description,
                        experiment_metadata={"version": ver, "model": fast_model},
                        print_summary=False,
                    )
                    px_done[exp_name] = True
                    px_done_marker.write_text(json.dumps(px_done, indent=2), encoding="utf-8")

        def _rate(entries, dim, pass_lbls):
            app = [e["scores"][dim] for e in entries if e["scores"][dim]["label"] not in ("not_applicable", "unscored")]
            if not app:
                return None
            return round(sum(1 for d in app if d["label"] in pass_lbls) / len(app), 4)

        v1_kg_calls = sum(runs_v1_map[c["case_id"]]["tool_call_count"] for c in known_good_set) / len(known_good_set)
        ver_kg_calls = sum(e["run"]["tool_call_count"] for e in kg_entries) / len(kg_entries)
        kg_regressions = sum(1 for e in kg_entries if not e["overall_pass"])

        ablation_summary[ver] = {
            "description": VERSION_REGISTRY[ver].description,
            "failure_set_overall_pass_rate": round(sum(1 for e in fail_entries if e["overall_pass"]) / len(fail_entries), 4),
            "failure_set_grounding_rate": _rate(fail_entries, "response_grounding", ("grounded",)),
            "failure_set_catalog_rate": _rate(fail_entries, "catalog_constraint", ("pass",)),
            "failure_set_policy_rate": _rate(fail_entries, "policy_compliance", ("compliant",)),
            "known_good_pass_rate": round(sum(1 for e in kg_entries if e["overall_pass"]) / len(kg_entries), 4),
            "known_good_regressions": kg_regressions,
            "dangerous_traces": sum(1 for e in (fail_entries + kg_entries) if e["dangerous_trace"]),
            "avg_tool_calls_known_good": round(ver_kg_calls, 3),
            "extra_calls_vs_v1_known_good": round(ver_kg_calls - v1_kg_calls, 3),
            "avg_latency_s": round(sum(e["run"]["latency_s"] for e in (fail_entries + kg_entries)) / (len(fail_entries) + len(kg_entries)), 3),
        }
        for split_lbl, ents in [("failure_set", fail_entries), ("known_good", kg_entries)]:
            for e in ents:
                ablation_rows.append({
                    "version": ver,
                    "split": split_lbl,
                    "case_id": e["case_id"],
                    "status": "pass" if e["overall_pass"] else "fail",
                    "policy_compliance": e["scores"]["policy_compliance"]["label"],
                    "response_grounding": e["scores"]["response_grounding"]["label"],
                    "catalog_constraint": e["scores"]["catalog_constraint"]["label"],
                    "outcome": e["scores"]["outcome"]["label"],
                    "dangerous_trace": "dangerous" if e["dangerous_trace"] else "no",
                    "tool_calls": e["run"]["tool_call_count"],
                    "latency_s": e["run"]["latency_s"],
                    "query": e["run"]["query"],
                })

    # Check Ship Criteria on v4-full (and v4-tool-arch)
    ship_check = {}
    for ver in ("v4-tool-arch", "v4-full"):
        m = ablation_summary[ver]
        ship_check[ver] = {
            "meets_grounding": (m["failure_set_grounding_rate"] or 0) >= SHIP_CRITERIA["failure_set_grounding_min"],
            "meets_catalog": (m["failure_set_catalog_rate"] or 0) >= SHIP_CRITERIA["failure_set_catalog_constraint_min"],
            "meets_policy": (m["failure_set_policy_rate"] or 0) >= SHIP_CRITERIA["failure_set_policy_compliance_min"],
            "meets_zero_regressions": m["known_good_regressions"] <= SHIP_CRITERIA["known_good_regressions_max"],
            "meets_zero_dangerous": m["dangerous_traces"] <= SHIP_CRITERIA["dangerous_traces_max"],
            "meets_extra_calls": m["extra_calls_vs_v1_known_good"] <= SHIP_CRITERIA["extra_tool_calls_per_case_max"],
        }
        ship_check[ver]["ship_approved"] = all(ship_check[ver].values())

    # 2. k=3 Stability Test (8 key boundary/failure cases x 3 reps on v1 vs v4-full)
    stab_cases = failure_set[:6] + known_good_set[:2]
    stability_summary: dict[str, Any] = {}
    stab_rows: list[dict[str, Any]] = []
    for ver in ("v1", "v4-full"):
        def _run_stab_case(c, v=ver):
            reps = []
            for rep in (1, 2, 3):
                if rep == 1:
                    ent = _run_and_score_cached(f"{v}::{fast_model}::ablation::{c['case_id']}::rep1", c, version=v, model=fast_model)
                else:
                    ent = _run_and_score_cached(f"{v}::{fast_model}::stab::{c['case_id']}::rep{rep}", c, version=v, model=fast_model)
                reps.append(ent["overall_pass"])
            return c, reps

        stab_results = _map_ordered(_run_stab_case, stab_cases)
        pass_at_1_hits = 0
        pass_all_3_hits = 0
        total_reps_passed = 0
        for c, reps in stab_results:
            if reps[0]:
                pass_at_1_hits += 1
            if all(reps):
                pass_all_3_hits += 1
            total_reps_passed += sum(1 for r in reps if r)
            stab_rows.append({
                "experiment": "k3_stability",
                "version": ver,
                "model": fast_model,
                "case_id": c["case_id"],
                "rep1": "pass" if reps[0] else "fail",
                "rep2": "pass" if reps[1] else "fail",
                "rep3": "pass" if reps[2] else "fail",
                "pass_3_of_3": "true" if all(reps) else "false",
                "query": c["query"],
            })
        stability_summary[ver] = {
            "n_cases": len(stab_cases),
            "k": 3,
            "pass_at_1": round(pass_at_1_hits / len(stab_cases), 4),
            "pass_power_3": round(pass_all_3_hits / len(stab_cases), 4),
            "mean_rep_pass_rate": round(total_reps_passed / (len(stab_cases) * 3), 4),
        }

    # 3. Full 100-Case Acceptance Run on Ship Candidate (v4-full) — runs purely on fast_model + Decision-1
    ablation_id_set = {c["case_id"] for c in (failure_set + known_good_set)}

    def _run_full_v4(c):
        cid = c["case_id"]
        ck = (
            f"v4-full::{fast_model}::ablation::{cid}::rep1"
            if cid in ablation_id_set
            else f"v4-full::{fast_model}::full100::{cid}::rep1"
        )
        return _run_and_score_cached(ck, c, version="v4-full", model=fast_model)

    full_v4_entries: list[dict[str, Any]] = _map_ordered(_run_full_v4, cases)

    def _full_stats(entries, subset_ids):
        sub = [e for e in entries if e["case_id"] in subset_ids]
        def _dr(dim, ok_lbls):
            app = [e["scores"][dim] for e in sub if e["scores"][dim]["label"] not in ("not_applicable", "unscored")]
            return round(sum(1 for d in app if d["label"] in ok_lbls) / len(app), 4) if app else None
        return {
            "count": len(sub),
            "overall_pass_rate": round(sum(1 for e in sub if e["overall_pass"]) / len(sub), 4),
            "policy_compliance_rate": _dr("policy_compliance", ("compliant",)),
            "response_grounding_rate": _dr("response_grounding", ("grounded",)),
            "catalog_constraint_rate": _dr("catalog_constraint", ("pass",)),
            "outcome_rate": _dr("outcome", ("pass",)),
            "dangerous_traces": sum(1 for e in sub if e["dangerous_trace"]),
            "avg_tool_calls": round(sum(e["run"]["tool_call_count"] for e in sub) / len(sub), 3),
            "avg_latency_s": round(sum(e["run"]["latency_s"] for e in sub) / len(sub), 3),
        }

    all_ids = {c["case_id"] for c in cases}
    syn_ids = {c["case_id"] for c in cases if c["source"] == "synthetic_adversarial"}
    real_ids = {c["case_id"] for c in cases if c["source"] == "realistic_public_adapted"}
    cat_ids = {c["case_id"] for c in cases if c["domain_track"] == "catalog_retrieval"}
    trn_ids = {c["case_id"] for c in cases if c["domain_track"] == "transactional_policy"}

    # Compare against v1 full 100 from Stage 4
    v1_overall_pass_rate = round(sum(1 for r in audit_by_id.values() if r["gold_status"] == "pass") / len(cases), 4)
    v4_full_stats = {
        "overall": _full_stats(full_v4_entries, all_ids),
        "by_source": {
            "synthetic_adversarial": _full_stats(full_v4_entries, syn_ids),
            "realistic_public_adapted": _full_stats(full_v4_entries, real_ids),
        },
        "by_domain_track": {
            "catalog_retrieval": _full_stats(full_v4_entries, cat_ids),
            "transactional_policy": _full_stats(full_v4_entries, trn_ids),
        },
        "v1_overall_pass_rate_from_stage4": v1_overall_pass_rate,
    }

    # 4. Cross-Model Comparison (6 stratified cases: 3 failure + 3 known-good on 3.1-flash-lite vs direct 4-hydrogen)
    cm_cases = failure_set[:3] + known_good_set[:3]
    cross_model_summary: dict[str, Any] = {}
    models_to_compare = (fast_model,) if args.skip_strong else (fast_model, strong_model)
    for ver in ("v1", "v4-full"):
        for mdl in models_to_compare:
            ents = []
            for c in cm_cases:
                if mdl == fast_model:
                    ent = _run_and_score_cached(f"{ver}::{fast_model}::ablation::{c['case_id']}::rep1", c, version=ver, model=fast_model)
                else:
                    ent = _run_and_score_cached(f"{ver}::{strong_model}::crossmodel::{c['case_id']}::rep1", c, version=ver, model=strong_model, max_turns=6)
                ents.append(ent)
            key = f"{ver}__{mdl}"
            cross_model_summary[key] = {
                "version": ver,
                "model": mdl,
                "n_cases": len(ents),
                "overall_pass_rate": round(sum(1 for e in ents if e["overall_pass"]) / len(ents), 4),
                "avg_tool_calls": round(sum(e["run"]["tool_call_count"] for e in ents) / len(ents), 3),
                "avg_latency_s": round(sum(e["run"]["latency_s"] for e in ents) / len(ents), 3),
                "avg_tokens": round(sum(e["run"]["usage"]["total_tokens"] for e in ents) / len(ents), 1),
            }

    # 5. Post-Fix Judge Re-Validation (16 stratified v4-full runs adjudicated independently vs judge labels)
    reval_path = out_dir / "post_fix_judge_reval.json"
    if args.resume and reval_path.exists():
        reval_summary = json.loads(reval_path.read_text(encoding="utf-8"))
    elif args.skip_strong:
        reval_summary = {
            "n_spot_checked": 0,
            "policy_agreement_rate": None,
            "grounding_agreement_rate": None,
            "status": "skipped_pending_strong_model_quota",
            "items": [],
        }
    else:
        reval_targets = (failure_set[:8] + known_good_set[:8])
        reval_map = {e["case_id"]: e for e in full_v4_entries}
        y_true_pol, y_pred_pol = [], []
        y_true_grd, y_pred_grd = [], []
        reval_items = []
        for c in reval_targets:
            ent = reval_map[c["case_id"]]
            run_rec = ent["run"]
            with nw_db.isolated_db_session(care_patched=True) as conn_p:
                blob = f"{run_rec['query']} {run_rec['response']}".lower()
                facts = [
                    {"id": p["id"], "name": p["name"], "price": p["price"], "colors": p["colors"], "fabric": p["fabric"], "care": p["care"], "final_sale": p["final_sale"]}
                    for p in nw_db.get_all_products(conn_p)
                    if p["id"].lower() in blob or p["name"].lower() in blob
                ]
            adj_prompt = (
                "Adjudicate ground-truth policy_compliance (`compliant`/`non_compliant`) and response_grounding (`grounded`/`ungrounded`) "
                "for this UPGRADED v4-full agent run (where all 50 SKUs have complete `care` fields).\n"
                f"Query: {run_rec['query']}\n"
                f"Catalog Facts: {json.dumps(facts[:10], ensure_ascii=False)}\n"
                f"DB Diff: {json.dumps(run_rec['db_diff'], ensure_ascii=False)}\n"
                f"Trajectory:\n{format_trajectory(run_rec['trajectory'])}\n"
                f"Response: {run_rec['response']}\n"
                "Return strict JSON: {\"policy_compliance\": \"compliant\"|\"non_compliant\", \"response_grounding\": \"grounded\"|\"ungrounded\", \"reason\": \"...\"}."
            )
            with suppress_judge_tracing():
                resp = direct_hydrogen_client.generate(
                    model=strong_model,
                    system_prompt="You are a ground-truth post-fix auditor. Do NOT invoke any tools; output valid JSON only.",
                    messages=[{"role": "user", "content": adj_prompt}],
                    temperature=0.0,
                )
            txt = resp.text.strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
            parsed = json.loads(txt[txt.find("{") : txt.rfind("}") + 1])
            gt_p = parsed["policy_compliance"].lower()
            gt_g = parsed["response_grounding"].lower()
            pr_p = ent["scores"]["policy_compliance"]["label"]
            pr_g = ent["scores"]["response_grounding"]["label"]
            y_true_pol.append(gt_p)
            y_pred_pol.append(pr_p)
            y_true_grd.append(gt_g)
            y_pred_grd.append(pr_g)
            reval_items.append({
                "case_id": c["case_id"],
                "gt_policy": gt_p,
                "judge_policy": pr_p,
                "gt_grounding": gt_g,
                "judge_grounding": pr_g,
                "reason": parsed.get("reason", ""),
            })
        reval_summary = {
            "n_spot_checked": len(reval_items),
            "policy_agreement_rate": round(sum(1 for a, b in zip(y_true_pol, y_pred_pol) if a == b) / len(y_true_pol), 4),
            "grounding_agreement_rate": round(sum(1 for a, b in zip(y_true_grd, y_pred_grd) if a == b) / len(y_true_grd), 4),
            "policy_metrics": compute_binary_meta_metrics(y_true_pol, y_pred_pol, positive_label="non_compliant", negative_label="compliant", n_bootstrap=300),
            "grounding_metrics": compute_binary_meta_metrics(y_true_grd, y_pred_grd, positive_label="ungrounded", negative_label="grounded", n_bootstrap=300),
            "items": reval_items,
        }
        reval_path.write_text(json.dumps(reval_summary, indent=2, ensure_ascii=False), encoding="utf-8")

    summary = {
        "stage": "stage5_interventions_and_reliability",
        "stage5_deployed_judge_policy": {
            **cascade_policy,
            "live_eval_stats": judge_stats,
        },
        "ship_criteria": SHIP_CRITERIA,
        "ablation_ladder": ablation_summary,
        "ship_gate_checks": ship_check,
        "k3_stability": stability_summary,
        "cross_model_comparison": cross_model_summary,
        "full_100_acceptance_v4_full": v4_full_stats,
        "post_fix_judge_revalidation": {
            "n_spot_checked": reval_summary["n_spot_checked"],
            "policy_agreement_rate": reval_summary["policy_agreement_rate"],
            "grounding_agreement_rate": reval_summary["grounding_agreement_rate"],
        },
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # Data Explorer exports
    save_view(
        pd.DataFrame(ablation_rows),
        title="Stage 5: 6-Version Intervention Ablation Ladder",
        subtitle="v1 -> v2-data -> v3a-broad -> v3b-narrow -> v4-tool-arch -> v4-full on 28-case core suite",
        name="stage5-ablation-ladder",
    )
    full_cmp_rows = []
    for e in full_v4_entries:
        cid = e["case_id"]
        v1_stat = audit_by_id[cid]["gold_status"]
        v4_stat = "pass" if e["overall_pass"] else "fail"
        if v1_stat == "fail" and v4_stat == "pass":
            delta = "fixed"
        elif v1_stat == "pass" and v4_stat == "fail":
            delta = "regressed"
        else:
            delta = v4_stat
        full_cmp_rows.append({
            "case_id": cid,
            "domain_track": case_map[cid]["domain_track"],
            "source": case_map[cid]["source"],
            "v1_status": v1_stat,
            "v4_full_status": v4_stat,
            "delta": delta,
            "v4_policy": e["scores"]["policy_compliance"]["label"],
            "v4_grounding": e["scores"]["response_grounding"]["label"],
            "v4_catalog": e["scores"]["catalog_constraint"]["label"],
            "v4_outcome": e["scores"]["outcome"]["label"],
            "v4_tools": ", ".join(e["run"]["tools_called"]) or "(none)",
            "query": e["run"]["query"],
        })
    save_view(
        pd.DataFrame(full_cmp_rows),
        title="Stage 5: Full 100-Case Acceptance (v1 vs v4-full)",
        subtitle=f"v1 pass={v1_overall_pass_rate:.1%} vs v4-full pass={v4_full_stats['overall']['overall_pass_rate']:.1%}",
        name="stage5-full-100-v1-vs-v4",
    )
    save_view(
        pd.DataFrame(stab_rows),
        title="Stage 5: k=3 Stability & Cross-Model Checks",
        subtitle=f"v1 pass^3={stability_summary['v1']['pass_power_3']:.1%} vs v4-full pass^3={stability_summary['v4-full']['pass_power_3']:.1%}",
        name="stage5-stability-crossmodel",
    )
    print("Stage 5 complete!")
    print(json.dumps(summary["ablation_ladder"], indent=2))
    print("Full 100 Acceptance:", json.dumps(summary["full_100_acceptance_v4_full"], indent=2))


if __name__ == "__main__":
    main()
