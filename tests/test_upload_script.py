"""Tests for GitHub repository upload retry, hashing, and secret-safety helpers."""

from __future__ import annotations

import hashlib
import importlib.util
import pathlib

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_SCRIPT = _ROOT / "scripts" / "upload_to_github.py"
_SPEC = importlib.util.spec_from_file_location("upload_to_github", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_should_retry_transient_http_400_and_rate_limits() -> None:
    assert (
        _MOD.should_retry(
            400,
            {
                "message": (
                    "We received a malformed request from your client. "
                    "Sorry about that. Please try resubmitting your request and contact us if the problem persists."
                )
            },
        )
        is True
    )
    assert _MOD.should_retry(429, {"message": "rate limit"}) is True
    assert _MOD.should_retry(502, {}) is True
    assert _MOD.should_retry(403, {"message": "You have exceeded a secondary rate limit"}) is True


def test_should_not_retry_fatal_auth_not_found_or_validation() -> None:
    assert _MOD.should_retry(401, {"message": "Bad credentials"}) is False
    assert _MOD.should_retry(404, {"message": "Not Found"}) is False
    assert _MOD.should_retry(422, {"message": "Validation Failed"}) is False


def test_git_blob_sha_matches_git_object_spec() -> None:
    payload = b"hello\n"
    expected = hashlib.sha1(b"blob 6\0hello\n").hexdigest()
    assert _MOD.git_blob_sha(payload) == expected


def test_clean_upload_set_has_zero_secret_leaks() -> None:
    files = _MOD.collect_clean_files(_ROOT)
    assert len(files) >= 90
    assert _MOD.scan_secret_leaks(_ROOT, files) == []
