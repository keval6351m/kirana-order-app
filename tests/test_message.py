import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import connect
from app.llm import LLMError, ParsedAction, ParsedMessage, validate_llm_payload
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _setup_app(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path, dict[str, int], dict[tuple[str, str], int]]:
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


def test_unknown_store_returns_404(tmp_path, monkeypatch):
    client, _, _, _ = _setup_app(tmp_path, monkeypatch)
    res = client.post(
        "/message",
        json={"id": "m1", "store": "no-such-store", "from": "5000000201", "text": "2 kg sugar"},
    )
    assert res.status_code == 404


def test_clear_order_and_duplicate_id_and_from_preserved(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_app(tmp_path, monkeypatch)
    sugar_id = products[("sharma-kirana", "Sugar")]
    calls = {"count": 0}

    def fake_parse(**kwargs):
        calls["count"] += 1
        # Confirm LLM received ONLY Sharma's products (no Eggs/Bread/Onion from Patel)
        names = {p["name"] for p in kwargs["products"]}
        assert "Sugar" in names
        assert "Bread" not in names
        assert "Eggs" not in names
        return ParsedMessage(
            language="en",
            actions=[ParsedAction(type="add", product_id=sugar_id, qty_milli=2000)],
        )

    monkeypatch.setattr(main_module, "parse_message", fake_parse)

    raw_sender = "+91 5000000201"
    r1 = client.post(
        "/message",
        json={"id": "m1", "store": "sharma-kirana", "from": raw_sender, "text": "2 kg sugar"},
    )
    assert r1.status_code == 200
    assert "2 kg Sugar" in r1.json()["reply"]
    assert "Rs 92" in r1.json()["reply"]
    assert calls["count"] == 1

    # Duplicate id for same store returns saved reply without calling LLM again
    r2 = client.post(
        "/message",
        json={"id": "m1", "store": "sharma-kirana", "from": raw_sender, "text": "2 kg sugar"},
    )
    assert r2.status_code == 200
    assert r2.json()["reply"] == r1.json()["reply"]
    assert calls["count"] == 1

    conn = connect(db_file)
    try:
        sharma = stores["sharma-kirana"]
        order = conn.execute("SELECT phone, status FROM orders WHERE store_id = ?", (sharma,)).fetchone()
        assert order["phone"] == raw_sender  # preserved verbatim
        assert order["status"] == "new"
        stock = conn.execute(
            "SELECT stock FROM products WHERE id = ? AND store_id = ?", (sugar_id, sharma)
        ).fetchone()["stock"]
        assert stock == 48000
    finally:
        conn.close()


def test_two_concurrent_copies_of_same_id_only_apply_once(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_app(tmp_path, monkeypatch)
    sugar_id = products[("sharma-kirana", "Sugar")]
    barrier = threading.Barrier(2)

    def fake_parse(**kwargs):
        # Synchronize both threads outside DB tx so both race into Phase 3 together.
        barrier.wait()
        time.sleep(0.05)
        return ParsedMessage(
            language="en",
            actions=[ParsedAction(type="add", product_id=sugar_id, qty_milli=2000)],
        )

    monkeypatch.setattr(main_module, "parse_message", fake_parse)

    def send():
        return TestClient(main_module.app).post(
            "/message",
            json={"id": "dup-race", "store": "sharma-kirana", "from": "5000000201", "text": "2 kg sugar"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        r1, r2 = list(pool.map(lambda _: send(), range(2)))

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["reply"] == r2.json()["reply"]

    conn = connect(db_file)
    try:
        sharma = stores["sharma-kirana"]
        stock = conn.execute(
            "SELECT stock FROM products WHERE id = ? AND store_id = ?", (sugar_id, sharma)
        ).fetchone()["stock"]
        assert stock == 48000  # deducted ONCE, not twice
        item_qty = conn.execute(
            "SELECT qty FROM order_items WHERE store_id = ? AND product_id = ?", (sharma, sugar_id)
        ).fetchone()["qty"]
        assert item_qty == 2000
        history_len = len(
            __import__("json").loads(
                conn.execute(
                    "SELECT history FROM chats WHERE store_id = ? AND phone = '5000000201'", (sharma,)
                ).fetchone()["history"]
            )
        )
        assert history_len == 2  # single user + single assistant turn
    finally:
        conn.close()


def test_ambiguous_message_asks_and_llm_failure_is_not_cached(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_app(tmp_path, monkeypatch)
    sharma = stores["sharma-kirana"]
    sunflower_id = products[("sharma-kirana", "Sunflower oil 1 L")]

    # First call fails -> polite retry message, nothing saved, NOT cached in messages
    def fail_parse(**kwargs):
        raise LLMError("Groq timeout")

    monkeypatch.setattr(main_module, "parse_message", fail_parse)
    fail_res = client.post(
        "/message",
        json={"id": "m-fail", "store": "sharma-kirana", "from": "5000000202", "text": "tel dena"},
    )
    assert fail_res.status_code == 200
    assert "dubara" in fail_res.json()["reply"].lower()

    conn = connect(db_file)
    try:
        cached = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE store_id = ? AND msg_id = 'm-fail'", (sharma,)
        ).fetchone()[0]
        assert cached == 0
    finally:
        conn.close()

    # Retry with same id now works when LLM recovers
    def ask_parse(**kwargs):
        return ParsedMessage(
            language="hinglish",
            actions=[],
            question="Sunflower oil 1 L ya Groundnut oil 1 L, aur kitne packet chahiye?",
        )

    monkeypatch.setattr(main_module, "parse_message", ask_parse)
    ask_res = client.post(
        "/message",
        json={"id": "m-fail", "store": "sharma-kirana", "from": "5000000202", "text": "tel dena"},
    )
    assert ask_res.status_code == 200
    assert "Sunflower" in ask_res.json()["reply"]

    # Follow-up resolves the pending clarify question
    def resolve_parse(**kwargs):
        assert kwargs["pending"]["type"] == "clarify"
        return ParsedMessage(
            language="hinglish",
            actions=[ParsedAction(type="add", product_id=sunflower_id, qty_milli=1000)],
        )

    monkeypatch.setattr(main_module, "parse_message", resolve_parse)
    ok_res = client.post(
        "/message",
        json={"id": "m-resolve", "store": "sharma-kirana", "from": "5000000202", "text": "1 sunflower"},
    )
    assert ok_res.status_code == 200
    assert "Rs 155" in ok_res.json()["reply"]


def test_milk_litre_conversion_insufficient_pending_and_bargain(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_app(tmp_path, monkeypatch)
    patel_milk = products[("patel-store", "Milk 500 ml")]
    patel_bread = products[("patel-store", "Bread")]  # stock = 4

    # 1 litre doodh => 2 packets Milk 500 ml (Rs 66)
    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(
            language="hinglish",
            actions=[ParsedAction(type="add", product_id=patel_milk, qty_milli=2000)],
        ),
    )
    milk_res = client.post(
        "/message",
        json={"id": "p1", "store": "patel-store", "from": "5000000203", "text": "1 litre doodh"},
    )
    assert "2 packet Milk 500 ml" in milk_res.json()["reply"]
    assert "Rs 66" in milk_res.json()["reply"]

    # Bargaining ignored
    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(language="hi", actions=[ParsedAction(type="bargain")]),
    )
    bargain_res = client.post(
        "/message",
        json={"id": "p2", "store": "patel-store", "from": "5000000203", "text": "20 में दे दो"},
    )
    assert "फिक्स्ड" in bargain_res.json()["reply"]

    # Ask for 6 Bread (only 4 left) -> asks & stores pending
    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(
            language="en",
            actions=[ParsedAction(type="add", product_id=patel_bread, qty_milli=6000)],
        ),
    )
    short_res = client.post(
        "/message",
        json={"id": "p3", "store": "patel-store", "from": "5000000203", "text": "6 bread"},
    )
    assert "Only 4 packet of Bread is left" in short_res.json()["reply"]

    # Confirm pending -> adds 4 Bread (66 + 180 = Rs 246)
    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(language="en", actions=[ParsedAction(type="confirm_pending")]),
    )
    confirm_res = client.post(
        "/message",
        json={"id": "p4", "store": "patel-store", "from": "5000000203", "text": "yes"},
    )
    assert "4 packet Bread" in confirm_res.json()["reply"]
    assert "Rs 246" in confirm_res.json()["reply"]


def test_validate_llm_payload_rejects_cross_store_id_and_fractional_packet():
    products = [
        {"id": 1, "name": "Sugar", "unit": "kg", "price": 4600, "stock": 50000},
        {"id": 2, "name": "Bread", "unit": "packet", "price": 4500, "stock": 4000},
    ]

    # Unknown/cross-store product_id turns into safe clarify question (no action!)
    p1 = validate_llm_payload(
        {"language": "en", "actions": [{"type": "add", "product_id": 999, "qty": 1, "price": 1}], "question": None},
        products,
    )
    assert p1.actions == []
    assert p1.question is not None

    # Fractional packet quantity rejected
    p2 = validate_llm_payload(
        {"language": "hinglish", "actions": [{"type": "add", "product_id": 2, "qty": 1.5}], "question": None},
        products,
    )
    assert p2.actions == []
    assert "whole number" in p2.question.lower()

    # Fractional kg allowed and extra LLM price field ignored
    p3 = validate_llm_payload(
        {"language": "en", "actions": [{"type": "add", "product_id": 1, "qty": 0.5, "price": 1}], "question": None},
        products,
    )
    assert len(p3.actions) == 1
    assert p3.actions[0] == ParsedAction(type="add", product_id=1, qty_milli=500)

    # Bad schema raises LLMError
    with pytest.raises(LLMError):
        validate_llm_payload({"language": "en", "actions": "bad"}, products)


def test_parse_message_sets_reasoning_effort_low_for_gpt_oss(monkeypatch):
    from app import llm as llm_module

    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": '{"language": "hinglish", "actions": [], "question": "Aapko Sunflower oil 1 L chahiye ya Groundnut oil 1 L, aur kitne packet?"}'
                        }
                    }
                ]
            }

    def fake_post(url, headers, json, timeout):
        captured["url"] = url
        captured["payload"] = json
        return FakeResponse()

    monkeypatch.setattr(llm_module.httpx, "post", fake_post)

    res = llm_module.parse_message(
        store_name="Sharma Kirana",
        products=[
            {"id": 1, "name": "Sunflower oil 1 L", "unit": "packet", "price": 15500, "stock": 12000},
            {"id": 2, "name": "Groundnut oil 1 L", "unit": "packet", "price": 19000, "stock": 10000},
        ],
        history=[],
        pending=None,
        open_order=None,
        user_text="tel dena",
        api_key="dummy-key",
        model="openai/gpt-oss-120b",
    )
    assert captured["payload"]["reasoning_effort"] == "low"
    assert res.language == "hinglish"
    assert "packet" in res.question.lower()
    assert "sunflower" in res.question.lower()
    assert "groundnut" in res.question.lower()


def test_roman_text_never_gets_devanagari_reply(tmp_path, monkeypatch):
    client, _, _, products = _setup_app(tmp_path, monkeypatch)
    sugar_id = products[("sharma-kirana", "Sugar")]

    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(
            language="hi",  # Simulate LLM confusing Roman Hinglish with Devanagari Hindi
            actions=[ParsedAction(type="add", product_id=sugar_id, qty_milli=1000)],
        ),
    )

    res = client.post(
        "/message",
        json={"id": "lang-fix-1", "store": "sharma-kirana", "from": "5000000299", "text": "1 kilo sugar"},
    )
    assert res.status_code == 200
    reply = res.json()["reply"]
    assert "Ho gaya!" in reply
    assert not any("\u0900" <= ch <= "\u097f" for ch in reply)


def test_size_in_product_name_is_not_treated_as_quantity():
    from app.llm import is_missing_explicit_qty

    products = [
        {"id": 1, "name": "Sunflower oil 1 L", "unit": "packet", "price": 15500, "stock": 12000},
        {"id": 2, "name": "Milk 500 ml", "unit": "packet", "price": 3400, "stock": 30000},
        {"id": 3, "name": "Sugar", "unit": "kg", "price": 4600, "stock": 50000},
    ]

    # Exact sized product name (with or without filler words) must ask for quantity.
    assert is_missing_explicit_qty("Sunflower oil 1 L", "Sunflower oil 1 L") is True
    assert is_missing_explicit_qty("sunflower oil 1 l chahiye", "Sunflower oil 1 L") is True
    assert is_missing_explicit_qty("Milk 500 ml", "Milk 500 ml") is True
    assert is_missing_explicit_qty("Milk 500 ml packet dena", "Milk 500 ml") is True

    # Explicit quantities and unit conversions stay allowed.
    assert is_missing_explicit_qty("2 Sunflower oil 1 L", "Sunflower oil 1 L") is False
    assert is_missing_explicit_qty("Sunflower oil 1 L 2 packet", "Sunflower oil 1 L") is False
    assert is_missing_explicit_qty("ek Milk 500 ml", "Milk 500 ml") is False
    assert is_missing_explicit_qty("1 litre doodh", "Milk 500 ml") is False
    assert is_missing_explicit_qty("1 kg sugar", "Sugar") is False

    # Even if LLM mistakenly guesses qty=1 for 'Sunflower oil 1 L', validator blocks it and asks.
    p_oil = validate_llm_payload(
        {"language": "hinglish", "actions": [{"type": "add", "product_id": 1, "qty": 1}], "question": None},
        products,
        user_text="Sunflower oil 1 L",
    )
    assert p_oil.actions == []
    assert "Sunflower oil 1 L" in p_oil.question
    assert "packet" in p_oil.question.lower()

    p_milk = validate_llm_payload(
        {"language": "en", "actions": [{"type": "add", "product_id": 2, "qty": 1}], "question": None},
        products,
        user_text="Milk 500 ml",
    )
    assert p_milk.actions == []
    assert "Milk 500 ml" in p_milk.question
    assert "packets" in p_milk.question.lower()

    # '1 litre doodh' still passes through as 2 packets of Milk 500 ml.
    p_doodh = validate_llm_payload(
        {"language": "hinglish", "actions": [{"type": "add", "product_id": 2, "qty": 2}], "question": None},
        products,
        user_text="1 litre doodh",
    )
    assert p_doodh.actions == [ParsedAction(type="add", product_id=2, qty_milli=2000)]

    # '2 kilo chini' saves exactly 2 kg Sugar (2000 milli-units).
    p_sugar = validate_llm_payload(
        {"language": "hinglish", "actions": [{"type": "add", "product_id": 3, "qty": 2}], "question": None},
        products,
        user_text="2 kilo chini",
    )
    assert p_sugar.actions == [ParsedAction(type="add", product_id=3, qty_milli=2000)]


def test_two_kilo_chini_saves_2kg_not_1kg(tmp_path, monkeypatch):
    client, db_file, stores, products = _setup_app(tmp_path, monkeypatch)
    sugar_id = products[("sharma-kirana", "Sugar")]

    monkeypatch.setattr(
        main_module,
        "parse_message",
        lambda **kw: ParsedMessage(
            language="hinglish",
            actions=[ParsedAction(type="add", product_id=sugar_id, qty_milli=2000)],
        ),
    )

    res = client.post(
        "/message",
        json={"id": "chini-2kg", "store": "sharma-kirana", "from": "9999888877", "text": "2 kilo chini"},
    )
    assert res.status_code == 200
    assert "2 kg Sugar" in res.json()["reply"]
    assert "Rs 92" in res.json()["reply"]

    conn = connect(db_file)
    try:
        item = conn.execute(
            "SELECT qty, amount FROM order_items WHERE store_id = ? AND product_id = ?",
            (stores["sharma-kirana"], sugar_id),
        ).fetchone()
        assert item["qty"] == 2000
        assert item["amount"] == 9200
    finally:
        conn.close()
