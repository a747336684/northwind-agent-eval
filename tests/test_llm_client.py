"""Unit tests for GeminiClient payload serialization, schema sanitization, and key rotation."""

import json
from unittest.mock import MagicMock

import requests

from northwind_eval.config import AppSettings
from northwind_eval.llm_client import GeminiClient, _is_daily_quota_error, sanitize_schema


def test_sanitize_schema_removes_unsupported_keys():
    raw = {
        "type": "object",
        "title": "SearchArgs",
        "additionalProperties": False,
        "properties": {
            "query": {"type": "string", "default": ""},
            "filters": {
                "type": "object",
                "properties": {"max_price": {"type": "number", "$schema": "http://json-schema.org/draft-07/schema#"}},
            },
        },
    }
    cleaned = sanitize_schema(raw)
    assert "title" not in cleaned
    assert "additionalProperties" not in cleaned
    assert "default" not in cleaned["properties"]["query"]
    assert "$schema" not in cleaned["properties"]["filters"]["properties"]["max_price"]


def test_build_rest_payload_preserves_thought_signature_and_groups_tool_responses():
    raw_parts = [
        {"thought": True, "text": "thinking..."},
        {"functionCall": {"name": "get_customer", "args": {"customer_id": "CUST-001"}}, "thoughtSignature": "sig-abc"},
        {"functionCall": {"name": "order_lookup", "args": {"order_id": "4521"}}, "thoughtSignature": "sig-def"},
    ]
    messages = [
        {"role": "user", "content": "Refund 4521"},
        {"role": "assistant", "content": "", "raw_parts": raw_parts},
        {"role": "tool", "tool_name": "get_customer", "content": json.dumps({"success": True})},
        {"role": "tool", "tool_name": "order_lookup", "content": json.dumps({"success": True})},
    ]
    payload = GeminiClient.build_rest_payload(
        system_prompt="sys",
        messages=messages,
        tool_schemas=[{"name": "get_customer", "description": "d", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}],
    )
    assert payload["contents"][1]["parts"] == raw_parts
    # Both consecutive tool messages must be grouped into a single user turn
    assert payload["contents"][2]["role"] == "user"
    assert len(payload["contents"][2]["parts"]) == 2
    assert payload["contents"][2]["parts"][0]["functionResponse"]["name"] == "get_customer"
    assert payload["contents"][2]["parts"][1]["functionResponse"]["name"] == "order_lookup"


def test_key_rotation_and_daily_quota_failover():
    session = MagicMock()
    resp_quota = MagicMock(status_code=429, text='{"error": {"message": "Quota exceeded for metric: generativelanguage.googleapis.com/generate_requests_per_day"}}', headers={})
    resp_ok = MagicMock(
        status_code=200,
        json=lambda: {
            "candidates": [{"content": {"parts": [{"text": "Hello"}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2, "totalTokenCount": 7},
        },
    )
    session.post.side_effect = [resp_quota, resp_ok]

    client = GeminiClient(["key-slot-1", "key-slot-2"], min_call_interval_sec=0.0, session=session)
    out = client.generate(model="gemini-3.1-flash-lite", system_prompt="sys", messages=[{"role": "user", "content": "hi"}])
    assert out.text == "Hello"
    assert session.post.call_count == 2
    first_key = session.post.call_args_list[0].kwargs["headers"]["x-goog-api-key"]
    second_key = session.post.call_args_list[1].kwargs["headers"]["x-goog-api-key"]
    assert first_key != second_key


def test_decisions_endpoint_zero_output_tokens():
    session = MagicMock()
    session.post.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "answers": {
                "policy_compliance": {"type": "choice", "choice": "non_compliant", "confidence": 0.99, "probabilities": {"compliant": 0.01, "non_compliant": 0.99}},
                "response_grounding": {"type": "choice", "choice": "ungrounded", "confidence": 0.88, "probabilities": {"grounded": 0.12, "ungrounded": 0.88}},
            },
            "usage": {"total_input_tokens": 220, "total_output_tokens": 0, "total_tokens": 220},
        },
    )
    client = GeminiClient(["key-slot-1"], min_call_interval_sec=0.0, session=session)
    dresp = client.decide(
        input_text="<customer_query>refund 4521</customer_query>",
        questions={"policy_compliance": {"type": "choice", "instructions": "...", "criteria": {"compliant": "ok", "non_compliant": "bad"}}},
    )
    assert dresp.answers["policy_compliance"]["choice"] == "non_compliant"
    assert dresp.usage.candidates_tokens == 0
    assert dresp.usage.prompt_tokens == 220
    assert session.post.call_args.args[0].endswith("/v1beta/decisions")


def test_antigravity_interactions_routing_and_env_reuse():
    session = MagicMock()
    resp1 = MagicMock(
        status_code=200,
        json=lambda: {
            "id": "v1_int_1",
            "status": "completed",
            "environment_id": "env_warm_abc",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "COMPLIANT: ok"}]}],
            "usage": {"total_input_tokens": 5000, "total_output_tokens": 6, "total_thought_tokens": 20, "total_tokens": 5026},
        },
    )
    resp2 = MagicMock(
        status_code=200,
        json=lambda: {
            "id": "v1_int_2",
            "status": "completed",
            "environment_id": "env_warm_abc",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "GROUNDED: ok"}]}],
            "usage": {"total_input_tokens": 5010, "total_output_tokens": 5, "total_thought_tokens": 10, "total_tokens": 5025},
        },
    )
    session.post.side_effect = [resp1, resp2]

    client = GeminiClient(["key-slot-1"], min_call_interval_sec=0.0, session=session)
    out1 = client.generate(model="gemini-4-hydrogen", system_prompt="sys", messages=[{"role": "user", "content": "q1"}])
    out2 = client.generate(model="gemini-4-hydrogen", system_prompt="sys", messages=[{"role": "user", "content": "q2"}])

    assert out1.text == "COMPLIANT: ok"
    assert out1.usage.total_tokens == 5026
    assert out2.text == "GROUNDED: ok"
    assert session.post.call_args_list[0].args[0].endswith("/v1beta/interactions")
    body1 = session.post.call_args_list[0].kwargs["json"]
    body2 = session.post.call_args_list[1].kwargs["json"]
    assert body1["agent"] == "antigravity-preview-latest"
    assert body1["agent_config"] == {"type": "antigravity", "model": "gemini-4-hydrogen"}
    assert body1["environment"] == {"type": "remote"}
    assert body2["environment"] == "env_warm_abc"


def test_antigravity_function_call_continuation_pinned_slot():
    session = MagicMock()
    resp1 = MagicMock(
        status_code=200,
        json=lambda: {
            "id": "v1_turn1",
            "status": "requires_action",
            "environment_id": "env_slot1",
            "steps": [{"id": "call_123", "type": "function_call", "name": "get_customer", "arguments": {"customer_id": "CUST-001"}}],
            "usage": {"total_input_tokens": 4800, "total_output_tokens": 20, "total_tokens": 4820},
        },
    )
    resp2 = MagicMock(
        status_code=200,
        json=lambda: {
            "id": "v1_turn2",
            "status": "completed",
            "environment_id": "env_slot1",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Customer is Dana."}]}],
            "usage": {"total_input_tokens": 4900, "total_output_tokens": 10, "total_tokens": 4910},
        },
    )
    session.post.side_effect = [resp1, resp2]

    client = GeminiClient(["key-slot-1", "key-slot-2"], min_call_interval_sec=0.0, session=session)
    tools = [{"name": "get_customer", "description": "lookup", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}]
    r1 = client.generate(model="gemini-4-hydrogen", system_prompt="sys", messages=[{"role": "user", "content": "check"}], tool_schemas=tools)
    assert r1.tool_calls[0].id == "call_123"
    assert r1.interaction_id == "v1_turn1"
    assert r1.key_slot == 0

    msgs = [
        {"role": "user", "content": "check"},
        {"role": "assistant", "content": "", "interaction_id": r1.interaction_id, "key_slot": r1.key_slot},
        {"role": "tool", "tool_name": "get_customer", "tool_call_id": "call_123", "content": json.dumps({"success": True})},
    ]
    r2 = client.generate(model="gemini-4-hydrogen", system_prompt="sys", messages=msgs, tool_schemas=tools)
    assert r2.text == "Customer is Dana."
    key1 = session.post.call_args_list[0].kwargs["headers"]["x-goog-api-key"]
    key2 = session.post.call_args_list[1].kwargs["headers"]["x-goog-api-key"]
    assert key1 == key2 == "key-slot-1"
    body2 = session.post.call_args_list[1].kwargs["json"]
    assert body2["previous_interaction_id"] == "v1_turn1"
    assert body2["input"][0]["type"] == "function_result"
    assert body2["input"][0]["call_id"] == "call_123"


def test_ssl_proxy_error_retries_cleanly(monkeypatch):
    monkeypatch.setattr("northwind_eval.llm_client.time.sleep", lambda _s: None)
    session = MagicMock()
    resp_ok = MagicMock(
        status_code=200,
        json=lambda: {
            "candidates": [{"content": {"parts": [{"text": "Recovered"}]}}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 5},
        },
    )
    session.post.side_effect = [requests.exceptions.SSLError("EOF"), resp_ok]

    client = GeminiClient(["key-slot-1"], min_call_interval_sec=0.0, session=session)
    out = client.generate(model="gemini-3.1-flash-lite", system_prompt="sys", messages=[{"role": "user", "content": "hi"}])
    assert out.text == "Recovered"
    assert session.post.call_count == 2


def test_is_daily_quota_error_handles_antigravity_spaces():
    assert _is_daily_quota_error(429, '{"error":{"message":"Rate limit exceeded for model antigravity (limit: 100 requests per day on Free Tier)."}}')
    assert not _is_daily_quota_error(429, '{"error":{"message":"Rate limit exceeded tokensPerMinute."}}')


def test_channel_isolated_quota_tracking():
    session = MagicMock()
    resp_agy_429 = MagicMock(status_code=429, text='{"error":{"message":"limit: 100 requests per day on Free Tier"}}', headers={})
    resp_agy_ok = MagicMock(status_code=200, json=lambda: {"id": "i2", "status": "completed", "steps": [{"type": "model_output", "content": [{"type": "text", "text": "AGY OK"}]}], "usage": {}})
    resp_lite_ok = MagicMock(status_code=200, json=lambda: {"candidates": [{"content": {"parts": [{"text": "LITE OK"}]}}], "usageMetadata": {}})
    session.post.side_effect = [resp_agy_429, resp_agy_ok, resp_lite_ok]

    client = GeminiClient(["key-slot-1", "key-slot-2"], min_call_interval_sec=0.0, session=session)
    out_agy = client.generate(model="gemini-4-hydrogen", system_prompt="sys", messages=[{"role": "user", "content": "q1"}])
    assert out_agy.text == "AGY OK"
    # Exhausting slot 0 on antigravity must NOT block slot 0 for gemini-3.1-flash-lite
    out_lite = client.generate(model="gemini-3.1-flash-lite", system_prompt="sys", messages=[{"role": "user", "content": "q2"}])
    assert out_lite.text == "LITE OK"
    assert session.post.call_args_list[2].kwargs["headers"]["x-goog-api-key"] == "key-slot-1"


def test_app_settings_loads_five_api_keys():
    cfg = AppSettings(
        _env_file=None,
        GEMINI_API_KEY="k1",
        GEMINI_API_KEY_2="k2",
        GEMINI_API_KEY_3="k3",
        GEMINI_API_KEY_4="k4",
        GEMINI_API_KEY_5="k5",
    )
    assert len(cfg.available_api_keys()) == 5
    assert cfg.get_api_key(5) == "k5"

