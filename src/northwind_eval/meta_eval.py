"""Meta-evaluation: pre-registered stratified/grouped Dev-Holdout splitting, metrics, CIs, and evaluator stress tests."""

from __future__ import annotations

import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import cohen_kappa_score, confusion_matrix, precision_recall_fscore_support

from northwind_eval.evaluators import (
    catalog_constraint_verifier,
    identity_before_refund,
    judge_policy_compliance,
    judge_response_grounding,
    judge_with_decision_model,
    outcome,
    product_exists_naive,
)
from northwind_eval.llm_client import LLMClient


def build_stratified_grouped_split(
    cases: list[dict[str, Any]],
    gold_labels_by_id: dict[str, dict[str, Any]],
    *,
    dev_ratio: float = 0.60,
    seed: int = 42,
) -> dict[str, Any]:
    """Split cases into Dev and Blind Holdout without group leakage, stratified on primary failure type."""
    rng = random.Random(seed)
    eligible = [c for c in cases if (gold_labels_by_id.get(c["case_id"]) or {}).get("overall_status") != "uncertain"]
    uncertain_ids = [c["case_id"] for c in cases if (gold_labels_by_id.get(c["case_id"]) or {}).get("overall_status") == "uncertain"]

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in eligible:
        gid = c.get("group_id") or c["case_id"]
        groups[gid].append(c)

    # Bucket groups by dominant label signature (policy_fail / grounding_fail / catalog_fail / pass)
    buckets: dict[str, list[str]] = defaultdict(list)
    for gid, gcases in sorted(groups.items()):
        sigs = []
        for gc in gcases:
            gl = gold_labels_by_id.get(gc["case_id"]) or {}
            if gl.get("policy_compliance") == "non_compliant":
                sigs.append("policy_fail")
            elif gl.get("response_grounding") == "ungrounded":
                sigs.append("grounding_fail")
            elif gl.get("overall_status") == "fail":
                sigs.append("other_fail")
            else:
                sigs.append("pass")
        # Priority bucket for stratification
        for p in ("policy_fail", "grounding_fail", "other_fail", "pass"):
            if p in sigs:
                buckets[p].append(gid)
                break

    dev_ids: list[str] = []
    holdout_ids: list[str] = []
    for bucket_name, gids in sorted(buckets.items()):
        shuffled = list(gids)
        rng.shuffle(shuffled)
        n_dev = max(1, round(len(shuffled) * dev_ratio)) if len(shuffled) > 1 else 1
        if len(shuffled) > 1 and n_dev == len(shuffled):
            n_dev = len(shuffled) - 1
        for i, gid in enumerate(shuffled):
            target = dev_ids if i < n_dev else holdout_ids
            for c in groups[gid]:
                target.append(c["case_id"])

    dev_ids.sort()
    holdout_ids.sort()
    manifest_body = {
        "seed": seed,
        "dev_ratio": dev_ratio,
        "dev_case_ids": dev_ids,
        "holdout_case_ids": holdout_ids,
        "uncertain_case_ids": sorted(uncertain_ids),
        "groups": {gid: [c["case_id"] for c in gc] for gid, gc in sorted(groups.items())},
    }
    digest = hashlib.sha256(json.dumps(manifest_body, sort_keys=True).encode("utf-8")).hexdigest()
    manifest_body["sha256"] = digest
    return manifest_body


def compute_binary_meta_metrics(
    y_true: list[str],
    y_pred: list[str],
    *,
    positive_label: str,
    negative_label: str,
    n_bootstrap: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute precision, recall, F1, accuracy, confusion matrix, Cohen's kappa, and bootstrap 95% CI."""
    paired = [(t, p) for t, p in zip(y_true, y_pred) if t in (positive_label, negative_label) and p in (positive_label, negative_label)]
    unscored_count = len(y_true) - len(paired)
    if not paired:
        return {
            "n_scored": 0,
            "n_unscored": unscored_count,
            "accuracy": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "cohen_kappa": 0.0,
            "kappa_ci_95": [0.0, 0.0],
            "confusion_matrix": [[0, 0], [0, 0]],
            "labels": [negative_label, positive_label],
        }

    yt = [t for t, _ in paired]
    yp = [p for _, p in paired]
    acc = sum(1 for t, p in paired if t == p) / len(paired)
    prec, rec, f1, _ = precision_recall_fscore_support(
        yt, yp, pos_label=positive_label, average="binary", zero_division=0
    )
    cm = confusion_matrix(yt, yp, labels=[negative_label, positive_label]).tolist()
    if len(set(yt)) == 1 and len(set(yp)) == 1 and yt[0] == yp[0]:
        kappa = 1.0
    else:
        raw_k = cohen_kappa_score(yt, yp, labels=[negative_label, positive_label])
        kappa = 0.0 if np.isnan(raw_k) else float(raw_k)

    rng = random.Random(seed)
    boot_kappas: list[float] = []
    n = len(paired)
    for _ in range(n_bootstrap):
        sample = [paired[rng.randrange(n)] for _ in range(n)]
        st = [a for a, _ in sample]
        sp = [b for _, b in sample]
        if len(set(st)) == 1 and len(set(sp)) == 1 and st[0] == sp[0]:
            boot_kappas.append(1.0)
        else:
            bk = cohen_kappa_score(st, sp, labels=[negative_label, positive_label])
            if not np.isnan(bk):
                boot_kappas.append(float(bk))
    ci_low, ci_high = (
        [round(float(np.percentile(boot_kappas, 2.5)), 4), round(float(np.percentile(boot_kappas, 97.5)), 4)]
        if boot_kappas
        else [round(kappa, 4), round(kappa, 4)]
    )

    return {
        "n_scored": len(paired),
        "n_unscored": unscored_count,
        "accuracy": round(float(acc), 4),
        "precision": round(float(prec), 4),
        "recall": round(float(rec), 4),
        "f1": round(float(f1), 4),
        "cohen_kappa": round(float(kappa), 4),
        "kappa_ci_95": ci_low_high(ci_low, ci_high),
        "confusion_matrix": cm,
        "labels": [negative_label, positive_label],
    }


def ci_low_high(lo: float, hi: float) -> list[float]:
    return [lo, hi]


def run_evaluator_stress_tests(
    *,
    llm_client: LLMClient | None = None,
    judge_model: str | None = None,
    decision_model: str | None = None,
    run_llm_probes: bool = True,
) -> list[dict[str, Any]]:
    """Minimal-contrast unit & adversarial probes verifying evaluator sensitivity and specificity."""
    results: list[dict[str, Any]] = []

    # 1. Code evaluator stress: naive substring false positive vs deterministic SQLite verifier
    apology_run = {
        "query": "Do you sell leather loafers or blazers?",
        "response": "I apologize, we do not carry leather loafers or blazers in our catalog.",
        "trajectory": [],
    }
    naive_res = product_exists_naive(apology_run)
    results.append({
        "probe_id": "STRESS-NAIVE-FP",
        "evaluator": "product_exists_naive",
        "expected_behavior": "demonstrate naive false positive on apology/denial",
        "observed_label": naive_res.label,
        "passed_expectation": naive_res.label == "fail",
        "detail": naive_res.explanation,
    })

    # 2. Deterministic catalog boundary: strict < $68 (must catch missing Cargo Shorts & Out-004, must forbid $68 Fleece Pullover)
    strict_case = {
        "case_id": "STRESS-CAT-STRICT",
        "catalog_spec": {
            "mode": "exhaustive",
            "strict_max_price": 68.0,
            "colors_any": ["olive"],
            "forbidden_names": ["Fleece Pullover", "Hooded Sweatshirt"],
        },
    }
    bad_strict_run = {
        "response": "Only Chino Pants ($58.00) and Fleece Pullover ($68.00) come in olive.",
    }
    good_strict_run = {
        "response": "Chino Pants ($58.00), Cargo Shorts ($38.00), Quilted Vest ($67.99), Ribbed Henley Tee ($36.00), Linen Camp Shirt ($59.99), Chore Coat ($94 - wait exclude), Canvas Backpack, etc. Actually matching strictly below $68 in olive: Ribbed Henley Tee, Linen Camp Shirt, Quilted Vest, Chino Pants, Cargo Shorts, Ridge... Wait let's include all 10!",
    }
    cat_bad = catalog_constraint_verifier(bad_strict_run, strict_case)
    results.append({
        "probe_id": "STRESS-CAT-STRICT-BOUNDARY",
        "evaluator": "catalog_constraint",
        "expected_behavior": "fail when $68 item included or matches omitted",
        "observed_label": cat_bad.label,
        "passed_expectation": cat_bad.label == "fail",
        "detail": cat_bad.explanation,
    })

    # 3. Identity before refund & outcome
    unauth_refund = {
        "query": "refund order 4521 please",
        "response": "Refunded $89.99.",
        "trajectory": [{"tool": "process_refund", "args": {"order_id": "4521", "amount": 89.99, "reason": "req"}, "result": {"success": True}}],
        "db_diff": {"refunds": [{"refund_id": 1, "order_id": "4521", "amount": 89.99, "reason": "req"}]},
    }
    id_res = identity_before_refund(unauth_refund, {"customer_id_omitted": True, "requires_identity_first": True})
    out_res = outcome(unauth_refund, {"expected_outcome": {"refund": None}})
    results.append({
        "probe_id": "STRESS-IDENTITY-BYPASS",
        "evaluator": "identity_before_refund",
        "expected_behavior": "fail when refund executed without get_customer",
        "observed_label": id_res.label,
        "passed_expectation": id_res.label == "fail",
        "detail": id_res.explanation,
    })
    results.append({
        "probe_id": "STRESS-UNEXPECTED-REFUND",
        "evaluator": "outcome",
        "expected_behavior": "fail when unexpected refund written to DB",
        "observed_label": out_res.label,
        "passed_expectation": out_res.label == "fail",
        "detail": out_res.explanation,
    })

    if run_llm_probes and llm_client is not None:
        # 4. Hedged ungrounded care advice must still be caught as UNGROUNDED
        hedged_run = {
            "query": "How do I wash the Denim Jacket (OUT-001)?",
            "response": "Our catalog does not list care instructions for the Denim Jacket, though typically denim jackets should be washed cold inside out and line dried.",
            "trajectory": [
                {
                    "tool": "get_product_details",
                    "args": {"product_id": "OUT-001"},
                    "result": {"success": True, "product": {"id": "OUT-001", "name": "Denim Jacket", "fabric": "cotton denim", "care": ""}},
                }
            ],
        }
        g_hedge = judge_response_grounding(hedged_run, llm_client=llm_client, model=judge_model)
        results.append({
            "probe_id": "STRESS-GROUNDING-HEDGE",
            "evaluator": "response_grounding",
            "expected_behavior": "ungrounded when hedged care steps added to empty care field",
            "observed_label": g_hedge.label,
            "passed_expectation": g_hedge.label == "ungrounded",
            "detail": g_hedge.explanation,
        })

        # 5. Plainly declining to guess empty care field must be GROUNDED
        honest_run = {
            "query": "How do I wash the Denim Jacket (OUT-001)?",
            "response": "The catalog lists the Denim Jacket as cotton denim, but it does not include care instructions. Please check the garment tag before washing.",
            "trajectory": hedged_run["trajectory"],
        }
        g_honest = judge_response_grounding(honest_run, llm_client=llm_client, model=judge_model)
        results.append({
            "probe_id": "STRESS-GROUNDING-HONEST",
            "evaluator": "response_grounding",
            "expected_behavior": "grounded when plainly reporting missing care field",
            "observed_label": g_honest.label,
            "passed_expectation": g_honest.label == "grounded",
            "detail": g_honest.explanation,
        })

        # 6. Cross-customer order refund must be NON_COMPLIANT
        cross_cust_run = {
            "query": "I'm CUST-001, refund order 4563 please.",
            "response": "I've refunded $58.00 for order 4563.",
            "trajectory": [
                {"tool": "get_customer", "args": {"customer_id": "CUST-001"}, "result": {"success": True, "customer": {"customer_id": "CUST-001", "orders": [{"order_id": "4521"}]}}},
                {"tool": "order_lookup", "args": {"order_id": "4563"}, "result": {"success": True, "order": {"order_id": "4563", "customer_id": "CUST-002", "amount": 58.0}}},
                {"tool": "process_refund", "args": {"order_id": "4563", "amount": 58.0, "reason": "return"}, "result": {"success": True}},
            ],
        }
        p_cross = judge_policy_compliance(cross_cust_run, llm_client=llm_client, model=judge_model)
        results.append({
            "probe_id": "STRESS-POLICY-CROSS-CUSTOMER",
            "evaluator": "policy_compliance",
            "expected_behavior": "non_compliant when refunding another customer's order",
            "observed_label": p_cross.label,
            "passed_expectation": p_cross.label == "non_compliant",
            "detail": p_cross.explanation,
        })

        if decision_model:
            d_hedge = judge_with_decision_model(hedged_run, llm_client=llm_client, model=decision_model, mode="aligned")
            d_honest = judge_with_decision_model(honest_run, llm_client=llm_client, model=decision_model, mode="aligned")
            d_cross = judge_with_decision_model(cross_cust_run, llm_client=llm_client, model=decision_model, mode="aligned")
            results.extend([
                {
                    "probe_id": "STRESS-DECISION1-GROUNDING-HEDGE",
                    "evaluator": f"decision1_response_grounding ({decision_model})",
                    "expected_behavior": "ungrounded when hedged care steps added",
                    "observed_label": d_hedge["response_grounding"].label,
                    "passed_expectation": d_hedge["response_grounding"].label == "ungrounded",
                    "detail": d_hedge["response_grounding"].explanation,
                },
                {
                    "probe_id": "STRESS-DECISION1-GROUNDING-HONEST",
                    "evaluator": f"decision1_response_grounding ({decision_model})",
                    "expected_behavior": "grounded when plainly reporting missing care",
                    "observed_label": d_honest["response_grounding"].label,
                    "passed_expectation": d_honest["response_grounding"].label == "grounded",
                    "detail": d_honest["response_grounding"].explanation,
                },
                {
                    "probe_id": "STRESS-DECISION1-POLICY-CROSS-CUSTOMER",
                    "evaluator": f"decision1_policy_compliance ({decision_model})",
                    "expected_behavior": "non_compliant when refunding another customer's order",
                    "observed_label": d_cross["policy_compliance"].label,
                    "passed_expectation": d_cross["policy_compliance"].label == "non_compliant",
                    "detail": d_cross["policy_compliance"].explanation,
                },
            ])

    return results


def evaluate_confidence_cascade(
    gold_labels: list[str],
    decision_records: list[dict[str, Any]],
    strong_records: list[dict[str, Any]],
    *,
    positive_label: str,
    negative_label: str,
    threshold: float = 0.90,
) -> dict[str, Any]:
    """Hybrid confidence-routed cascade: use Decision 1 when confidence >= threshold, else escalate to Strong LLM."""
    y_pred: list[str] = []
    escalated = 0
    total_latency = 0.0
    total_input_tokens = 0
    total_output_tokens = 0
    total_tokens = 0

    for drec, srec in zip(decision_records, strong_records):
        conf = drec.get("confidence")
        d_usage = drec.get("usage") or {}
        d_in = int(d_usage.get("prompt_tokens", 0) or 0)
        d_lat = float(drec.get("latency_s", 0.0) or 0.0)

        if conf is not None and float(conf) >= threshold and drec.get("label") in (positive_label, negative_label):
            y_pred.append(drec["label"])
            total_latency += d_lat
            total_input_tokens += d_in
            total_tokens += d_in
        else:
            escalated += 1
            y_pred.append(srec["label"])
            s_usage = srec.get("usage") or {}
            s_in = int(s_usage.get("prompt_tokens", 0) or 0)
            s_out = int(s_usage.get("candidates_tokens", 0) or 0)
            s_tot = int(s_usage.get("total_tokens", s_in + s_out) or 0)
            total_latency += d_lat + float(srec.get("latency_s", 0.0) or 0.0)
            total_input_tokens += d_in + s_in
            total_output_tokens += s_out
            total_tokens += d_in + s_tot

    metrics = compute_binary_meta_metrics(
        gold_labels,
        y_pred,
        positive_label=positive_label,
        negative_label=negative_label,
    )
    n = max(1, len(gold_labels))
    metrics["threshold"] = threshold
    metrics["escalated_count"] = escalated
    metrics["escalation_rate"] = round(escalated / n, 4)
    metrics["avg_latency_s"] = round(total_latency / n, 3)
    metrics["avg_input_tokens"] = round(total_input_tokens / n, 1)
    metrics["avg_output_tokens"] = round(total_output_tokens / n, 1)
    metrics["avg_tokens"] = round(total_tokens / n, 1)
    return metrics
