"""Launch the local Northwind Apparel Gradio Agent App on http://127.0.0.1:7860."""

from __future__ import annotations

from northwind_eval.gradio_app import launch_gradio


if __name__ == "__main__":
    launch_gradio(host="127.0.0.1", port=7860)
