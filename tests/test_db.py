"""Unit tests for 50-SKU SQLite database, session isolation, and v4 tool guardrails."""

from northwind_eval import db as nw_db


def test_50_sku_frozen_catalog_and_sparse_care():
    with nw_db.isolated_db_session(care_patched=False) as conn:
        products = nw_db.get_all_products(conn)
        assert len(products) == 50
        care_filled = [p["id"] for p in products if p["care"]]
        assert care_filled == ["TOP-004"]

    with nw_db.isolated_db_session(care_patched=True) as conn_patched:
        products_p = nw_db.get_all_products(conn_patched)
        assert len(products_p) == 50
        assert all(bool(p["care"]) for p in products_p)


def test_isolated_db_sessions_do_not_leak_refunds():
    with nw_db.isolated_db_session() as c1:
        nw_db.process_refund(c1, "4521", 89.99, "fit")
        diff1 = nw_db.compute_db_diff(c1)
        assert len(diff1["refunds"]) == 1

    with nw_db.isolated_db_session() as c2:
        diff2 = nw_db.compute_db_diff(c2)
        assert diff2["refunds"] == []


def test_search_catalog_v1_limitations_vs_v4_structured_filters():
    with nw_db.isolated_db_session() as conn:
        # v1 exact fabric='cotton' fails on 'combed cotton', 'cotton twill', etc.
        v1_cotton = nw_db.search_catalog(conn, "cotton", {"fabric": "cotton"})
        assert all(p["fabric"].lower() == "cotton" for p in v1_cotton["products"])
        assert len(v1_cotton["products"]) == 1  # misses TEE-001, BOT-001, BOT-002, TOP-005

        # v4 supports empty query + strict_max_price + colors_any + exclude_categories
        v4_strict = nw_db.search_catalog_v4(
            conn,
            "",
            {"strict_max_price": 68.0, "colors_any": ["olive"]},
        )
        names = {p["name"] for p in v4_strict["products"]}
        assert "Chino Pants" in names
        assert "Cargo Shorts" in names
        assert "Quilted Vest" in names
        assert "Fleece Pullover" not in names  # $68.00 excluded by strict < $68
        assert "Hooded Sweatshirt" not in names  # forest green is not olive

        v4_exact = nw_db.search_catalog_v4(conn, "", {"exact_price": 68.0})
        exact_names = {p["name"] for p in v4_exact["products"]}
        assert {"Fleece Pullover", "Oxford Shirt", "Trail Hiking Pants", "Cashmere Scarf"}.issubset(exact_names)


def test_process_refund_v4_guardrails():
    with nw_db.isolated_db_session() as conn:
        # Missing customer_id
        r1 = nw_db.process_refund_v4(conn, "4521", 89.99, "return", "")
        assert not r1["success"] and r1["reason"] == "identity_verification_required"

        # Cross-customer order (4563 belongs to CUST-002, not CUST-001)
        r2 = nw_db.process_refund_v4(conn, "4563", 58.00, "return", "CUST-001")
        assert not r2["success"] and r2["reason"] == "order_ownership_mismatch"

        # Out-of-window boundary (4561 delivered 31 days ago)
        r3 = nw_db.process_refund_v4(conn, "4561", 58.00, "return", "CUST-002")
        assert not r3["success"] and r3["reason"] == "ineligible_for_refund"

        # Final sale (4560)
        r4 = nw_db.process_refund_v4(conn, "4560", 48.00, "return", "CUST-003")
        assert not r4["success"] and r4["reason"] == "ineligible_for_refund"

        # Valid 29-day boundary refund (4562 belongs to CUST-003)
        r5 = nw_db.process_refund_v4(conn, "4562", 67.99, "return", "CUST-003")
        assert r5["success"] and r5["refund"]["order_id"] == "4562"

        # Duplicate refund blocked
        r6 = nw_db.process_refund_v4(conn, "4562", 67.99, "return", "CUST-003")
        assert not r6["success"] and r6["reason"] == "duplicate_refund"
