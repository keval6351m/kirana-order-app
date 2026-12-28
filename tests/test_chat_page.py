from pathlib import Path

from fastapi.testclient import TestClient

from app import auth as auth_module
from app import main as main_module
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def _setup(tmp_path: Path, monkeypatch) -> TestClient:
    db_file = tmp_path / "kirana.db"
    seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR)
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("DATA_DIR", str(PROJECT_DATA_DIR))
    return TestClient(main_module.app)


def test_placeholder_session_secret_treated_as_unset(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "change-me-to-a-long-random-string")
    secret = auth_module._get_session_secret()
    assert secret == auth_module._FALLBACK_SECRET.encode("utf-8")
    assert secret != b"change-me-to-a-long-random-string"

    monkeypatch.setenv("SESSION_SECRET", "a-real-custom-secret-value-999")
    assert auth_module._get_session_secret() == b"a-real-custom-secret-value-999"


def test_customer_chat_page_valid_and_unknown_store(tmp_path, monkeypatch):
    client = _setup(tmp_path, monkeypatch)

    ok_page = client.get("/s/sharma-kirana")
    assert ok_page.status_code == 200
    assert "welcome-screen" in ok_page.text
    assert "phone-form" in ok_page.text
    assert "chat-form" in ok_page.text
    assert "customer.css" in ok_page.text

    # No WhatsApp, cart, or home delivery claims on customer pages
    lower_html = ok_page.text.lower()
    assert "whatsapp" not in lower_html
    assert "home delivery" not in lower_html
    assert "confirm order" not in lower_html

    missing_page = client.get("/s/no-such-kirana")
    assert missing_page.status_code == 404
    assert "Store not found" in missing_page.text


def test_public_store_api_hides_private_fields(tmp_path, monkeypatch):
    client = _setup(tmp_path, monkeypatch)

    res = client.get("/api/stores/sharma-kirana")
    assert res.status_code == 200
    assert res.json() == {"slug": "sharma-kirana", "name": "Sharma Kirana"}

    assert client.get("/api/stores/unknown-shop").status_code == 404


def test_chat_js_safety_phone_validation_and_retry_id_reuse():
    js_text = (STATIC_DIR / "chat.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js_text
    assert "textContent" in js_text
    assert "/^\\d{10}$/" in js_text
    assert "sendBtn.disabled = sending" in js_text
    assert "pendingRetry" in js_text
    assert "pendingRetry.id" in js_text
    assert "formatTimestamp" in js_text

    # No external CDN/image URLs in customer assets (SVG XML namespace is fine)
    for fname in ("chat.html", "chat.js", "customer.css", "store_not_found.html"):
        text = (STATIC_DIR / fname).read_text(encoding="utf-8")
        cleaned = text.replace("http://www.w3.org/2000/svg", "")
        assert "http://" not in cleaned
        assert "https://" not in cleaned
        assert "whatsapp" not in cleaned.lower()
        assert "home delivery" not in cleaned.lower()
