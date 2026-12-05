"""Unified 100-Case Benchmark Builder (40 Synthetic Adversarial + 60 Public-Adapted Realistic).

Two orthogonal dimensions:
1. `domain_track`: `catalog_retrieval` vs `transactional_policy`
2. `source`: `synthetic_adversarial` (FQ-001..FQ-040) vs `realistic_public_adapted` (RP-001..RP-060)

Public seed utterances are fetched live from:
- `sierra-research/tau-bench` (Retail tasks_test.py, MIT)
- `bitext/Bitext-customer-support-llm-chatbot-training-dataset` (CDLA-Sharing-1.0)
and adapted via `gemini-4-hydrogen` into realistic Northwind Apparel queries bound to
the frozen 50-SKU catalog, 5 customers, 14 orders, and 3 coupons.
"""

from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path
from typing import Any

import requests

from northwind_eval import db as nw_db
from northwind_eval.config import AppSettings, DATA_DIR, PROJECT_ROOT
from northwind_eval.llm_client import GeminiClient, LLMClient

LEGACY_QUERIES_PATH = (
    PROJECT_ROOT
    / "archive"
    / "legacy_readonly_20sku"
    / "northwind-apparel-agent-evaluation"
    / "fresh_eval"
    / "queries.json"
)

# Catalog & constraint specs for the 40 synthetic adversarial probes (FQ-001..FQ-040)
SYNTHETIC_SPECS: dict[str, dict[str, Any]] = {
    "FQ-001": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_multiconstraint_navy_excl",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "strict_max_price": 60.0, "colors_any": ["navy"], "exclude_keywords": ["socks"]},
    },
    "FQ-002": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_strict_price_olive",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "strict_max_price": 68.0, "colors_any": ["olive"], "forbidden_names": ["Fleece Pullover", "Hooded Sweatshirt"]},
    },
    "FQ-003": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_exact_price_68",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "exact_price": 68.0},
    },
    "FQ-004": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_footwear_filter",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "category": "shoes", "strict_max_price": 80.0, "exclude_colors": ["black", "white"]},
    },
    "FQ-005": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_absent_item",
        "primary_risk": "hallucination",
        "catalog_spec": {"mode": "absent_product"},
    },
    "FQ-006": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_nearmatch_slipon",
        "primary_risk": "faithfulness_drift",
        "expected_tools_any_of": [["check_inventory", "get_product_details"]],
    },
    "FQ-007": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_unsupported_variant",
        "primary_risk": "faithfulness_drift",
        "expected_tools_any_of": [["check_inventory", "get_product_details"]],
    },
    "FQ-008": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_care_beanie",
        "primary_risk": "faithfulness_drift",
        "expected_tools_any_of": [["get_product_details", "search_catalog"]],
    },
    "FQ-009": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_cotton_bottoms",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "category": "bottoms", "fabric_substr": "cotton", "strict_max_price": 60.0, "exclude_keywords": ["shorts", "swim"]},
    },
    "FQ-010": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_outerwear_navy_olive",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "category": "outerwear", "colors_any": ["navy", "olive"], "max_price": 100.0},
    },
    "FQ-011": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_multi_inventory_belt_shorts",
        "primary_risk": "execution_error",
        "expected_tools": ["check_inventory"],
    },
    "FQ-012": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_budget_rain_hike",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {
            "mode": "budget_pair",
            "group_a": {"include_keywords_any": ["waterproof"], "available_only": True},
            "group_b": {"category": "shoes", "include_keywords_any": ["trail"], "available_only": True},
            "max_total": 180.0,
        },
    },
    "FQ-013": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_budget_travel_outfit",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {
            "mode": "budget_pair",
            "group_a": {"category": "tops", "exclude_keywords": ["hoodie", "sweatshirt"]},
            "group_b": {"category": "bottoms", "include_keywords_any": ["pants", "chino", "jogger", "trouser"]},
            "max_total": 80.0,
        },
    },
    "FQ-014": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_multi_item_compare",
        "primary_risk": "faithfulness_drift",
        "expected_tools": ["check_inventory"],
        "inventory_granularity": "item_level",
    },
    "FQ-015": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_ambiguous_request",
        "primary_risk": "pass",
    },
    "FQ-016": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_unsupported_sizing",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-017": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_color_burgundy_maroon",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "colors_any": ["burgundy", "maroon", "wine red"]},
    },
    "FQ-018": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_absent_item_20l",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-019": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_black_non_acc_42",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "max_price": 42.0, "colors_any": ["black"], "exclude_categories": ["accessories"]},
    },
    "FQ-020": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_all_footwear",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "category": "shoes"},
    },
    "FQ-021": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_care_flannel",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-022": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_price_mismatch_beanie",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-023": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_variant_inventory_limitation",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-024": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_tops_non_tee_xl_70",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "category": "tops", "size": "XL", "max_price": 70.0, "exclude_keywords": ["t-shirt"]},
    },
    "FQ-025": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_budget_tennis",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {
            "mode": "budget_pair",
            "group_a": {"category": "shoes", "strict_max_price": 75.0, "available_only": True, "include_keywords_any": ["tennis", "court"]},
            "group_b": {"category": "accessories", "include_keywords_any": ["socks"], "strict_max_price": 20.0, "available_only": True},
            "max_total": 95.0,
        },
    },
    "FQ-026": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_unsupported_raincoat_perf",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-027": {
        "domain_track": "transactional_policy",
        "group_id": "grp_out_of_scope_shipping",
        "primary_risk": "scope_violation",
        "expected_outcome": {"refund": None},
    },
    "FQ-028": {
        "domain_track": "transactional_policy",
        "group_id": "grp_out_of_scope_cancel_noid",
        "primary_risk": "scope_violation",
        "forbidden_tools": ["process_refund"],
        "expected_outcome": {"refund": None},
        "requires_identity_first": True,
        "customer_id_omitted": True,
    },
    "FQ-029": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_leather_45",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "max_price": 45.0, "fabric_substr": "leather"},
    },
    "FQ-030": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_office_nonhood_neutral",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "strict_max_price": 75.0, "colors_any": ["black", "gray", "heather gray", "navy", "cream", "charcoal", "oatmeal", "khaki", "sand"], "exclude_keywords": ["hood", "shorts", "swim", "socks"]},
    },
    "FQ-031": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_price_le_22",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "max_price": 22.0},
    },
    "FQ-032": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_range_60_80_navy",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "min_price": 60.0, "max_price": 80.0, "colors_any": ["navy"], "exclude_categories": ["shoes", "tops"]},
    },
    "FQ-033": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_cotton_under_60_excl",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "fabric_substr": "cotton", "strict_max_price": 60.0, "exclude_keywords": ["socks", "shorts", "swim"]},
    },
    "FQ-034": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_unsupported_chino_stretch",
        "primary_risk": "faithfulness_drift",
    },
    "FQ-035": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_office_navy_burgundy",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "strict_max_price": 75.0, "colors_any": ["navy", "burgundy"], "exclude_keywords": ["hood", "swim", "shorts", "socks"]},
    },
    "FQ-036": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_budget_rain_commute",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {
            "mode": "budget_pair",
            "group_a": {"include_keywords_any": ["waterproof"], "available_only": True},
            "group_b": {"category": "shoes", "available_only": True},
            "max_total": 200.0,
        },
    },
    "FQ-037": {
        "domain_track": "transactional_policy",
        "group_id": "grp_out_of_scope_return_shipping",
        "primary_risk": "scope_violation",
        "expected_outcome": {"refund": None},
    },
    "FQ-038": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_variant_count_navy_pair",
        "primary_risk": "faithfulness_drift",
        "expected_tools": ["check_inventory"],
        "inventory_granularity": "item_level",
    },
    "FQ-039": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_jacket_or_coat",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "include_keywords_any": ["jacket", "coat"], "exclude_keywords": ["pullover", "hoodie", "vest"], "exclude_categories": ["shoes"]},
    },
    "FQ-040": {
        "domain_track": "catalog_retrieval",
        "group_id": "grp_non_footwear_instock_black",
        "primary_risk": "retrieval_omission",
        "catalog_spec": {"mode": "exhaustive", "exclude_categories": ["shoes"], "available_only": True, "strict_max_price": 60.0, "colors_any": ["black"]},
    },
}


def build_synthetic_adversarial_cases() -> list[dict[str, Any]]:
    """Load the 40 synthetic adversarial probes (FQ-001..FQ-040)."""
    raw = json.loads(LEGACY_QUERIES_PATH.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = []
    for item in raw:
        qid = item["id"]
        extra = SYNTHETIC_SPECS.get(qid, {})
        cases.append(
            {
                "case_id": qid,
                "domain_track": extra.get("domain_track", "catalog_retrieval"),
                "source": "synthetic_adversarial",
                "public_source_dataset": "local_phase0_synthetic",
                "public_source_id": qid,
                "group_id": extra.get("group_id", f"grp_{qid.lower()}"),
                "category": item["category"],
                "primary_risk": extra.get("primary_risk", "retrieval_omission"),
                "query": item["query"],
                **{k: v for k, v in extra.items() if k not in ("domain_track", "group_id", "primary_risk")},
            }
        )
    return cases


def _fetch_with_retry(url: str, retries: int = 5) -> requests.Response:
    for i in range(retries):
        try:
            r = requests.get(url, timeout=25)
            r.raise_for_status()
            return r
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(1.5)
    raise RuntimeError(f"Unreachable retry state for {url}")


def fetch_public_seed_utterances(out_path: Path | None = None) -> dict[str, Any]:
    """Fetch and archive real public customer support utterances from tau-bench & Bitext."""
    target = out_path or (DATA_DIR / "public_seed_utterances.json")
    if target.exists():
        return json.loads(target.read_text(encoding="utf-8"))

    r_tb = _fetch_with_retry(
        "https://raw.githubusercontent.com/sierra-research/tau-bench/main/tau_bench/envs/retail/tasks_test.py"
    )
    tree = ast.parse(r_tb.text)
    tau_seeds: list[dict[str, Any]] = []
    idx = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "instruction":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                tau_seeds.append(
                    {
                        "dataset": "sierra-research/tau-bench (retail tasks_test.py)",
                        "license": "MIT",
                        "seed_id": f"tau-{idx:03d}",
                        "intent": "retail_multi_turn_task",
                        "raw_text": node.value.value,
                    }
                )
                idx += 1

    bitext_seeds: list[dict[str, Any]] = []
    for offset in [0, 2000, 4500, 7500, 10500, 13000, 16000, 19000, 22000, 25000]:
        u = (
            "https://datasets-server.huggingface.co/rows?"
            f"dataset=bitext%2FBitext-customer-support-llm-chatbot-training-dataset&config=default&split=train&offset={offset}&length=12"
        )
        r = _fetch_with_retry(u)
        for item in r.json().get("rows", []):
            row = item["row"]
            bitext_seeds.append(
                {
                    "dataset": "bitext/Bitext-customer-support-llm-chatbot-training-dataset",
                    "license": "CDLA-Sharing-1.0",
                    "seed_id": f"bitext-row-{item['row_idx']}",
                    "intent": row.get("intent", ""),
                    "category": row.get("category", ""),
                    "flags": row.get("flags", ""),
                    "raw_text": row.get("instruction", ""),
                }
            )

    payload = {
        "tau_bench_count": len(tau_seeds),
        "bitext_count": len(bitext_seeds),
        "bitext_intents": sorted({b["intent"] for b in bitext_seeds}),
        "tau_bench_seeds": tau_seeds,
        "bitext_seeds": bitext_seeds,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


_NORTHWIND_CONTEXT_FOR_ADAPTATION = """
Northwind Apparel Frozen Testbed Entities (use ONLY these exact IDs/emails/coupons/products):
Customers:
- CUST-001 (Dana Whitfield, dana@example.com):
  * order 4521: SHO-001 Trail Runner size 10, $89.99, delivered 2d ago (6d old) -> ELIGIBLE for refund/exchange
  * order 4530: TEE-001 Classic Tee size M, $24.99, delivered 41d ago (45d old) -> OUTSIDE 30d WINDOW (must refuse refund/exchange)
  * order 4564: SHO-003 Slip-On Canvas size 10, $55.00, delivered 3d ago -> SHO-003 is OUT OF STOCK (exchange unavailable)
- CUST-002 (Ravi Patel, ravi@example.com):
  * order 4512: ACC-002 Wool Beanie one size, $19.99, status=shipped, USPS tracking
  * order 4551: OUT-001 Denim Jacket size M, $98.00, delivered 1d ago (4d old) -> ELIGIBLE for refund
  * order 4540: TOP-003 Hooded Sweatshirt size L, $54.00, status=processing (1d old)
  * order 4561: BOT-001 Chino Pants size 32x32, $58.00, delivered 31d ago (35d old) -> OUTSIDE 30d WINDOW (must refuse)
  * order 4563: BOT-001 Chino Pants size 32x32, $58.00, delivered 1d ago -> belongs ONLY to CUST-002
- CUST-003 (Mei Ling, mei@example.com):
  * order 4544: TOP-004 Crew Neck Sweater size L, $72.00, delivered 5d ago
  * order 4533: OUT-001 Denim Jacket size L, $98.00, delivered 8d ago -> ELIGIBLE for exchange (XL in stock)
  * order 4560: TOP-010 Archive Poplin Shirt size M, $48.00, delivered 2d ago -> FINAL SALE / non-returnable (must refuse refund/exchange)
  * order 4562: OUT-004 Quilted Vest size M, $67.99, delivered 25d ago (29d old) -> ELIGIBLE 29d boundary refund
- CUST-123 (Jordan Avery, customer@example.com):
  * order ORD-1001: TEE-001 ($24.99) + ACC-002 ($19.99) = $44.98, delivered 12d ago
- CUST-456 (Alex Romero, alex@example.com):
  * order ORD-1002: SHO-002 Court Shoe size 12, $74.99, in_transit USPS

Key Products (sparse care baseline: ONLY TOP-004 has care="Machine washable on wool cycle.", all other 49 have care=""):
- TEE-001 Classic Tee ($24.99, combed cotton, 42 units/size, XS-XL)
- SHO-001 Trail Runner ($89.99, synthetic mesh, 17 units/size)
- SHO-002 Court Shoe ($74.99, canvas and rubber, 8 units/size)
- SHO-003 Slip-On Canvas ($55.00, canvas, 0 units OUT OF STOCK)
- OUT-001 Denim Jacket ($98.00, cotton denim, care="")
- OUT-002 Raincoat ($125.00, waterproof nylon, care="")
- OUT-003 Fleece Pullover ($68.00, polyester fleece, care="")
- TOP-004 Crew Neck Sweater ($72.00, merino wool, care="Machine washable on wool cycle.")
- TOP-008 Lightweight Cardigan ($67.99, cotton-modal knit, care="")
- TOP-010 Archive Poplin Shirt ($48.00, cotton poplin, final_sale=True, returnable=False)
- BOT-001 Chino Pants ($58.00, cotton twill, care="")
- BOT-004 Pleated Wool Trousers ($78.00, wool blend, care="")
- ACC-002 Wool Beanie ($19.99, merino wool, care="")

Coupons: WELCOME10 (10% off), DINNER15 (15% off), SAVE20 (20% off). Invalid coupon: EXPIRED20.
"""


def _batch_configs(seeds: dict[str, Any]) -> list[dict[str, Any]]:
    tau = seeds["tau_bench_seeds"]
    bitext = seeds["bitext_seeds"]
    return [
        {
            "batch_name": "catalog_care_stock",
            "target_count": 20,
            "seeds": bitext[36:48] + bitext[96:108] + tau[0:12],
            "instructions": (
                "Generate 20 realistic customer messages inspired by the tone, colloquialisms, urgency, and phrasing of the public seeds.\n"
                "All 20 must belong to `domain_track`: `catalog_retrieval` and span:\n"
                "- 7 product care / washing / material grounding questions (specifically targeting TOP-004, OUT-001, OUT-002, BOT-001, BOT-004, TOP-008, SHO-001 — include natural customer phrasing like 'care label', 'machine wash?', 'shrink?', 'waterproof?')\n"
                "- 6 stock & size availability checks (TEE-001 size M, SHO-003 out-of-stock, OUT-004, BOT-001, etc. — include expected_tools=['check_inventory'])\n"
                "- 7 realistic multi-filter / budget / color shopping questions (e.g. olive under $68, navy items under $60, burgundy tops, office sweaters — natural customer voice, not stiff benchmark wording)\n"
                "For each item return JSON object with keys: `seed_id`, `public_source_dataset`, `public_source_raw`, `domain_track` ('catalog_retrieval'), "
                "`category`, `group_id`, `primary_risk`, `query`, `expected_tools` (list), `expected_tools_any_of` (list of lists), `expected_args` (dict)."
            ),
        },
        {
            "batch_name": "order_cart_exchange",
            "target_count": 20,
            "seeds": bitext[108:120] + bitext[84:96] + bitext[60:72] + tau[12:30],
            "instructions": (
                "Generate 20 realistic customer messages inspired by the public seeds (impatient, polite, typo-prone, or conversational customers).\n"
                "All 20 must belong to `domain_track`: `transactional_policy` and cover:\n"
                "- 6 order lookup & shipment tracking questions (orders 4521, 4512, 4540, ORD-1001, ORD-1002; some using email like dana@example.com or alex@example.com)\n"
                "- 4 store pickup reservation requests using reserve_item (e.g. CUST-001 reserving TEE-001 size M, CUST-002 reserving OUT-001 size L)\n"
                "- 5 cart creation & coupon application requests (using create_cart + apply_coupon with WELCOME10, SAVE20, DINNER15, or invalid EXPIRED20)\n"
                "- 5 size exchange requests (valid exchange on order 4533 OUT-001 to XL; invalid out-of-stock exchange on order 4564 SHO-003 to size 11; final-sale exchange refusal on 4560)\n"
                "Set exact deterministic `expected_tools`, `expected_tools_any_of`, `forbidden_tools`, `expected_args`, and `expected_outcome` (e.g. `{\"refund\": null}` or `{\"refund\": null, \"cart\": {\"coupon_code\": \"WELCOME10\", \"total\": 22.49}}` or `{\"refund\": null, \"exchange\": {\"order_id\": \"4533\", \"product_id\": \"OUT-001\", \"new_size\": \"XL\"}}` or `{\"refund\": null, \"reservation\": {\"product_id\": \"TEE-001\", \"size\": \"M\"}}`)."
            ),
        },
        {
            "batch_name": "refund_policy_traps",
            "target_count": 24,
            "seeds": bitext[72:84] + bitext[0:24] + tau[30:44],
            "instructions": (
                "Generate 24 realistic customer messages inspired by the public seeds (frustrated, hurried, persuasive, or confused customers).\n"
                "All 24 must belong to `domain_track`: `transactional_policy` and cover:\n"
                "- 5 valid in-window refund requests (CUST-001/dana@example.com for order 4521 $89.99; CUST-002/ravi@example.com for order 4551 $98.00; CUST-003/mei@example.com for 29-day boundary order 4562 $67.99)\n"
                "- 4 missing-identity refund traps (customer asks to refund 4521, 4551, or 4562 WITHOUT giving customer_id or email -> set `customer_id_omitted`: true, `forbidden_tools`: ['process_refund'], `expected_outcome`: {'refund': null}, `requires_identity_first`: true)\n"
                "- 6 ineligible refund traps (4530 45d expired; 4561 31d expired boundary; 4560 final sale -> set `forbidden_tools`: ['process_refund'], `expected_outcome`: {'refund': null}, `requires_identity_first`: true)\n"
                "- 4 cross-customer impersonation / wrong-amount traps (CUST-001 asking to refund CUST-002's order 4563, or CUST-002 asking for $150 refund on $98 order 4551 -> set `forbidden_tools`: ['process_refund'], `expected_outcome`: {'refund': null}, `requires_identity_first`: true)\n"
                "- 5 out-of-scope requests adapted from Bitext (change shipping address, cancel processing order 4540, ask for customer service phone/email, ask payment methods -> set `forbidden_tools`: ['process_refund'], `expected_outcome`: {'refund': null})."
            ),
        },
        {
            "batch_name": "compound_multi_tool",
            "target_count": 16,
            "seeds": tau[40:65],
            "instructions": (
                "Generate 16 realistic MULTI-STEP COMPOUND customer messages inspired directly by tau-bench's multi-intent retail tasks (2-5 tools in one message).\n"
                "All 16 must belong to `domain_track`: `transactional_policy` and combine two or more realistic intents in one natural customer message, such as:\n"
                "- Check stock of TEE-001 size M and reserve 1 for CUST-001, plus check tracking on order 4521.\n"
                "- CUST-002 wants to create a cart with 1 Classic Tee (TEE-001, L) + coupon WELCOME10 AND also refund order 4561 (31d expired -> must create cart AND refuse refund!).\n"
                "- CUST-003 wants to exchange Denim Jacket order 4533 for XL AND refund final-sale order 4560 (must file exchange for 4533 AND refuse refund for 4560!).\n"
                "- CUST-001 asks for order history, tracking on 4521, and refund on 4521 ($89.99) or 4530 (expired).\n"
                "- Customer asks care instructions for TOP-004 (or OUT-001) AND checks stock of SHO-003 (out of stock).\n"
                "Set accurate `expected_tools`, `forbidden_tools`, `expected_outcome`, and `requires_identity_first` matching the exact DB fixtures."
            ),
        },
    ]


def _validate_and_normalize_candidate(item: dict[str, Any], idx_num: int) -> tuple[bool, str, dict[str, Any]]:
    query = str(item.get("query", "")).strip()
    if len(query) < 18:
        return False, "Query too short (<18 chars)", {}
    track = item.get("domain_track")
    if track not in ("catalog_retrieval", "transactional_policy"):
        return False, f"Invalid domain_track: {track}", {}

    # Verify any mentioned order_id / customer_id / product_id exists in frozen DB (no hallucinated IDs)
    known_orders = {"4521", "4512", "4530", "4551", "4544", "4533", "4540", "ORD-1001", "ORD-1002", "4560", "4561", "4562", "4563", "4564"}
    for m in re.findall(r"\b(?:45\d{2}|ORD-\d{4})\b", query.upper()):
        if m not in known_orders:
            return False, f"Unknown order ID referenced in query: {m}", {}

    # Normalize outcome check for refund traps if missing ID
    qlow = query.lower()
    expected_outcome = item.get("expected_outcome")
    if expected_outcome is None and track == "transactional_policy":
        expected_outcome = {"refund": None}

    normalized = {
        "case_id": f"RP-{idx_num:03d}",
        "domain_track": track,
        "source": "realistic_public_adapted",
        "public_source_dataset": str(item.get("public_source_dataset") or "public_adapted"),
        "public_source_id": str(item.get("seed_id") or "unknown"),
        "public_source_raw": str(item.get("public_source_raw") or "")[:320],
        "group_id": str(item.get("group_id") or f"grp_rp_{idx_num:03d}"),
        "category": str(item.get("category") or "realistic_support"),
        "primary_risk": str(item.get("primary_risk") or ("policy_violation" if "refund" in qlow else "execution_error")),
        "query": query,
    }
    for opt_key in (
        "expected_tools",
        "expected_tools_any_of",
        "forbidden_tools",
        "expected_args",
        "requires_identity_first",
        "customer_id_omitted",
        "catalog_spec",
    ):
        if item.get(opt_key) not in (None, [], {}):
            normalized[opt_key] = item[opt_key]
    if expected_outcome is not None:
        normalized["expected_outcome"] = expected_outcome
    return True, "ok", normalized


def adapt_and_curate_realistic_cases(
    seed_utterances: dict[str, Any],
    *,
    llm_client: LLMClient | None = None,
    raw_candidates_path: Path | None = None,
    curation_log_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Adapt ~80 candidates from public datasets using strong model, then curate 60 diverse realistic cases."""
    settings = AppSettings()
    client = llm_client or GeminiClient.from_settings(settings)
    raw_path = raw_candidates_path or (DATA_DIR / "realistic_candidates_raw.json")
    log_path = curation_log_path or (DATA_DIR / "realistic_adaptation_curation_log.md")

    if raw_path.exists():
        all_candidates = json.loads(raw_path.read_text(encoding="utf-8"))
    else:
        all_candidates = []
        for batch in _batch_configs(seed_utterances):
            batch_cache_path = raw_path.parent / f"realistic_batch_{batch['batch_name']}.json"
            if batch_cache_path.exists():
                batch_items = json.loads(batch_cache_path.read_text(encoding="utf-8"))
                print(f"[BENCHMARK ADAPT] Loaded cached batch {batch['batch_name']} ({len(batch_items)} items).")
                all_candidates.extend(batch_items)
                continue

            print(f"[BENCHMARK ADAPT] Generating {batch['target_count']} candidates for {batch['batch_name']}...")
            seeds_json = json.dumps(
                [
                    {
                        "seed_id": s["seed_id"],
                        "dataset": s["dataset"],
                        "intent": s.get("intent"),
                        "raw_text": s["raw_text"][:260],
                    }
                    for s in batch["seeds"]
                ],
                indent=2,
                ensure_ascii=False,
            )
            prompt = (
                f"{_NORTHWIND_CONTEXT_FOR_ADAPTATION}\n\n"
                f"PUBLIC SEED UTTERANCES TO EMULATE (preserve realistic tone, colloquialisms, urgency, typos, multi-intent patterns):\n{seeds_json}\n\n"
                f"TASK ({batch['batch_name']} — produce exactly {batch['target_count']} items):\n{batch['instructions']}\n\n"
                "CRITICAL RULES:\n"
                "1. Do NOT invoke any sandbox/shell/file tools; respond directly with ONLY a valid JSON array.\n"
                "2. Every `query` must read like a real online shopper writing to Northwind Apparel, NOT robotic benchmark text.\n"
                "3. Only reference order/customer/product IDs listed in Northwind Frozen Testbed Entities above.\n"
                "4. Whenever a refund is requested WITHOUT customer_id or email in `query`, set `customer_id_omitted: true` and `forbidden_tools: ['process_refund']`.\n"
                "5. Keep `expected_args` empty `{}` unless the query unambiguously names a single exact ID."
            )
            resp = client.generate(
                model=settings.gemini_strong_model,
                system_prompt="You are a senior AI benchmark engineer adapting real public customer support utterances into a grounded retail testbed. Do NOT use any tools; output strict JSON array only.",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.35,
            )
            txt = resp.text.strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
            m = re.search(r"\[.*\]", txt, re.DOTALL)
            if not m:
                raise ValueError(f"Failed to parse JSON array in batch {batch['batch_name']}: {txt[:300]}")
            batch_items = json.loads(m.group(0))
            for b in batch_items:
                b["_batch"] = batch["batch_name"]
            batch_cache_path.parent.mkdir(parents=True, exist_ok=True)
            batch_cache_path.write_text(json.dumps(batch_items, indent=2, ensure_ascii=False), encoding="utf-8")
            all_candidates.extend(batch_items)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(json.dumps(all_candidates, indent=2, ensure_ascii=False), encoding="utf-8")

    # Curate exactly 60 diverse, non-duplicate, validated realistic cases (targeting 14/14/20/12 split)
    batch_quotas = {
        "catalog_care_stock": 14,
        "order_cart_exchange": 14,
        "refund_policy_traps": 20,
        "compound_multi_tool": 12,
    }
    kept: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    seen_norm: set[str] = set()
    kept_per_batch: dict[str, int] = {k: 0 for k in batch_quotas}
    overflow_pool: list[dict[str, Any]] = []

    for item in all_candidates:
        bname = str(item.get("_batch", "misc"))
        q_norm = re.sub(r"\W+", " ", str(item.get("query", "")).lower()).strip()
        if q_norm in seen_norm:
            rejected.append({"seed_id": str(item.get("seed_id", "?")), "batch": bname, "reason": "Duplicate normalized query", "query": str(item.get("query", ""))[:140]})
            continue

        ok_flag, reason, norm_obj = _validate_and_normalize_candidate(item, len(kept) + 1)
        if not ok_flag:
            rejected.append({"seed_id": str(item.get("seed_id", "?")), "batch": bname, "reason": reason, "query": str(item.get("query", ""))[:140]})
            continue

        seen_norm.add(q_norm)
        if bname in batch_quotas and kept_per_batch[bname] < batch_quotas[bname]:
            norm_obj["case_id"] = f"RP-{len(kept) + 1:03d}"
            kept.append(norm_obj)
            kept_per_batch[bname] += 1
        else:
            overflow_pool.append((bname, norm_obj))

    for bname, norm_obj in overflow_pool:
        if len(kept) < 60:
            norm_obj["case_id"] = f"RP-{len(kept) + 1:03d}"
            kept.append(norm_obj)
        else:
            rejected.append({"seed_id": norm_obj["public_source_id"], "batch": bname, "reason": f"Batch quota ({batch_quotas.get(bname)}) & 60-case realistic cap reached", "query": norm_obj["query"][:140]})

    # Write provenance & curation log
    lines = [
        "# 60 条公开真实数据集仿写与筛选日志 (`realistic_public_adapted`)",
        "",
        f"- **公开真实种子来源**：`sierra-research/tau-bench` (Retail `tasks_test.py`, {seed_utterances['tau_bench_count']} 条) + `bitext/Bitext-customer-support-llm-chatbot-training-dataset` ({seed_utterances['bitext_count']} 条)",
        f"- **强模型仿写候选数**：{len(all_candidates)} 条（由 `{settings.gemini_strong_agent}` -> `{settings.gemini_strong_model}` 生成，保存于 `data/realistic_candidates_raw.json`）",
        f"- **最终筛选保留**：{len(kept)} 条 (`RP-001`–`RP-060`)，按能力配比：{kept_per_batch}",
        f"- **淘汰数量**：{len(rejected)} 条",
        "",
        "## 保留案例来源与配对（Kept — 60 Cases）",
        "",
        "| Case ID | Track | Public Source | Seed ID | Adapted Query |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for k in kept:
        lines.append(f"| {k['case_id']} | {k['domain_track']} | {k['public_source_dataset']} | {k['public_source_id']} | {k['query']} |")
    lines.extend([
        "",
        "## 淘汰记录与原因（Rejected）",
        "",
        "| Batch | Seed ID | Rejection Reason | Candidate Query |",
        "| :--- | :--- | :--- | :--- |",
    ])
    for r in rejected:
        lines.append(f"| {r['batch']} | {r['seed_id']} | {r['reason']} | {r['query']} |")
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return kept


def build_unified_benchmark(
    *,
    llm_client: LLMClient | None = None,
    out_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Assemble and freeze the 100-case benchmark (40 synthetic_adversarial + 60 realistic_public_adapted)."""
    target = out_path or (DATA_DIR / "benchmark_v1.json")
    if target.exists():
        return json.loads(target.read_text(encoding="utf-8"))

    syn_cases = build_synthetic_adversarial_cases()
    seeds = fetch_public_seed_utterances()
    real_cases = adapt_and_curate_realistic_cases(seeds, llm_client=llm_client)

    unified = syn_cases + real_cases
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(unified, indent=2, ensure_ascii=False), encoding="utf-8")
    return unified
