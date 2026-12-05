"""Tests for interactive Data Explorer HTML generation and column sorting."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from northwind_eval.config import EXPORTS_DIR
from northwind_eval.df_view import save_view, upgrade_exported_views


def test_save_view_emits_sortable_headers_and_scripts(tmp_path: Path) -> None:
    df = pd.DataFrame(
        [
            {"case_id": "FQ-002", "status": "pass", "latency_s": "12.4s"},
            {"case_id": "FQ-001", "status": "fail", "latency_s": "3.2s"},
        ]
    )
    out_file = save_view(
        df,
        title="Sample Audit View",
        subtitle="unit test",
        name="sample-audit",
        export_dir=tmp_path,
    )
    html_text = out_file.read_text(encoding="utf-8")

    assert 'data-col-idx="0"' in html_text
    assert 'onclick="sortTable(0)"' in html_text
    assert 'aria-sort="none"' in html_text
    assert "function sortTable(" in html_text
    assert "function resetSort()" in html_text
    assert 'id="resetSortBtn"' in html_text
    assert "badge" in html_text
    assert (tmp_path / "index.html").exists()

    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[0]["slug"] == "sample-audit"


def test_upgrade_exported_views_idempotent(tmp_path: Path) -> None:
    df = pd.DataFrame([{"id": "A-1", "score": 0.5}, {"id": "A-2", "score": 0.9}])
    out_file = save_view(df, title="T1", subtitle="S1", name="t1", export_dir=tmp_path)

    upgraded_first = upgrade_exported_views(tmp_path)
    upgraded_second = upgrade_exported_views(tmp_path)

    assert upgraded_first == [out_file]
    assert upgraded_second == [out_file]
    text = out_file.read_text(encoding="utf-8")
    assert text.count("sort-icon") >= 2
    assert "A-1" in text and "A-2" in text


def test_all_project_exported_tables_have_column_sorting() -> None:
    manifest_path = EXPORTS_DIR / "manifest.json"
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(entries) == 9
    for entry in entries:
        page = (EXPORTS_DIR / entry["file"]).read_text(encoding="utf-8")
        assert 'onclick="sortTable(' in page, f"Missing sort handler in {entry['file']}"
        assert "function sortTable(" in page, f"Missing sortTable JS in {entry['file']}"
        assert "function resetSort()" in page, f"Missing resetSort JS in {entry['file']}"
