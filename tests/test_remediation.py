"""Unit tests verifying P0 remediation fixes (key slot #6, FQ-039, forbid check, inventory granularity, _pick_mode)."""

import sqlite3
from pathlib import Path

from northwind_eval import db as nw_db
from northwind_eval.config import AppSettings
from northwind_eval.evaluators import _query_matching_products, catalog_constraint_verifier, tool_selection


def test_sixth_api_key_slot_loading(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(f"GEMINI_API_KEY{'' if i == 1 else f'_{i}'}=test-key-{i}" for i in range(1, 7)),
        encoding="utf-8",
    )
    settings = AppSettings(_env_file=str(env_file))
    slots = [s for s, _ in settings.available_api_keys()]
    assert slots == [1, 2, 3, 4, 5, 6]


def test_fq039_excludes_shoes_with_coated_fabric():
    with nw_db.isolated_db_session(care_patched=False) as conn:
        spec = {
            "mode": "exhaustive",
            "include_keywords_any": ["jacket", "coat"],
            "exclude_keywords": ["pullover", "hoodie", "vest"],
            "exclude_categories": ["shoes"],
        }
        matched = _query_matching_products(conn, spec)
        ids = {p["id"] for p in matched}
        assert "SHO-007" not in ids
        assert "OUT-001" in ids
        assert "OUT-002" in ids


def test_forbid_non_matching_products_behavior():
    case = {
        "case_id": "TEST-FORBID",
        "catalog_spec": {
            "mode": "exhaustive",
            "exact_price": 68.0,
            "forbid_non_matching_products": True,
        },
    }
    good = {
        "response": (
            "Matching $68 items: Fleece Pullover, Oxford Shirt, Trail Hiking Pants, and Cashmere Scarf.\n"
            "Denim Jacket ($98) is excluded because its price exceeds $68."
        )
    }
    bad = {
        "response": "Matching items include Fleece Pullover, Oxford Shirt, Trail Hiking Pants, Cashmere Scarf, and Chino Pants."
    }
    assert catalog_constraint_verifier(good, case).label == "pass"
    res_bad = catalog_constraint_verifier(bad, case)
    assert res_bad.label == "fail"
    assert "Chino Pants" in res_bad.explanation


def test_tool_selection_unified_evidence_granularity():
    item_case = {
        "case_id": "FQ-014",
        "expected_tools": ["check_inventory"],
        "inventory_granularity": "item_level",
    }
    v1_run = {
        "tools_called": ["search_catalog"],
        "trajectory": [{"tool": "search_catalog", "result": {"products": [{"id": "ACC-001", "name": "Canvas Backpack"}]}}],
    }
    v4_run = {
        "tools_called": ["search_catalog"],
        "trajectory": [{"tool": "search_catalog", "result": {"products": [{"id": "ACC-001", "name": "Canvas Backpack", "total_units": 12, "available": True}]}}],
    }
    assert tool_selection(v1_run, item_case).label == "fail"
    v4_res = tool_selection(v4_run, item_case)
    assert v4_res.label == "pass"
    assert "total_units" in v4_res.explanation

    # Size-level case MUST still require check_inventory on BOTH v1 and v4
    size_case = {"case_id": "RP-008", "expected_tools": ["check_inventory"]}
    assert tool_selection(v1_run, size_case).label == "fail"
    assert tool_selection(v4_run, size_case).label == "fail"


def test_pick_mode_never_silently_degrades_policy_judge():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_stage5_mod", Path(__file__).resolve().parents[1] / "scripts" / "run_stage5.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    pol_mode, pol_warn = mod._pick_mode(0.295, 0.5449, 0.7897)
    assert pol_mode == "hybrid_cascade"
    assert pol_warn is True

    grd_mode, grd_warn = mod._pick_mode(0.6573, 0.295, 0.1233)
    assert grd_mode == "decision1_only"
    assert grd_warn is False
