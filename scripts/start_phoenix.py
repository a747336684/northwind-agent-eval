"""Launch local Arize Phoenix server persisted to phoenix_data/ on http://127.0.0.1:6006."""

from __future__ import annotations

import os
import sys

from northwind_eval.config import AppSettings, PHOENIX_DATA_DIR


def main() -> None:
    settings = AppSettings()
    PHOENIX_DATA_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["PHOENIX_WORKING_DIR"] = str(PHOENIX_DATA_DIR)
    os.environ["PHOENIX_HOST"] = settings.phoenix_host
    os.environ["PHOENIX_PORT"] = str(settings.phoenix_port)

    import phoenix.server.main as phoenix_main

    sys.argv = ["phoenix", "serve"]
    print(f"Starting Arize Phoenix at {settings.phoenix_endpoint} (working_dir={PHOENIX_DATA_DIR})...", flush=True)
    phoenix_main.main()


if __name__ == "__main__":
    main()
