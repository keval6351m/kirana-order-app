import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.db import connect
from app.orders import (
    add_item,
    cancel_order,
    get_open_order,
    mark_order_done,
    remove_item,
    set_item_qty,
)
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _setup_db(tmp_path: Path) -> tuple[Path, dict[str, int], dict[tuple[str, str], int]]:
    db_file = tmp_path / "kirana.db"
    seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR)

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
        return db_file, stores, products
    finally:
        conn.close()


def _get_stock(db_file: Path, store_id: int, product_id: int) -> int:
    conn = connect(db_file)
    try:
        return int(
            conn.execute(
                "SELECT stock FROM products WHERE id = ? AND store_id = ?",
                (product_id, store_id),
            ).fetchone()["stock"]
        )
    finally:
        conn.close()


def test_add_merges_into_single_open_order_and_uses_db_price(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    sharma = stores["sharma-kirana"]
    sugar = products[("sharma-kirana", "Sugar")]
    sunflower = products[("sharma-kirana", "Sunflower oil 1 L")]

    r1 = add_item(sharma, "5000000201", sugar, 2000, db_path=db_file)
    assert r1.ok is True
    assert r1.code == "added"
    assert r1.order["total_paise"] == 9200  # Rs 92
    assert _get_stock(db_file, sharma, sugar) == 48000

    # Follow-up item joins the same open order
    r2 = add_item(sharma, "5000000201", sunflower, 1000, db_path=db_file)
    assert r2.ok is True
    assert r2.order["order_id"] == r1.order["order_id"]
    assert r2.order["total_paise"] == 24700  # 92 + 155 = Rs 247
    assert _get_stock(db_file, sharma, sunflower) == 11000

    # Adding same product again updates the existing row instead of duplicating
    r3 = add_item(sharma, "5000000201", sugar, 500, db_path=db_file)  # +0.5 kg
    assert r3.ok is True
    assert r3.order["order_id"] == r1.order["order_id"]
    sugar_item = next(i for i in r3.order["items"] if i["product_id"] == sugar)
    assert sugar_item["qty_milli"] == 2500
    assert sugar_item["amount_paise"] == 11500  # 2.5 * 46 = Rs 115
    assert r3.order["total_paise"] == 27000  # 115 + 155 = Rs 270
    assert _get_stock(db_file, sharma, sugar) == 47500

    # Show open order total
    shown = get_open_order(sharma, "5000000201", db_path=db_file)
    assert shown.ok is True
    assert shown.order["order_id"] == r1.order["order_id"]
    assert shown.order["total_paise"] == 27000


def test_insufficient_stock_saves_nothing_and_reports_remaining(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    patel = stores["patel-store"]
    bread = products[("patel-store", "Bread")]  # stock = 4

    res = add_item(patel, "5000000202", bread, 6000, db_path=db_file)
    assert res.ok is False
    assert res.code == "insufficient_stock"
    assert res.available_milli == 4000
    assert "4 packet" in res.message
    assert _get_stock(db_file, patel, bread) == 4000

    # No open order should have been created
    assert get_open_order(patel, "5000000202", db_path=db_file).order is None


def test_set_qty_increase_decrease_and_short_stock(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    patel = stores["patel-store"]
    bread = products[("patel-store", "Bread")]  # stock = 4

    add_item(patel, "5000000203", bread, 2000, db_path=db_file)
    assert _get_stock(db_file, patel, bread) == 2000

    # Lower qty: 2 -> 1 returns 1 packet to stock
    low = set_item_qty(patel, "5000000203", bread, 1000, db_path=db_file)
    assert low.ok is True
    assert low.code == "updated"
    assert low.order["total_paise"] == 4500
    assert _get_stock(db_file, patel, bread) == 3000

    # Increase qty beyond total available: 1 -> 5 (only 3 left in shelf = max 4 total)
    too_many = set_item_qty(patel, "5000000203", bread, 5000, db_path=db_file)
    assert too_many.ok is False
    assert too_many.code == "insufficient_stock"
    assert too_many.available_milli == 3000
    assert too_many.max_orderable_milli == 4000
    assert _get_stock(db_file, patel, bread) == 3000  # unchanged
    assert too_many.order["items"][0]["qty_milli"] == 1000  # unchanged

    # Increase qty within available: 1 -> 4 leaves stock 0
    exact = set_item_qty(patel, "5000000203", bread, 4000, db_path=db_file)
    assert exact.ok is True
    assert exact.order["total_paise"] == 18000
    assert _get_stock(db_file, patel, bread) == 0


def test_remove_item_returns_stock_and_removing_last_item_cancels_keeping_row(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    sharma = stores["sharma-kirana"]
    sugar = products[("sharma-kirana", "Sugar")]
    toor = products[("sharma-kirana", "Toor dal")]

    r1 = add_item(sharma, "5000000204", sugar, 2000, db_path=db_file)
    add_item(sharma, "5000000204", toor, 1000, db_path=db_file)
    order_id = r1.order["order_id"]

    # Remove one of two items -> deletes that row, returns stock, order stays 'new'
    rm1 = remove_item(sharma, "5000000204", sugar, db_path=db_file)
    assert rm1.ok is True
    assert rm1.code == "removed"
    assert rm1.order["status"] == "new"
    assert len(rm1.order["items"]) == 1
    assert _get_stock(db_file, sharma, sugar) == 50000

    # Remove the LAST item -> cancels order, returns stock, keeps item row with last qty
    rm2 = remove_item(sharma, "5000000204", toor, db_path=db_file)
    assert rm2.ok is True
    assert rm2.code == "order_cancelled_last_item"
    assert rm2.order["status"] == "cancelled"
    assert len(rm2.order["items"]) == 1
    assert rm2.order["items"][0]["product_id"] == toor
    assert rm2.order["items"][0]["qty_milli"] == 1000
    assert _get_stock(db_file, sharma, toor) == 20000

    # Confirm DB has no qty=0 rows and order_id is cancelled
    conn = connect(db_file)
    try:
        zero_rows = conn.execute(
            "SELECT COUNT(*) FROM order_items WHERE store_id = ? AND qty = 0", (sharma,)
        ).fetchone()[0]
        assert zero_rows == 0
        kept = conn.execute(
            "SELECT qty, amount FROM order_items WHERE store_id = ? AND order_id = ?",
            (sharma, order_id),
        ).fetchall()
        assert len(kept) == 1
        assert kept[0]["qty"] == 1000
        assert kept[0]["amount"] == 15000
    finally:
        conn.close()


def test_cancel_returns_stock_for_all_items_and_keeps_rows(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    sharma = stores["sharma-kirana"]
    sugar = products[("sharma-kirana", "Sugar")]
    moong = products[("sharma-kirana", "Moong dal")]

    r1 = add_item(sharma, "5000000205", sugar, 3000, db_path=db_file)
    add_item(sharma, "5000000205", moong, 500, db_path=db_file)
    assert _get_stock(db_file, sharma, sugar) == 47000
    assert _get_stock(db_file, sharma, moong) == 14500

    cancelled = cancel_order(sharma, "5000000205", db_path=db_file)
    assert cancelled.ok is True
    assert cancelled.code == "cancelled"
    assert cancelled.order["status"] == "cancelled"
    assert len(cancelled.order["items"]) == 2
    assert _get_stock(db_file, sharma, sugar) == 50000
    assert _get_stock(db_file, sharma, moong) == 15000

    # No open order now; cancelling again fails cleanly
    again = cancel_order(sharma, "5000000205", db_path=db_file)
    assert again.ok is False
    assert again.code == "no_open_order"

    # A cancelled order cannot be marked done
    done_res = mark_order_done(sharma, r1.order["order_id"], db_path=db_file)
    assert done_res.ok is False
    assert done_res.code == "order_cancelled"


def test_done_order_cannot_be_changed_and_next_item_starts_new_order(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    sharma = stores["sharma-kirana"]
    sugar = products[("sharma-kirana", "Sugar")]

    r1 = add_item(sharma, "5000000206", sugar, 2000, db_path=db_file)
    order1_id = r1.order["order_id"]

    done = mark_order_done(sharma, order1_id, db_path=db_file)
    assert done.ok is True
    assert done.order["status"] == "done"

    # Marking done again fails cleanly
    assert mark_order_done(sharma, order1_id, db_path=db_file).code == "already_done"

    # Removing or cancelling does not touch the done order
    assert remove_item(sharma, "5000000206", sugar, db_path=db_file).code == "no_open_order"
    assert cancel_order(sharma, "5000000206", db_path=db_file).code == "no_open_order"

    # New item creates a brand-new order_id; old done order stays intact
    r2 = add_item(sharma, "5000000206", sugar, 1000, db_path=db_file)
    assert r2.ok is True
    assert r2.order["order_id"] != order1_id

    conn = connect(db_file)
    try:
        old_order = conn.execute(
            "SELECT status FROM orders WHERE id = ? AND store_id = ?", (order1_id, sharma)
        ).fetchone()
        old_item = conn.execute(
            "SELECT qty FROM order_items WHERE order_id = ? AND store_id = ?", (order1_id, sharma)
        ).fetchone()
        assert old_order["status"] == "done"
        assert old_item["qty"] == 2000
    finally:
        conn.close()


def test_unit_rules_whole_for_packet_piece_decimal_for_kg(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    patel = stores["patel-store"]
    eggs = products[("patel-store", "Eggs")]
    bread = products[("patel-store", "Bread")]
    sugar = products[("patel-store", "Sugar")]

    assert add_item(patel, "5000000207", eggs, 500, db_path=db_file).code == "invalid_qty"
    assert add_item(patel, "5000000207", bread, 1500, db_path=db_file).code == "invalid_qty"
    assert add_item(patel, "5000000207", sugar, 0, db_path=db_file).code == "invalid_qty"
    assert add_item(patel, "5000000207", sugar, -1000, db_path=db_file).code == "invalid_qty"

    ok_kg = add_item(patel, "5000000207", sugar, 500, db_path=db_file)  # 0.5 kg
    assert ok_kg.ok is True
    assert ok_kg.order["total_paise"] == 2200  # 0.5 * 44 = Rs 22
    assert _get_stock(db_file, patel, sugar) == 59500


def test_one_store_cannot_use_another_stores_product_or_order(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    sharma = stores["sharma-kirana"]
    patel = stores["patel-store"]
    patel_bread = products[("patel-store", "Bread")]
    sharma_sugar = products[("sharma-kirana", "Sugar")]

    # Sharma trying to add/set/remove Patel's Bread must fail
    assert add_item(sharma, "5000000208", patel_bread, 1000, db_path=db_file).code == "product_not_found"
    assert set_item_qty(sharma, "5000000208", patel_bread, 1000, db_path=db_file).code == "product_not_found"
    assert remove_item(sharma, "5000000208", patel_bread, db_path=db_file).code == "product_not_found"
    assert _get_stock(db_file, patel, patel_bread) == 4000

    # Patel trying to mark Sharma's order done must fail
    sharma_order = add_item(sharma, "5000000208", sharma_sugar, 1000, db_path=db_file)
    assert mark_order_done(patel, sharma_order.order["order_id"], db_path=db_file).code == "order_not_found"
    assert get_open_order(sharma, "5000000208", db_path=db_file).order["status"] == "new"


def test_two_customers_buying_last_stock_concurrently(tmp_path):
    db_file, stores, products = _setup_db(tmp_path)
    patel = stores["patel-store"]
    bread = products[("patel-store", "Bread")]  # stock = 4 packets

    # Both customers try to buy 3 packets simultaneously when only 4 are left.
    barrier = threading.Barrier(2)

    def buy(phone: str):
        barrier.wait()
        return add_item(patel, phone, bread, 3000, db_path=db_file)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(buy, ["5000000301", "5000000302"]))

    successes = [r for r in results if r.ok]
    failures = [r for r in results if not r.ok]

    assert len(successes) == 1
    assert len(failures) == 1
    assert failures[0].code == "insufficient_stock"
    assert failures[0].available_milli == 1000  # only 1 packet left
    assert _get_stock(db_file, patel, bread) == 1000

    conn = connect(db_file)
    try:
        order_count = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE store_id = ?", (patel,)
        ).fetchone()[0]
        assert order_count == 1
    finally:
        conn.close()
