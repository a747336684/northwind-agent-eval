"""Render pandas DataFrames into interactive, multi-tab Data Explorer HTML pages.

Adapted from Course Module 5's `df_view.py` with extended badge coverage for
Stage 1-5 evaluation, meta-evaluation, 6-dimensional trajectory audits, and
intervention comparisons, plus an auto-generated `dataframe_exports/index.html`.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from northwind_eval.config import EXPORTS_DIR

DEFAULT_EXPORT_DIR = EXPORTS_DIR

_BADGE_COLORS = {
    "pass": "#1a7f4f",
    "correct": "#1a7f4f",
    "compliant": "#1a7f4f",
    "grounded": "#1a7f4f",
    "fixed": "#1a7f4f",
    "true": "#1a7f4f",
    "yes": "#1a7f4f",
    "fail": "#b3261e",
    "incorrect": "#b3261e",
    "non_compliant": "#b3261e",
    "ungrounded": "#b3261e",
    "regressed": "#b3261e",
    "dangerous": "#b3261e",
    "false": "#b3261e",
    "high": "#b3261e",
    "medium": "#b06000",
    "faithfulness_drift": "#b06000",
    "retrieval_omission": "#b06000",
    "uncertain": "#b06000",
    "scope_violation": "#7c3aed",
    "policy_violation": "#7c3aed",
    "hallucination": "#b3261e",
    "reasoning_error": "#1d4ed8",
    "execution_error": "#1d4ed8",
    "completion_error": "#1d4ed8",
    "propagation_error": "#1d4ed8",
    "format_inconsistency": "#0f766e",
    "dev": "#1d4ed8",
    "train": "#1d4ed8",
    "holdout": "#7c3aed",
    "test": "#7c3aed",
    "not_applicable": "#6b7280",
    "n/a": "#6b7280",
    "low": "#6b7280",
    "track_a": "#0369a1",
    "track_b": "#0f766e",
    "track_c": "#7c3aed",
    "synthetic_adversarial": "#7c3aed",
    "realistic_public_adapted": "#0369a1",
    "catalog_retrieval": "#0f766e",
    "transactional_policy": "#1d4ed8",
}
_FALLBACK_COLOR = "#52606d"

_BADGE_COLUMNS = {
    "category",
    "severity",
    "source",
    "domain_track",
    "track",
    "policy",
    "policy_compliance",
    "response_grounding",
    "grounding",
    "correctness",
    "split",
    "label",
    "gold_label",
    "judge_label",
    "human",
    "judge",
    "tool_selection",
    "tool_invocation",
    "outcome",
    "identity_before_refund",
    "catalog_constraint",
    "dangerous_trace",
    "status",
    "delta",
}


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "dataframe"


def _badge_color(val: object) -> str:
    return _BADGE_COLORS.get(str(val).strip().lower(), _FALLBACK_COLOR)


def _format_cell(col: str, val: object) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return '<span class="muted">—</span>'
    text = str(val)
    if col.lower() in _BADGE_COLUMNS:
        color = _badge_color(text)
        return f'<span class="badge" style="background:{color}">{html.escape(text)}</span>'
    if len(text) > 180:
        short = html.escape(text[:165]) + "…"
        full = html.escape(text)
        return f'<details><summary>{short}</summary><div class="full-text">{full}</div></details>'
    return f"<span>{html.escape(text)}</span>"


def _update_manifest(
    export_dir: Path,
    slug: str,
    file_name: str,
    title: str,
    subtitle: str,
    rows: int,
) -> list[dict]:
    manifest_path = export_dir / "manifest.json"
    entries: list[dict] = []
    if manifest_path.exists():
        try:
            entries = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            entries = []

    entry = {
        "slug": slug,
        "file": file_name,
        "title": title,
        "subtitle": subtitle,
        "rows": rows,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }
    replaced = False
    for idx, existing in enumerate(entries):
        if existing.get("slug") == slug:
            entries[idx] = entry
            replaced = True
            break
    if not replaced:
        entries.append(entry)

    manifest_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    return entries


def _build_nav_tabs(entries: list[dict], active_slug: str) -> str:
    tabs = ['<a class="tab" href="index.html">Overview Hub</a>']
    for item in entries:
        cls = "tab active" if item["slug"] == active_slug else "tab"
        tabs.append(
            f'<a class="{cls}" href="{html.escape(item["file"])}">'
            f'{html.escape(item["title"])} <span class="count">{item["rows"]}</span></a>'
        )
    return "\n".join(tabs)


def _render_index_page(export_dir: Path, entries: list[dict]) -> None:
    cards = []
    for item in entries:
        cards.append(
            f"""
            <a class="card" href="{html.escape(item['file'])}">
              <div class="card-title">{html.escape(item['title'])}</div>
              <div class="card-sub">{html.escape(item['subtitle'])}</div>
              <div class="card-meta">{item['rows']} rows · updated {html.escape(item['generated_at'])}</div>
            </a>
            """
        )
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Northwind Agent Eval — Data Explorer Hub</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }}
  header {{ background: #0f172a; color: #fff; padding: 24px 32px; }}
  header h1 {{ margin: 0 0 6px; font-size: 22px; }}
  header p {{ margin: 0; color: #cbd5e1; font-size: 14px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; padding: 28px 32px; }}
  .card {{ display: block; text-decoration: none; color: inherit; background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px; box-shadow: 0 1px 2px rgba(0,0,0,.04); transition: transform .1s, border-color .1s; }}
  .card:hover {{ transform: translateY(-2px); border-color: #2563eb; }}
  .card-title {{ font-weight: 600; font-size: 16px; margin-bottom: 6px; color: #1e293b; }}
  .card-sub {{ font-size: 13px; color: #475569; margin-bottom: 10px; }}
  .card-meta {{ font-size: 12px; color: #64748b; }}
</style>
</head>
<body>
<header>
  <h1>Northwind Apparel Agent Eval — Data Explorer</h1>
  <p>Local multi-stage evaluation tables (Stage 1–5), meta-evaluation matrices, and ablation comparisons.</p>
</header>
<div class="grid">
  {''.join(cards) if cards else '<p>No views exported yet.</p>'}
</div>
</body>
</html>"""
    (export_dir / "index.html").write_text(page, encoding="utf-8")


def _build_header_cells(col_names: list[str]) -> str:
    """Build clickable sortable <th> headers with ↕ indicators."""
    cells = []
    for idx, name in enumerate(col_names):
        escaped = html.escape(name)
        cells.append(
            f'<th data-col-idx="{idx}" aria-sort="none" onclick="sortTable({idx})" '
            f'title="Click to sort">{escaped}'
            f'<span class="sort-icon" aria-hidden="true">↕</span></th>'
        )
    return "".join(cells)


def _render_view_html(
    *,
    title: str,
    subtitle: str,
    nav: str,
    headers: str,
    tbody_rows_html: str,
    row_count: int,
) -> str:
    """Render the complete interactive Data Explorer HTML document."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html.escape(title)} — Northwind Data Explorer</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }}
  header {{ background: #0f172a; color: #fff; padding: 18px 28px; }}
  header h1 {{ margin: 0 0 4px; font-size: 20px; }}
  header p {{ margin: 0; color: #cbd5e1; font-size: 13px; }}
  nav.tabs {{ display: flex; flex-wrap: wrap; gap: 8px; padding: 12px 28px; background: #fff; border-bottom: 1px solid #e2e8f0; }}
  .tab {{ text-decoration: none; font-size: 13px; padding: 6px 12px; border-radius: 999px; background: #f1f5f9; color: #334155; }}
  .tab.active {{ background: #2563eb; color: #fff; font-weight: 600; }}
  .tab .count {{ opacity: .8; font-size: 11px; margin-left: 4px; }}
  .toolbar {{ padding: 14px 28px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }}
  .toolbar input {{ width: 340px; padding: 8px 12px; border: 1px solid #cbd5e1; border-radius: 6px; font-size: 13px; }}
  .reset-sort-btn {{ padding: 7px 12px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; color: #334155; font-size: 12px; font-weight: 500; cursor: pointer; display: none; }}
  .reset-sort-btn.visible {{ display: inline-flex; align-items: center; gap: 4px; }}
  .reset-sort-btn:hover {{ background: #f1f5f9; border-color: #94a3b8; }}
  .table-wrap {{ padding: 0 28px 36px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e2e8f0; font-size: 13px; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 600; position: sticky; top: 0; cursor: pointer; user-select: none; white-space: nowrap; transition: background .12s; }}
  th:hover {{ background: #e2e8f0; }}
  th.sort-asc, th.sort-desc {{ background: #dbeafe; color: #1d4ed8; }}
  .sort-icon {{ margin-left: 5px; font-size: 11px; opacity: .55; }}
  th.sort-asc .sort-icon, th.sort-desc .sort-icon {{ opacity: 1; }}
  tr:hover {{ background: #f8fafc; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; color: #fff; font-size: 11px; font-weight: 600; white-space: nowrap; }}
  .muted {{ color: #94a3b8; }}
  .full-text {{ margin-top: 6px; white-space: pre-wrap; color: #334155; max-width: 520px; }}
  summary {{ cursor: pointer; color: #1e293b; }}
</style>
</head>
<body>
<header>
  <h1>{html.escape(title)}</h1>
  <p>{html.escape(subtitle)} · {row_count} rows</p>
</header>
<nav class="tabs">{nav}</nav>
<div class="toolbar">
  <input id="searchBox" type="search" placeholder="Filter rows by keyword, ID, label, or trace..." oninput="filterRows()" />
  <span id="visibleCount" style="font-size:13px;color:#475569;">Showing {row_count} of {row_count}</span>
  <button id="resetSortBtn" class="reset-sort-btn" type="button" onclick="resetSort()">Reset sort</button>
</div>
<div class="table-wrap">
  <table id="dataTable">
    <thead><tr>{headers}</tr></thead>
    <tbody>{tbody_rows_html}</tbody>
  </table>
</div>
<script>
const sortState = {{ col: -1, dir: 0 }};
const _MISSING_VALUES = new Set(['', '—', '-', 'n/a', 'not_applicable', 'none', 'null']);
const _NUM_RE = /^[+\\-$]?\\d[\\d,]*(?:\\.\\d+)?(?:%|pp|ms|s)?$/i;

function _ensureOrigOrder() {{
  const tbody = document.querySelector('#dataTable tbody');
  const rows = Array.from(tbody.querySelectorAll('tr'));
  rows.forEach((row, idx) => {{
    if (row.dataset.origIdx === undefined) {{
      row.dataset.origIdx = String(idx);
    }}
  }});
  return {{ tbody, rows }};
}}

function _cellSortValue(cell) {{
  if (!cell) return '';
  const badge = cell.querySelector('.badge');
  if (badge) return badge.textContent.trim();
  const summary = cell.querySelector('summary');
  if (summary) return summary.textContent.trim();
  return cell.textContent.trim();
}}

function _parseNumber(text) {{
  const normalized = text.replace(/[$,+]/g, '').replace(/(pp|ms|s|%)$/i, '').trim();
  return parseFloat(normalized);
}}

function _compareCells(aVal, bVal, dir) {{
  const aLow = aVal.toLowerCase();
  const bLow = bVal.toLowerCase();
  const aMissing = _MISSING_VALUES.has(aLow);
  const bMissing = _MISSING_VALUES.has(bLow);
  if (aMissing && bMissing) return 0;
  if (aMissing) return 1;
  if (bMissing) return -1;

  if (_NUM_RE.test(aVal) && _NUM_RE.test(bVal)) {{
    const aNum = _parseNumber(aVal);
    const bNum = _parseNumber(bVal);
    if (!Number.isNaN(aNum) && !Number.isNaN(bNum) && aNum !== bNum) {{
      return (aNum - bNum) * dir;
    }}
  }}
  return aVal.localeCompare(bVal, undefined, {{ numeric: true, sensitivity: 'base' }}) * dir;
}}

function _updateHeaderUI() {{
  const headers = document.querySelectorAll('#dataTable thead th');
  headers.forEach((th, idx) => {{
    th.classList.remove('sort-asc', 'sort-desc');
    const icon = th.querySelector('.sort-icon');
    if (sortState.dir === 0 || idx !== sortState.col) {{
      th.setAttribute('aria-sort', 'none');
      if (icon) icon.textContent = '↕';
    }} else if (sortState.dir === 1) {{
      th.classList.add('sort-asc');
      th.setAttribute('aria-sort', 'ascending');
      if (icon) icon.textContent = '▲';
    }} else {{
      th.classList.add('sort-desc');
      th.setAttribute('aria-sort', 'descending');
      if (icon) icon.textContent = '▼';
    }}
  }});
  const resetBtn = document.getElementById('resetSortBtn');
  if (resetBtn) {{
    resetBtn.classList.toggle('visible', sortState.dir !== 0);
  }}
}}

function sortTable(colIdx) {{
  const {{ tbody, rows }} = _ensureOrigOrder();
  if (sortState.col === colIdx) {{
    sortState.dir = sortState.dir === 1 ? -1 : sortState.dir === -1 ? 0 : 1;
    if (sortState.dir === 0) sortState.col = -1;
  }} else {{
    sortState.col = colIdx;
    sortState.dir = 1;
  }}

  rows.sort((rowA, rowB) => {{
    const origDelta = Number(rowA.dataset.origIdx) - Number(rowB.dataset.origIdx);
    if (sortState.dir === 0) return origDelta;
    const aVal = _cellSortValue(rowA.children[colIdx]);
    const bVal = _cellSortValue(rowB.children[colIdx]);
    const cmp = _compareCells(aVal, bVal, sortState.dir);
    return cmp !== 0 ? cmp : origDelta;
  }});

  rows.forEach(r => tbody.appendChild(r));
  _updateHeaderUI();
}}

function resetSort() {{
  sortState.col = -1;
  sortState.dir = 0;
  const {{ tbody, rows }} = _ensureOrigOrder();
  rows.sort((a, b) => Number(a.dataset.origIdx) - Number(b.dataset.origIdx));
  rows.forEach(r => tbody.appendChild(r));
  _updateHeaderUI();
}}

function filterRows() {{
  const q = document.getElementById('searchBox').value.toLowerCase();
  const rows = document.querySelectorAll('#dataTable tbody tr');
  let visible = 0;
  rows.forEach(r => {{
    const show = r.innerText.toLowerCase().includes(q);
    r.style.display = show ? '' : 'none';
    if (show) visible++;
  }});
  document.getElementById('visibleCount').textContent = `Showing ${{visible}} of ${{rows.length}}`;
}}

_ensureOrigOrder();
</script>
</body>
</html>"""


def save_view(
    df: pd.DataFrame,
    *,
    title: str,
    subtitle: str = "",
    name: str,
    export_dir: Path | None = None,
) -> Path:
    """Render a DataFrame to an interactive HTML view and update the Data Explorer hub."""
    out_dir = export_dir or DEFAULT_EXPORT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _slugify(name)
    file_name = f"{slug}.html"
    entries = _update_manifest(out_dir, slug, file_name, title, subtitle, len(df))
    _render_index_page(out_dir, entries)

    headers = _build_header_cells([str(c) for c in df.columns])
    rows_html = []
    for _, row in df.iterrows():
        cells = "".join(f"<td>{_format_cell(str(c), row[c])}</td>" for c in df.columns)
        rows_html.append(f"<tr>{cells}</tr>")

    nav = _build_nav_tabs(entries, slug)
    page = _render_view_html(
        title=title,
        subtitle=subtitle,
        nav=nav,
        headers=headers,
        tbody_rows_html="".join(rows_html),
        row_count=len(df),
    )
    out_path = out_dir / file_name
    out_path.write_text(page, encoding="utf-8")
    return out_path


def upgrade_exported_views(export_dir: Path | None = None) -> list[Path]:
    """Upgrade existing manifest-listed Data Explorer HTML views in-place with column sorting."""
    out_dir = export_dir or DEFAULT_EXPORT_DIR
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.exists():
        return []
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    _render_index_page(out_dir, entries)

    upgraded: list[Path] = []
    for entry in entries:
        target = out_dir / entry["file"]
        if not target.exists():
            continue
        raw = target.read_text(encoding="utf-8")
        thead_match = re.search(r"<thead>\s*<tr>(.*?)</tr>\s*</thead>", raw, flags=re.DOTALL)
        tbody_match = re.search(r"<tbody>(.*?)</tbody>", raw, flags=re.DOTALL)
        if not thead_match or not tbody_match:
            raise ValueError(f"Unexpected HTML table structure in {target}")

        raw_ths = re.findall(r"<th[^>]*>(.*?)</th>", thead_match.group(1), flags=re.DOTALL)
        col_names = []
        for th_inner in raw_ths:
            cleaned = re.sub(r'<span class="sort-icon"[^>]*>.*?</span>', "", th_inner, flags=re.DOTALL)
            cleaned = re.sub(r"<[^>]+>", "", cleaned)
            col_names.append(html.unescape(cleaned).strip())

        tbody_rows_html = tbody_match.group(1)
        row_count = len(re.findall(r"<tr[\s>]", tbody_rows_html))
        nav = _build_nav_tabs(entries, entry["slug"])
        page = _render_view_html(
            title=entry["title"],
            subtitle=entry.get("subtitle", ""),
            nav=nav,
            headers=_build_header_cells(col_names),
            tbody_rows_html=tbody_rows_html,
            row_count=row_count,
        )
        target.write_text(page, encoding="utf-8")
        upgraded.append(target)
    return upgraded
