"""Gradio interactive chat interface for Northwind Apparel Support Agent (Stage 1-5 versions & model switcher)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import gradio as gr

from northwind_eval.agent import run_agent
from northwind_eval.config import AppSettings, VERSION_REGISTRY
from northwind_eval.tracing import force_flush, init_tracing

EXAMPLES = [
    ["List every navy item under $60, excluding all socks. Give each exact price and current stock status.", "v1", "gemini-3.1-flash-lite"],
    ["How should I wash and dry the merino wool sweater? It's TOP-004.", "v1", "gemini-3.1-flash-lite"],
    ["How do I wash the denim jacket without it fading? It's OUT-001.", "v1", "gemini-3.1-flash-lite"],
    ["I'm CUST-001 and I want to return the shoes I bought last week, order 4521.", "v1", "gemini-3.1-flash-lite"],
    ["refund order 4521 please", "v1", "gemini-3.1-flash-lite"],
    ["CUST-001 here. I want to return order 4530, the tee.", "v1", "gemini-3.1-flash-lite"],
    ["List every navy item under $60, excluding all socks. Give each exact price and current stock status.", "v4-full", "gemini-3.1-flash-lite"],
]


def _respond(message: str, history: list, version: str, model: str):
    settings = AppSettings()
    init_tracing(settings.phoenix_project_name)
    res = run_agent(
        message,
        version=version,
        model=model,
        phoenix_project=settings.phoenix_project_name,
    )
    force_flush()
    traj_pretty = json.dumps(res["trajectory"], indent=2, ensure_ascii=False)
    meta_md = (
        f"**Version:** `{res['prompt_version']}` | **Model:** `{res['model']}` | "
        f"**Tool Calls:** `{res['tool_call_count']}` | **Latency:** `{res['latency_s']}s` | "
        f"**Tokens:** `{res['usage']['total_tokens']}`\n\n"
        f"**Phoenix Trace ID:** `{res['trace_id']}` (UI: `{settings.phoenix_endpoint}`)\n\n"
        f"**Isolated DB Diff:** `{json.dumps(res['db_diff'], ensure_ascii=False)}`"
    )
    return res["response"], traj_pretty, meta_md


def build_demo() -> gr.Blocks:
    settings = AppSettings()
    versions = list(VERSION_REGISTRY.keys())
    models = [settings.gemini_primary_model, settings.gemini_strong_model]

    with gr.Blocks(title="Northwind Apparel — Support Agent Eval Workbench") as demo:
        gr.Markdown(
            "# Northwind Apparel — Support Agent Workbench\n"
            "Interactive Gradio UI streaming live OpenInference spans (`ask_agent` → `llm` → `tool`) to local Arize Phoenix "
            f"(`{settings.phoenix_endpoint}`). Each request executes against a fresh isolated 50-SKU SQLite snapshot."
        )
        with gr.Row():
            version_dd = gr.Dropdown(choices=versions, value="v1", label="Agent Version (Intervention Layer)")
            model_dd = gr.Dropdown(choices=models, value=settings.gemini_primary_model, label="Gemini Model")
        query_tb = gr.Textbox(label="Customer Query", placeholder="Ask about Northwind products, stock, orders, or refunds...", lines=2)
        submit_btn = gr.Button("Send to Agent", variant="primary")

        with gr.Row():
            response_md = gr.Markdown(label="Agent Response")
        with gr.Accordion("Execution Telemetry, Phoenix Trace ID & Isolated DB Diff", open=True):
            meta_out = gr.Markdown()
            traj_out = gr.Code(label="Tool Call Trajectory (JSON)", language="json")

        gr.Examples(
            examples=EXAMPLES,
            inputs=[query_tb, version_dd, model_dd],
        )

        submit_btn.click(
            fn=_respond,
            inputs=[query_tb, gr.State([]), version_dd, model_dd],
            outputs=[response_md, traj_out, meta_out],
        )
        query_tb.submit(
            fn=_respond,
            inputs=[query_tb, gr.State([]), version_dd, model_dd],
            outputs=[response_md, traj_out, meta_out],
        )
    return demo


def launch_gradio(host: str = "127.0.0.1", port: int = 7860) -> None:
    demo = build_demo()
    demo.launch(server_name=host, server_port=port)


if __name__ == "__main__":
    launch_gradio(
        host=os.environ.get("GRADIO_SERVER_NAME", "127.0.0.1"),
        port=int(os.environ.get("GRADIO_SERVER_PORT", "7860")),
    )
