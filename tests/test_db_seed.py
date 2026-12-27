import sqlite3
from pathlib import Path

import pytest

from app.db import (
    connect,
    hash_password,
    init_db,
    milli_to_units_str,
    paise_to_rupees_str,
    rupees_to_paise,
    units_to_milli,
    verify_password,
)
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def test_seed_loads_project_csvs_with_names_hashed_passwords_and_scaled_ints(tmp_path):
    db_file = tmp_path / "kirana.db"

    seeded = seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR)
    assert seeded is True

    conn = connect(db_file)
    try:
        stores = conn.execute("SELECT id, slug, name, email, pw_hash, api_key FROM stores ORDER BY slug").fetchall()
        assert len(stores) == 2

        by_slug = {row["slug"]: row for row in stores}
        assert by_slug["sharma-kirana"]["name"] == "Sharma Kirana"
        assert by_slug["sharma-kirana"]["email"] == "sharma@example.com"
        assert by_slug["sharma-kirana"]["api_key"] == "key-sharma"
        assert by_slug["sharma-kirana"]["pw_hash"] != "sharma-pass-1"
        assert verify_password("sharma-pass-1", by_slug["sharma-kirana"]["pw_hash"])
        assert not verify_password("wrong-pass", by_slug["sharma-kirana"]["pw_hash"])

        assert by_slug["patel-store"]["name"] == "Patel Store"
        assert by_slug["patel-store"]["api_key"] == "key-patel"
        assert verify_password("patel-pass-1", by_slug["patel-store"]["pw_hash"])

        sharma_id = by_slug["sharma-kirana"]["id"]
        patel_id = by_slug["patel-store"]["id"]

        sharma_products = conn.execute(
            "SELECT name, unit, price, stock FROM products WHERE store_id = ? ORDER BY name",
            (sharma_id,),
        ).fetchall()
        patel_products = conn.execute(
            "SELECT name, unit, price, stock FROM products WHERE store_id = ? ORDER BY name",
            (patel_id,),
        ).fetchall()
        assert len(sharma_products) == 8
        assert len(patel_products) == 6

        sugar = conn.execute(
            "SELECT price, stock FROM products WHERE store_id = ? AND name = 'Sugar'",
            (sharma_id,),
        ).fetchone()
        assert sugar["price"] == 4600
        assert sugar["stock"] == 50000

        bread = conn.execute(
            "SELECT price, stock FROM products WHERE store_id = ? AND name = 'Bread'",
            (patel_id,),
        ).fetchone()
        assert bread["price"] == 4500
        assert bread["stock"] == 4000
    finally:
        conn.close()


def test_seed_skips_when_stores_exist_and_preserves_stock(tmp_path):
    db_file = tmp_path / "kirana.db"
    assert seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR) is True

    conn = connect(db_file)
    try:
        sharma_id = conn.execute("SELECT id FROM stores WHERE slug = 'sharma-kirana'").fetchone()["id"]
        conn.execute(
            "UPDATE products SET stock = 48000 WHERE store_id = ? AND name = 'Sugar'",
            (sharma_id,),
        )
    finally:
        conn.close()

    assert seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR) is False

    conn = connect(db_file)
    try:
        sharma_id = conn.execute("SELECT id FROM stores WHERE slug = 'sharma-kirana'").fetchone()["id"]
        sugar_stock = conn.execute(
            "SELECT stock FROM products WHERE store_id = ? AND name = 'Sugar'",
            (sharma_id,),
        ).fetchone()["stock"]
        assert sugar_stock == 48000
    finally:
        conn.close()


def test_seed_trims_spaces_and_handles_decimals(tmp_path):
    db_file = tmp_path / "trimmed.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    (data_dir / "stores.csv").write_text(
        " store , name , email , password , api_key \n"
        " demo-shop , Demo Shop , Demo@Example.com ,  secret-1  ,  key-demo  \n"
        "   ,   ,   ,   ,   \n",
        encoding="utf-8-sig",
    )
    (data_dir / "products.csv").write_text(
        " store , product , unit , price , stock \n"
        " demo-shop , Loose Dal , kg , 125.5 , 12.75 \n",
        encoding="utf-8-sig",
    )

    assert seed_from_csv(db_path=db_file, data_dir=data_dir) is True

    conn = connect(db_file)
    try:
        store = conn.execute("SELECT id, slug, name, email, pw_hash, api_key FROM stores").fetchone()
        assert store["slug"] == "demo-shop"
        assert store["name"] == "Demo Shop"
        assert store["email"] == "demo@example.com"
        assert store["api_key"] == "key-demo"
        assert verify_password("secret-1", store["pw_hash"])

        prod = conn.execute(
            "SELECT name, unit, price, stock FROM products WHERE store_id = ?",
            (store["id"],),
        ).fetchone()
        assert prod["name"] == "Loose Dal"
        assert prod["unit"] == "kg"
        assert prod["price"] == 12550
        assert prod["stock"] == 12750
    finally:
        conn.close()


def test_seed_rolls_back_on_unknown_store_in_products_csv(tmp_path):
    db_file = tmp_path / "rollback.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    (data_dir / "stores.csv").write_text(
        "store,name,email,password,api_key\n"
        "shop-a,Shop A,a@example.com,pass-a,key-a\n",
        encoding="utf-8",
    )
    (data_dir / "products.csv").write_text(
        "store,product,unit,price,stock\n"
        "missing-shop,Sugar,kg,40,10\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="unknown store"):
        seed_from_csv(db_path=db_file, data_dir=data_dir)

    conn = connect(db_file)
    try:
        assert conn.execute("SELECT COUNT(*) FROM stores").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0
    finally:
        conn.close()


def test_schema_constraints_and_store_isolation(tmp_path):
    db_file = tmp_path / "constraints.db"
    assert seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR) is True

    conn = connect(db_file)
    try:
        sharma_id = conn.execute("SELECT id FROM stores WHERE slug = 'sharma-kirana'").fetchone()["id"]
        patel_id = conn.execute("SELECT id FROM stores WHERE slug = 'patel-store'").fetchone()["id"]
        patel_bread_id = conn.execute(
            "SELECT id FROM products WHERE store_id = ? AND name = 'Bread'",
            (patel_id,),
        ).fetchone()["id"]
        sharma_sugar_id = conn.execute(
            "SELECT id FROM products WHERE store_id = ? AND name = 'Sugar'",
            (sharma_id,),
        ).fetchone()["id"]

        order_id = conn.execute(
            "INSERT INTO orders (store_id, phone, status) VALUES (?, '5000000201', 'new')",
            (sharma_id,),
        ).lastrowid

        # Cross-store product inside order_items must be rejected by composite FK
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO order_items (order_id, store_id, product_id, qty, amount) VALUES (?, ?, ?, 1000, 4500)",
                (order_id, sharma_id, patel_bread_id),
            )

        # Zero quantity row must be rejected by CHECK (qty > 0)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO order_items (order_id, store_id, product_id, qty, amount) VALUES (?, ?, ?, 0, 0)",
                (order_id, sharma_id, sharma_sugar_id),
            )

        # Duplicate open ('new') order for same (store_id, phone) must be rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO orders (store_id, phone, status) VALUES (?, '5000000201', 'new')",
                (sharma_id,),
            )

        # Same phone can have an open order at a different store
        patel_order_id = conn.execute(
            "INSERT INTO orders (store_id, phone, status) VALUES (?, '5000000201', 'new')",
            (patel_id,),
        ).lastrowid
        assert patel_order_id != order_id

        # Same msg_id allowed across different stores, blocked within same store
        conn.execute(
            "INSERT INTO messages (store_id, msg_id, reply) VALUES (?, 'm1', 'Done A')",
            (sharma_id,),
        )
        conn.execute(
            "INSERT INTO messages (store_id, msg_id, reply) VALUES (?, 'm1', 'Done B')",
            (patel_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO messages (store_id, msg_id, reply) VALUES (?, 'm1', 'Dup')",
                (sharma_id,),
            )

        # Chats unique per (store_id, phone)
        conn.execute(
            "INSERT INTO chats (store_id, phone, history, pending) VALUES (?, '5000000201', '[]', NULL)",
            (sharma_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO chats (store_id, phone, history, pending) VALUES (?, '5000000201', '[]', NULL)",
                (sharma_id,),
            )
    finally:
        conn.close()


def test_scaling_and_password_helpers():
    assert rupees_to_paise("46") == 4600
    assert rupees_to_paise("45.5") == 4550
    assert paise_to_rupees_str(9200) == "92"
    assert paise_to_rupees_str(2250) == "22.5"
    assert paise_to_rupees_str(2255) == "22.55"

    assert units_to_milli("0.5") == 500
    assert units_to_milli("2") == 2000
    assert milli_to_units_str(500) == "0.5"
    assert milli_to_units_str(2000) == "2"

    with pytest.raises(ValueError):
        rupees_to_paise("10.123")
    with pytest.raises(ValueError):
        units_to_milli("1.2345")

    h1 = hash_password("pass123")
    h2 = hash_password("pass123")
    assert h1 != h2  # unique random salt per hash
    assert verify_password("pass123", h1)
    assert verify_password("pass123", h2)
    assert not verify_password("pass124", h1)
    assert not verify_password("pass123", "not-a-valid-hash")
