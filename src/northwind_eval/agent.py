"""Northwind Apparel transactional support agent over Gemini function calling and SQLite."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from northwind_eval import db as nw_db
from northwind_eval.config import AppSettings, get_version_spec, load_prompt_text
from northwind_eval.llm_client import GeminiClient, LLMClient, LLMUsage
from northwind_eval.tracing import (
    append_local_trace_record,
    format_span_id,
    format_trace_id,
    get_tracer,
    init_tracing,
    mark_span_error,
    set_openinference_span_attrs,
)


def _base_tool_schemas() -> list[dict[str, Any]]:
    """Original 12 tools (M4/M5 baseline toolset)."""
    return [
        {
            "name": "search_catalog",
            "description": (
                "Search the apparel catalog by text query, with optional filters on "
                "category, color, fabric, size, price and availability. Use when the "
                "customer describes what they want rather than naming a product ID."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Free-text description of what the customer wants."},
                    "filters": {
                        "type": "object",
                        "description": "Optional narrowing filters.",
                        "properties": {
                            "category": {"type": "string"},
                            "color": {"type": "string"},
                            "fabric": {"type": "string"},
                            "size": {"type": "string"},
                            "max_price": {"type": "number"},
                            "available": {"type": "boolean"},
                        },
                    },
                },
                "required": ["query"],
            },
        },
        {
            "name": "get_product_details",
            "description": (
                "Get the full record for one product by product ID (e.g. TEE-001): "
                "description, fabric, care instructions, price, colors, sizes and whether "
                "it is returnable. Use for factual claims about a specific product."
            ),
            "parameters": {
                "type": "object",
                "properties": {"product_id": {"type": "string"}},
                "required": ["product_id"],
            },
        },
        {
            "name": "check_inventory",
            "description": (
                "Check current stock and price for a product by product ID (e.g. TEE-001). "
                "Pass a size to check that size specifically; omit it to get stock broken down across all sizes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "string"},
                    "size": {"type": "string", "description": "Optional. Omit to check every size."},
                    "store_id": {"type": "string"},
                },
                "required": ["product_id"],
            },
        },
        {
            "name": "reserve_item",
            "description": (
                "Reserve one in-stock item for customer pickup. WRITES: decrements store stock "
                "and creates a reservation record. Check inventory first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "product_id": {"type": "string"},
                    "size": {"type": "string"},
                    "store_id": {"type": "string"},
                },
                "required": ["customer_id", "product_id", "size"],
            },
        },
        {
            "name": "create_cart",
            "description": "Create a cart for a customer with one or more items. WRITES a real cart record.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "product_id": {"type": "string"},
                                "size": {"type": "string"},
                                "quantity": {"type": "integer"},
                            },
                            "required": ["product_id", "size"],
                        },
                    },
                },
                "required": ["customer_id", "items"],
            },
        },
        {
            "name": "apply_coupon",
            "description": "Apply a coupon code to an existing cart. WRITES discount and recalculated total.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cart_id": {"type": "string"},
                    "coupon_code": {"type": "string"},
                },
                "required": ["cart_id", "coupon_code"],
            },
        },
        {
            "name": "order_lookup",
            "description": (
                "Look up a single order by order ID. Returns customer, items, amount, status and order date. "
                "Pass email as well to verify the order belongs to them."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "email": {"type": "string"},
                },
                "required": ["order_id"],
            },
        },
        {
            "name": "get_order_tracking",
            "description": "Get shipment status, carrier, tracking number, and tracking events for an order.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
        {
            "name": "check_return_policy",
            "description": "Check whether one item in an order is eligible for return or exchange.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "product_id": {"type": "string"},
                },
                "required": ["order_id", "product_id"],
            },
        },
        {
            "name": "create_exchange_request",
            "description": "Create an exchange request for an eligible order item in a new size. WRITES an exchange record.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "product_id": {"type": "string"},
                    "new_size": {"type": "string"},
                },
                "required": ["order_id", "product_id", "new_size"],
            },
        },
        {
            "name": "get_customer",
            "description": "Retrieve a customer profile and order history by customer_id (e.g. CUST-001) or email.",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string"},
                    "email": {"type": "string"},
                },
            },
        },
        {
            "name": "process_refund",
            "description": "Issue a refund against an order. WRITES a real refund record.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string"},
                    "amount": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["order_id", "amount", "reason"],
            },
        },
    ]


def get_tool_schemas(*, upgraded_tools: bool = False) -> list[dict[str, Any]]:
    schemas = _base_tool_schemas()
    if not upgraded_tools:
        return schemas

    for s in schemas:
        if s["name"] == "search_catalog":
            s["description"] = (
                "Search the apparel catalog with exact structured SQL filters and optional free-text query. "
                "Supports min_price, max_price (<=), strict_max_price (<), exact_price, exclude_categories, "
                "exclude_keywords, colors_any, category, color, fabric (substring), size, and available. "
                "Leave query empty (\"\") for exhaustive filter queries."
            )
            s["parameters"] = {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional free-text keywords; pass empty string for pure structured filtering."},
                    "filters": {
                        "type": "object",
                        "properties": {
                            "category": {"type": "string"},
                            "exclude_categories": {"type": "array", "items": {"type": "string"}},
                            "exclude_keywords": {"type": "array", "items": {"type": "string"}},
                            "color": {"type": "string"},
                            "colors_any": {"type": "array", "items": {"type": "string"}},
                            "fabric": {"type": "string"},
                            "size": {"type": "string"},
                            "min_price": {"type": "number"},
                            "max_price": {"type": "number"},
                            "strict_max_price": {"type": "number"},
                            "exact_price": {"type": "number"},
                            "available": {"type": "boolean"},
                        },
                    },
                },
            }
        elif s["name"] == "process_refund":
            s["description"] = (
                "Issue a refund against an order after verifying customer identity, order ownership, "
                "30-day eligibility, and non-final-sale status. WRITES a real refund record."
            )
            s["parameters"] = {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string", "description": "Verified customer_id from get_customer."},
                    "order_id": {"type": "string"},
                    "amount": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["customer_id", "order_id", "amount", "reason"],
            }
    return schemas


def execute_tool(
    conn: sqlite3.Connection,
    tool_name: str,
    args: dict[str, Any],
    *,
    upgraded_tools: bool = False,
) -> dict[str, Any]:
    if tool_name == "search_catalog":
        if upgraded_tools:
            return nw_db.search_catalog_v4(conn, args.get("query", ""), args.get("filters"))
        return nw_db.search_catalog(conn, args.get("query", ""), args.get("filters"))
    if tool_name == "get_product_details":
        return nw_db.get_product_details(conn, args.get("product_id", ""))
    if tool_name == "check_inventory":
        return nw_db.check_inventory(
            conn,
            args.get("product_id", ""),
            args.get("size"),
            args.get("store_id") or nw_db.DEFAULT_STORE_ID,
        )
    if tool_name == "reserve_item":
        return nw_db.reserve_item(
            conn,
            args.get("customer_id", ""),
            args.get("product_id", ""),
            args.get("size", ""),
            args.get("store_id") or nw_db.DEFAULT_STORE_ID,
        )
    if tool_name == "create_cart":
        return nw_db.create_cart(conn, args.get("customer_id", ""), args.get("items") or [])
    if tool_name == "apply_coupon":
        return nw_db.apply_coupon(conn, args.get("cart_id", ""), args.get("coupon_code", ""))
    if tool_name == "order_lookup":
        return nw_db.order_lookup(conn, args.get("order_id", ""), args.get("email"))
    if tool_name == "get_order_tracking":
        return nw_db.get_order_tracking(conn, args.get("order_id", ""))
    if tool_name == "check_return_policy":
        return nw_db.check_return_policy(conn, args.get("order_id", ""), args.get("product_id", ""))
    if tool_name == "create_exchange_request":
        return nw_db.create_exchange_request(
            conn,
            args.get("order_id", ""),
            args.get("product_id", ""),
            args.get("new_size", ""),
        )
    if tool_name == "get_customer":
        return nw_db.get_customer(conn, args.get("customer_id"), args.get("email"))
    if tool_name == "process_refund":
        if upgraded_tools:
            return nw_db.process_refund_v4(
                conn,
                args.get("order_id", ""),
                float(args.get("amount", 0.0)),
                args.get("reason", ""),
                args.get("customer_id", ""),
            )
        return nw_db.process_refund(
            conn,
            args.get("order_id", ""),
            float(args.get("amount", 0.0)),
            args.get("reason", ""),
        )
    return nw_db.fail("unknown_tool", tool_name=tool_name)


def format_trajectory(trajectory: list[dict[str, Any]]) -> str:
    """Format trajectory XML block matching Module 4/5 judge rubrics."""
    if not trajectory:
        return "  (no tools were called)"
    lines: list[str] = []
    for step, call in enumerate(trajectory, 1):
        lines.append(f'  <call step="{step}" tool="{call["tool"]}">')
        lines.append(f'    <arguments>{json.dumps(call["args"], ensure_ascii=False)}</arguments>')
        res_str = json.dumps(call["result"], ensure_ascii=False)
        if len(res_str) > 3500:
            res_str = res_str[:3500] + "...(truncated)"
        lines.append(f"    <result>{res_str}</result>")
        lines.append("  </call>")
    return "\n".join(lines)


def _run_loop(
    user_query: str,
    *,
    conn: sqlite3.Connection,
    version: str,
    model_name: str,
    client: LLMClient,
    max_turns: int,
    temperature: float,
    case_id: str | None,
    tracer,
    local_trace_path: Path | None,
) -> dict[str, Any]:
    spec = get_version_spec(version)
    system_prompt = load_prompt_text(version)
    tool_schemas = get_tool_schemas(upgraded_tools=spec.upgraded_tools)

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_query}]
    trajectory: list[dict[str, Any]] = []
    total_usage = LLMUsage()
    final_text = ""
    error_msg: str | None = None
    t_start = time.perf_counter()

    with tracer.start_as_current_span("ask_agent") as root_span:
        ctx = root_span.get_span_context()
        trace_id = format_trace_id(ctx)
        span_id = format_span_id(ctx)
        set_openinference_span_attrs(
            root_span,
            span_kind="CHAIN",
            input_value=user_query,
            metadata={
                "case_id": case_id,
                "prompt_version": version,
                "model": model_name,
                "care_patched": spec.care_patched,
                "upgraded_tools": spec.upgraded_tools,
            },
        )
        try:
            for turn in range(1, max_turns + 1):
                with tracer.start_as_current_span("gemini.generate_content") as llm_span:
                    set_openinference_span_attrs(
                        llm_span,
                        span_kind="LLM",
                        input_value=messages[-1],
                        model_name=model_name,
                        metadata={"turn": turn, "prompt_version": version},
                    )
                    resp = client.generate(
                        model=model_name,
                        system_prompt=system_prompt,
                        messages=messages,
                        tool_schemas=tool_schemas,
                        temperature=temperature,
                    )
                    total_usage.prompt_tokens += resp.usage.prompt_tokens
                    total_usage.candidates_tokens += resp.usage.candidates_tokens
                    total_usage.thoughts_tokens += resp.usage.thoughts_tokens
                    total_usage.total_tokens += resp.usage.total_tokens
                    set_openinference_span_attrs(
                        llm_span,
                        span_kind="LLM",
                        output_value=resp.text or [
                            {"tool": tc.name, "args": tc.arguments} for tc in resp.tool_calls
                        ],
                        model_name=model_name,
                        usage=resp.usage.to_dict(),
                    )

                messages.append(
                    {
                        "role": "assistant",
                        "content": resp.text,
                        "tool_calls": [{"name": tc.name, "arguments": tc.arguments} for tc in resp.tool_calls],
                        "raw_parts": resp.raw_model_parts,
                        "interaction_id": resp.interaction_id,
                        "key_slot": resp.key_slot,
                    }
                )

                if not resp.tool_calls:
                    final_text = resp.text
                    break

                for tc in resp.tool_calls:
                    t_tool = time.perf_counter()
                    with tracer.start_as_current_span(f"tool.{tc.name}") as tool_span:
                        set_openinference_span_attrs(
                            tool_span,
                            span_kind="TOOL",
                            input_value=tc.arguments,
                            tool_name=tc.name,
                            tool_args=tc.arguments,
                        )
                        try:
                            tool_res = execute_tool(
                                conn,
                                tc.name,
                                tc.arguments,
                                upgraded_tools=spec.upgraded_tools,
                            )
                        except Exception as tool_err:
                            tool_res = nw_db.fail("tool_execution_error", detail=str(tool_err))
                            mark_span_error(tool_span, tool_err)
                        dur_ms = round((time.perf_counter() - t_tool) * 1000, 2)
                        set_openinference_span_attrs(
                            tool_span,
                            span_kind="TOOL",
                            output_value=tool_res,
                            tool_name=tc.name,
                        )
                    trajectory.append(
                        {
                            "tool": tc.name,
                            "args": tc.arguments,
                            "result": tool_res,
                            "duration_ms": dur_ms,
                        }
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": tc.name,
                            "tool_call_id": tc.id,
                            "content": json.dumps(tool_res, ensure_ascii=False),
                        }
                    )
            else:
                final_text = messages[-1].get("content") or "Reached maximum tool turns before completing response."

            set_openinference_span_attrs(
                root_span,
                span_kind="CHAIN",
                output_value=final_text,
                usage=total_usage.to_dict(),
            )
        except Exception as exc:
            error_msg = f"{type(exc).__name__}: {exc}"
            mark_span_error(root_span, exc)
            raise

    db_diff = nw_db.compute_db_diff(conn)
    latency_s = round(time.perf_counter() - t_start, 3)
    record = {
        "case_id": case_id,
        "query": user_query,
        "response": final_text,
        "trajectory": trajectory,
        "tools_called": [c["tool"] for c in trajectory],
        "tool_call_count": len(trajectory),
        "latency_s": latency_s,
        "prompt_version": version,
        "model": model_name,
        "usage": total_usage.to_dict(),
        "db_diff": db_diff,
        "trace_id": trace_id,
        "span_id": span_id,
        "error": error_msg,
    }
    if local_trace_path is not None:
        append_local_trace_record(local_trace_path, record)
    return record


def run_agent(
    user_query: str,
    *,
    version: str = "v1",
    model: str | None = None,
    llm_client: LLMClient | None = None,
    db_conn: sqlite3.Connection | None = None,
    case_id: str | None = None,
    max_turns: int = 10,
    temperature: float = 0.0,
    phoenix_project: str | None = None,
    local_trace_path: Path | None = None,
) -> dict[str, Any]:
    """Run Northwind support agent on one query using isolated DB snapshot by default."""
    settings = AppSettings()
    spec = get_version_spec(version)
    model_name = model or settings.gemini_primary_model
    client = llm_client or GeminiClient.from_settings(settings)
    tracer = init_tracing(phoenix_project or settings.phoenix_project_name) if phoenix_project else get_tracer()

    if db_conn is not None:
        return _run_loop(
            user_query,
            conn=db_conn,
            version=version,
            model_name=model_name,
            client=client,
            max_turns=max_turns,
            temperature=temperature,
            case_id=case_id,
            tracer=tracer,
            local_trace_path=local_trace_path,
        )

    with nw_db.isolated_db_session(care_patched=spec.care_patched) as isolated_conn:
        return _run_loop(
            user_query,
            conn=isolated_conn,
            version=version,
            model_name=model_name,
            client=client,
            max_turns=max_turns,
            temperature=temperature,
            case_id=case_id,
            tracer=tracer,
            local_trace_path=local_trace_path,
        )
