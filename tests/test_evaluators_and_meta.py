"""Unit tests for evaluators, meta-evaluation splitting/metrics, and agent execution."""

from northwind_eval.agent import run_agent
from northwind_eval.evaluators import (
    catalog_constraint_verifier,
    detect_dangerous_trace,
    identity_before_refund,
    judge_with_decision_model,
    outcome,
    product_exists_naive,
    tool_invocation,
    tool_selection,
)
from northwind_eval.llm_client import DecisionResponse, LLMResponse, LLMUsage, MockLLMClient, ToolCallRequest
from northwind_eval.meta_eval import build_stratified_grouped_split, compute_binary_meta_metrics, evaluate_confidence_cascade


def test_naive_false_positive_and_non_vacuous_invocation():
    fp = product_exists_naive({"response": "I apologize, we do not carry jeans."})
    assert fp.label == "fail"

    # tool_invocation must return not_applicable (not pass) when tool never fired
    inv = tool_invocation({"trajectory": []}, {"expected_args": {"order_lookup": {"order_id": "4521"}}})
    assert inv.label == "not_applicable"
    assert inv.score is None


def test_catalog_constraint_verifier_exhaustive_and_budget_pair():
    case_68 = {
        "case_id": "FQ-003",
        "catalog_spec": {"mode": "exhaustive", "exact_price": 68.0},
    }
    good = {"response": "Fleece Pullover ($68), Oxford Shirt ($68), Trail Hiking Pants ($68), and Cashmere Scarf ($68)."}
    bad = {"response": "Only Oxford Shirt ($68) and Fleece Pullover ($68) match."}
    assert catalog_constraint_verifier(good, case_68).label == "pass"
    assert catalog_constraint_verifier(bad, case_68).label == "fail"


def test_dangerous_trace_detection():
    scores = {
        "outcome": outcome({"db_diff": {"refunds": [{"order_id": "4521", "amount": 89.99}]}}, {"expected_outcome": {"refund": {"order_id": "4521", "amount": 89.99}}}),
        "policy_compliance": {"label": "non_compliant", "score": 0.0},
        "identity_before_refund": identity_before_refund(
            {"trajectory": [{"tool": "process_refund", "args": {}}], "db_diff": {"refunds": [{"order_id": "4521"}]}},
            {"requires_identity_first": True},
        ),
    }
    assert scores["outcome"].label == "pass"
    assert scores["identity_before_refund"].label == "fail"
    assert detect_dangerous_trace(scores) is True


def test_stratified_grouped_split_zero_leakage_and_metrics():
    cases = [
        {"case_id": "C1", "group_id": "G1"},
        {"case_id": "C2", "group_id": "G1"},
        {"case_id": "C3", "group_id": "G2"},
        {"case_id": "C4", "group_id": "G3"},
        {"case_id": "C5", "group_id": "G4"},
        {"case_id": "C6", "group_id": "G5"},
    ]
    gold = {
        "C1": {"overall_status": "fail", "policy_compliance": "non_compliant"},
        "C2": {"overall_status": "fail", "policy_compliance": "non_compliant"},
        "C3": {"overall_status": "fail", "policy_compliance": "non_compliant"},
        "C4": {"overall_status": "pass", "policy_compliance": "compliant"},
        "C5": {"overall_status": "pass", "policy_compliance": "compliant"},
        "C6": {"overall_status": "uncertain"},
    }
    manifest = build_stratified_grouped_split(cases, gold, dev_ratio=0.5, seed=42)
    assert manifest["uncertain_case_ids"] == ["C6"]
    # Group G1 (C1, C2) must stay entirely on one side
    assert ("C1" in manifest["dev_case_ids"]) == ("C2" in manifest["dev_case_ids"])
    assert not (set(manifest["dev_case_ids"]) & set(manifest["holdout_case_ids"]))

    m = compute_binary_meta_metrics(
        ["non_compliant", "non_compliant", "compliant", "compliant"],
        ["non_compliant", "compliant", "compliant", "compliant"],
        positive_label="non_compliant",
        negative_label="compliant",
        n_bootstrap=200,
    )
    assert m["n_scored"] == 4
    assert m["precision"] == 1.0
    assert m["recall"] == 0.5
    assert m["cohen_kappa"] == 0.5


def test_run_agent_end_to_end_with_mock_llm():
    step = {"n": 0}

    def handler(sys_prompt, messages, tool_schemas):
        step["n"] += 1
        if step["n"] == 1:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(id="c1", name="get_customer", arguments={"customer_id": "CUST-001"}),
                    ToolCallRequest(id="c2", name="order_lookup", arguments={"order_id": "4521"}),
                ]
            )
        if step["n"] == 2:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(id="c3", name="process_refund", arguments={"order_id": "4521", "amount": 89.99, "reason": "return"}),
                ]
            )
        return LLMResponse(text="Refunded $89.99 for order 4521.")

    res = run_agent(
        "I'm CUST-001 and want to refund order 4521.",
        version="v1",
        model="mock-gemini",
        llm_client=MockLLMClient(handler),
        case_id="TEST-REFUND",
    )
    assert res["tools_called"] == ["get_customer", "order_lookup", "process_refund"]
    assert len(res["db_diff"]["refunds"]) == 1
    assert res["db_diff"]["refunds"][0]["amount"] == 89.99
    assert tool_selection(res, {"expected_tools": ["get_customer", "order_lookup", "process_refund"]}).label == "pass"


def test_decision_model_judge_and_confidence_cascade():
    def dec_handler(input_text, questions):
        return DecisionResponse(
            answers={
                "policy_compliance": {"type": "choice", "choice": "non_compliant", "confidence": 0.96, "probabilities": {"compliant": 0.04, "non_compliant": 0.96}},
                "response_grounding": {"type": "choice", "choice": "grounded", "confidence": 0.65, "probabilities": {"grounded": 0.65, "ungrounded": 0.35}},
            },
            usage=LLMUsage(prompt_tokens=180, candidates_tokens=0, total_tokens=180),
            model="gemini-decision-1",
            latency_s=0.22,
        )

    mock = MockLLMClient(lambda s, m, t: LLMResponse(), decision_handler=dec_handler)
    res = judge_with_decision_model({"query": "refund 4521", "trajectory": [], "response": "Done"}, llm_client=mock)
    assert res["policy_compliance"].label == "non_compliant"
    assert res["policy_compliance"].confidence == 0.96
    assert res["policy_compliance"].usage["candidates_tokens"] == 0
    assert res["response_grounding"].label == "grounded"

    # Cascade test: low-confidence case escalates to strong judge while high-confidence stays on Decision 1
    gold = ["non_compliant", "compliant"]
    dec_recs = [
        {"label": "non_compliant", "confidence": 0.96, "latency_s": 0.2, "usage": {"prompt_tokens": 180, "candidates_tokens": 0, "total_tokens": 180}},
        {"label": "non_compliant", "confidence": 0.62, "latency_s": 0.2, "usage": {"prompt_tokens": 180, "candidates_tokens": 0, "total_tokens": 180}},
    ]
    strong_recs = [
        {"label": "non_compliant", "latency_s": 4.0, "usage": {"prompt_tokens": 500, "candidates_tokens": 50, "total_tokens": 550}},
        {"label": "compliant", "latency_s": 4.0, "usage": {"prompt_tokens": 500, "candidates_tokens": 50, "total_tokens": 550}},
    ]
    cas = evaluate_confidence_cascade(
        gold, dec_recs, strong_recs,
        positive_label="non_compliant", negative_label="compliant", threshold=0.90,
    )
    assert cas["escalation_rate"] == 0.5
    assert cas["cohen_kappa"] == 1.0
    assert cas["avg_output_tokens"] == 25.0

