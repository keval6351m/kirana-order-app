import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.db import milli_to_units_str, paise_to_rupees_str, units_to_milli
from app.orders import is_whole_unit

DEFAULT_LLM_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_LLM_MODEL = "openai/gpt-oss-120b"
DEFAULT_TIMEOUT_SECONDS = 20.0

ALLOWED_LANGUAGES = frozenset({"en", "hi", "hinglish"})
ALLOWED_ACTION_TYPES = frozenset(
    {
        "add",
        "set_qty",
        "remove",
        "cancel",
        "confirm_pending",
        "reject_pending",
        "show",
        "bargain",
        "unavailable",
        "other",
    }
)

_HINGLISH_WORDS = frozenset(
    {
        "kilo",
        "doodh",
        "dudh",
        "tel",
        "dena",
        "dedo",
        "chahiye",
        "nahi",
        "nhi",
        "haan",
        "ha",
        "aapo",
        "karo",
        "batao",
        "hata",
        "hatado",
        "nikal",
        "kadhi",
        "nakho",
        "kitna",
        "kitne",
        "daam",
        "bhav",
        "paisa",
        "rupaye",
        "sasta",
        "aadha",
        "adha",
        "pav",
        "dedh",
        "dhai",
        "bhej",
        "de",
        "do",
        "kardo",
        "rehne",
        "rakh",
        "band",
        "total",
        "darjan",
        "ande",
        "cheeni",
        "chawal",
        "dal",
        "dawai",
    }
)


class LLMError(Exception):
    """Raised when the LLM call fails or returns unusable output."""


@dataclass
class ParsedAction:
    type: str
    product_id: int | None = None
    qty_milli: int | None = None
    item: str | None = None


@dataclass
class ParsedMessage:
    language: str
    actions: list[ParsedAction]
    question: str | None = None


def detect_fallback_language(text: str) -> str:
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "hi"
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    if tokens & _HINGLISH_WORDS:
        return "hinglish"
    return "en"


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


_FILLER_TOKENS = frozenset(
    {
        "please",
        "pls",
        "plz",
        "want",
        "need",
        "give",
        "me",
        "send",
        "add",
        "only",
        "just",
        "the",
        "for",
        "of",
        "order",
        "chahiye",
        "chahie",
        "chaiye",
        "dena",
        "de",
        "do",
        "dedo",
        "bhej",
        "bhejo",
        "la",
        "lao",
        "rakh",
        "rakho",
        "daal",
        "dalna",
        "hai",
        "bhai",
        "ji",
        "packet",
        "packets",
        "pkt",
        "pkts",
        "pack",
        "packs",
        "piece",
        "pieces",
        "pc",
        "pcs",
        "bottle",
        "bottles",
        "box",
        "boxes",
    }
)


def _normalize_text(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _plural_unit(unit: str) -> str:
    u = unit.strip().lower()
    if u in {"kg", "g", "ml", "l", "litre", "liter"}:
        return unit
    return unit if u.endswith("s") else f"{unit}s"


def is_missing_explicit_qty(user_text: str, product_name: str) -> bool:
    """Return True when the user named a sized product (e.g. 'Sunflower oil 1 L' or 'Milk 500 ml')
    without giving an explicit quantity separate from the size embedded in the product name."""
    if not user_text or not re.search(r"\d", product_name):
        return False
    norm_user = _normalize_text(user_text)
    norm_name = _normalize_text(product_name)
    if not norm_user or not norm_name:
        return False

    pattern = re.compile(r"(?<!\w)" + re.escape(norm_name) + r"(?!\w)")
    if not pattern.search(norm_user):
        return False

    remainder = pattern.sub(" ", norm_user)
    tokens = [tok for tok in remainder.split() if tok]
    if not tokens:
        return True
    return all(tok in _FILLER_TOKENS for tok in tokens)


def _clarify_question(language: str, kind: str, name: str = "", unit: str = "") -> str:
    if kind == "whole_unit":
        if language == "hi":
            return f"कृपया {name} के लिए पूरा नंबर बताएं ({unit})।"
        if language == "hinglish":
            return f"Please {name} ke liye whole number {unit} bataiye."
        return f"Please specify a whole number of {unit} for {name}."
    if kind == "missing_qty":
        if language == "hi":
            return f"{name} के कितने {unit} चाहिए?"
        if language == "hinglish":
            return f"{name} ke kitne {unit} chahiye?"
        return f"How many {_plural_unit(unit)} of {name} would you like?"
    if language == "hi":
        return "कृपया सही प्रोडक्ट और मात्रा बताएं।"
    if language == "hinglish":
        return "Please sahi product aur quantity bataiye."
    return "Could you please clarify the product and quantity?"


def build_system_prompt(
    store_name: str,
    products: list[dict[str, Any]],
    open_order: dict[str, Any] | None,
    pending: dict[str, Any] | None,
) -> str:
    catalog = [
        {
            "id": int(p["id"]),
            "name": p["name"],
            "unit": p["unit"],
            "price_rs": paise_to_rupees_str(int(p["price"])),
            "stock": milli_to_units_str(int(p["stock"])),
        }
        for p in products
    ]

    order_view: list[dict[str, Any]] = []
    if open_order and open_order.get("items"):
        for item in open_order["items"]:
            order_view.append(
                {
                    "product_id": int(item["product_id"]),
                    "name": item["name"],
                    "unit": item["unit"],
                    "qty": milli_to_units_str(int(item["qty_milli"])),
                }
            )

    return (
        f"Order parser for kirana store '{store_name}'. Output ONLY strict JSON: "
        '{"language":"en"|"hi"|"hinglish","actions":[...],"question":null|"<short question>"}. '
        "Never compute prices/totals/discounts.\n"
        f"PRODUCTS:{json.dumps(catalog, separators=(',', ':'), ensure_ascii=False)}\n"
        f"OPEN_ORDER:{json.dumps(order_view, separators=(',', ':'), ensure_ascii=False)}\n"
        f"PENDING:{json.dumps(pending, separators=(',', ':'), ensure_ascii=False)}\n"
        "LANG: 'hi'=Devanagari script; 'hinglish'=Hindi words in English letters (e.g. tel dena, aadha kilo, hata do, cancel karo, 40 me do, haan, nahi); 'en'=pure English.\n"
        "ACTIONS:\n"
        '{"type":"add","product_id":int,"qty":num} | {"type":"set_qty","product_id":int,"qty":num} | '
        '{"type":"remove","product_id":int} | {"type":"cancel"} | {"type":"confirm_pending"} | '
        '{"type":"reject_pending"} | {"type":"show"} | {"type":"bargain"} | '
        '{"type":"unavailable","item":str} | {"type":"other"}\n'
        "RULES:\n"
        "- Use ONLY product_id from PRODUCTS. Never guess or substitute.\n"
        "- Conversions: 1 litre doodh=2 packets Milk 500 ml; aadha litre=1; 1.5 litre=3; aadha/half kg=0.5; pav/250g=0.25; dedh=1.5; dhai=2.5; 1 dozen/darjan=12.\n"
        "- Size in product name is NOT a quantity: if customer types 'Sunflower oil 1 L', 'Groundnut oil 1 L', or 'Milk 500 ml' without a separate count, actions=[], ask how many packets (e.g. 'Sunflower oil 1 L ke kitne packet chahiye?'). '2 Sunflower oil 1 L' or '1 litre doodh' (=2 packets Milk 500 ml) DO have a quantity.\n"
        "- Ambiguous/missing qty: actions=[], ask in customer's language BOTH which exact variant AND how many packets/units (e.g. 'tel dena' -> language='hinglish', question='Aapko Sunflower oil 1 L chahiye ya Groundnut oil 1 L, aur kitne packet?').\n"
        "- Remove item in OPEN_ORDER (e.g. 'sugar hata do') -> remove without asking qty. 'order cancel karo' -> cancel.\n"
        "- Custom price/discount (e.g. 'sugar 40 me do', '40 ma aapo') -> [{\"type\":\"bargain\"}], do NOT add item.\n"
        "- Item not in PRODUCTS -> [{\"type\":\"unavailable\",\"item\":\"<name>\"}].\n"
        "- PENDING insufficient_stock: yes/haan/ok/offered qty -> confirm_pending; no/nahi -> reject_pending; other qty -> add/set_qty.\n"
        "- PENDING clarify: resolve using history (e.g. '1 sunflower' -> add 1 packet Sunflower oil 1 L).\n"
        "- Clear order -> emit action immediately, question=null. Greeting/other -> [{\"type\":\"other\"}] with short helpful question in customer's language."
    )


def validate_llm_payload(
    raw: Any, products: list[dict[str, Any]], user_text: str = ""
) -> ParsedMessage:
    if not isinstance(raw, dict):
        raise LLMError("LLM payload must be a JSON object")

    raw_lang = raw.get("language", "en")
    language = raw_lang.strip().lower() if isinstance(raw_lang, str) else "en"
    if language not in ALLOWED_LANGUAGES:
        language = "en"
    if language == "hi" and user_text and not any("\u0900" <= ch <= "\u097f" for ch in user_text):
        language = "hinglish"

    raw_actions = raw.get("actions")
    if not isinstance(raw_actions, list):
        raise LLMError("LLM payload 'actions' must be a list")

    raw_question = raw.get("question")
    question: str | None = None
    if isinstance(raw_question, str) and raw_question.strip():
        question = raw_question.strip()[:400]

    products_by_id = {int(p["id"]): p for p in products}
    validated: list[ParsedAction] = []

    for entry in raw_actions:
        if not isinstance(entry, dict):
            raise LLMError("Each action must be a JSON object")
        action_type = entry.get("type")
        if not isinstance(action_type, str) or action_type not in ALLOWED_ACTION_TYPES:
            raise LLMError(f"Unsupported action type: {action_type!r}")

        if action_type in {"add", "set_qty"}:
            pid = entry.get("product_id")
            if isinstance(pid, bool) or not isinstance(pid, int) or pid not in products_by_id:
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=question or _clarify_question(language, "generic"),
                )
            product = products_by_id[pid]
            raw_qty = entry.get("qty")
            if raw_qty is None or isinstance(raw_qty, bool):
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=question or _clarify_question(language, "generic"),
                )
            try:
                qty_milli = units_to_milli(raw_qty)
            except ValueError:
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=question or _clarify_question(language, "generic"),
                )
            if qty_milli <= 0:
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=question or _clarify_question(language, "generic"),
                )
            if is_whole_unit(product["unit"]) and qty_milli % 1000 != 0:
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=_clarify_question(
                        language, "whole_unit", name=product["name"], unit=product["unit"]
                    ),
                )
            if action_type == "add" and is_missing_explicit_qty(user_text, product["name"]):
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=_clarify_question(
                        language, "missing_qty", name=product["name"], unit=product["unit"]
                    ),
                )
            validated.append(
                ParsedAction(type=action_type, product_id=pid, qty_milli=qty_milli)
            )

        elif action_type == "remove":
            pid = entry.get("product_id")
            if isinstance(pid, bool) or not isinstance(pid, int) or pid not in products_by_id:
                return ParsedMessage(
                    language=language,
                    actions=[],
                    question=question or _clarify_question(language, "generic"),
                )
            validated.append(ParsedAction(type="remove", product_id=pid))

        elif action_type == "unavailable":
            item_name = entry.get("item")
            cleaned_item = item_name.strip()[:60] if isinstance(item_name, str) and item_name.strip() else "item"
            validated.append(ParsedAction(type="unavailable", item=cleaned_item))

        else:
            validated.append(ParsedAction(type=action_type))

    if not validated and question is None:
        raise LLMError("LLM returned neither actions nor a clarifying question")

    return ParsedMessage(language=language, actions=validated, question=question)


def parse_message(
    store_name: str,
    products: list[dict[str, Any]],
    history: list[dict[str, str]],
    pending: dict[str, Any] | None,
    open_order: dict[str, Any] | None,
    user_text: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> ParsedMessage:
    resolved_key = (os.getenv("LLM_API_KEY", "") if api_key is None else api_key).strip()
    if not resolved_key:
        raise LLMError("LLM_API_KEY is not configured")

    resolved_base = (
        os.getenv("LLM_BASE_URL", DEFAULT_LLM_BASE_URL) if base_url is None else base_url
    ).strip().rstrip("/") or DEFAULT_LLM_BASE_URL
    resolved_model = (
        os.getenv("LLM_MODEL", DEFAULT_LLM_MODEL) if model is None else model
    ).strip() or DEFAULT_LLM_MODEL

    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": build_system_prompt(store_name, products, open_order, pending),
        }
    ]
    for turn in history[-6:]:
        role = turn.get("role")
        content = turn.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_text})

    payload: dict[str, Any] = {
        "model": resolved_model,
        "messages": messages,
        "temperature": 0,
        "max_completion_tokens": 1024,
        "response_format": {"type": "json_object"},
    }
    if "gpt-oss" in resolved_model.lower():
        payload["reasoning_effort"] = "low"

    response = None
    for attempt in range(3):
        try:
            response = httpx.post(
                f"{resolved_base}/chat/completions",
                headers={"Authorization": f"Bearer {resolved_key}"},
                json=payload,
                timeout=timeout,
            )
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM network error: {type(exc).__name__}") from exc

        if response.status_code != 429 or attempt == 2:
            break
        retry_after = response.headers.get("retry-after", "")
        try:
            wait_s = min(max(float(retry_after), 0.5), 4.0)
        except ValueError:
            wait_s = 1.5 * (attempt + 1)
        time.sleep(wait_s)

    assert response is not None
    if response.status_code != 200:
        err_code = ""
        try:
            err_body = response.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("error"), dict):
                err_code = str(err_body["error"].get("code") or "")
        except ValueError:
            err_code = ""
        suffix = f" ({err_code})" if err_code else ""
        raise LLMError(f"LLM API returned HTTP {response.status_code}{suffix}")

    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM returned empty content")
        parsed_json = json.loads(_strip_code_fence(content))
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM returned invalid JSON response") from exc

    return validate_llm_payload(parsed_json, products, user_text=user_text)
