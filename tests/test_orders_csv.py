import csv
import io
from pathlib import Path

from fastapi.testclient import TestClient

from app import main as main_module
from app.db import connect
from app.orders import add_item, cancel_order, mark_order_done, remove_item
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _setup_env(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path, dict[str, int], dict[tuple[str, str], int]]:
    db_file = tmp_path / "kirana.db"
    seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR)
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("DATA_DIR", str(PROJECT_DATA_DIR))

    conn = connect(db_file)
    try:
        stores = {
            row["slug"]: int(row["id"])
            for row in conn.execute("SELECT id, slug FROM stores").fetchall()
        }
        products = {}
        for slug, sid in stores.items():
            for row in conn.execute(
                "SELECT id, name FROM products WHERE store_id = ?", (sid,)
            ).fetchall():
                products[(slug, row["name"])] = int(row["id"])
    finally:
        conn.close()

    return TestClient(main_module.app), db_file, stores, products


def _parse_csv(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_orders_csv_missing_or_wrong_key_gives_401(tmp_path, monkeypatch):
    client, _, _, _ = _setup_env(tmp_path, monkeypatch)

    assert client.get("/orders.csv").status_code == 401
    assert client.get("/orders.csv", headers={"X-API-Key": ""}).status_code == 401
    assert client.get("/orders.csv", headers={"X-API-Key": "   "}).status_code == 401
    assert client.get("/orders.csv", headers={"X-API-Key": "wrong-key"}).status_code == 401


def test_orders_csv_columns_isolation_formatting_and_statuses(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_env(tmp_path, monkeypatch)
    sharma = stores["sharma-kirana"]
    patel = stores["patel-store"]

    sugar = products[("sharma-kirana", "Sugar")]
    moong = products[("sharma-kirana", "Moong dal")]
    sunflower = products[("sharma-kirana", "Sunflower oil 1 L")]
    bread = products[("patel-store", "Bread")]

    # Sharma order 1 (new, 2 items sharing order_id)
    o1 = add_item(sharma, "5000000201", sugar, 2000, db_path=db_file).order["order_id"]
    add_item(sharma, "5000000201", moong, 500, db_path=db_file)

    # Sharma order 2 (done)
    o2 = add_item(sharma, "5000000202", sunflower, 1000, db_path=db_file).order["order_id"]
    mark_order_done(sharma, o2, db_path=db_file)

    # Sharma order 3 (cancelled by removing last item -> keeps last qty, no qty=0)
    o3 = add_item(sharma, "5000000203", sugar, 1000, db_path=db_file).order["order_id"]
    remove_item(sharma, "5000000203", sugar, db_path=db_file)

    # Sharma order 4 (cancelled explicitly)
    o4 = add_item(sharma, "5000000204", moong, 500, db_path=db_file).order["order_id"]
    cancel_order(sharma, "5000000204", db_path=db_file)

    # Patel order (must never appear under Sharma's key)
    p1 = add_item(patel, "5000000301", bread, 4000, db_path=db_file).order["order_id"]

    sharma_res = client.get("/orders.csv", headers={"X-API-Key": "key-sharma"})
    assert sharma_res.status_code == 200
    assert sharma_res.headers["content-type"].startswith("text/csv")

    sharma_rows = _parse_csv(sharma_res.text)
    assert sharma_rows[0] == ["order_id", "customer", "product", "qty", "amount", "status"]
    assert sharma_rows[1:] == [
        [str(o1), "5000000201", "Moong dal", "0.5", "60", "new"],
        [str(o1), "5000000201", "Sugar", "2", "92", "new"],
        [str(o2), "5000000202", "Sunflower oil 1 L", "1", "155", "done"],
        [str(o3), "5000000203", "Sugar", "1", "46", "cancelled"],
        [str(o4), "5000000204", "Moong dal", "0.5", "60", "cancelled"],
    ]

    patel_res = client.get("/orders.csv", headers={"X-API-Key": "key-patel"})
    assert patel_res.status_code == 200
    patel_rows = _parse_csv(patel_res.text)
    assert patel_rows == [
        ["order_id", "customer", "product", "qty", "amount", "status"],
        [str(p1), "5000000301", "Bread", "4", "180", "new"],
    ]


def test_orders_csv_formula_injection_protection(tmp_path, monkeypatch):
    client, db_file, stores, _ = _setup_env(tmp_path, monkeypatch)
    sharma = stores["sharma-kirana"]

    conn = connect(db_file)
    try:
        evil_prod = conn.execute(
            "INSERT INTO products (store_id, name, unit, price, stock) VALUES (?, ?, 'kg', 1000, 10000)",
            (sharma, "=SUM(1,1)"),
        ).lastrowid
    finally:
        conn.close()

    add_item(sharma, "=cmd|' /C calc'!A0", evil_prod, 1000, db_path=db_file)
    add_item(sharma, "+919999999999", evil_prod, 1000, db_path=db_file)
    add_item(sharma, "@evil", evil_prod, 1000, db_path=db_file)
    add_item(sharma, "-1+2", evil_prod, 1000, db_path=db_file)
    add_item(sharma, "  =1+1", evil_prod, 1000, db_path=db_file)

    res = client.get("/orders.csv", headers={"X-API-Key": "key-sharma"})
    assert res.status_code == 200
    rows = _parse_csv(res.text)[1:]
    assert len(rows) == 5

    customers = [r[1] for r in rows]
    assert customers == [
        "'=cmd|' /C calc'!A0",
        "'+919999999999",
        "'@evil",
        "'-1+2",
        "'  =1+1",
    ]
    assert all(r[2] == "'=SUM(1,1)" for r in rows)


def test_orders_csv_empty_store_returns_header_only(tmp_path, monkeypatch):
    client, _, _, _ = _setup_env(tmp_path, monkeypatch)

    res = client.get("/orders.csv", headers={"X-API-Key": "key-patel"})
    assert res.status_code == 200
    assert res.text == "order_id,customer,product,qty,amount,status\n"
