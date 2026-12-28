from pathlib import Path

from fastapi.testclient import TestClient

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


def test_start_page_has_two_cards_and_does_not_list_stores(tmp_path, monkeypatch):
    client = _setup(tmp_path, monkeypatch)

    res = client.get("/")
    assert res.status_code == 200
    assert "Customer" in res.text
    assert "Store Owner" in res.text
    assert "store-code-form" in res.text
    assert "/login" in res.text
    assert "/signup" in res.text
    # Must NOT list all stores on the start page
    assert "Sharma Kirana" not in res.text
    assert "Patel Store" not in res.text


def test_login_and_signup_have_home_link_and_logout_goes_home(tmp_path, monkeypatch):
    client = _setup(tmp_path, monkeypatch)

    login_html = client.get("/login").text
    signup_html = client.get("/signup").text
    assert 'href="/"' in login_html
    assert "Home" in login_html
    assert 'href="/"' in signup_html
    assert "Home" in signup_html

    owner_js = (STATIC_DIR / "owner.js").read_text(encoding="utf-8")
    assert 'window.location.href = "/";' in owner_js


def test_all_static_assets_avoid_innerhtml_and_external_urls():
    for path in STATIC_DIR.iterdir():
        if path.suffix not in {".html", ".js", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".js":
            assert "innerHTML" not in text, f"innerHTML found in {path.name}"
        cleaned = text.replace("http://www.w3.org/2000/svg", "")
        assert "http://" not in cleaned, f"external http URL in {path.name}"
        assert "https://" not in cleaned, f"external https URL in {path.name}"


def test_owner_dashboard_has_sidebar_stats_search_and_filters():
    owner_html = (STATIC_DIR / "owner.html").read_text(encoding="utf-8")
    for required in (
        "Dashboard",
        "Products",
        "Orders",
        "Logout",
        "stat-products",
        "stat-total-orders",
        "stat-done-orders",
        "stat-new-orders",
        "recent-orders-list",
        "product-search",
        "filter-all",
        "filter-new",
        "filter-done",
        "filter-cancelled",
        "store-link-text",
        "api-key-text",
    ):
        assert required in owner_html, f"Missing {required} in owner.html"
