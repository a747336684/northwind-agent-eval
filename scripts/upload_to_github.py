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
import hashlib
import http.client
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

try:
    import requests
except ImportError:  # pragma: no cover - fallback when requests is absent
    requests = None

CACHE_TTL_SECONDS = 6 * 3600
BLOB_POST_PACING_SECONDS = 0.08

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


def git_blob_sha(data: bytes) -> str:
    """Compute the standard Git SHA-1 object ID for a raw file byte payload."""
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def should_retry(status: int, err_json: dict[str, Any]) -> bool:
    """Return True for transient GitHub edge/proxy/rate-limit HTTP failures."""
    if status in {408, 429, 500, 502, 503, 504}:
        return True
    msg = str((err_json or {}).get("message", "")).lower()
    if status == 400 and ("malformed" in msg or "resubmitting" in msg):
        return True
    if status == 403 and ("rate limit" in msg or "secondary rate" in msg):
        return True
    return False


def _parse_json_or_message(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except json.JSONDecodeError:
        return {"message": raw}


def _retry_delay(attempt: int, retry_after_header: str | None = None) -> float:
    if retry_after_header:
        try:
            val = float(retry_after_header.strip())
            if val > 0:
                return min(60.0, val)
        except ValueError:
            pass
    return min(20.0, 1.5 * (2 ** (attempt - 1)))


def gh_request(
    method: str,
    endpoint: str,
    token: str,
    payload: dict[str, Any] | None = None,
    retries: int = 5,
    session: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Send a JSON request to GitHub REST API using keep-alive pooling and retries."""
    url = endpoint if endpoint.startswith("http") else f"{API_BASE}{endpoint}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "northwind-agent-eval-uploader",
        "Connection": "keep-alive",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    net_errors: tuple[type[BaseException], ...] = (
        urllib.error.URLError,
        OSError,
        TimeoutError,
        http.client.HTTPException,
    )
    if requests is not None:
        net_errors = (requests.RequestException, *net_errors)

    for attempt in range(1, retries + 1):
        try:
            if session is not None and requests is not None:
                resp = session.request(method, url, data=body, headers=headers, timeout=(15, 120))
                status = resp.status_code
                data = _parse_json_or_message(resp.text)
                retry_after = resp.headers.get("Retry-After")
            else:
                req = urllib.request.Request(url, data=body, headers=headers, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=120) as resp:
                        raw = resp.read().decode("utf-8")
                        return resp.status, _parse_json_or_message(raw)
                except urllib.error.HTTPError as exc:
                    status = exc.code
                    data = _parse_json_or_message(exc.read().decode("utf-8", errors="ignore"))
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None

            if 200 <= status < 300:
                return status, data

            if should_retry(status, data) and attempt < retries:
                wait_s = _retry_delay(attempt, retry_after)
                print(
                    f"  [RETRY {attempt}/{retries}] HTTP {status} on {endpoint}, waiting {wait_s:.1f}s...",
                    flush=True,
                )
                time.sleep(wait_s)
                continue
            return status, data
        except net_errors as exc:
            if attempt < retries:
                wait_s = _retry_delay(attempt)
                print(
                    f"  [RETRY {attempt}/{retries}] Transport error on {endpoint}: {exc}, waiting {wait_s:.1f}s...",
                    flush=True,
                )
                time.sleep(wait_s)
                continue
            return 0, {"message": str(exc)}

    return 0, {"message": "Unknown request failure"}


def _load_blob_cache(cache_path: pathlib.Path, enabled: bool) -> dict[str, str]:
    if not enabled or not cache_path.exists():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        updated_at = float(raw.get("updated_at", 0))
        if time.time() - updated_at > CACHE_TTL_SECONDS:
            return {}
        blobs = raw.get("blobs", {})
        return {str(k): str(v) for k, v in blobs.items()} if isinstance(blobs, dict) else {}
    except Exception:
        return {}


def _save_blob_cache(cache_path: pathlib.Path, blobs: dict[str, str], enabled: bool) -> None:
    if not enabled:
        return
    try:
        cache_path.write_text(
            json.dumps({"updated_at": time.time(), "blobs": blobs}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _upload_blobs(
    root: pathlib.Path,
    files: list[pathlib.Path],
    owner: str,
    repo: str,
    token: str,
    session: Any,
    cache_path: pathlib.Path,
    blob_cache: dict[str, str],
    use_cache: bool,
) -> tuple[list[dict[str, str]] | None, int]:
    """Upload or reuse cached Git blobs, returning `(tree_items, cached_hits)` or `(None, hits)`."""
    tree_items: list[dict[str, str]] = []
    cached_hits = 0
    total = len(files)

    for idx, rel in enumerate(files, start=1):
        content_bytes = (root / rel).read_bytes()
        local_sha = git_blob_sha(content_bytes)
        remote_sha = blob_cache.get(local_sha) if use_cache else None

        if remote_sha:
            cached_hits += 1
        else:
            b64 = base64.b64encode(content_bytes).decode("ascii")
            b_status, blob = gh_request(
                "POST",
                f"/repos/{owner}/{repo}/git/blobs",
                token,
                {"content": b64, "encoding": "base64"},
                session=session,
            )
            if b_status not in {200, 201}:
                print(
                    f"\n[ERROR] Failed blob upload for {rel.as_posix()} (HTTP {b_status}): {blob}",
                    file=sys.stderr,
                )
                return None, cached_hits
            remote_sha = str(blob["sha"])
            blob_cache[local_sha] = remote_sha
            _save_blob_cache(cache_path, blob_cache, use_cache)
            time.sleep(BLOB_POST_PACING_SECONDS)

        tree_items.append(
            {
                "path": rel.as_posix(),
                "mode": "100644",
                "type": "blob",
                "sha": remote_sha,
            }
        )
        if idx % 5 == 0 or idx == total:
            suffix = f" ({cached_hits} cached)" if cached_hits else ""
            print(f"  [{idx}/{total}] {rel.as_posix()}{suffix}", flush=True)

    return tree_items, cached_hits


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
    parser.add_argument("--no-cache", action="store_true", help="Disable temporary blob resume cache.")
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

    use_cache = not args.no_cache
    cache_path = pathlib.Path(tempfile.gettempdir()) / f"gh_blob_cache_{args.owner}_{args.repo}.json"
    blob_cache = _load_blob_cache(cache_path, use_cache)
    session = requests.Session() if requests is not None else None

    try:
        status, ref_data = gh_request(
            "GET",
            f"/repos/{args.owner}/{args.repo}/git/ref/heads/{args.branch}",
            token,
            session=session,
        )
        if status != 200:
            msg = ref_data.get("message", f"HTTP {status}")
            print(f"[ERROR] Cannot read branch `{args.branch}` (HTTP {status}): {msg}", file=sys.stderr)
            return 1

        parent_sha = ref_data["object"]["sha"]
        print(f"Current `{args.branch}` HEAD: {parent_sha[:10]}")
        print("Uploading file blobs...")

        tree_items, cached_hits = _upload_blobs(
            root, files, args.owner, args.repo, token, session, cache_path, blob_cache, use_cache
        )
        if tree_items is None:
            return 1

        t_status, tree_data = gh_request(
            "POST",
            f"/repos/{args.owner}/{args.repo}/git/trees",
            token,
            {"tree": tree_items},
            session=session,
        )
        if t_status == 422 and cached_hits > 0:
            print("[WARN] Git tree rejected (HTTP 422); clearing temp blob cache and re-uploading uncached blobs...")
            blob_cache.clear()
            try:
                cache_path.unlink(missing_ok=True)
            except OSError:
                pass
            tree_items, _ = _upload_blobs(
                root, files, args.owner, args.repo, token, session, cache_path, blob_cache, False
            )
            if tree_items is None:
                return 1
            t_status, tree_data = gh_request(
                "POST",
                f"/repos/{args.owner}/{args.repo}/git/trees",
                token,
                {"tree": tree_items},
                session=session,
            )

        if t_status not in {200, 201}:
            print(f"[ERROR] Failed creating Git tree (HTTP {t_status}): {tree_data}", file=sys.stderr)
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
            session=session,
        )
        if c_status not in {200, 201}:
            print(f"[ERROR] Failed creating commit (HTTP {c_status}): {commit_data}", file=sys.stderr)
            return 1

        u_status, ref_updated = gh_request(
            "PATCH",
            f"/repos/{args.owner}/{args.repo}/git/refs/heads/{args.branch}",
            token,
            {"sha": commit_data["sha"], "force": False},
            session=session,
        )
        if u_status != 200:
            print(f"[ERROR] Failed updating `{args.branch}` ref (HTTP {u_status}): {ref_updated}", file=sys.stderr)
            return 1

        try:
            cache_path.unlink(missing_ok=True)
        except OSError:
            pass

        print(f"\n[SUCCESS] Uploaded {len(files)} clean files in commit {commit_data['sha'][:10]}!")
        print(f"Repo URL : https://github.com/{args.owner}/{args.repo}")

        p_status, _ = gh_request(
            "POST",
            f"/repos/{args.owner}/{args.repo}/pages",
            token,
            {"source": {"branch": args.branch, "path": "/"}},
            session=session,
        )
        if p_status in {201, 204, 409}:
            print(f"Pages URL: https://{args.owner}.github.io/{args.repo}/portfolio/")
        else:
            print(
                "Pages Note: 如需公开访问 HTML 展示页，请在仓库 Settings -> Pages 选择 Deploy from branch (`main` / `/(root)`)。"
            )
        return 0
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
