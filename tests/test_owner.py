from pathlib import Path

from fastapi.testclient import TestClient

from app import main as main_module
from app.db import connect
from app.orders import add_item, cancel_order
from app.seed import seed_from_csv

PROJECT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "static"


def _setup(tmp_path: Path, monkeypatch) -> tuple[Path, dict[str, int], dict[tuple[str, str], int]]:
    db_file = tmp_path / "kirana.db"
    seed_from_csv(db_path=db_file, data_dir=PROJECT_DATA_DIR)
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("DATA_DIR", str(PROJECT_DATA_DIR))
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-1234567890")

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


def _login(client: TestClient, email: str, password: str) -> dict:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    assert "httponly" in res.headers.get("set-cookie", "").lower()
    assert "samesite=lax" in res.headers.get("set-cookie", "").lower()
    return res.json()


def test_unauthenticated_owner_endpoints_rejected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    client = TestClient(main_module.app)

    assert client.get("/api/owner/me").status_code == 401
    assert client.get("/api/products").status_code == 401
    assert client.get("/api/orders").status_code == 401
    assert client.post("/api/orders/1/done").status_code == 401
    assert client.get("/owner", follow_redirects=False).status_code == 302


def test_signup_unique_slug_api_key_login_logout_and_tampered_cookie(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    c1 = TestClient(main_module.app)

    s1 = c1.post(
        "/api/auth/signup",
        json={"name": "Gupta Kirana", "email": "gupta@example.com", "password": "secret-password"},
    )
    assert s1.status_code == 200
    d1 = s1.json()
    assert d1["slug"] == "gupta-kirana"
    assert d1["store_link"] == "/s/gupta-kirana"
    assert d1["api_key"].startswith("key-")
    assert "httponly" in s1.headers.get("set-cookie", "").lower()

    # Duplicate email rejected
    dup = c1.post(
        "/api/auth/signup",
        json={"name": "Other Shop", "email": "GUPTA@example.com", "password": "secret-password"},
    )
    assert dup.status_code == 409

    # Same store name gets unique slug
    c2 = TestClient(main_module.app)
    s2 = c2.post(
        "/api/auth/signup",
        json={"name": "Gupta Kirana", "email": "gupta2@example.com", "password": "secret-password"},
    )
    assert s2.status_code == 200
    assert s2.json()["slug"] == "gupta-kirana-2"
    assert s2.json()["api_key"] != d1["api_key"]

    # Wrong password rejected
    c3 = TestClient(main_module.app)
    assert c3.post("/api/auth/login", json={"email": "gupta@example.com", "password": "wrong"}).status_code == 401

    # Tampered cookie rejected
    c3.cookies.set("kirana_session", "tampered.token")
    assert c3.get("/api/owner/me").status_code == 401

    # Logout requires CSRF token
    assert c1.post("/api/auth/logout").status_code == 403
    assert c1.post("/api/auth/logout", headers={"X-CSRF-Token": d1["csrf_token"]}).status_code == 200
    assert c1.get("/api/owner/me").status_code == 401


def test_products_crud_validation_and_csrf(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    client = TestClient(main_module.app)
    me = _login(client, "sharma@example.com", "sharma-pass-1")
    csrf = {"X-CSRF-Token": me["csrf_token"]}

    assert me["api_key"] == "key-sharma"
    assert me["store_link"] == "/s/sharma-kirana"

    # Missing/wrong CSRF token blocked
    assert (
        client.post(
            "/api/products",
            json={"name": "Salt", "unit": "kg", "price": 25, "stock": 10},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/products",
            headers={"X-CSRF-Token": "wrong"},
            json={"name": "Salt", "unit": "kg", "price": 25, "stock": 10},
        ).status_code
        == 403
    )

    # Negative price or stock rejected
    assert (
        client.post(
            "/api/products",
            headers=csrf,
            json={"name": "Salt", "unit": "kg", "price": -10, "stock": 10},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/products",
            headers=csrf,
            json={"name": "Salt", "unit": "kg", "price": 25, "stock": -1},
        ).status_code
        == 400
    )

    # Fractional packet stock rejected; fractional kg accepted
    assert (
        client.post(
            "/api/products",
            headers=csrf,
            json={"name": "Soap", "unit": "packet", "price": 30, "stock": 2.5},
        ).status_code
        == 400
    )
    created = client.post(
        "/api/products",
        headers=csrf,
        json={"name": "Salt", "unit": "kg", "price": 25.5, "stock": 10.5},
    )
    assert created.status_code == 201
    prod_id = created.json()["product"]["id"]
    assert created.json()["product"]["price_rs"] == "25.5"
    assert created.json()["product"]["stock"] == "10.5"

    # Duplicate product name (case-insensitive) rejected
    dup = client.post(
        "/api/products",
        headers=csrf,
        json={"name": "sugar", "unit": "kg", "price": 50, "stock": 5},
    )
    assert dup.status_code == 409

    # Edit works
    updated = client.put(
        f"/api/products/{prod_id}",
        headers=csrf,
        json={"name": "Tata Salt", "unit": "kg", "price": 28, "stock": 20},
    )
    assert updated.status_code == 200
    assert updated.json()["product"]["name"] == "Tata Salt"
    assert updated.json()["product"]["price_rs"] == "28"


def test_cross_store_owner_isolation(tmp_path, monkeypatch):
    db_file, stores, products = _setup(tmp_path, monkeypatch)
    sharma_id = stores["sharma-kirana"]
    patel_id = stores["patel-store"]
    sharma_sugar = products[("sharma-kirana", "Sugar")]
    patel_bread = products[("patel-store", "Bread")]

    sharma_order = add_item(sharma_id, "5000000201", sharma_sugar, 2000, db_path=db_file).order["order_id"]
    patel_order = add_item(patel_id, "5000000301", patel_bread, 2000, db_path=db_file).order["order_id"]
    cancelled_order = add_item(sharma_id, "5000000202", sharma_sugar, 1000, db_path=db_file).order["order_id"]
    cancel_order(sharma_id, "5000000202", db_path=db_file)

    client = TestClient(main_module.app)
    me = _login(client, "sharma@example.com", "sharma-pass-1")
    csrf = {"X-CSRF-Token": me["csrf_token"]}

    # Sharma sees only Sharma's products (never Patel's Bread or Eggs)
    prod_names = {p["name"] for p in client.get("/api/products").json()["products"]}
    assert "Sugar" in prod_names
    assert "Bread" not in prod_names
    assert "Eggs" not in prod_names

    # Even if Sharma sends store_id=patel_id in POST body, server uses session store_id
    hack_add = client.post(
        "/api/products",
        headers=csrf,
        json={"store_id": patel_id, "name": "Ghee", "unit": "kg", "price": 600, "stock": 5},
    )
    assert hack_add.status_code == 201
    conn = connect(db_file)
    try:
        ghee_store = conn.execute("SELECT store_id FROM products WHERE name = 'Ghee'").fetchone()["store_id"]
        assert ghee_store == sharma_id
    finally:
        conn.close()

    # Sharma CANNOT edit Patel's Bread
    edit_other = client.put(
        f"/api/products/{patel_bread}",
        headers=csrf,
        json={"name": "Hacked Bread", "unit": "packet", "price": 1, "stock": 999},
    )
    assert edit_other.status_code == 404
    conn = connect(db_file)
    try:
        bread_row = conn.execute(
            "SELECT name, price, stock FROM products WHERE id = ? AND store_id = ?",
            (patel_bread, patel_id),
        ).fetchone()
        assert bread_row["name"] == "Bread"
        assert bread_row["price"] == 4500
        assert bread_row["stock"] == 4000 - 2000
    finally:
        conn.close()

    # Sharma sees only Sharma's orders (never Patel's)
    orders = client.get("/api/orders").json()["orders"]
    order_ids = {o["order_id"] for o in orders}
    assert sharma_order in order_ids
    assert cancelled_order in order_ids
    assert patel_order not in order_ids

    # Sharma CANNOT mark Patel's order done
    assert (
        client.post(f"/api/orders/{patel_order}/done", headers=csrf).status_code == 404
    )

    # Sharma CAN mark its own order done, but cannot mark twice or mark cancelled
    assert (
        client.post(f"/api/orders/{sharma_order}/done", headers=csrf).status_code == 200
    )
    assert (
        client.post(f"/api/orders/{sharma_order}/done", headers=csrf).status_code == 409
    )
    assert (
        client.post(f"/api/orders/{cancelled_order}/done", headers=csrf).status_code == 409
    )


def test_static_pages_serve_and_js_avoids_innerhtml(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    client = TestClient(main_module.app)

    assert client.get("/login").status_code == 200
    assert client.get("/signup").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/owner.js").status_code == 200
    assert client.get("/static/auth.js").status_code == 200

    # Ensure zero innerHTML usage in our JS files
    for js_file in STATIC_DIR.glob("*.js"):
        assert "innerHTML" not in js_file.read_text(encoding="utf-8")
