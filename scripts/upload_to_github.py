"""One-click clean upload of northwind-agent-eval to GitHub via Git Data API.

Does not require local `git.exe`. Prompts interactively for a GitHub token,
verifies zero secret leaks before network access, creates Git blobs/tree/commit
on `main` excluding local environments, databases, and `.env`, and optionally
enables GitHub Pages for `portfolio/`.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

OWNER = "a747336684"
REPO = "northwind-agent-eval"
BRANCH = "main"
API_BASE = "https://api.github.com"

EXCLUDE_DIRS = {
    ".env",
    ".venv",
    "phoenix_data",
    "phoenix-data",
    "__pycache__",
    ".pytest_cache",
    "archive",
    ".git",
    "node_modules",
}
EXCLUDE_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pyc"}
EXCLUDE_FILENAMES = {".env"}

SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"github_pat_[0-9A-Za-z_]{20,}"),
)


def collect_clean_files(root: pathlib.Path) -> list[pathlib.Path]:
    """Return sorted clean files under `root` relative paths."""
    files: list[pathlib.Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if set(rel.parts) & EXCLUDE_DIRS:
            continue
        if any(part.endswith(".egg-info") for part in rel.parts):
            continue
        if path.suffix in EXCLUDE_SUFFIXES or path.name in EXCLUDE_FILENAMES:
            continue
        files.append(rel)
    return files


def scan_secret_leaks(root: pathlib.Path, files: list[pathlib.Path]) -> list[tuple[str, str]]:
    """Verify no API tokens or `.env` secret values appear in upload files."""
    env_secrets: list[str] = []
    env_path = root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" not in line or line.strip().startswith("#"):
                continue
            key, val = line.split("=", 1)
            key = key.strip().upper()
            val = val.strip().strip('"').strip("'")
            if any(tok in key for tok in ("KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH")) and len(val) >= 8:
                env_secrets.append(val)

    leaks: list[tuple[str, str]] = []
    for rel in files:
        full = root / rel
        if full.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico"}:
            continue
        text = full.read_text(encoding="utf-8", errors="ignore")
        for pat in SECRET_PATTERNS:
            if pat.search(text):
                leaks.append((rel.as_posix(), pat.pattern))
        for secret in env_secrets:
            if secret in text:
                leaks.append((rel.as_posix(), "ENV_SECRET_VALUE"))
    return leaks


def gh_request(
    method: str,
    endpoint: str,
    token: str,
    payload: dict[str, Any] | None = None,
    retries: int = 3,
) -> tuple[int, dict[str, Any]]:
    """Send a JSON request to GitHub REST API with retries."""
    url = endpoint if endpoint.startswith("http") else f"{API_BASE}{endpoint}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "northwind-agent-eval-uploader",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            err_raw = exc.read().decode("utf-8", errors="ignore")
            try:
                err_json = json.loads(err_raw) if err_raw else {}
            except json.JSONDecodeError:
                err_json = {"message": err_raw}
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(1.5 * attempt)
                continue
            return exc.code, err_json
        except urllib.error.URLError as exc:
            if attempt < retries:
                time.sleep(1.5 * attempt)
                continue
            return 0, {"message": str(exc)}
    return 0, {"message": "Unknown request failure"}


def prompt_token() -> str:
    """Read token from env or interactive masked prompt."""
    env_tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if sys.stdin.isatty():
        tok = getpass.getpass("请输入 GitHub Token (Classic `repo` 或 Fine-grained `Contents: Write`，输入时不可见): ")
    else:
        print("请输入 GitHub Token 后按回车：", flush=True)
        tok = sys.stdin.readline()
    return tok.strip().strip('"').strip("'")


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload clean repository files to GitHub main branch.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect clean files & secret scan without uploading.")
    parser.add_argument("--owner", default=OWNER)
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--branch", default=BRANCH)
    args = parser.parse_args()

    root = pathlib.Path(__file__).resolve().parent.parent
    files = collect_clean_files(root)
    total_mb = sum((root / f).stat().st_size for f in files) / (1024 * 1024)
    leaks = scan_secret_leaks(root, files)

    print(f"Repository target : https://github.com/{args.owner}/{args.repo} (branch: {args.branch})")
    print(f"Clean files found : {len(files)} ({total_mb:.2f} MB)")
    print(f"Secret leaks check: {len(leaks)}")

    if leaks:
        print("[ABORT] Detected potential secrets in clean upload set:", leaks[:5], file=sys.stderr)
        return 2

    if args.dry_run:
        print("[DRY-RUN] Ready to upload cleanly. Re-run without --dry-run to enter token and push.")
        return 0

    token = prompt_token()
    if not token:
        print("[ERROR] Token is empty.", file=sys.stderr)
        return 1

    status, ref_data = gh_request(
        "GET", f"/repos/{args.owner}/{args.repo}/git/ref/heads/{args.branch}", token
    )
    if status != 200:
        msg = ref_data.get("message", f"HTTP {status}")
        print(f"[ERROR] Cannot read branch `{args.branch}`: {msg}", file=sys.stderr)
        return 1

    parent_sha = ref_data["object"]["sha"]
    print(f"Current `{args.branch}` HEAD: {parent_sha[:10]}")
    print("Uploading file blobs...")

    tree_items: list[dict[str, str]] = []
    total = len(files)
    for idx, rel in enumerate(files, start=1):
        content_bytes = (root / rel).read_bytes()
        b64 = base64.b64encode(content_bytes).decode("ascii")
        b_status, blob = gh_request(
            "POST",
            f"/repos/{args.owner}/{args.repo}/git/blobs",
            token,
            {"content": b64, "encoding": "base64"},
        )
        if b_status not in {200, 201}:
            print(f"\n[ERROR] Failed blob upload for {rel.as_posix()}: {blob}", file=sys.stderr)
            return 1
        tree_items.append(
            {
                "path": rel.as_posix(),
                "mode": "100644",
                "type": "blob",
                "sha": blob["sha"],
            }
        )
        if idx % 10 == 0 or idx == total:
            print(f"  [{idx}/{total}] {rel.as_posix()}")

    t_status, tree_data = gh_request(
        "POST",
        f"/repos/{args.owner}/{args.repo}/git/trees",
        token,
        {"tree": tree_items},
    )
    if t_status not in {200, 201}:
        print(f"[ERROR] Failed creating Git tree: {tree_data}", file=sys.stderr)
        return 1

    c_status, commit_data = gh_request(
        "POST",
        f"/repos/{args.owner}/{args.repo}/git/commits",
        token,
        {
            "message": "Publish northwind-agent-eval clean codebase, results, and portfolio",
            "tree": tree_data["sha"],
            "parents": [parent_sha],
        },
    )
    if c_status not in {200, 201}:
        print(f"[ERROR] Failed creating commit: {commit_data}", file=sys.stderr)
        return 1

    u_status, ref_updated = gh_request(
        "PATCH",
        f"/repos/{args.owner}/{args.repo}/git/refs/heads/{args.branch}",
        token,
        {"sha": commit_data["sha"], "force": False},
    )
    if u_status != 200:
        print(f"[ERROR] Failed updating `{args.branch}` ref: {ref_updated}", file=sys.stderr)
        return 1

    print(f"\n[SUCCESS] Uploaded {total} clean files in commit {commit_data['sha'][:10]}!")
    print(f"Repo URL : https://github.com/{args.owner}/{args.repo}")

    p_status, pages_data = gh_request(
        "POST",
        f"/repos/{args.owner}/{args.repo}/pages",
        token,
        {"source": {"branch": args.branch, "path": "/"}},
    )
    if p_status in {201, 204, 409}:
        print(f"Pages URL: https://{args.owner}.github.io/{args.repo}/portfolio/")
    else:
        print(
            "Pages Note: 如需公开访问 HTML 展示页，请在仓库 Settings -> Pages 选择 Deploy from branch (`main` / `/(root)`)。"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
