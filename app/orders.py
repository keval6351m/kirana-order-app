import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from app.db import milli_to_units_str, paise_to_rupees_str, transaction

WHOLE_NUMBER_UNITS = frozenset(
    {"packet", "packets", "pkt", "pkts", "piece", "pieces", "pc", "pcs", "pack", "packs"}
)


@dataclass
class OrderResult:
    ok: bool
    code: str
    message: str
    order: dict[str, Any] | None = None
    item: dict[str, Any] | None = None
    available_milli: int | None = None
    max_orderable_milli: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def is_whole_unit(unit: str) -> bool:
    return unit.strip().lower() in WHOLE_NUMBER_UNITS


def compute_amount_paise(price_paise: int, qty_milli: int) -> int:
    value = (Decimal(price_paise) * Decimal(qty_milli)) / Decimal(1000)
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _validate_qty(qty_milli: int, unit: str) -> str | None:
    if isinstance(qty_milli, bool) or not isinstance(qty_milli, int):
        return "Quantity must be an integer in thousandths."
    if qty_milli <= 0:
        return "Quantity must be greater than zero."
    if is_whole_unit(unit) and qty_milli % 1000 != 0:
        return f"{unit.capitalize()} quantity must be a whole number."
    return None


def _get_product(db: sqlite3.Connection, store_id: int, product_id: int) -> sqlite3.Row | None:
    return db.execute(
        "SELECT id, store_id, name, unit, price, stock FROM products WHERE id = ? AND store_id = ?",
        (product_id, store_id),
    ).fetchone()


def _get_open_order(db: sqlite3.Connection, store_id: int, phone: str) -> sqlite3.Row | None:
    return db.execute(
        """
        SELECT id, store_id, phone, status, created_at, updated_at
        FROM orders
        WHERE store_id = ? AND phone = ? AND status = 'new'
        """,
        (store_id, phone),
    ).fetchone()


def _get_or_create_open_order(db: sqlite3.Connection, store_id: int, phone: str) -> int:
    existing = _get_open_order(db, store_id, phone)
    if existing is not None:
        return int(existing["id"])
    cur = db.execute(
        "INSERT INTO orders (store_id, phone, status) VALUES (?, ?, 'new')",
        (store_id, phone),
    )
    return int(cur.lastrowid)


def _fetch_order_summary(db: sqlite3.Connection, store_id: int, order_id: int) -> dict[str, Any] | None:
    order = db.execute(
        """
        SELECT id, store_id, phone, status, created_at, updated_at
        FROM orders
        WHERE id = ? AND store_id = ?
        """,
        (order_id, store_id),
    ).fetchone()
    if order is None:
        return None

    rows = db.execute(
        """
        SELECT oi.product_id, p.name, p.unit, p.price, oi.qty, oi.amount
        FROM order_items oi
        JOIN products p
          ON p.id = oi.product_id AND p.store_id = oi.store_id
        WHERE oi.order_id = ? AND oi.store_id = ?
        ORDER BY p.name
        """,
        (order_id, store_id),
    ).fetchall()

    items: list[dict[str, Any]] = []
    total_paise = 0
    for row in rows:
        total_paise += int(row["amount"])
        items.append(
            {
                "product_id": int(row["product_id"]),
                "name": row["name"],
                "unit": row["unit"],
                "price_paise": int(row["price"]),
                "qty_milli": int(row["qty"]),
                "amount_paise": int(row["amount"]),
            }
        )

    return {
        "order_id": int(order["id"]),
        "store_id": int(order["store_id"]),
        "phone": order["phone"],
        "status": order["status"],
        "items": items,
        "total_paise": total_paise,
        "created_at": order["created_at"],
        "updated_at": order["updated_at"],
    }


def _find_order_item(
    db: sqlite3.Connection, store_id: int, order_id: int, product_id: int
) -> sqlite3.Row | None:
    return db.execute(
        """
        SELECT order_id, store_id, product_id, qty, amount
        FROM order_items
        WHERE order_id = ? AND store_id = ? AND product_id = ?
        """,
        (order_id, store_id, product_id),
    ).fetchone()


def _format_qty_unit(qty_milli: int, unit: str) -> str:
    return f"{milli_to_units_str(qty_milli)} {unit}"


def _format_insufficient_msg(name: str, available_milli: int, unit: str) -> str:
    left = _format_qty_unit(available_milli, unit)
    if available_milli == 0:
        return f"Sorry, {name} is out of stock."
    return f"Only {left} of {name} is left. Would you like {left}?"


def add_item_tx(
    db: sqlite3.Connection,
    store_id: int,
    phone: str,
    product_id: int,
    qty_milli: int,
) -> OrderResult:
    product = _get_product(db, store_id, product_id)
    if product is None:
        return OrderResult(ok=False, code="product_not_found", message="Product not found in this store.")

    qty_error = _validate_qty(qty_milli, product["unit"])
    if qty_error:
        return OrderResult(ok=False, code="invalid_qty", message=qty_error)

    # Atomic check and decrement stock in a single UPDATE filtered by store_id.
    cur = db.execute(
        """
        UPDATE products
        SET stock = stock - ?
        WHERE id = ? AND store_id = ? AND stock >= ?
        """,
        (qty_milli, product_id, store_id, qty_milli),
    )
    if cur.rowcount == 0:
        current_stock = int(
            db.execute(
                "SELECT stock FROM products WHERE id = ? AND store_id = ?",
                (product_id, store_id),
            ).fetchone()["stock"]
        )
        return OrderResult(
            ok=False,
            code="insufficient_stock",
            message=_format_insufficient_msg(product["name"], current_stock, product["unit"]),
            item={
                "product_id": int(product["id"]),
                "name": product["name"],
                "unit": product["unit"],
                "price_paise": int(product["price"]),
                "requested_milli": qty_milli,
            },
            available_milli=current_stock,
            max_orderable_milli=current_stock,
        )

    # Price always comes from the database, never from the caller or LLM.
    price_paise = int(
        db.execute(
            "SELECT price FROM products WHERE id = ? AND store_id = ?",
            (product_id, store_id),
        ).fetchone()["price"]
    )

    order_id = _get_or_create_open_order(db, store_id, phone)
    existing_item = _find_order_item(db, store_id, order_id, product_id)
    if existing_item is not None:
        new_qty_milli = int(existing_item["qty"]) + qty_milli
        new_amount_paise = compute_amount_paise(price_paise, new_qty_milli)
        db.execute(
            """
            UPDATE order_items
            SET qty = ?, amount = ?
            WHERE order_id = ? AND store_id = ? AND product_id = ?
            """,
            (new_qty_milli, new_amount_paise, order_id, store_id, product_id),
        )
    else:
        new_qty_milli = qty_milli
        new_amount_paise = compute_amount_paise(price_paise, new_qty_milli)
        db.execute(
            """
            INSERT INTO order_items (order_id, store_id, product_id, qty, amount)
            VALUES (?, ?, ?, ?, ?)
            """,
            (order_id, store_id, product_id, new_qty_milli, new_amount_paise),
        )

    db.execute(
        "UPDATE orders SET updated_at = datetime('now') WHERE id = ? AND store_id = ?",
        (order_id, store_id),
    )

    summary = _fetch_order_summary(db, store_id, order_id)
    total_str = paise_to_rupees_str(summary["total_paise"])
    return OrderResult(
        ok=True,
        code="added",
        message=f"Added {_format_qty_unit(qty_milli, product['unit'])} {product['name']}. Total Rs {total_str}.",
        order=summary,
        item={
            "product_id": int(product["id"]),
            "name": product["name"],
            "unit": product["unit"],
            "price_paise": price_paise,
            "qty_milli": new_qty_milli,
            "amount_paise": new_amount_paise,
        },
    )


def set_item_qty_tx(
    db: sqlite3.Connection,
    store_id: int,
    phone: str,
    product_id: int,
    new_qty_milli: int,
) -> OrderResult:
    product = _get_product(db, store_id, product_id)
    if product is None:
        return OrderResult(ok=False, code="product_not_found", message="Product not found in this store.")

    qty_error = _validate_qty(new_qty_milli, product["unit"])
    if qty_error:
        return OrderResult(ok=False, code="invalid_qty", message=qty_error)

    open_order = _get_open_order(db, store_id, phone)
    if open_order is None:
        return add_item_tx(db, store_id, phone, product_id, new_qty_milli)

    order_id = int(open_order["id"])
    existing_item = _find_order_item(db, store_id, order_id, product_id)
    if existing_item is None:
        return add_item_tx(db, store_id, phone, product_id, new_qty_milli)

    old_qty_milli = int(existing_item["qty"])
    delta_milli = new_qty_milli - old_qty_milli
    if delta_milli > 0:
        cur = db.execute(
            """
            UPDATE products
            SET stock = stock - ?
            WHERE id = ? AND store_id = ? AND stock >= ?
            """,
            (delta_milli, product_id, store_id, delta_milli),
        )
        if cur.rowcount == 0:
            current_stock = int(
                db.execute(
                    "SELECT stock FROM products WHERE id = ? AND store_id = ?",
                    (product_id, store_id),
                ).fetchone()["stock"]
            )
            max_orderable = current_stock + old_qty_milli
            return OrderResult(
                ok=False,
                code="insufficient_stock",
                message=_format_insufficient_msg(product["name"], max_orderable, product["unit"]),
                order=_fetch_order_summary(db, store_id, order_id),
                item={
                    "product_id": int(product["id"]),
                    "name": product["name"],
                    "unit": product["unit"],
                    "price_paise": int(product["price"]),
                    "qty_milli": old_qty_milli,
                    "requested_milli": new_qty_milli,
                },
                available_milli=current_stock,
                max_orderable_milli=max_orderable,
            )
    elif delta_milli < 0:
        db.execute(
            "UPDATE products SET stock = stock + ? WHERE id = ? AND store_id = ?",
            (-delta_milli, product_id, store_id),
        )

    price_paise = int(
        db.execute(
            "SELECT price FROM products WHERE id = ? AND store_id = ?",
            (product_id, store_id),
        ).fetchone()["price"]
    )
    new_amount_paise = compute_amount_paise(price_paise, new_qty_milli)
    db.execute(
        """
        UPDATE order_items
        SET qty = ?, amount = ?
        WHERE order_id = ? AND store_id = ? AND product_id = ?
        """,
        (new_qty_milli, new_amount_paise, order_id, store_id, product_id),
    )
    db.execute(
        "UPDATE orders SET updated_at = datetime('now') WHERE id = ? AND store_id = ?",
        (order_id, store_id),
    )

    summary = _fetch_order_summary(db, store_id, order_id)
    total_str = paise_to_rupees_str(summary["total_paise"])
    return OrderResult(
        ok=True,
        code="updated",
        message=f"Updated {product['name']} to {_format_qty_unit(new_qty_milli, product['unit'])}. Total Rs {total_str}.",
        order=summary,
        item={
            "product_id": int(product["id"]),
            "name": product["name"],
            "unit": product["unit"],
            "price_paise": price_paise,
            "qty_milli": new_qty_milli,
            "amount_paise": new_amount_paise,
        },
    )


def remove_item_tx(
    db: sqlite3.Connection,
    store_id: int,
    phone: str,
    product_id: int,
) -> OrderResult:
    product = _get_product(db, store_id, product_id)
    if product is None:
        return OrderResult(ok=False, code="product_not_found", message="Product not found in this store.")

    open_order = _get_open_order(db, store_id, phone)
    if open_order is None:
        return OrderResult(ok=False, code="no_open_order", message="No open order found.")

    order_id = int(open_order["id"])
    existing_item = _find_order_item(db, store_id, order_id, product_id)
    if existing_item is None:
        return OrderResult(
            ok=False,
            code="item_not_in_order",
            message=f"{product['name']} is not in your open order.",
            order=_fetch_order_summary(db, store_id, order_id),
        )

    removed_qty_milli = int(existing_item["qty"])
    removed_amount_paise = int(existing_item["amount"])
    db.execute(
        "UPDATE products SET stock = stock + ? WHERE id = ? AND store_id = ?",
        (removed_qty_milli, product_id, store_id),
    )

    item_count = int(
        db.execute(
            "SELECT COUNT(*) FROM order_items WHERE order_id = ? AND store_id = ?",
            (order_id, store_id),
        ).fetchone()[0]
    )

    if item_count == 1:
        # Keep the last item row with its last quantity and cancel the order (no qty=0 rows).
        db.execute(
            """
            UPDATE orders
            SET status = 'cancelled', updated_at = datetime('now')
            WHERE id = ? AND store_id = ? AND status = 'new'
            """,
            (order_id, store_id),
        )
        summary = _fetch_order_summary(db, store_id, order_id)
        return OrderResult(
            ok=True,
            code="order_cancelled_last_item",
            message=f"Removed {product['name']}. Your order is now cancelled.",
            order=summary,
            item={
                "product_id": int(product["id"]),
                "name": product["name"],
                "unit": product["unit"],
                "qty_milli": removed_qty_milli,
                "amount_paise": removed_amount_paise,
            },
        )

    db.execute(
        "DELETE FROM order_items WHERE order_id = ? AND store_id = ? AND product_id = ?",
        (order_id, store_id, product_id),
    )
    db.execute(
        "UPDATE orders SET updated_at = datetime('now') WHERE id = ? AND store_id = ?",
        (order_id, store_id),
    )

    summary = _fetch_order_summary(db, store_id, order_id)
    total_str = paise_to_rupees_str(summary["total_paise"])
    return OrderResult(
        ok=True,
        code="removed",
        message=f"Removed {product['name']}. Total Rs {total_str}.",
        order=summary,
        item={
            "product_id": int(product["id"]),
            "name": product["name"],
            "unit": product["unit"],
            "qty_milli": removed_qty_milli,
            "amount_paise": removed_amount_paise,
        },
    )


def cancel_order_tx(db: sqlite3.Connection, store_id: int, phone: str) -> OrderResult:
    open_order = _get_open_order(db, store_id, phone)
    if open_order is None:
        return OrderResult(ok=False, code="no_open_order", message="No open order to cancel.")

    order_id = int(open_order["id"])
    items = db.execute(
        "SELECT product_id, qty FROM order_items WHERE order_id = ? AND store_id = ?",
        (order_id, store_id),
    ).fetchall()

    for item in items:
        db.execute(
            "UPDATE products SET stock = stock + ? WHERE id = ? AND store_id = ?",
            (int(item["qty"]), int(item["product_id"]), store_id),
        )

    db.execute(
        """
        UPDATE orders
        SET status = 'cancelled', updated_at = datetime('now')
        WHERE id = ? AND store_id = ? AND status = 'new'
        """,
        (order_id, store_id),
    )

    summary = _fetch_order_summary(db, store_id, order_id)
    return OrderResult(
        ok=True,
        code="cancelled",
        message=f"Order #{order_id} cancelled.",
        order=summary,
    )


def get_open_order_tx(db: sqlite3.Connection, store_id: int, phone: str) -> OrderResult:
    open_order = _get_open_order(db, store_id, phone)
    if open_order is None:
        return OrderResult(ok=True, code="no_open_order", message="You have no open order.", order=None)

    summary = _fetch_order_summary(db, store_id, int(open_order["id"]))
    total_str = paise_to_rupees_str(summary["total_paise"])
    return OrderResult(
        ok=True,
        code="ok",
        message=f"Your order total is Rs {total_str}.",
        order=summary,
    )


def mark_order_done_tx(db: sqlite3.Connection, store_id: int, order_id: int) -> OrderResult:
    order = db.execute(
        "SELECT id, store_id, phone, status FROM orders WHERE id = ? AND store_id = ?",
        (order_id, store_id),
    ).fetchone()
    if order is None:
        return OrderResult(ok=False, code="order_not_found", message="Order not found in this store.")
    if order["status"] == "done":
        return OrderResult(
            ok=False,
            code="already_done",
            message="Order is already marked done.",
            order=_fetch_order_summary(db, store_id, order_id),
        )
    if order["status"] == "cancelled":
        return OrderResult(
            ok=False,
            code="order_cancelled",
            message="Cancelled order cannot be marked done.",
            order=_fetch_order_summary(db, store_id, order_id),
        )

    db.execute(
        """
        UPDATE orders
        SET status = 'done', updated_at = datetime('now')
        WHERE id = ? AND store_id = ? AND status = 'new'
        """,
        (order_id, store_id),
    )
    return OrderResult(
        ok=True,
        code="done",
        message=f"Order #{order_id} marked done.",
        order=_fetch_order_summary(db, store_id, order_id),
    )


def add_item(
    store_id: int,
    phone: str,
    product_id: int,
    qty_milli: int,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return add_item_tx(db, store_id, phone, product_id, qty_milli)


def set_item_qty(
    store_id: int,
    phone: str,
    product_id: int,
    new_qty_milli: int,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return set_item_qty_tx(db, store_id, phone, product_id, new_qty_milli)


def remove_item(
    store_id: int,
    phone: str,
    product_id: int,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return remove_item_tx(db, store_id, phone, product_id)


def cancel_order(
    store_id: int,
    phone: str,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return cancel_order_tx(db, store_id, phone)


def get_open_order(
    store_id: int,
    phone: str,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return get_open_order_tx(db, store_id, phone)


def mark_order_done(
    store_id: int,
    order_id: int,
    db_path: str | Path | None = None,
) -> OrderResult:
    with transaction(db_path) as db:
        return mark_order_done_tx(db, store_id, order_id)
