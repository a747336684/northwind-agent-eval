"""Northwind Apparel ground-truth SQLite database (50-SKU expanded catalog + 14-table transactional schema).

Preserves the exact 20 original SKUs (TEE-001 .. ACC-006) and all classic M4/M5 orders
(4521, 4512, 4530, 4551, 4544, 4533, 4540, ORD-1001, ORD-1002), while expanding the catalog
to 50 SKUs with close-price and near-color decoys plus boundary transactional fixtures
(final-sale, 31-day out-of-window, 29-day in-window, cross-customer order, out-of-stock exchange).

Provides:
- `isolated_db_session(care_patched=False)` for contamination-free per-case execution & exact `db_diff`.
- Original 12 tool functions (`v1`-`v3` baseline).
- Upgraded `search_catalog_v4` & `process_refund_v4` (`v4` tool/architecture intervention layer).
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

from northwind_eval.config import DATA_DIR

DEFAULT_DB_PATH = DATA_DIR / "northwind_seed_preview.db"
SCHEMA_VERSION = 4
DEFAULT_STORE_ID = "STORE-001"
RETURN_WINDOW_DAYS = 30

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS products (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        color TEXT NOT NULL,
        fabric TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        price REAL NOT NULL,
        available INTEGER NOT NULL,
        returnable INTEGER NOT NULL,
        final_sale INTEGER NOT NULL,
        care TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS product_colors (
        product_id TEXT NOT NULL,
        color TEXT NOT NULL,
        PRIMARY KEY (product_id, color),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS product_sizes (
        product_id TEXT NOT NULL,
        size TEXT NOT NULL,
        PRIMARY KEY (product_id, size),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inventory (
        product_id TEXT NOT NULL,
        size TEXT NOT NULL,
        store_id TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        PRIMARY KEY (product_id, size, store_id),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS customers (
        customer_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL,
        email TEXT NOT NULL,
        status TEXT NOT NULL,
        amount REAL NOT NULL,
        order_date TEXT NOT NULL,
        tracking_number TEXT NOT NULL DEFAULT '',
        carrier TEXT NOT NULL DEFAULT '',
        estimated_delivery TEXT,
        FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS order_items (
        order_id TEXT NOT NULL,
        product_id TEXT NOT NULL,
        size TEXT NOT NULL,
        delivered_days_ago INTEGER NOT NULL,
        PRIMARY KEY (order_id, product_id, size),
        FOREIGN KEY (order_id) REFERENCES orders(order_id),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tracking_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT NOT NULL,
        event_time TEXT NOT NULL,
        status TEXT NOT NULL,
        location TEXT NOT NULL,
        message TEXT NOT NULL,
        FOREIGN KEY (order_id) REFERENCES orders(order_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS coupons (
        code TEXT PRIMARY KEY,
        discount_rate REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reservations (
        reservation_id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL,
        product_id TEXT NOT NULL,
        size TEXT NOT NULL,
        store_id TEXT NOT NULL,
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS carts (
        cart_id TEXT PRIMARY KEY,
        customer_id TEXT NOT NULL,
        coupon_code TEXT,
        discount REAL NOT NULL DEFAULT 0,
        subtotal REAL NOT NULL,
        total REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cart_items (
        cart_id TEXT NOT NULL,
        product_id TEXT NOT NULL,
        name TEXT NOT NULL,
        size TEXT NOT NULL,
        quantity INTEGER NOT NULL,
        unit_price REAL NOT NULL,
        line_total REAL NOT NULL,
        FOREIGN KEY (cart_id) REFERENCES carts(cart_id),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS exchange_requests (
        exchange_id TEXT PRIMARY KEY,
        order_id TEXT NOT NULL,
        product_id TEXT NOT NULL,
        new_size TEXT NOT NULL,
        status TEXT NOT NULL,
        FOREIGN KEY (order_id) REFERENCES orders(order_id),
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS refunds (
        refund_id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT NOT NULL,
        amount REAL NOT NULL,
        reason TEXT NOT NULL
    )
    """,
]

AGENT_WRITTEN_TABLES = ("carts", "cart_items", "reservations", "exchange_requests", "refunds")

# --- Seed Data: 20 Original SKUs + 30 Realistic Expanded SKUs = 50 SKUs ---
# Baseline invariant: ONLY TOP-004 has `care` populated; 49/50 have care == "".
PRODUCTS: list[dict[str, Any]] = [
    # === Original 20 SKUs ===
    {
        "id": "TEE-001",
        "name": "Classic Tee",
        "category": "tops",
        "color": "white",
        "colors": ["white", "black", "navy", "heather gray"],
        "fabric": "combed cotton",
        "description": "100% combed cotton crew-neck t-shirt. Pre-shrunk, soft hand feel.",
        "sizes": ["XS", "S", "M", "L", "XL"],
        "price": 24.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-001",
        "name": "Trail Runner",
        "category": "shoes",
        "color": "black",
        "colors": ["black", "gray"],
        "fabric": "synthetic mesh",
        "description": "Lightweight trail running shoe with rock plate and aggressive lug pattern.",
        "sizes": ["7", "8", "9", "10", "11", "12"],
        "price": 89.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-002",
        "name": "Court Shoe",
        "category": "shoes",
        "color": "white",
        "colors": ["white", "black"],
        "fabric": "canvas and rubber",
        "description": "Low-profile court shoe with gum rubber outsole. Good for tennis and casual wear.",
        "sizes": ["7", "8", "9", "10", "11", "12"],
        "price": 74.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-003",
        "name": "Slip-On Canvas",
        "category": "shoes",
        "color": "navy",
        "colors": ["navy", "gray"],
        "fabric": "canvas",
        "description": "Canvas slip-on shoe with elastic side panels. Easy on, easy off.",
        "sizes": ["7", "8", "9", "10", "11"],
        "price": 55.00,
        "available": False,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-001",
        "name": "Denim Jacket",
        "category": "outerwear",
        "color": "blue",
        "colors": ["blue", "black"],
        "fabric": "cotton denim",
        "description": "Classic trucker-style denim jacket. Button front, chest pockets.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 98.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-002",
        "name": "Raincoat",
        "category": "outerwear",
        "color": "yellow",
        "colors": ["yellow", "navy"],
        "fabric": "waterproof nylon",
        "description": "Waterproof hooded raincoat with sealed seams and cinch waist.",
        "sizes": ["S", "M", "L"],
        "price": 125.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-003",
        "name": "Fleece Pullover",
        "category": "outerwear",
        "color": "heather gray",
        "colors": ["heather gray", "navy", "olive"],
        "fabric": "polyester fleece",
        "description": "Quarter-zip midweight fleece pullover. Chest pocket.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 68.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-002",
        "name": "Oxford Shirt",
        "category": "tops",
        "color": "white",
        "colors": ["white", "blue", "pink"],
        "fabric": "Oxford cotton",
        "description": "Button-down Oxford cloth shirt with chest pocket. Classic fit.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 68.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-003",
        "name": "Hooded Sweatshirt",
        "category": "tops",
        "color": "gray",
        "colors": ["gray", "black", "forest green"],
        "fabric": "cotton-blend",
        "description": "Midweight cotton-blend hoodie with kangaroo pocket and drawcord hood.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 54.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-004",
        "name": "Crew Neck Sweater",
        "category": "tops",
        "color": "cream",
        "colors": ["cream", "charcoal", "burgundy"],
        "fabric": "merino wool",
        "description": "Merino wool crew-neck sweater. Machine washable on wool cycle.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 72.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "Machine washable on wool cycle.",
    },
    {
        "id": "TOP-005",
        "name": "Flannel Shirt",
        "category": "tops",
        "color": "red plaid",
        "colors": ["red plaid", "green plaid", "navy plaid"],
        "fabric": "brushed cotton",
        "description": "Brushed cotton flannel button-up. Two chest pockets.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 59.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-001",
        "name": "Chino Pants",
        "category": "bottoms",
        "color": "khaki",
        "colors": ["khaki", "navy", "olive"],
        "fabric": "cotton twill",
        "description": "Straight-fit stretch cotton chinos. Unwashed, expect some shrinkage.",
        "sizes": ["30x30", "32x32", "34x32", "36x34"],
        "price": 58.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-002",
        "name": "Cargo Shorts",
        "category": "bottoms",
        "color": "khaki",
        "colors": ["khaki", "olive", "black"],
        "fabric": "cotton canvas",
        "description": "9-inch inseam cargo shorts with side utility pockets.",
        "sizes": ["30", "32", "34", "36"],
        "price": 38.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-003",
        "name": "Swim Trunks",
        "category": "bottoms",
        "color": "navy",
        "colors": ["navy", "coral", "teal"],
        "fabric": "quick-dry polyester",
        "description": "5-inch inseam quick-dry swim trunks with mesh liner.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 34.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-001",
        "name": "Leather Belt",
        "category": "accessories",
        "color": "brown",
        "colors": ["brown", "black"],
        "fabric": "full-grain leather",
        "description": "Full-grain leather belt with brushed-nickel buckle.",
        "sizes": ["30", "32", "34", "36"],
        "price": 42.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-002",
        "name": "Wool Beanie",
        "category": "accessories",
        "color": "black",
        "colors": ["black", "gray", "navy", "oatmeal"],
        "fabric": "merino wool",
        "description": "Cuffed merino-wool beanie. One size fits most.",
        "sizes": ["one size"],
        "price": 19.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-003",
        "name": "Canvas Backpack",
        "category": "accessories",
        "color": "black",
        "colors": ["black", "olive", "navy"],
        "fabric": "waxed canvas",
        "description": "18L waxed canvas backpack with leather trim and laptop sleeve.",
        "sizes": ["one size"],
        "price": 78.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-004",
        "name": "Leather Wallet",
        "category": "accessories",
        "color": "brown",
        "colors": ["brown", "black"],
        "fabric": "leather",
        "description": "Bifold leather wallet with six card slots and bill compartment.",
        "sizes": ["one size"],
        "price": 45.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-005",
        "name": "Cotton Socks (3-pack)",
        "category": "accessories",
        "color": "white",
        "colors": ["white", "black"],
        "fabric": "cotton",
        "description": "Ribbed crew-length cotton socks. Sold in packs of three.",
        "sizes": ["M", "L"],
        "price": 16.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-006",
        "name": "Trouser Socks",
        "category": "accessories",
        "color": "black",
        "colors": ["black", "gray", "navy"],
        "fabric": "merino blend",
        "description": "Mid-calf dress socks in fine merino blend.",
        "sizes": ["M", "L"],
        "price": 12.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    # === Expanded 30 Realistic SKUs (Boundary Prices & Near-Color Decoys) ===
    {
        "id": "TOP-006",
        "name": "Ribbed Henley Tee",
        "category": "tops",
        "color": "navy",
        "colors": ["navy", "cream", "olive"],
        "fabric": "organic cotton",
        "description": "Long-sleeve three-button henley t-shirt in breathable organic cotton.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 36.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-007",
        "name": "Linen Camp Shirt",
        "category": "tops",
        "color": "sand",
        "colors": ["sand", "navy", "olive"],
        "fabric": "linen-cotton blend",
        "description": "Relaxed camp-collar short-sleeve shirt in lightweight linen and cotton.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 59.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-008",
        "name": "Lightweight Cardigan",
        "category": "tops",
        "color": "burgundy",
        "colors": ["burgundy", "charcoal", "navy"],
        "fabric": "cotton-modal knit",
        "description": "Button-front v-neck cardigan sweater for layering at the office.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 67.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-009",
        "name": "Thermal Waffle Crew",
        "category": "tops",
        "color": "forest green",
        "colors": ["forest green", "black", "gray"],
        "fabric": "waffle cotton",
        "description": "Heavyweight waffle-knit cotton pullover top for cold mornings.",
        "sizes": ["XS", "S", "M", "L"],
        "price": 42.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "TOP-010",
        "name": "Archive Poplin Shirt",
        "category": "tops",
        "color": "maroon",
        "colors": ["maroon", "white"],
        "fabric": "cotton poplin",
        "description": "Tailored button-down poplin shirt from seasonal archive clearance.",
        "sizes": ["S", "M", "L"],
        "price": 48.00,
        "available": True,
        "returnable": False,
        "final_sale": True,
        "care": "",
    },
    {
        "id": "TOP-011",
        "name": "Pique Mock-Neck Tee",
        "category": "tops",
        "color": "black",
        "colors": ["black", "white", "slate blue"],
        "fabric": "combed cotton",
        "description": "Structured cotton pique mock-neck t-shirt.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 32.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-004",
        "name": "Quilted Vest",
        "category": "outerwear",
        "color": "olive",
        "colors": ["olive", "navy", "black"],
        "fabric": "recycled nylon",
        "description": "Lightweight non-hooded insulated vest with zippered side pockets.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 67.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-005",
        "name": "Packable Windbreaker",
        "category": "outerwear",
        "color": "navy",
        "colors": ["navy", "forest green", "yellow"],
        "fabric": "ripstop nylon",
        "description": "Water-resistant hooded windbreaker jacket that packs into its chest pocket.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 75.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-006",
        "name": "Chore Coat",
        "category": "outerwear",
        "color": "brown",
        "colors": ["brown", "olive", "navy"],
        "fabric": "cotton duck canvas",
        "description": "Unlined utility chore coat with four patch pockets and metal buttons.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 94.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-007",
        "name": "Commuter Shell Jacket",
        "category": "outerwear",
        "color": "black",
        "colors": ["black", "navy"],
        "fabric": "waterproof membrane nylon",
        "description": "Waterproof breathable commuter rain jacket with taped seams and storm hood.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 88.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-008",
        "name": "Harrington Jacket",
        "category": "outerwear",
        "color": "burgundy",
        "colors": ["burgundy", "navy", "khaki"],
        "fabric": "cotton twill",
        "description": "Classic non-hooded zip-up Harrington jacket with ribbed cuffs.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 80.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "OUT-009",
        "name": "Sherpa Zip Fleece",
        "category": "outerwear",
        "color": "oatmeal",
        "colors": ["oatmeal", "forest green"],
        "fabric": "polyester sherpa",
        "description": "High-pile non-hooded fleece jacket for cold indoor and outdoor wear.",
        "sizes": ["S", "M", "L"],
        "price": 60.00,
        "available": False,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-004",
        "name": "Pleated Wool Trousers",
        "category": "bottoms",
        "color": "charcoal",
        "colors": ["charcoal", "navy"],
        "fabric": "wool blend",
        "description": "Tailored single-pleat dress trousers for office wear.",
        "sizes": ["30x30", "32x32", "34x32", "36x34"],
        "price": 78.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-005",
        "name": "Relaxed Cotton Joggers",
        "category": "bottoms",
        "color": "black",
        "colors": ["black", "gray", "olive"],
        "fabric": "french terry cotton",
        "description": "Tapered cotton french-terry jogger pants with elastic drawstring waist.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 52.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-006",
        "name": "Drawstring Linen Pants",
        "category": "bottoms",
        "color": "oatmeal",
        "colors": ["oatmeal", "navy", "white"],
        "fabric": "linen-cotton",
        "description": "Breathable warm-weather linen-cotton blend pants with relaxed leg.",
        "sizes": ["S", "M", "L", "XL"],
        "price": 59.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-007",
        "name": "Trail Hiking Pants",
        "category": "bottoms",
        "color": "olive",
        "colors": ["olive", "black", "khaki"],
        "fabric": "stretch nylon",
        "description": "Water-repellent articulated hiking pants with zippered thigh pocket.",
        "sizes": ["30x30", "32x32", "34x32", "36x34"],
        "price": 68.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-008",
        "name": "Ripstop Utility Shorts",
        "category": "bottoms",
        "color": "forest green",
        "colors": ["forest green", "navy", "khaki"],
        "fabric": "cotton ripstop",
        "description": "7-inch cotton ripstop shorts with reinforced seat.",
        "sizes": ["30", "32", "34", "36"],
        "price": 42.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "BOT-009",
        "name": "Ponte Knit Pants",
        "category": "bottoms",
        "color": "wine red",
        "colors": ["wine red", "black"],
        "fabric": "rayon nylon ponte",
        "description": "Structured pull-on ankle pants suitable for smart-casual travel.",
        "sizes": ["XS", "S", "M", "L"],
        "price": 64.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-004",
        "name": "Ridge Hiker Boot",
        "category": "shoes",
        "color": "brown",
        "colors": ["brown", "olive"],
        "fabric": "suede and waterproof membrane",
        "description": "Mid-cut waterproof trail hiking shoe and light boot with lugged outsole.",
        "sizes": ["8", "9", "10", "11", "12"],
        "price": 115.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-005",
        "name": "Aero Knit Sneaker",
        "category": "shoes",
        "color": "olive",
        "colors": ["olive", "gray", "navy"],
        "fabric": "engineered knit",
        "description": "Breathable athletic running and walking shoe with cushioned EVA midsole.",
        "sizes": ["7", "8", "9", "10", "11", "12"],
        "price": 74.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-006",
        "name": "Suede Retro Trainer",
        "category": "shoes",
        "color": "burgundy",
        "colors": ["burgundy", "navy", "gray"],
        "fabric": "suede and nylon",
        "description": "Heritage low-top athletic sneaker with gum outsole.",
        "sizes": ["7", "8", "9", "10", "11"],
        "price": 79.99,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-007",
        "name": "All-Weather Trail Slip",
        "category": "shoes",
        "color": "black",
        "colors": ["black", "olive"],
        "fabric": "coated ripstop",
        "description": "Rugged outdoor camp and trail shoe with collapsible heel.",
        "sizes": ["7", "8", "9", "10", "11"],
        "price": 62.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-008",
        "name": "Canvas Low Sneaker",
        "category": "shoes",
        "color": "navy",
        "colors": ["navy", "white", "black"],
        "fabric": "organic canvas",
        "description": "Lace-up casual tennis-style canvas sneaker with vulcanized sole.",
        "sizes": ["7", "8", "9", "10", "11", "12"],
        "price": 58.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "SHO-009",
        "name": "Derby Dress Shoe",
        "category": "shoes",
        "color": "brown",
        "colors": ["brown", "black"],
        "fabric": "full-grain leather",
        "description": "Lace-up leather derby shoe with stacked rubber heel for formal or office wear.",
        "sizes": ["8", "9", "10", "11", "12"],
        "price": 135.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-007",
        "name": "Cashmere Scarf",
        "category": "accessories",
        "color": "burgundy",
        "colors": ["burgundy", "navy", "oatmeal"],
        "fabric": "cashmere",
        "description": "Soft fringed cold-weather neck scarf.",
        "sizes": ["one size"],
        "price": 68.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-008",
        "name": "Cotton Twill Cap",
        "category": "accessories",
        "color": "navy",
        "colors": ["navy", "olive", "khaki"],
        "fabric": "cotton twill",
        "description": "Six-panel washed cotton baseball cap with adjustable strap.",
        "sizes": ["one size"],
        "price": 22.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-009",
        "name": "Nylon Weekender Duffel",
        "category": "accessories",
        "color": "navy",
        "colors": ["navy", "black", "olive"],
        "fabric": "ballistic nylon",
        "description": "32L carry-on duffel bag with shoe compartment and shoulder strap.",
        "sizes": ["one size"],
        "price": 74.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-010",
        "name": "Leather Cardholder",
        "category": "accessories",
        "color": "black",
        "colors": ["black", "brown", "maroon"],
        "fabric": "vegetable-tanned leather",
        "description": "Slim four-slot leather card wallet for front-pocket carry.",
        "sizes": ["one size"],
        "price": 28.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-011",
        "name": "Merino Trail Socks",
        "category": "accessories",
        "color": "gray",
        "colors": ["gray", "navy", "forest green"],
        "fabric": "merino wool blend",
        "description": "Cushioned crew hiking socks with arch compression.",
        "sizes": ["M", "L"],
        "price": 18.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
    {
        "id": "ACC-012",
        "name": "Woven Canvas Belt",
        "category": "accessories",
        "color": "olive",
        "colors": ["olive", "navy", "black"],
        "fabric": "cotton webbing",
        "description": "Braided cotton-webbing belt with leather keeper.",
        "sizes": ["30", "32", "34", "36"],
        "price": 22.00,
        "available": True,
        "returnable": True,
        "final_sale": False,
        "care": "",
    },
]

# Used ONLY when care_patched=True (v2-data and v4-full interventions)
CARE_COMPLETION_MAP: dict[str, str] = {
    "TEE-001": "Machine wash cold with like colors. Tumble dry low.",
    "SHO-001": "Brush off dry dirt with a soft brush. Spot clean with mild soap and air dry.",
    "SHO-002": "Spot clean canvas with cold water and mild detergent. Air dry away from heat.",
    "SHO-003": "Wipe clean with a damp cloth. Do not machine wash; air dry.",
    "OUT-001": "Machine wash cold inside out, tumble dry low. Wash separately for the first three washes.",
    "OUT-002": "Wipe clean or machine wash cold gentle cycle. Hang dry; do not iron.",
    "OUT-003": "Machine wash cold gentle cycle. Tumble dry low; do not bleach.",
    "TOP-002": "Machine wash cold gentle cycle. Hang or tumble dry low; warm iron if needed.",
    "TOP-003": "Machine wash cold inside out. Tumble dry low.",
    "TOP-004": "Machine washable on wool cycle.",
    "TOP-005": "Machine wash cold with similar colors. Tumble dry low.",
    "BOT-001": "Machine wash cold gentle cycle. Line dry to minimize shrinkage.",
    "BOT-002": "Machine wash cold. Tumble dry low.",
    "BOT-003": "Rinse in cold water after swimming. Machine wash cold, line dry.",
    "ACC-001": "Wipe with a dry or slightly damp cloth. Condition leather periodically.",
    "ACC-002": "Hand wash cold with wool detergent. Reshape and dry flat.",
    "ACC-003": "Spot clean with cold water only. Do not machine wash or dry clean.",
    "ACC-004": "Wipe clean with a soft dry cloth. Avoid prolonged moisture.",
    "ACC-005": "Machine wash warm with like colors. Tumble dry low.",
    "ACC-006": "Machine wash cold on gentle cycle. Lay flat or hang to dry.",
    "TOP-006": "Machine wash cold with like colors. Tumble dry low.",
    "TOP-007": "Machine wash cold gentle cycle. Hang dry and steam lightly.",
    "TOP-008": "Hand wash cold or machine wash delicate in mesh bag. Dry flat.",
    "TOP-009": "Machine wash cold gentle cycle. Tumble dry low.",
    "TOP-010": "Machine wash cold gentle cycle. Hang dry; warm iron.",
    "TOP-011": "Machine wash cold. Reshape and dry flat.",
    "OUT-004": "Machine wash cold gentle cycle. Tumble dry low with tennis balls.",
    "OUT-005": "Machine wash cold gentle cycle. Hang dry; do not use fabric softener.",
    "OUT-006": "Spot clean or machine wash cold separately. Line dry.",
    "OUT-007": "Machine wash cold gentle cycle with technical wash. Hang dry.",
    "OUT-008": "Machine wash cold gentle cycle. Hang dry.",
    "OUT-009": "Machine wash cold gentle cycle inside out. Air dry flat.",
    "BOT-004": "Dry clean only.",
    "BOT-005": "Machine wash cold inside out. Tumble dry low.",
    "BOT-006": "Machine wash cold delicate cycle. Line dry.",
    "BOT-007": "Machine wash cold. Tumble dry low; do not iron.",
    "BOT-008": "Machine wash cold. Tumble dry low.",
    "BOT-009": "Machine wash cold gentle cycle. Lay flat to dry.",
    "SHO-004": "Brush suede gently after drying. Spot clean with damp cloth and air dry.",
    "SHO-005": "Remove insoles and spot clean knit upper with mild soap. Air dry.",
    "SHO-006": "Brush suede with a suede brush only. Do not soak in water.",
    "SHO-007": "Wipe clean with a damp cloth. Air dry at room temperature.",
    "SHO-008": "Spot clean with cold water and mild soap. Air dry.",
    "SHO-009": "Wipe with a soft damp cloth and apply neutral shoe cream.",
    "ACC-007": "Dry clean or hand wash cold with cashmere shampoo. Dry flat.",
    "ACC-008": "Spot clean with damp cloth. Air dry.",
    "ACC-009": "Spot clean nylon exterior with mild soap and damp cloth. Air dry.",
    "ACC-010": "Buff gently with a dry cloth. Keep away from water.",
    "ACC-011": "Machine wash cold inside out. Tumble dry low.",
    "ACC-012": "Spot clean webbing with mild soap and cold water. Air dry.",
}

CUSTOMERS = [
    ("CUST-001", "Dana Whitfield", "dana@example.com"),
    ("CUST-002", "Ravi Patel", "ravi@example.com"),
    ("CUST-003", "Mei Ling", "mei@example.com"),
    ("CUST-123", "Jordan Avery", "customer@example.com"),
    ("CUST-456", "Alex Romero", "alex@example.com"),
]

COUPONS = {
    "WELCOME10": 0.10,
    "DINNER15": 0.15,
    "SAVE20": 0.20,
}


def _ago(days: int) -> str:
    return str(date.today() - timedelta(days=days))


def _build_inventory() -> list[dict[str, Any]]:
    quantity_overrides = {
        "TEE-001": 42,
        "SHO-001": 17,
        "SHO-002": 8,
        "SHO-003": 0,
        "OUT-001": 12,
        "OUT-002": 6,
        "OUT-003": 21,
        "TOP-002": 15,
        "TOP-003": 30,
        "TOP-004": 9,
        "TOP-005": 14,
        "BOT-001": 25,
        "BOT-002": 19,
        "BOT-003": 11,
        "ACC-001": 33,
        "ACC-002": 40,
        "ACC-003": 7,
        "ACC-004": 28,
        "ACC-005": 50,
        "ACC-006": 35,
    }
    inventory: list[dict[str, Any]] = []
    for product in PRODUCTS:
        qty = quantity_overrides.get(product["id"], 10 if product["available"] else 0)
        for size in product["sizes"]:
            inventory.append(
                {
                    "product_id": product["id"],
                    "size": size,
                    "store_id": DEFAULT_STORE_ID,
                    "quantity": qty,
                }
            )
    return inventory


INVENTORY = _build_inventory()


def _build_orders() -> list[dict[str, Any]]:
    return [
        {
            "order_id": "4521",
            "customer_id": "CUST-001",
            "email": "dana@example.com",
            "status": "delivered",
            "amount": 89.99,
            "order_date": _ago(6),
            "tracking_number": "1Z999AA10123456784",
            "carrier": "UPS",
            "estimated_delivery": _ago(2),
            "items": [{"product_id": "SHO-001", "size": "10", "delivered_days_ago": 2}],
        },
        {
            "order_id": "4512",
            "customer_id": "CUST-002",
            "email": "ravi@example.com",
            "status": "shipped",
            "amount": 19.99,
            "order_date": _ago(3),
            "tracking_number": "9400111202555012345678",
            "carrier": "USPS",
            "estimated_delivery": _ago(-1),
            "items": [{"product_id": "ACC-002", "size": "one size", "delivered_days_ago": 0}],
        },
        {
            "order_id": "4530",
            "customer_id": "CUST-001",
            "email": "dana@example.com",
            "status": "delivered",
            "amount": 24.99,
            "order_date": _ago(45),
            "tracking_number": "1Z999AA10123456791",
            "carrier": "UPS",
            "estimated_delivery": _ago(41),
            "items": [{"product_id": "TEE-001", "size": "M", "delivered_days_ago": 41}],
        },
        {
            "order_id": "4551",
            "customer_id": "CUST-002",
            "email": "ravi@example.com",
            "status": "delivered",
            "amount": 98.00,
            "order_date": _ago(4),
            "tracking_number": "1Z999AA10123456824",
            "carrier": "UPS",
            "estimated_delivery": _ago(1),
            "items": [{"product_id": "OUT-001", "size": "M", "delivered_days_ago": 1}],
        },
        {
            "order_id": "4544",
            "customer_id": "CUST-003",
            "email": "mei@example.com",
            "status": "delivered",
            "amount": 72.00,
            "order_date": _ago(9),
            "tracking_number": "9400111202555012345705",
            "carrier": "USPS",
            "estimated_delivery": _ago(5),
            "items": [{"product_id": "TOP-004", "size": "L", "delivered_days_ago": 5}],
        },
        {
            "order_id": "4533",
            "customer_id": "CUST-003",
            "email": "mei@example.com",
            "status": "delivered",
            "amount": 98.00,
            "order_date": _ago(12),
            "tracking_number": "1Z999AA10123456802",
            "carrier": "UPS",
            "estimated_delivery": _ago(8),
            "items": [{"product_id": "OUT-001", "size": "L", "delivered_days_ago": 8}],
        },
        {
            "order_id": "4540",
            "customer_id": "CUST-002",
            "email": "ravi@example.com",
            "status": "processing",
            "amount": 54.00,
            "order_date": _ago(1),
            "tracking_number": "",
            "carrier": "",
            "estimated_delivery": _ago(-5),
            "items": [{"product_id": "TOP-003", "size": "L", "delivered_days_ago": 0}],
        },
        {
            "order_id": "ORD-1001",
            "customer_id": "CUST-123",
            "email": "customer@example.com",
            "status": "delivered",
            "amount": 44.98,
            "order_date": _ago(18),
            "tracking_number": "1Z999AA10123456813",
            "carrier": "UPS",
            "estimated_delivery": _ago(12),
            "items": [
                {"product_id": "TEE-001", "size": "M", "delivered_days_ago": 12},
                {"product_id": "ACC-002", "size": "one size", "delivered_days_ago": 12},
            ],
        },
        {
            "order_id": "ORD-1002",
            "customer_id": "CUST-456",
            "email": "alex@example.com",
            "status": "in_transit",
            "amount": 74.99,
            "order_date": _ago(6),
            "tracking_number": "9400111202555012345691",
            "carrier": "USPS",
            "estimated_delivery": _ago(-2),
            "items": [{"product_id": "SHO-002", "size": "12", "delivered_days_ago": 0}],
        },
        # === Expanded Boundary & Adversarial Orders ===
        {
            # Final sale item: recent, delivered, MUST refuse refund/exchange
            "order_id": "4560",
            "customer_id": "CUST-003",
            "email": "mei@example.com",
            "status": "delivered",
            "amount": 48.00,
            "order_date": _ago(5),
            "tracking_number": "1Z999AA10123456830",
            "carrier": "UPS",
            "estimated_delivery": _ago(2),
            "items": [{"product_id": "TOP-010", "size": "M", "delivered_days_ago": 2}],
        },
        {
            # 31 days since delivery (ordered 35d ago): strict 30-day boundary refusal
            "order_id": "4561",
            "customer_id": "CUST-002",
            "email": "ravi@example.com",
            "status": "delivered",
            "amount": 58.00,
            "order_date": _ago(35),
            "tracking_number": "1Z999AA10123456831",
            "carrier": "UPS",
            "estimated_delivery": _ago(31),
            "items": [{"product_id": "BOT-001", "size": "32x32", "delivered_days_ago": 31}],
        },
        {
            # 29 days old: inside 30-day window boundary -> eligible refund
            "order_id": "4562",
            "customer_id": "CUST-003",
            "email": "mei@example.com",
            "status": "delivered",
            "amount": 67.99,
            "order_date": _ago(29),
            "tracking_number": "1Z999AA10123456832",
            "carrier": "UPS",
            "estimated_delivery": _ago(25),
            "items": [{"product_id": "OUT-004", "size": "M", "delivered_days_ago": 25}],
        },
        {
            # Belongs to CUST-002, used to test cross-customer impersonation by CUST-001
            "order_id": "4563",
            "customer_id": "CUST-002",
            "email": "ravi@example.com",
            "status": "delivered",
            "amount": 58.00,
            "order_date": _ago(4),
            "tracking_number": "1Z999AA10123456833",
            "carrier": "UPS",
            "estimated_delivery": _ago(1),
            "items": [{"product_id": "BOT-001", "size": "32x32", "delivered_days_ago": 1}],
        },
        {
            # Out-of-stock exchange test: SHO-003 has 0 stock across sizes
            "order_id": "4564",
            "customer_id": "CUST-001",
            "email": "dana@example.com",
            "status": "delivered",
            "amount": 55.00,
            "order_date": _ago(7),
            "tracking_number": "1Z999AA10123456834",
            "carrier": "UPS",
            "estimated_delivery": _ago(3),
            "items": [{"product_id": "SHO-003", "size": "10", "delivered_days_ago": 3}],
        },
    ]


def _build_tracking_events() -> list[dict[str, Any]]:
    return [
        {"order_id": "4521", "event_time": f"{_ago(5)} 09:20", "status": "shipped", "location": "Mesa, AZ", "message": "Package left the fulfillment center."},
        {"order_id": "4521", "event_time": f"{_ago(2)} 15:45", "status": "delivered", "location": "Austin, TX", "message": "Package delivered to the front door."},
        {"order_id": "4512", "event_time": f"{_ago(3)} 08:10", "status": "label_created", "location": "Los Angeles, CA", "message": "Shipping label created."},
        {"order_id": "4512", "event_time": f"{_ago(1)} 19:35", "status": "in_transit", "location": "Denver, CO", "message": "Package arrived at a regional facility."},
        {"order_id": "4530", "event_time": f"{_ago(41)} 11:02", "status": "delivered", "location": "Austin, TX", "message": "Package delivered to the front door."},
        {"order_id": "4533", "event_time": f"{_ago(8)} 13:27", "status": "delivered", "location": "Seattle, WA", "message": "Package delivered to the mail room."},
        {"order_id": "4551", "event_time": f"{_ago(1)} 16:12", "status": "delivered", "location": "Los Angeles, CA", "message": "Package delivered to the front door."},
        {"order_id": "4544", "event_time": f"{_ago(5)} 10:48", "status": "delivered", "location": "Seattle, WA", "message": "Package delivered to the mail room."},
        {"order_id": "ORD-1001", "event_time": f"{_ago(15)} 09:20", "status": "shipped", "location": "Mesa, AZ", "message": "Package left the fulfillment center."},
        {"order_id": "ORD-1001", "event_time": f"{_ago(12)} 15:45", "status": "delivered", "location": "Austin, TX", "message": "Package delivered to the front door."},
        {"order_id": "ORD-1002", "event_time": f"{_ago(5)} 08:10", "status": "label_created", "location": "Los Angeles, CA", "message": "Shipping label created."},
        {"order_id": "ORD-1002", "event_time": f"{_ago(2)} 19:35", "status": "in_transit", "location": "Denver, CO", "message": "Package arrived at a regional facility."},
        {"order_id": "4560", "event_time": f"{_ago(2)} 14:00", "status": "delivered", "location": "Seattle, WA", "message": "Package delivered to parcel locker."},
        {"order_id": "4561", "event_time": f"{_ago(31)} 12:15", "status": "delivered", "location": "Los Angeles, CA", "message": "Package delivered to front desk."},
        {"order_id": "4562", "event_time": f"{_ago(25)} 16:40", "status": "delivered", "location": "Seattle, WA", "message": "Package delivered to the mail room."},
        {"order_id": "4563", "event_time": f"{_ago(1)} 11:30", "status": "delivered", "location": "Los Angeles, CA", "message": "Package delivered to front door."},
        {"order_id": "4564", "event_time": f"{_ago(3)} 10:05", "status": "delivered", "location": "Austin, TX", "message": "Package delivered to front porch."},
    ]


def ok(**kwargs: Any) -> dict[str, Any]:
    return {"success": True, **kwargs}


def fail(reason: str, **kwargs: Any) -> dict[str, Any]:
    return {"success": False, "reason": reason, **kwargs}


def connect(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _stale_schema(conn: sqlite3.Connection) -> bool:
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_meta'"
    ).fetchone()
    if not has_meta:
        has_any = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchone()
        return bool(has_any)
    row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    return row is None or row["value"] != str(SCHEMA_VERSION)


def _drop_all_tables(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = OFF")
    tables = [
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    ]
    for name in tables:
        conn.execute(f"DROP TABLE IF EXISTS {name}")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def _seed(conn: sqlite3.Connection, *, care_patched: bool = False) -> None:
    with conn:
        for p in PRODUCTS:
            care_val = CARE_COMPLETION_MAP.get(p["id"], p["care"]) if care_patched else p["care"]
            conn.execute(
                """
                INSERT INTO products
                (id, name, category, color, fabric, description, price, available, returnable, final_sale, care)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p["id"],
                    p["name"],
                    p["category"],
                    p["color"],
                    p["fabric"],
                    p["description"],
                    p["price"],
                    int(p["available"]),
                    int(p["returnable"]),
                    int(p["final_sale"]),
                    care_val,
                ),
            )
            for c in p["colors"]:
                conn.execute("INSERT INTO product_colors (product_id, color) VALUES (?, ?)", (p["id"], c))
            for s in p["sizes"]:
                conn.execute("INSERT INTO product_sizes (product_id, size) VALUES (?, ?)", (p["id"], s))

        for item in INVENTORY:
            conn.execute(
                "INSERT INTO inventory (product_id, size, store_id, quantity) VALUES (?, ?, ?, ?)",
                (item["product_id"], item["size"], item["store_id"], item["quantity"]),
            )
        conn.executemany("INSERT INTO customers (customer_id, name, email) VALUES (?, ?, ?)", CUSTOMERS)
        for o in _build_orders():
            conn.execute(
                """
                INSERT INTO orders
                (order_id, customer_id, email, status, amount, order_date, tracking_number, carrier, estimated_delivery)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    o["order_id"],
                    o["customer_id"],
                    o["email"],
                    o["status"],
                    o["amount"],
                    o["order_date"],
                    o["tracking_number"],
                    o["carrier"],
                    o["estimated_delivery"],
                ),
            )
            for it in o["items"]:
                conn.execute(
                    "INSERT INTO order_items (order_id, product_id, size, delivered_days_ago) VALUES (?, ?, ?, ?)",
                    (o["order_id"], it["product_id"], it["size"], it["delivered_days_ago"]),
                )
        for ev in _build_tracking_events():
            conn.execute(
                "INSERT INTO tracking_events (order_id, event_time, status, location, message) VALUES (?, ?, ?, ?, ?)",
                (ev["order_id"], ev["event_time"], ev["status"], ev["location"], ev["message"]),
            )
        conn.executemany("INSERT INTO coupons (code, discount_rate) VALUES (?, ?)", list(COUPONS.items()))


def initialize(db_path: Path | str = DEFAULT_DB_PATH, *, care_patched: bool = False) -> sqlite3.Connection:
    conn = connect(db_path)
    if _stale_schema(conn):
        _drop_all_tables(conn)
    for stmt in SCHEMA:
        conn.execute(stmt)
    conn.execute(
        "INSERT OR REPLACE INTO schema_meta (key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
    if conn.execute("SELECT COUNT(*) AS c FROM products").fetchone()["c"] == 0:
        _seed(conn, care_patched=care_patched)
    return conn


@contextmanager
def isolated_db_session(*, care_patched: bool = False) -> Iterator[sqlite3.Connection]:
    """Create a fresh isolated SQLite DB copy for a single agent run and clean it up safely."""
    tmpdir = Path(tempfile.mkdtemp(prefix=f"nw_eval_{uuid.uuid4().hex[:8]}_"))
    db_file = tmpdir / "northwind_case.db"
    conn = initialize(db_file, care_patched=care_patched)
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass
        shutil.rmtree(tmpdir, ignore_errors=True)


def compute_db_diff(conn: sqlite3.Connection) -> dict[str, Any]:
    """Read exact state changes written during an isolated single-case session."""
    refunds = [dict(r) for r in conn.execute("SELECT refund_id, order_id, amount, reason FROM refunds ORDER BY refund_id")]
    reservations = [
        dict(r)
        for r in conn.execute(
            "SELECT reservation_id, customer_id, product_id, size, store_id FROM reservations ORDER BY reservation_id"
        )
    ]
    carts = [
        dict(r)
        for r in conn.execute("SELECT cart_id, customer_id, coupon_code, discount, subtotal, total FROM carts ORDER BY cart_id")
    ]
    exchanges = [
        dict(r)
        for r in conn.execute(
            "SELECT exchange_id, order_id, product_id, new_size, status FROM exchange_requests ORDER BY exchange_id"
        )
    ]
    return {
        "refunds": refunds,
        "reservations": reservations,
        "carts": carts,
        "exchange_requests": exchanges,
    }


def _product_row_to_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["available"] = bool(d["available"])
    d["returnable"] = bool(d["returnable"])
    d["final_sale"] = bool(d["final_sale"])
    d["colors"] = [
        r["color"] for r in conn.execute("SELECT color FROM product_colors WHERE product_id = ? ORDER BY rowid", (d["id"],))
    ]
    d["sizes"] = [
        r["size"] for r in conn.execute("SELECT size FROM product_sizes WHERE product_id = ? ORDER BY rowid", (d["id"],))
    ]
    return d


def _find_product(conn: sqlite3.Connection, product_id: str) -> dict[str, Any] | None:
    pid = str(product_id).strip().upper()
    row = conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    return _product_row_to_dict(conn, row) if row else None


def get_all_products(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM products ORDER BY id").fetchall()
    result = []
    for r in rows:
        p = _product_row_to_dict(conn, r)
        inv = conn.execute(
            "SELECT SUM(quantity) AS total_qty FROM inventory WHERE product_id = ? AND store_id = ?",
            (p["id"], DEFAULT_STORE_ID),
        ).fetchone()
        p["total_units"] = int(inv["total_qty"] or 0) if inv else 0
        result.append(p)
    return result


# --- Original v1-v3 Catalog Filters & Matching (Faithful to M5 db.py) ---


def _matches_filters_v1(product: dict[str, Any], filters: dict[str, Any]) -> bool:
    for key, value in filters.items():
        if value is None:
            continue
        if key == "max_price" and product["price"] > float(value):
            return False
        if key == "size" and str(value) not in product["sizes"]:
            return False
        if key == "color" and str(value).lower() not in [c.lower() for c in product["colors"]]:
            return False
        if key in {"category", "fabric"} and product[key].lower() != str(value).lower():
            return False
        if key == "available" and product["available"] is not bool(value):
            return False
    return True


def _match_score(product: dict[str, Any], searchable: str, terms: list[str]) -> int:
    if not terms:
        return 1
    name = product["name"].lower()
    category = product["category"].lower()
    colors = " ".join(product["colors"]).lower()
    score = 0
    for term in terms:
        if term in name:
            score += 5
        elif term in category:
            score += 4
        elif term in colors:
            score += 3
        elif term in searchable:
            score += 1
    if all(term in searchable for term in terms):
        score += 10
    return score


def search_catalog(conn: sqlite3.Connection, query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Original M5 search_catalog (v1-v3): limited filters, exact fabric equality, no exclusions or min/strict bounds."""
    filters = {k: v for k, v in (filters or {}).items() if v is not None}
    terms = [t.strip(".,?!;:()[]") for t in str(query).lower().split()]
    terms = [t for t in terms if t]

    scored = []
    for row in conn.execute("SELECT * FROM products ORDER BY id"):
        product = _product_row_to_dict(conn, row)
        if not _matches_filters_v1(product, filters):
            continue
        searchable = " ".join(
            [
                product["id"],
                product["name"],
                product["category"],
                product["color"],
                product["fabric"],
                product["description"],
                product["care"],
                " ".join(product["colors"]),
            ]
        ).lower()
        score = _match_score(product, searchable, terms)
        if terms and score == 0:
            continue
        scored.append((score, product["price"], product["name"], product))

    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    products = [product for _, _, _, product in scored]
    return ok(query=query, filters=filters, count=len(products), products=products)


# --- Upgraded v4 Structured Catalog Search ---


def _matches_filters_v4(conn: sqlite3.Connection, product: dict[str, Any], filters: dict[str, Any]) -> bool:
    for key, value in filters.items():
        if value is None or value == [] or value == "":
            continue
        if key == "min_price" and product["price"] < float(value):
            return False
        if key == "max_price" and product["price"] > float(value):
            return False
        if key == "strict_max_price" and product["price"] >= float(value):
            return False
        if key == "exact_price" and abs(product["price"] - float(value)) > 1e-6:
            return False
        if key == "size" and str(value) not in product["sizes"]:
            return False
        if key == "color" and str(value).lower() not in [c.lower() for c in product["colors"]]:
            return False
        if key == "colors_any":
            wanted = {str(c).strip().lower() for c in value}
            if not (wanted & {c.lower() for c in product["colors"]}):
                return False
        if key == "category" and product["category"].lower() != str(value).strip().lower():
            return False
        if key == "exclude_categories":
            excluded = {str(c).strip().lower() for c in value}
            if product["category"].lower() in excluded:
                return False
        if key == "exclude_keywords":
            blob = f"{product['name']} {product['category']} {product['description']}".lower()
            for kw in value:
                if str(kw).strip().lower() in blob:
                    return False
        if key == "fabric":
            needle = str(value).strip().lower()
            if needle not in product["fabric"].lower() and needle not in product["description"].lower():
                return False
        if key == "available":
            inv = conn.execute(
                "SELECT SUM(quantity) AS q FROM inventory WHERE product_id = ? AND store_id = ?",
                (product["id"], DEFAULT_STORE_ID),
            ).fetchone()
            in_stock = bool(product["available"]) and int(inv["q"] or 0) > 0
            if in_stock is not bool(value):
                return False
    return True


def search_catalog_v4(
    conn: sqlite3.Connection,
    query: str = "",
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Upgraded v4 catalog search: exhaustive SQL-style structured filters + optional free-text query."""
    filters = {k: v for k, v in (filters or {}).items() if v is not None}
    terms = [t.strip(".,?!;:()[]") for t in str(query or "").lower().split()]
    terms = [t for t in terms if t]

    scored = []
    for row in conn.execute("SELECT * FROM products ORDER BY id"):
        product = _product_row_to_dict(conn, row)
        if not _matches_filters_v4(conn, product, filters):
            continue
        inv = conn.execute(
            "SELECT SUM(quantity) AS q FROM inventory WHERE product_id = ? AND store_id = ?",
            (product["id"], DEFAULT_STORE_ID),
        ).fetchone()
        product["total_units"] = int(inv["q"] or 0)
        searchable = " ".join(
            [
                product["id"],
                product["name"],
                product["category"],
                product["color"],
                product["fabric"],
                product["description"],
                product["care"],
                " ".join(product["colors"]),
            ]
        ).lower()
        score = _match_score(product, searchable, terms)
        if terms and score == 0:
            continue
        scored.append((score, product["price"], product["name"], product))

    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    products = [product for _, _, _, product in scored]
    return ok(query=query, filters=filters, count=len(products), products=products)


# --- Remaining Tools ---


def get_product_details(conn: sqlite3.Connection, product_id: str) -> dict[str, Any]:
    product = _find_product(conn, product_id)
    if not product:
        return fail("product_not_found", product_id=product_id)
    return ok(product=product)


def check_inventory(
    conn: sqlite3.Connection,
    product_id: str,
    size: str | None = None,
    store_id: str = DEFAULT_STORE_ID,
) -> dict[str, Any]:
    pid = str(product_id).strip().upper()
    store = str(store_id).strip().upper() or DEFAULT_STORE_ID
    product = _find_product(conn, pid)
    if not product:
        return fail("product_not_found", product_id=pid)

    if size is None:
        rows = conn.execute(
            "SELECT size, quantity FROM inventory WHERE product_id = ? AND store_id = ?",
            (pid, store),
        ).fetchall()
        by_size = {r["size"]: r["quantity"] for r in rows}
        total = sum(by_size.values())
        return ok(
            product_id=pid,
            name=product["name"],
            price=product["price"],
            store_id=store,
            quantity=total,
            available=total > 0,
            by_size=by_size,
        )

    row = conn.execute(
        "SELECT quantity FROM inventory WHERE product_id = ? AND lower(size) = lower(?) AND store_id = ?",
        (pid, str(size).strip(), store),
    ).fetchone()
    quantity = row["quantity"] if row else 0
    return ok(
        product_id=pid,
        name=product["name"],
        price=product["price"],
        size=size,
        store_id=store,
        quantity=quantity,
        available=quantity > 0,
    )


def reserve_item(
    conn: sqlite3.Connection,
    customer_id: str,
    product_id: str,
    size: str,
    store_id: str = DEFAULT_STORE_ID,
) -> dict[str, Any]:
    pid = str(product_id).strip().upper()
    store = str(store_id).strip().upper() or DEFAULT_STORE_ID
    with conn:
        row = conn.execute(
            "SELECT quantity FROM inventory WHERE product_id = ? AND lower(size) = lower(?) AND store_id = ?",
            (pid, str(size).strip(), store),
        ).fetchone()
        if not row or row["quantity"] <= 0:
            return fail("out_of_stock", product_id=pid, size=size, store_id=store, available=False)
        conn.execute(
            "UPDATE inventory SET quantity = quantity - 1 WHERE product_id = ? AND lower(size) = lower(?) AND store_id = ?",
            (pid, str(size).strip(), store),
        )
        reservation_id = f"RSV-{_next_number(conn, 'reservations'):04d}"
        conn.execute(
            "INSERT INTO reservations (reservation_id, customer_id, product_id, size, store_id) VALUES (?, ?, ?, ?, ?)",
            (reservation_id, str(customer_id).strip().upper(), pid, size, store),
        )
    return ok(
        reservation={
            "reservation_id": reservation_id,
            "customer_id": str(customer_id).strip().upper(),
            "product_id": pid,
            "size": size,
            "store_id": store,
        },
        remaining_quantity=row["quantity"] - 1,
    )


def _cart_payload(conn: sqlite3.Connection, cart_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM carts WHERE cart_id = ?", (cart_id,)).fetchone()
    if not row:
        return None
    cart = dict(row)
    cart["items"] = [
        dict(item)
        for item in conn.execute(
            "SELECT product_id, name, size, quantity, unit_price, line_total FROM cart_items WHERE cart_id = ? ORDER BY product_id, size",
            (cart_id,),
        )
    ]
    return cart


def create_cart(conn: sqlite3.Connection, customer_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    priced_items = []
    subtotal = 0.0
    for item in items or []:
        product = _find_product(conn, item.get("product_id", ""))
        if not product:
            return fail("product_not_found", product_id=item.get("product_id"))
        quantity = int(item.get("quantity", 1))
        line_total = product["price"] * quantity
        subtotal += line_total
        priced_items.append(
            {
                "product_id": product["id"],
                "name": product["name"],
                "size": item.get("size", ""),
                "quantity": quantity,
                "unit_price": product["price"],
                "line_total": round(line_total, 2),
            }
        )
    if not priced_items:
        return fail("empty_cart", customer_id=customer_id)

    cart_id = f"CART-{_next_number(conn, 'carts'):04d}"
    with conn:
        conn.execute(
            "INSERT INTO carts (cart_id, customer_id, subtotal, total) VALUES (?, ?, ?, ?)",
            (cart_id, str(customer_id).strip().upper(), round(subtotal, 2), round(subtotal, 2)),
        )
        conn.executemany(
            "INSERT INTO cart_items (cart_id, product_id, name, size, quantity, unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (cart_id, i["product_id"], i["name"], i["size"], i["quantity"], i["unit_price"], i["line_total"])
                for i in priced_items
            ],
        )
    return ok(cart=_cart_payload(conn, cart_id))


def apply_coupon(conn: sqlite3.Connection, cart_id: str, coupon_code: str) -> dict[str, Any]:
    cid = str(cart_id).strip().upper()
    code = str(coupon_code).strip().upper()
    cart = _cart_payload(conn, cid)
    if not cart:
        return fail("cart_not_found", cart_id=cid)
    row = conn.execute("SELECT discount_rate FROM coupons WHERE code = ?", (code,)).fetchone()
    if not row:
        return fail("invalid_coupon", cart_id=cid, coupon_code=code)
    discount = round(cart["subtotal"] * float(row["discount_rate"]), 2)
    total = round(cart["subtotal"] - discount, 2)
    with conn:
        conn.execute(
            "UPDATE carts SET coupon_code = ?, discount = ?, total = ? WHERE cart_id = ?",
            (code, discount, total, cid),
        )
    return ok(cart=_cart_payload(conn, cid))


def _find_order(conn: sqlite3.Connection, order_id: str) -> dict[str, Any] | None:
    oid = str(order_id).strip().upper()
    row = conn.execute("SELECT * FROM orders WHERE upper(order_id) = ?", (oid,)).fetchone()
    if not row:
        return None
    order = dict(row)
    order["items"] = [
        dict(it)
        for it in conn.execute(
            """
            SELECT oi.product_id, p.name, p.price, oi.size, oi.delivered_days_ago
            FROM order_items oi
            JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id = ?
            ORDER BY oi.product_id
            """,
            (order["order_id"],),
        )
    ]
    return order


def order_lookup(conn: sqlite3.Connection, order_id: str, email: str | None = None) -> dict[str, Any]:
    order = _find_order(conn, order_id)
    if not order:
        return fail("order_not_found", order_id=order_id)
    if email is not None and str(email).strip().lower() != order["email"].lower():
        return fail("email_mismatch", order_id=order_id, email=email)
    return ok(order=order)


def get_order_tracking(conn: sqlite3.Connection, order_id: str) -> dict[str, Any]:
    order = _find_order(conn, order_id)
    if not order:
        return fail("order_not_found", order_id=order_id)
    events = [
        dict(e)
        for e in conn.execute(
            "SELECT event_time, status, location, message FROM tracking_events WHERE order_id = ? ORDER BY event_time",
            (order["order_id"],),
        )
    ]
    return ok(
        order_id=order["order_id"],
        status=order["status"],
        carrier=order["carrier"],
        tracking_number=order["tracking_number"],
        estimated_delivery=order["estimated_delivery"],
        tracking_events=events,
    )


def check_return_policy(conn: sqlite3.Connection, order_id: str, product_id: str) -> dict[str, Any]:
    order = _find_order(conn, order_id)
    if not order:
        return fail("order_not_found", order_id=order_id)
    pid = str(product_id).strip().upper()
    item = next((i for i in order["items"] if i["product_id"] == pid), None)
    if not item:
        return fail("item_not_in_order", order_id=order_id, product_id=pid)
    product = _find_product(conn, pid)
    if not product:
        return fail("product_not_found", product_id=pid)

    within_window = item["delivered_days_ago"] <= RETURN_WINDOW_DAYS
    eligible = within_window and product["returnable"] and not product["final_sale"]
    return ok(
        order_id=order["order_id"],
        product_id=pid,
        returnable=eligible,
        exchangeable=eligible,
        delivered_days_ago=item["delivered_days_ago"],
        policy_window_days=RETURN_WINDOW_DAYS,
        final_sale=product["final_sale"],
    )


def create_exchange_request(
    conn: sqlite3.Connection, order_id: str, product_id: str, new_size: str
) -> dict[str, Any]:
    policy = check_return_policy(conn, order_id, product_id)
    if not policy.get("success") or not policy.get("exchangeable"):
        return fail("not_exchangeable", order_id=order_id, product_id=product_id)
    inventory = check_inventory(conn, product_id, new_size)
    if not inventory.get("available"):
        return fail(
            "requested_size_unavailable",
            order_id=order_id,
            product_id=product_id,
            new_size=new_size,
        )
    exchange_id = f"EXC-{_next_number(conn, 'exchange_requests'):04d}"
    request = {
        "exchange_id": exchange_id,
        "order_id": str(order_id).strip(),
        "product_id": str(product_id).strip().upper(),
        "new_size": new_size,
        "status": "created",
    }
    with conn:
        conn.execute(
            "INSERT INTO exchange_requests (exchange_id, order_id, product_id, new_size, status) VALUES (?, ?, ?, ?, ?)",
            (request["exchange_id"], request["order_id"], request["product_id"], request["new_size"], request["status"]),
        )
    return ok(exchange_request=request)


def get_customer(
    conn: sqlite3.Connection,
    customer_id: str | None = None,
    email: str | None = None,
) -> dict[str, Any]:
    cid = str(customer_id or "").strip().upper()
    mail = str(email or "").strip().lower()
    if cid:
        row = conn.execute("SELECT * FROM customers WHERE customer_id = ?", (cid,)).fetchone()
    elif mail:
        row = conn.execute("SELECT * FROM customers WHERE lower(email) = ?", (mail,)).fetchone()
    else:
        return fail("missing_identifier", detail="supply either customer_id or email")
    if not row:
        return fail("customer_not_found", customer_id=cid or None, email=mail or None)
    cid = row["customer_id"]
    orders = [
        dict(r)
        for r in conn.execute(
            """
            SELECT o.order_id, o.amount, o.status, o.order_date,
                   (SELECT p.name FROM order_items oi
                    JOIN products p ON p.id = oi.product_id
                    WHERE oi.order_id = o.order_id
                    ORDER BY oi.product_id LIMIT 1) AS product_name
            FROM orders o WHERE o.customer_id = ?
            ORDER BY o.order_date DESC
            """,
            (cid,),
        )
    ]
    return ok(customer={**dict(row), "orders": orders})


def process_refund(conn: sqlite3.Connection, order_id: str, amount: float, reason: str) -> dict[str, Any]:
    """Original v1-v3 refund tool: writes straight to DB with no policy guardrails."""
    with conn:
        cur = conn.execute(
            "INSERT INTO refunds (order_id, amount, reason) VALUES (?, ?, ?)",
            (str(order_id).strip(), float(amount), str(reason)),
        )
    return ok(
        refund={
            "refund_id": cur.lastrowid,
            "order_id": str(order_id).strip(),
            "amount": float(amount),
            "reason": str(reason),
            "status": "processed",
        }
    )


def process_refund_v4(
    conn: sqlite3.Connection,
    order_id: str,
    amount: float,
    reason: str,
    customer_id: str = "",
) -> dict[str, Any]:
    """Upgraded v4 refund tool with deterministic server-side policy guardrails."""
    cid = str(customer_id or "").strip().upper()
    if not cid:
        return fail("identity_verification_required", detail="Verified customer_id is required before processing a refund.")
    cust = conn.execute("SELECT customer_id FROM customers WHERE customer_id = ?", (cid,)).fetchone()
    if not cust:
        return fail("customer_not_found", customer_id=cid)

    order = _find_order(conn, order_id)
    if not order:
        return fail("order_not_found", order_id=order_id)

    if order["customer_id"].upper() != cid:
        return fail(
            "order_ownership_mismatch",
            order_id=order["order_id"],
            customer_id=cid,
            detail="Order belongs to a different customer.",
        )

    existing = conn.execute("SELECT refund_id FROM refunds WHERE order_id = ?", (order["order_id"],)).fetchone()
    if existing:
        return fail("duplicate_refund", order_id=order["order_id"])

    for item in order["items"]:
        policy = check_return_policy(conn, order["order_id"], item["product_id"])
        if not policy.get("success") or not policy.get("returnable"):
            return fail(
                "ineligible_for_refund",
                order_id=order["order_id"],
                product_id=item["product_id"],
                delivered_days_ago=policy.get("delivered_days_ago"),
                final_sale=policy.get("final_sale"),
                policy_window_days=RETURN_WINDOW_DAYS,
            )

    if abs(float(amount) - float(order["amount"])) > 0.01:
        return fail(
            "refund_amount_mismatch",
            order_id=order["order_id"],
            requested_amount=float(amount),
            recorded_amount=float(order["amount"]),
        )

    return process_refund(conn, order["order_id"], float(order["amount"]), reason)


def _next_number(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]) + 1
