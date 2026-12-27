import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, Response

SESSION_COOKIE_NAME = "kirana_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days

_FALLBACK_SECRET = secrets.token_hex(32)
_PLACEHOLDER_SECRETS = frozenset({"change-me-to-a-long-random-string"})


@dataclass
class OwnerSession:
    store_id: int
    csrf_token: str
    slug: str
    name: str
    email: str
    api_key: str


def _get_session_secret() -> bytes:
    configured = os.getenv("SESSION_SECRET", "").strip()
    if not configured or configured in _PLACEHOLDER_SECRETS:
        return _FALLBACK_SECRET.encode("utf-8")
    return configured.encode("utf-8")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _sign(payload_b64: str) -> str:
    sig = hmac.new(_get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(sig)


def create_session_token(store_id: int, csrf_token: str) -> str:
    payload = {
        "store_id": int(store_id),
        "csrf": csrf_token,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    payload_b64 = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"{payload_b64}.{_sign(payload_b64)}"


def verify_session_token(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = _sign(payload_b64)
    if not hmac.compare_digest(sig_b64.encode("ascii"), expected_sig.encode("ascii")):
        return None
    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    store_id = payload.get("store_id")
    csrf = payload.get("csrf")
    if (
        not isinstance(exp, int)
        or exp < int(time.time())
        or isinstance(store_id, bool)
        or not isinstance(store_id, int)
        or not isinstance(csrf, str)
        or not csrf
    ):
        return None
    return payload


def set_session_cookie(response: Response, store_id: int) -> str:
    csrf_token = secrets.token_urlsafe(24)
    token = create_session_token(store_id, csrf_token)
    secure_cookie = os.getenv("COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=secure_cookie,
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return csrf_token


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax", httponly=True)


def generate_api_key() -> str:
    return f"key-{secrets.token_urlsafe(24)}"


def slugify_store_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:48] or "store"


def make_unique_slug(conn, name: str) -> str:
    base = slugify_store_name(name)
    candidate = base
    counter = 2
    while conn.execute("SELECT 1 FROM stores WHERE slug = ?", (candidate,)).fetchone() is not None:
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def get_optional_session(request: Request, conn) -> OwnerSession | None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token)
    if payload is None:
        return None
    store = conn.execute(
        "SELECT id, slug, name, email, api_key FROM stores WHERE id = ?",
        (int(payload["store_id"]),),
    ).fetchone()
    if store is None:
        return None
    return OwnerSession(
        store_id=int(store["id"]),
        csrf_token=str(payload["csrf"]),
        slug=str(store["slug"]),
        name=str(store["name"]),
        email=str(store["email"]),
        api_key=str(store["api_key"]),
    )


def require_session(request: Request, conn) -> OwnerSession:
    session = get_optional_session(request, conn)
    if session is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return session


def require_csrf(request: Request, session: OwnerSession) -> None:
    header_token = request.headers.get("X-CSRF-Token", "").strip()
    if not header_token or not hmac.compare_digest(
        header_token.encode("utf-8"), session.csrf_token.encode("utf-8")
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token")
