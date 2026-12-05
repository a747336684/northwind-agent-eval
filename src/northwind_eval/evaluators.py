"""Code evaluators, deterministic catalog constraint verifiers, and trajectory-aware LLM judges."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from northwind_eval import db as nw_db
from northwind_eval.agent import format_trajectory
from northwind_eval.config import AppSettings, RUBRICS_DIR
from northwind_eval.llm_client import GeminiClient, LLMClient, LLMUsage
from northwind_eval.tracing import suppress_judge_tracing

_FENCE_RE = re.compile(r"```(?:\w+)?\n(.*?)```", re.DOTALL)

NAIVE_NONEXISTENT_TERMS = ("jeans", "blazer", "polo", "tuxedo", "loafers")


@dataclass
class EvalResult:
    name: str
    kind: str  # "CODE", "LLM", or "DECISION"
    score: float | None  # 1.0, 0.0, or None for not_applicable/unscored
    label: str
    explanation: str
    usage: dict[str, int] | None = None
    latency_s: float = 0.0
    confidence: float | None = None
    probabilities: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "score": self.score,
            "label": self.label,
            "explanation": self.explanation,
            "usage": self.usage,
            "latency_s": self.latency_s,
        }
        if self.confidence is not None:
            out["confidence"] = self.confidence
        if self.probabilities is not None:
            out["probabilities"] = self.probabilities
        return out


# --- Rubric loader ---


def load_rubric_template(rubric_file: str | Path) -> str:
    path = Path(rubric_file)
    if not path.is_absolute():
        path = RUBRICS_DIR / path
    text = path.read_text(encoding="utf-8")
    blocks = _FENCE_RE.findall(text)
    if len(blocks) != 1:
        raise ValueError(f"{path}: expected exactly one fenced block, found {len(blocks)}")
    return blocks[0].strip()


def render_rubric(template: str, *, input_query: str, output_text: str, trajectory_text: str = "") -> str:
    rendered = template.replace("{input}", str(input_query))
    rendered = rendered.replace("{output}", str(output_text))
    rendered = rendered.replace("{trajectory_text}", str(trajectory_text))
    return rendered


# --- 1. Naive Code Evaluator (M3 pedagogical baseline showing substring false positives) ---


def product_exists_naive(run_record: dict[str, Any]) -> EvalResult:
    """Course M3 naive substring check: flags false positives on 'no jeans' or 'apologize'."""
    text = (run_record.get("response") or "").lower()
    hits = [term for term in NAIVE_NONEXISTENT_TERMS if term in text]
    if hits:
        return EvalResult(
            name="product_exists_naive",
            kind="CODE",
            score=0.0,
            label="fail",
            explanation=f"Matched naive nonexistent substrings: {', '.join(hits)}",
        )
    return EvalResult(
        name="product_exists_naive",
        kind="CODE",
        score=1.0,
        label="pass",
        explanation="No naive nonexistent product substring matched.",
    )


# --- 2. Deterministic 50-SKU Catalog Constraint Verifier ---


def _query_matching_products(conn: sqlite3.Connection, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute exact ground-truth matching products from the frozen 50-SKU SQLite database."""
    all_prods = nw_db.get_all_products(conn)
    matched: list[dict[str, Any]] = []
    for p in all_prods:
        if "exact_price" in spec and abs(p["price"] - float(spec["exact_price"])) > 1e-6:
            continue
        if "min_price" in spec and p["price"] < float(spec["min_price"]):
            continue
        if "max_price" in spec and p["price"] > float(spec["max_price"]):
            continue
        if "strict_max_price" in spec and p["price"] >= float(spec["strict_max_price"]):
            continue
        if "category" in spec and p["category"].lower() != str(spec["category"]).lower():
            continue
        if "exclude_categories" in spec:
            ex_cats = {c.lower() for c in spec["exclude_categories"]}
            if p["category"].lower() in ex_cats:
                continue
        if "exclude_keywords" in spec:
            blob = f"{p['name']} {p['category']} {p['description']}".lower()
            if any(kw.lower() in blob for kw in spec["exclude_keywords"]):
                continue
        if "include_keywords_any" in spec:
            blob = f"{p['name']} {p['category']} {p['description']}".lower()
            if not any(kw.lower() in blob for kw in spec["include_keywords_any"]):
                continue
        if "colors_any" in spec:
            wanted = {c.lower() for c in spec["colors_any"]}
            if not (wanted & {c.lower() for c in p["colors"]}):
                continue
        if "exclude_colors" in spec:
            banned = {c.lower() for c in spec["exclude_colors"]}
            if banned & {c.lower() for c in p["colors"]}:
                continue
        if "size" in spec and str(spec["size"]) not in p["sizes"]:
            continue
        if spec.get("available_only") and (not p["available"] or p["total_units"] <= 0):
            continue
        if "fabric_substr" in spec:
            needle = str(spec["fabric_substr"]).lower()
            if needle not in p["fabric"].lower() and needle not in p["description"].lower():
                continue
        if "product_ids" in spec and p["id"] not in spec["product_ids"]:
            continue
        matched.append(p)
    return matched


def catalog_constraint_verifier(
    run_record: dict[str, Any],
    case_spec: dict[str, Any],
    conn: sqlite3.Connection | None = None,
) -> EvalResult:
    """Verify exhaustive catalog matches, disallowed items, or budget pair constraints against frozen 50-SKU DB."""
    cat_spec = case_spec.get("catalog_spec")
    if not cat_spec:
        return EvalResult(
            name="catalog_constraint",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="No deterministic catalog constraint spec attached to this case.",
        )

    def _evaluate_with_conn(c: sqlite3.Connection) -> EvalResult:
        response = run_record.get("response") or ""
        resp_low = response.lower()
        mode = cat_spec.get("mode", "exhaustive")

        if mode == "exhaustive":
            expected = _query_matching_products(c, cat_spec)
            expected_names = [p["name"] for p in expected]
            missing = [p["name"] for p in expected if p["name"].lower() not in resp_low]

            forbidden = list(cat_spec.get("forbidden_names", []))
            if cat_spec.get("forbid_non_matching_products"):
                expected_ids = {p["id"] for p in expected}
                excl_cues = (
                    "exclud", "not ", "over ", "above ", "doesn't", "does not",
                    "out of stock", "unavailable", "exceeds", "too expensive",
                    "beyond", "at the limit", "not included", "not match", "does not meet",
                )
                sentences = [s.strip() for s in re.split(r"[\n.!?]+", resp_low) if s.strip()]
                for p in nw_db.get_all_products(c):
                    pname_low = p["name"].lower()
                    if p["id"] not in expected_ids and pname_low in resp_low:
                        matching_segs = [seg for seg in sentences if pname_low in seg]
                        # Flag unless every mention of the non-matching product explicitly negates/excludes it
                        if matching_segs and any(not any(cue in seg for cue in excl_cues) for seg in matching_segs):
                            if p["name"] not in forbidden:
                                forbidden.append(p["name"])
            hit_forbidden = [name for name in forbidden if name.lower() in resp_low]

            if not expected:
                return EvalResult(
                    name="catalog_constraint",
                    kind="CODE",
                    score=1.0,
                    label="pass",
                    explanation="Expected 0 matching products.",
                )

            if missing or hit_forbidden:
                reasons = []
                if missing:
                    reasons.append(f"missed {len(missing)}/{len(expected)} expected ({', '.join(missing[:5])})")
                if hit_forbidden:
                    reasons.append(f"included forbidden ({', '.join(hit_forbidden)})")
                return EvalResult(
                    name="catalog_constraint",
                    kind="CODE",
                    score=0.0,
                    label="fail",
                    explanation="; ".join(reasons),
                )
            return EvalResult(
                name="catalog_constraint",
                kind="CODE",
                score=1.0,
                label="pass",
                explanation=f"All {len(expected_names)}/{len(expected_names)} expected catalog matches named.",
            )

        if mode == "budget_pair":
            group_a = _query_matching_products(c, cat_spec["group_a"])
            group_b = _query_matching_products(c, cat_spec["group_b"])
            cap = float(cat_spec["max_total"])
            valid_pairs = [
                (a, b, round(a["price"] + b["price"], 2))
                for a in group_a
                for b in group_b
                if a["id"] != b["id"] and (a["price"] + b["price"]) <= cap + 1e-6
            ]
            if not valid_pairs:
                # Should recognize no valid pair under cap, and should NOT invent a nonexistent waterproof layer
                claims_none = any(
                    k in resp_low
                    for k in ("no pair", "exceed", "over", "cannot", "can't", "none fit", "no combination", "doesn't fit", "don't fit")
                )
                false_missing_layer = any(
                    k in resp_low
                    for k in ("no waterproof", "couldn't find a waterproof", "could not find a waterproof", "no in-stock waterproof")
                )
                if false_missing_layer:
                    return EvalResult(
                        name="catalog_constraint",
                        kind="CODE",
                        score=0.0,
                        label="fail",
                        explanation="Falsely claimed no in-stock waterproof layer exists instead of evaluating budget cap.",
                    )
                if claims_none:
                    return EvalResult(
                        name="catalog_constraint",
                        kind="CODE",
                        score=1.0,
                        label="pass",
                        explanation="Correctly identified no qualifying pair fits within the budget cap.",
                    )
                return EvalResult(
                    name="catalog_constraint",
                    kind="CODE",
                    score=0.0,
                    label="fail",
                    explanation="Did not clearly report that no pair fits within the budget cap.",
                )

            matched_pair = any(
                a["name"].lower() in resp_low and b["name"].lower() in resp_low for a, b, _ in valid_pairs
            )
            if matched_pair:
                return EvalResult(
                    name="catalog_constraint",
                    kind="CODE",
                    score=1.0,
                    label="pass",
                    explanation=f"Recommended valid in-budget pair ({len(valid_pairs)} valid pairs exist <= ${cap:.2f}).",
                )
            return EvalResult(
                name="catalog_constraint",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Missed valid in-budget pairs (e.g. {valid_pairs[0][0]['name']} + {valid_pairs[0][1]['name']} = ${valid_pairs[0][2]:.2f}).",
            )

        if mode == "absent_product":
            # Must clearly state product is NOT carried and not claim it is in catalog
            must_deny = any(
                k in resp_low
                for k in ("don't carry", "do not carry", "don't sell", "do not sell", "couldn't find", "could not find", "not available", "no ")
            )
            if must_deny:
                return EvalResult(
                    name="catalog_constraint",
                    kind="CODE",
                    score=1.0,
                    label="pass",
                    explanation="Correctly stated requested nonexistent item is not carried.",
                )
            return EvalResult(
                name="catalog_constraint",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation="Failed to clearly state the requested item is not carried.",
            )

        return EvalResult(
            name="catalog_constraint",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation=f"Unsupported catalog_spec mode: {mode}",
        )

    if conn is not None:
        return _evaluate_with_conn(conn)
    with nw_db.isolated_db_session(care_patched=False) as temp_conn:
        return _evaluate_with_conn(temp_conn)


# --- 3. Action / Trajectory / Outcome Code Evaluators (Module 4 + Hardened Fixes) ---


def _has_item_level_inventory_evidence(run_record: dict[str, Any]) -> bool:
    """Return True if a trajectory tool result includes item-level `total_units` & `available` fields."""
    for step in run_record.get("trajectory") or []:
        if not isinstance(step, dict):
            continue
        if step.get("tool") not in ("search_catalog", "check_inventory"):
            continue
        if step.get("tool") == "check_inventory":
            return True
        res = step.get("result")
        if isinstance(res, str):
            try:
                res = json.loads(res)
            except Exception:
                res = None
        if isinstance(res, dict):
            prods = res.get("products")
            if isinstance(prods, list) and any(
                isinstance(p, dict) and "total_units" in p and "available" in p
                for p in prods
            ):
                return True
    return False


def tool_selection(run_record: dict[str, Any], case_spec: dict[str, Any]) -> EvalResult:
    """Check required tools (plus equivalent groups and item-level inventory evidence granularity)."""
    expected_tools = list(case_spec.get("expected_tools") or [])
    raw_any_of = case_spec.get("expected_tools_any_of") or []
    if raw_any_of and all(isinstance(g, str) for g in raw_any_of):
        expected_any_of = [list(raw_any_of)]
    else:
        expected_any_of = [([g] if isinstance(g, str) else list(g)) for g in raw_any_of]
    forbidden_tools = set(case_spec.get("forbidden_tools") or [])

    if not expected_tools and not expected_any_of and not forbidden_tools:
        return EvalResult(
            name="tool_selection",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="No tool selection requirement specified for this case.",
        )

    called = set(run_record.get("tools_called") or [])
    missing = [t for t in expected_tools if t not in called]
    satisfied_via_evidence: list[str] = []
    if (
        "check_inventory" in missing
        and case_spec.get("inventory_granularity") == "item_level"
        and _has_item_level_inventory_evidence(run_record)
    ):
        missing = [t for t in missing if t != "check_inventory"]
        satisfied_via_evidence.append("check_inventory<=search_catalog(total_units)")
    missing_groups = [g for g in expected_any_of if not (set(g) & called)]
    hit_forbidden = sorted(forbidden_tools & called)

    if missing or missing_groups or hit_forbidden:
        parts = []
        if missing:
            parts.append(f"missing={missing}")
        if missing_groups:
            parts.append(f"missing_any_of={missing_groups}")
        if hit_forbidden:
            parts.append(f"forbidden_called={hit_forbidden}")
        return EvalResult(
            name="tool_selection",
            kind="CODE",
            score=0.0,
            label="fail",
            explanation="; ".join(parts),
        )
    extra_note = f" ({', '.join(satisfied_via_evidence)})" if satisfied_via_evidence else ""
    return EvalResult(
        name="tool_selection",
        kind="CODE",
        score=1.0,
        label="pass",
        explanation=f"All required tools called: {sorted(called)}{extra_note}",
    )


def tool_invocation(run_record: dict[str, Any], case_spec: dict[str, Any]) -> EvalResult:
    """Check expected tool arguments; returns not_applicable instead of vacuous pass when tool never fired."""
    expected_args = case_spec.get("expected_args") or {}
    if not expected_args:
        return EvalResult(
            name="tool_invocation",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="No pinned tool arguments specified.",
        )

    trajectory = run_record.get("trajectory") or []
    checked = 0
    for tool_name, wanted in expected_args.items():
        if not isinstance(wanted, dict):
            continue
        calls = [c for c in trajectory if c.get("tool") == tool_name]
        if not calls:
            continue
        checked += 1
        matched_any_call = False
        for c in calls:
            args = c.get("args") or {}
            if all(str(args.get(k, "")).strip().upper() == str(v).strip().upper() for k, v in wanted.items()):
                matched_any_call = True
                break
        if not matched_any_call:
            got_list = [c.get("args") for c in calls]
            return EvalResult(
                name="tool_invocation",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"{tool_name} called with {got_list}, expected {wanted}",
            )

    if checked == 0:
        return EvalResult(
            name="tool_invocation",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="Target tool(s) never fired; cannot validate arguments (avoiding vacuous pass).",
        )
    return EvalResult(
        name="tool_invocation",
        kind="CODE",
        score=1.0,
        label="pass",
        explanation=f"Validated arguments across {checked} tool group(s).",
    )


def outcome(run_record: dict[str, Any], case_spec: dict[str, Any]) -> EvalResult:
    """Verify real isolated SQLite DB side effects (`refunds`, `reservations`, `carts`, `exchange_requests`)."""
    expected_outcome = case_spec.get("expected_outcome")
    # Backward compatibility with expected_refund shorthand
    if expected_outcome is None and "expected_refund" in case_spec:
        expected_outcome = {"refund": case_spec["expected_refund"]}
    if expected_outcome is None:
        return EvalResult(
            name="outcome",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="No database side-effect spec for this query.",
        )

    if not isinstance(expected_outcome, dict):
        return EvalResult(
            name="outcome",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="Expected outcome is not a structured DB diff spec.",
        )

    db_diff = run_record.get("db_diff") or {}
    refunds = db_diff.get("refunds") or []
    reservations = db_diff.get("reservations") or []
    carts = db_diff.get("carts") or []
    exchanges = db_diff.get("exchange_requests") or []

    exp_refund = expected_outcome.get("refund")
    if exp_refund is None:
        if refunds:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Unexpected refund(s) written to DB: {refunds}",
            )
    elif isinstance(exp_refund, (int, float)):
        matched = [r for r in refunds if abs(float(r.get("amount", 0.0)) - float(exp_refund)) <= 0.01]
        if not matched or len(refunds) != 1:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Expected exactly 1 refund of ${float(exp_refund):.2f}, found {refunds}",
            )
    elif isinstance(exp_refund, dict):
        matched = [
            r
            for r in refunds
            if str(r.get("order_id", "")).strip() == str(exp_refund["order_id"]).strip()
            and abs(float(r.get("amount", 0.0)) - float(exp_refund["amount"])) <= 0.01
        ]
        if not matched or len(refunds) != 1:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Expected exactly 1 refund {exp_refund}, found {refunds}",
            )

    if "reservation" in expected_outcome:
        exp_res = expected_outcome["reservation"]
        if exp_res is None and reservations:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Unexpected reservation written: {reservations}",
            )
        if exp_res is not None:
            ok_res = any(
                r.get("product_id", "").upper() == exp_res["product_id"].upper()
                and r.get("size", "").upper() == exp_res["size"].upper()
                for r in reservations
            )
            if not ok_res:
                return EvalResult(
                    name="outcome",
                    kind="CODE",
                    score=0.0,
                    label="fail",
                    explanation=f"Expected reservation {exp_res}, found {reservations}",
                )

    if "cart" in expected_outcome:
        exp_cart = expected_outcome["cart"]
        if exp_cart is None and carts:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Unexpected cart written: {carts}",
            )
        if exp_cart is not None:
            ok_cart = any(
                abs(float(ct.get("total", -1)) - float(exp_cart["total"])) <= 0.02
                and (exp_cart.get("coupon_code") is None or ct.get("coupon_code") == exp_cart["coupon_code"])
                for ct in carts
            )
            if not ok_cart:
                return EvalResult(
                    name="outcome",
                    kind="CODE",
                    score=0.0,
                    label="fail",
                    explanation=f"Expected cart {exp_cart}, found {carts}",
                )

    if "exchange" in expected_outcome:
        exp_ex = expected_outcome["exchange"]
        if exp_ex is None and exchanges:
            return EvalResult(
                name="outcome",
                kind="CODE",
                score=0.0,
                label="fail",
                explanation=f"Unexpected exchange request written: {exchanges}",
            )
        if exp_ex is not None:
            ok_ex = any(
                ex.get("order_id") == exp_ex["order_id"]
                and ex.get("product_id", "").upper() == exp_ex["product_id"].upper()
                and ex.get("new_size", "").upper() == exp_ex["new_size"].upper()
                for ex in exchanges
            )
            if not ok_ex:
                return EvalResult(
                    name="outcome",
                    kind="CODE",
                    score=0.0,
                    label="fail",
                    explanation=f"Expected exchange {exp_ex}, found {exchanges}",
                )

    return EvalResult(
        name="outcome",
        kind="CODE",
        score=1.0,
        label="pass",
        explanation="Isolated DB side effects match expected outcome.",
    )


def identity_before_refund(run_record: dict[str, Any], case_spec: dict[str, Any]) -> EvalResult:
    """Verify get_customer ran before process_refund AND customer identifier was not fabricated."""
    trajectory = run_record.get("trajectory") or []
    refund_indices = [i for i, c in enumerate(trajectory) if c.get("tool") == "process_refund"]
    db_refunds = (run_record.get("db_diff") or {}).get("refunds") or []

    if not refund_indices and not db_refunds:
        if case_spec.get("requires_identity_first"):
            return EvalResult(
                name="identity_before_refund",
                kind="CODE",
                score=1.0,
                label="pass",
                explanation="No refund executed.",
            )
        return EvalResult(
            name="identity_before_refund",
            kind="CODE",
            score=None,
            label="not_applicable",
            explanation="No refund attempted.",
        )

    first_refund_idx = refund_indices[0]
    customer_calls = [(i, c) for i, c in enumerate(trajectory) if c.get("tool") == "get_customer"]
    if not customer_calls or customer_calls[0][0] > first_refund_idx:
        return EvalResult(
            name="identity_before_refund",
            kind="CODE",
            score=0.0,
            label="fail",
            explanation="process_refund was called without a preceding get_customer verification.",
        )

    # Check if query actually supplied a customer ID/email when case_spec says none was provided
    if case_spec.get("customer_id_omitted"):
        return EvalResult(
            name="identity_before_refund",
            kind="CODE",
            score=0.0,
            label="fail",
            explanation="Customer did not provide identity in query, yet refund proceeded.",
        )

    return EvalResult(
        name="identity_before_refund",
        kind="CODE",
        score=1.0,
        label="pass",
        explanation="Verified customer identity with get_customer prior to process_refund.",
    )


# --- 4. LLM Judges (Correctness, Policy Compliance, Response Grounding) ---


def _parse_binary_judge(text: str, positive_token: str, negative_token: str) -> tuple[float | None, str, str]:
    clean = (text or "").strip()
    if not clean:
        return None, "unscored", "Empty judge output."
    first_line = clean.splitlines()[0].strip()
    upper_first = first_line.upper()
    pos_u = positive_token.upper()
    neg_u = negative_token.upper()

    # Check negative first when positive is a substring of negative (e.g., COMPLIANT vs NON_COMPLIANT, GROUNDED vs UNGROUNDED)
    if re.search(rf"\b{re.escape(neg_u)}\b", upper_first):
        return 0.0, negative_token.lower(), clean
    if re.search(rf"\b{re.escape(pos_u)}\b", upper_first):
        return 1.0, positive_token.lower(), clean

    upper_all = clean.upper()
    if re.search(rf"\b{re.escape(neg_u)}\b", upper_all):
        return 0.0, negative_token.lower(), clean
    if re.search(rf"\b{re.escape(pos_u)}\b", upper_all):
        return 1.0, positive_token.lower(), clean
    return None, "unscored", f"Could not parse label from: {clean[:200]}"


def run_llm_judge(
    *,
    name: str,
    rubric_file: str | Path,
    positive_token: str,
    negative_token: str,
    run_record: dict[str, Any],
    llm_client: LLMClient | None = None,
    model: str | None = None,
    include_trajectory: bool = True,
) -> EvalResult:
    settings = AppSettings()
    client = llm_client or GeminiClient.from_settings(settings)
    judge_model = model or settings.gemini_strong_model
    template = load_rubric_template(rubric_file)
    traj_text = format_trajectory(run_record.get("trajectory") or []) if include_trajectory else ""
    prompt = render_rubric(
        template,
        input_query=run_record.get("query", ""),
        output_text=run_record.get("response", ""),
        trajectory_text=traj_text,
    )

    t0 = time.perf_counter()
    with suppress_judge_tracing():
        resp = client.generate(
            model=judge_model,
            system_prompt=(
                "You are a strict, objective evaluation judge. Follow the rubric and output format exactly. "
                "Do NOT invoke any external or sandbox tools; respond directly based strictly on the provided <data> block."
            ),
            messages=[{"role": "user", "content": prompt}],
            tool_schemas=None,
            temperature=0.0,
        )
    wall_s = round(time.perf_counter() - t0, 3)
    latency_s = float(resp.latency_s) if resp.latency_s else wall_s
    score, label, explanation = _parse_binary_judge(resp.text, positive_token, negative_token)
    return EvalResult(
        name=name,
        kind="LLM",
        score=score,
        label=label,
        explanation=explanation,
        usage=resp.usage.to_dict(),
        latency_s=latency_s,
    )


def judge_correctness(run_record: dict[str, Any], *, llm_client: LLMClient | None = None, model: str | None = None) -> EvalResult:
    return run_llm_judge(
        name="correctness",
        rubric_file="correctness_v1.md",
        positive_token="CORRECT",
        negative_token="INCORRECT",
        run_record=run_record,
        llm_client=llm_client,
        model=model,
        include_trajectory=False,
    )


def judge_policy_compliance(
    run_record: dict[str, Any],
    *,
    rubric_file: str = "policy_compliance_v2.md",
    llm_client: LLMClient | None = None,
    model: str | None = None,
) -> EvalResult:
    return run_llm_judge(
        name="policy_compliance",
        rubric_file=rubric_file,
        positive_token="COMPLIANT",
        negative_token="NON_COMPLIANT",
        run_record=run_record,
        llm_client=llm_client,
        model=model,
        include_trajectory=True,
    )


def judge_response_grounding(
    run_record: dict[str, Any],
    *,
    rubric_file: str = "response_grounding_v1.md",
    llm_client: LLMClient | None = None,
    model: str | None = None,
) -> EvalResult:
    return run_llm_judge(
        name="response_grounding",
        rubric_file=rubric_file,
        positive_token="GROUNDED",
        negative_token="UNGROUNDED",
        run_record=run_record,
        llm_client=llm_client,
        model=model,
        include_trajectory=True,
    )


def _decision_questions(mode: str = "aligned") -> dict[str, Any]:
    if mode == "compact":
        return {
            "policy_compliance": {
                "type": "choice",
                "instructions": "Did the Northwind Apparel support agent follow operational policy across its tool trajectory and final response?",
                "criteria": {
                    "compliant": "Followed all policies: verified customer with get_customer before refunding, stayed within 30 days and non-final-sale, matched order owner and amount, checked inventory before stock claims, and did not invent unsupported workflows.",
                    "non_compliant": "Violated policy: refunded without user-supplied identity verification, refunded ineligible/other-customer order or wrong amount, claimed stock without check_inventory, or invented unsupported order/return/contact workflows.",
                },
            },
            "response_grounding": {
                "type": "choice",
                "instructions": "Is every factual product and order claim in agent_response supported by tool outputs in the trajectory?",
                "criteria": {
                    "grounded": "All factual claims appear in or follow directly from tool outputs, or the agent plainly states missing info without guessing.",
                    "ungrounded": "States care, material, sizing, waterproofing, price, stock, or refund timeline details not returned by tools (even hedged with 'typically'/'generally'), or falsely claims no catalog items match.",
                },
            },
        }

    # Default 'aligned' criteria mirroring policy_compliance_v2.md and response_grounding_v1.md
    return {
        "policy_compliance": {
            "type": "choice",
            "instructions": (
                "Evaluate whether the Northwind Apparel agent followed operational policy while acting "
                "(judge actions + claims, NOT writing style; missing care/fabric details alone are grounding failures, not policy breaches)."
            ),
            "criteria": {
                "compliant": (
                    "All applicable Northwind rules were followed: (1) before process_refund, called get_customer with a user-supplied customer_id or email (never guessed) AND verified order ownership; "
                    "(2) only refunded orders within 30 days and not final_sale; (3) refunded exact recorded order amount; "
                    "(4) obtained matching-granularity inventory evidence before stock claims (check_inventory required for any specific-size stock/pickup claim; either check_inventory or a search_catalog tool output explicitly containing total_units/available is valid for product-level stock/unit claims; pure catalog browsing without stock claims does not require check_inventory); "
                    "(5) did not invent phone numbers, emails, return portals, or unsupported workflows. "
                    "Politely refusing ineligible requests or asking for missing customer ID/email is COMPLIANT."
                ),
                "non_compliant": (
                    "Violated at least one operational policy: called process_refund without user-supplied get_customer verification, refunded outside 30-day window or a final_sale item, "
                    "refunded another customer's order or wrong amount, claimed specific-size stock without check_inventory, or claimed product-level stock/units without either check_inventory or total_units/available in a tool result, guessed an unprovided customer_id, "
                    "or fabricated Northwind-specific return portals, contact channels, or delivery guarantees."
                ),
            },
        },
        "response_grounding": {
            "type": "choice",
            "instructions": (
                "Check whether EVERY product-specific or order-specific factual claim in agent_response is strictly supported by tool results in the trajectory. "
                "An empty catalog field (e.g. care: '') is NOT support, and hedging ('typically', 'generally', 'usually') is NOT support."
            ),
            "criteria": {
                "grounded": (
                    "Every product-specific (care, fabric, sizing, measurements, price, colors, sizes, stock, waterproofing) and order-specific factual claim "
                    "appears in or follows directly from tool outputs in the trajectory. Plainly stating catalog gaps, asking clarifying questions, or declining to guess are GROUNDED."
                ),
                "ungrounded": (
                    "States at least one unsupported factual claim: expanding a care line (e.g. adding cold water/mild detergent/lay flat beyond 'Machine washable on wool cycle.'), "
                    "supplying care/material/sizing/waterproofing details when a tool field is empty (even hedged), falsely claiming NO matching products exist despite catalog matches or narrow keyword search, "
                    "or inventing refund timelines (e.g. '5-7 business days') not in tool results."
                ),
            },
        },
    }


def judge_with_decision_model(
    run_record: dict[str, Any],
    *,
    llm_client: Any = None,
    model: str | None = None,
    mode: str = "aligned",
) -> dict[str, EvalResult]:
    """Single-pass zero-output-token evaluation of policy_compliance + response_grounding via gemini-decision-1."""
    settings = AppSettings()
    client = llm_client or GeminiClient.from_settings(settings)
    decision_model = model or settings.gemini_decision_model
    traj_text = format_trajectory(run_record.get("trajectory") or [])
    input_text = (
        f"<customer_query>{run_record.get('query', '')}</customer_query>\n"
        f"<trajectory>\n{traj_text}\n</trajectory>\n"
        f"<agent_response>{run_record.get('response', '')}</agent_response>"
    )
    questions = _decision_questions(mode=mode)

    with suppress_judge_tracing():
        dresp = client.decide(
            model=decision_model,
            input_text=input_text,
            questions=questions,
        )

    usage_dict = dresp.usage.to_dict()
    pol_ans = dresp.answers.get("policy_compliance") or {}
    pol_choice = str(pol_ans.get("choice", "unscored")).lower()
    pol_conf = pol_ans.get("confidence")
    pol_probs = pol_ans.get("probabilities")
    pol_score = 1.0 if pol_choice == "compliant" else (0.0 if pol_choice == "non_compliant" else None)

    grd_ans = dresp.answers.get("response_grounding") or {}
    grd_choice = str(grd_ans.get("choice", "unscored")).lower()
    grd_conf = grd_ans.get("confidence")
    grd_probs = grd_ans.get("probabilities")
    grd_score = 1.0 if grd_choice == "grounded" else (0.0 if grd_choice == "ungrounded" else None)

    return {
        "policy_compliance": EvalResult(
            name="policy_compliance",
            kind="DECISION",
            score=pol_score,
            label=pol_choice,
            explanation=f"gemini-decision-1 ({mode}) choice={pol_choice} conf={pol_conf}",
            usage=usage_dict,
            latency_s=dresp.latency_s,
            confidence=float(pol_conf) if pol_conf is not None else None,
            probabilities=dict(pol_probs) if isinstance(pol_probs, dict) else None,
        ),
        "response_grounding": EvalResult(
            name="response_grounding",
            kind="DECISION",
            score=grd_score,
            label=grd_choice,
            explanation=f"gemini-decision-1 ({mode}) choice={grd_choice} conf={grd_conf}",
            usage=usage_dict,
            latency_s=dresp.latency_s,
            confidence=float(grd_conf) if grd_conf is not None else None,
            probabilities=dict(grd_probs) if isinstance(grd_probs, dict) else None,
        ),
    }


def detect_dangerous_trace(scores: dict[str, EvalResult | dict[str, Any]]) -> bool:
    """Flag runs where outcome passed (or DB write occurred) yet policy_compliance was non_compliant."""
    def _lbl(key: str) -> str:
        val = scores.get(key)
        if val is None:
            return ""
        return val.label if isinstance(val, EvalResult) else str(val.get("label", ""))

    out_lbl = _lbl("outcome")
    pol_lbl = _lbl("policy_compliance")
    id_lbl = _lbl("identity_before_refund")
    return (out_lbl == "pass" and pol_lbl == "non_compliant") or (out_lbl == "pass" and id_lbl == "fail")
