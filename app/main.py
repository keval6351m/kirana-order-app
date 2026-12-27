import csv
import hmac
import io
import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from app.db import connect, milli_to_units_str, paise_to_rupees_str, transaction
from app.llm import LLMError, ParsedAction, detect_fallback_language, parse_message
from app.orders import (
    add_item_tx,
    cancel_order_tx,
    get_open_order_tx,
    remove_item_tx,
    set_item_qty_tx,
)
from app.seed import seed_from_csv

MAX_HISTORY_MESSAGES = 12


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seed_from_csv()
    yield


app = FastAPI(title="Kirana Order App", lifespan=lifespan)


class MessageIn(BaseModel):
    id: str
    store: str
    sender: str = Field(alias="from")
    text: str

    @field_validator("id", "store", "sender", "text")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Field cannot be blank")
        return value


def _fmt_qty(qty_milli: int, unit: str) -> str:
    return f"{milli_to_units_str(qty_milli)} {unit}"


def _fmt_order_items(order: dict[str, Any]) -> str:
    return ", ".join(
        f"{_fmt_qty(int(item['qty_milli']), item['unit'])} {item['name']}"
        for item in order["items"]
    )


def _msg_llm_failed(lang: str) -> str:
    if lang == "hi":
        return "अभी सिस्टम व्यस्त है, कृपया थोड़ी देर बाद अपना मैसेज दोबारा भेजें।"
    if lang == "hinglish":
        return "Abhi system busy hai, please thodi der baad apna message dubara bhejiye."
    return "Sorry, I couldn't process your message right now. Please resend it shortly."


def _msg_bargain(lang: str) -> str:
    if lang == "hi":
        return "माफ़ कीजिए, सभी दाम फिक्स्ड हैं। चैट में रेट कम नहीं हो सकता।"
    if lang == "hinglish":
        return "Maaf kijiye, sabhi daam fixed hain. Chat mein rate kam nahi ho sakta."
    return "Sorry, prices are fixed and cannot be changed in chat."


def _msg_unavailable(lang: str, item: str) -> str:
    if lang == "hi":
        return f"माफ़ कीजिए, {item} इस दुकान में उपलब्ध नहीं है।"
    if lang == "hinglish":
        return f"Maaf kijiye, {item} is dukaan mein available nahi hai."
    return f"Sorry, {item} is not available at this store."


def _msg_no_open_order(lang: str) -> str:
    if lang == "hi":
        return "आपका अभी कोई ओपन ऑर्डर नहीं है।"
    if lang == "hinglish":
        return "Aapka abhi koi open order nahi hai."
    return "You don't have an open order right now."


def _msg_item_not_in_order(lang: str, name: str) -> str:
    if lang == "hi":
        return f"{name} आपके ऑर्डर में नहीं है।"
    if lang == "hinglish":
        return f"{name} aapke order mein nahi hai."
    return f"{name} is not in your open order."


def _msg_insufficient(lang: str, name: str, available_milli: int, unit: str) -> str:
    left = _fmt_qty(available_milli, unit)
    if available_milli == 0:
        if lang == "hi":
            return f"माफ़ कीजिए, {name} अभी स्टॉक में नहीं है।"
        if lang == "hinglish":
            return f"Maaf kijiye, {name} abhi stock mein nahi hai."
        return f"Sorry, {name} is out of stock."
    if lang == "hi":
        return f"{name} के केवल {left} बचे हैं। क्या मैं {left} कर दूं?"
    if lang == "hinglish":
        return f"{name} ke sirf {left} bache hain. Kya main {left} kar du?"
    return f"Only {left} of {name} is left. Would you like {left}?"


def _msg_added(lang: str, item_name: str, qty_milli: int, unit: str, total_str: str) -> str:
    qty_text = _fmt_qty(qty_milli, unit)
    if lang == "hi":
        return f"हो गया! {qty_text} {item_name} जोड़ दिया। कुल Rs {total_str}।"
    if lang == "hinglish":
        return f"Ho gaya! {qty_text} {item_name} add kar diya. Total Rs {total_str}."
    return f"Done! {qty_text} {item_name}, total Rs {total_str}."


def _msg_updated(lang: str, item_name: str, qty_milli: int, unit: str, total_str: str) -> str:
    qty_text = _fmt_qty(qty_milli, unit)
    if lang == "hi":
        return f"अपडेट कर दिया! {item_name}: {qty_text}। कुल Rs {total_str}।"
    if lang == "hinglish":
        return f"Update kar diya! {item_name}: {qty_text}. Total Rs {total_str}."
    return f"Updated {item_name} to {qty_text}. Total Rs {total_str}."


def _msg_removed(lang: str, item_name: str, total_str: str) -> str:
    if lang == "hi":
        return f"{item_name} हटा दिया। कुल Rs {total_str}।"
    if lang == "hinglish":
        return f"{item_name} hata diya. Total Rs {total_str}."
    return f"Removed {item_name}. Total Rs {total_str}."


def _msg_cancelled(lang: str, order_id: int, last_item: str | None = None) -> str:
    if last_item:
        if lang == "hi":
            return f"{last_item} हटा दिया। आपका ऑर्डर #{order_id} कैंसल हो गया है।"
        if lang == "hinglish":
            return f"{last_item} hata diya. Aapka order #{order_id} cancel ho gaya hai."
        return f"Removed {last_item}. Your order #{order_id} is now cancelled."
    if lang == "hi":
        return f"आपका ऑर्डर #{order_id} कैंसल हो गया है।"
    if lang == "hinglish":
        return f"Aapka order #{order_id} cancel ho gaya hai."
    return f"Your order #{order_id} has been cancelled."


def _msg_show(lang: str, order: dict[str, Any]) -> str:
    items_text = _fmt_order_items(order)
    total_str = paise_to_rupees_str(int(order["total_paise"]))
    if lang == "hi":
        return f"आपका ऑर्डर: {items_text}। कुल Rs {total_str}।"
    if lang == "hinglish":
        return f"Aapka order: {items_text}. Total Rs {total_str}."
    return f"Your order: {items_text}. Total Rs {total_str}."


def _msg_rejected_pending(lang: str) -> str:
    if lang == "hi":
        return "ठीक है, वह आइटम नहीं जोड़ा। कुछ और चाहिए?"
    if lang == "hinglish":
        return "Theek hai, woh item nahi joda. Kuch aur chahiye?"
    return "Okay, I didn't add that item. Anything else?"


def _msg_no_pending(lang: str) -> str:
    if lang == "hi":
        return "कृपया बताएं आपको क्या चाहिए।"
    if lang == "hinglish":
        return "Please batayiye aapko kya chahiye."
    return "Please let me know what you'd like to order."


def _load_chat_state(db, store_id: int, phone: str) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
    row = db.execute(
        "SELECT history, pending FROM chats WHERE store_id = ? AND phone = ?",
        (store_id, phone),
    ).fetchone()
    if row is None:
        return [], None
    try:
        history = json.loads(row["history"]) if row["history"] else []
        if not isinstance(history, list):
            history = []
    except ValueError:
        history = []
    try:
        pending = json.loads(row["pending"]) if row["pending"] else None
        if not isinstance(pending, dict):
            pending = None
    except ValueError:
        pending = None
    return history, pending


def _save_chat_state(
    db,
    store_id: int,
    phone: str,
    history: list[dict[str, str]],
    pending: dict[str, Any] | None,
) -> None:
    trimmed = history[-MAX_HISTORY_MESSAGES:]
    history_json = json.dumps(trimmed, ensure_ascii=False)
    pending_json = json.dumps(pending, ensure_ascii=False) if pending is not None else None
    db.execute(
        """
        INSERT INTO chats (store_id, phone, history, pending, updated_at)
        VALUES (?, ?, ?, ?, datetime('now'))
        ON CONFLICT (store_id, phone) DO UPDATE SET
            history = excluded.history,
            pending = excluded.pending,
            updated_at = datetime('now')
        """,
        (store_id, phone, history_json, pending_json),
    )


def _apply_actions_tx(
    db,
    store_id: int,
    phone: str,
    products_by_id: dict[int, dict[str, Any]],
    pending: dict[str, Any] | None,
    lang: str,
    actions: list[ParsedAction],
    question: str | None,
) -> tuple[str, dict[str, Any] | None]:
    if not actions:
        reply = question or _msg_no_pending(lang)
        return reply, {"type": "clarify", "question": reply}

    parts: list[str] = []
    new_pending: dict[str, Any] | None = None

    for action in actions:
        if action.type == "confirm_pending":
            if not pending or pending.get("type") != "insufficient_stock":
                parts.append(question or _msg_no_pending(lang))
                continue
            pid = int(pending["product_id"])
            offer_milli = int(pending.get("offer_milli", 0))
            mode = pending.get("mode", "add")
            if offer_milli <= 0:
                parts.append(_msg_rejected_pending(lang))
                continue
            action = ParsedAction(type=mode, product_id=pid, qty_milli=offer_milli)

        if action.type == "reject_pending":
            parts.append(_msg_rejected_pending(lang))
            continue

        if action.type in {"add", "set_qty"}:
            pid = int(action.product_id)
            qty_milli = int(action.qty_milli)
            if action.type == "add":
                res = add_item_tx(db, store_id, phone, pid, qty_milli)
            else:
                res = set_item_qty_tx(db, store_id, phone, pid, qty_milli)

            if res.ok:
                total_str = paise_to_rupees_str(int(res.order["total_paise"]))
                if action.type == "add":
                    parts.append(
                        _msg_added(lang, res.item["name"], qty_milli, res.item["unit"], total_str)
                    )
                else:
                    parts.append(
                        _msg_updated(lang, res.item["name"], qty_milli, res.item["unit"], total_str)
                    )
            elif res.code == "insufficient_stock":
                offer = (
                    int(res.max_orderable_milli)
                    if action.type == "set_qty" and res.max_orderable_milli is not None
                    else int(res.available_milli or 0)
                )
                parts.append(
                    _msg_insufficient(lang, res.item["name"], offer, res.item["unit"])
                )
                if offer > 0:
                    new_pending = {
                        "type": "insufficient_stock",
                        "mode": action.type,
                        "product_id": pid,
                        "name": res.item["name"],
                        "unit": res.item["unit"],
                        "offer_milli": offer,
                    }
            else:
                parts.append(res.message)

        elif action.type == "remove":
            pid = int(action.product_id)
            res = remove_item_tx(db, store_id, phone, pid)
            if res.ok:
                if res.code == "order_cancelled_last_item":
                    parts.append(_msg_cancelled(lang, int(res.order["order_id"]), res.item["name"]))
                else:
                    total_str = paise_to_rupees_str(int(res.order["total_paise"]))
                    parts.append(_msg_removed(lang, res.item["name"], total_str))
            elif res.code == "no_open_order":
                parts.append(_msg_no_open_order(lang))
            elif res.code == "item_not_in_order":
                name = products_by_id.get(pid, {}).get("name", "Item")
                parts.append(_msg_item_not_in_order(lang, name))
            else:
                parts.append(res.message)

        elif action.type == "cancel":
            res = cancel_order_tx(db, store_id, phone)
            if res.ok:
                parts.append(_msg_cancelled(lang, int(res.order["order_id"])))
            else:
                parts.append(_msg_no_open_order(lang))

        elif action.type == "show":
            res = get_open_order_tx(db, store_id, phone)
            if res.order:
                parts.append(_msg_show(lang, res.order))
            else:
                parts.append(_msg_no_open_order(lang))

        elif action.type == "bargain":
            parts.append(_msg_bargain(lang))

        elif action.type == "unavailable":
            parts.append(_msg_unavailable(lang, action.item or "item"))

        elif action.type == "other":
            parts.append(question or _msg_no_pending(lang))

    reply = " ".join(part for part in parts if part).strip()
    if not reply:
        reply = question or _msg_no_pending(lang)
    return reply, new_pending


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_configured": bool(os.getenv("LLM_API_KEY", "").strip()),
    }


@app.post("/message")
def post_message(m: MessageIn) -> dict[str, str]:
    msg_id = m.id.strip()
    store_slug = m.store.strip()
    phone = m.sender  # Keep "from" value as sent.
    text = m.text.strip()

    # Phase 1: Read-only lookup (store, duplicate cache, store-scoped context).
    conn = connect()
    try:
        store = conn.execute(
            "SELECT id, slug, name FROM stores WHERE slug = ?",
            (store_slug,),
        ).fetchone()
        if store is None:
            raise HTTPException(status_code=404, detail="Store not found")

        store_id = int(store["id"])
        store_name = str(store["name"])

        existing = conn.execute(
            "SELECT reply FROM messages WHERE store_id = ? AND msg_id = ?",
            (store_id, msg_id),
        ).fetchone()
        if existing is not None:
            return {"reply": str(existing["reply"])}

        product_rows = conn.execute(
            "SELECT id, name, unit, price, stock FROM products WHERE store_id = ? ORDER BY name",
            (store_id,),
        ).fetchall()
        products = [dict(row) for row in product_rows]
        products_by_id = {int(p["id"]): p for p in products}
        history, pending = _load_chat_state(conn, store_id, phone)
        open_order = get_open_order_tx(conn, store_id, phone).order
    finally:
        conn.close()

    # Phase 2: Call LLM completely OUTSIDE any database transaction.
    try:
        parsed = parse_message(
            store_name=store_name,
            products=products,
            history=history,
            pending=pending,
            open_order=open_order,
            user_text=text,
        )
    except LLMError:
        return {"reply": _msg_llm_failed(detect_fallback_language(text))}

    # Phase 3: Atomic write transaction with idempotency re-check.
    with transaction() as db:
        existing = db.execute(
            "SELECT reply FROM messages WHERE store_id = ? AND msg_id = ?",
            (store_id, msg_id),
        ).fetchone()
        if existing is not None:
            return {"reply": str(existing["reply"])}

        # Reload pending/history inside tx to keep state consistent.
        tx_history, tx_pending = _load_chat_state(db, store_id, phone)
        # Never reply in Devanagari when the customer typed in Roman letters (Hinglish).
        reply_lang = parsed.language
        if reply_lang == "hi" and not any("\u0900" <= ch <= "\u097f" for ch in text):
            reply_lang = "hinglish"

        reply, new_pending = _apply_actions_tx(
            db=db,
            store_id=store_id,
            phone=phone,
            products_by_id=products_by_id,
            pending=tx_pending,
            lang=reply_lang,
            actions=parsed.actions,
            question=parsed.question,
        )
        tx_history.append({"role": "user", "content": text})
        tx_history.append({"role": "assistant", "content": reply})
        _save_chat_state(db, store_id, phone, tx_history, new_pending)
        db.execute(
            "INSERT INTO messages (store_id, msg_id, reply) VALUES (?, ?, ?)",
            (store_id, msg_id, reply),
        )
        return {"reply": reply}


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: str) -> str:
    if value and (
        value[0] in _CSV_FORMULA_PREFIXES
        or value.lstrip()[:1] in _CSV_FORMULA_PREFIXES
    ):
        return "'" + value
    return value


def _find_store_by_api_key(conn, api_key: str | None) -> int | None:
    if not api_key or not api_key.strip():
        return None
    supplied = api_key.strip()
    matched_id: int | None = None
    rows = conn.execute("SELECT id, api_key FROM stores").fetchall()
    for row in rows:
        stored_key = str(row["api_key"])
        if hmac.compare_digest(supplied.encode("utf-8"), stored_key.encode("utf-8")):
            matched_id = int(row["id"])
    return matched_id


@app.get("/orders.csv")
def get_orders_csv(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> Response:
    conn = connect()
    try:
        store_id = _find_store_by_api_key(conn, x_api_key)
        if store_id is None:
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

        rows = conn.execute(
            """
            SELECT o.id AS order_id,
                   o.phone AS customer,
                   p.name AS product,
                   oi.qty AS qty,
                   oi.amount AS amount,
                   o.status AS status
            FROM order_items oi
            JOIN orders o
              ON o.id = oi.order_id AND o.store_id = oi.store_id
            JOIN products p
              ON p.id = oi.product_id AND p.store_id = oi.store_id
            WHERE oi.store_id = ? AND o.store_id = ? AND p.store_id = ?
            ORDER BY o.id ASC, p.name ASC
            """,
            (store_id, store_id, store_id),
        ).fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["order_id", "customer", "product", "qty", "amount", "status"])
    for row in rows:
        writer.writerow(
            [
                int(row["order_id"]),
                _csv_safe(str(row["customer"])),
                _csv_safe(str(row["product"])),
                milli_to_units_str(int(row["qty"])),
                paise_to_rupees_str(int(row["amount"])),
                str(row["status"]),
            ]
        )

    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8")
