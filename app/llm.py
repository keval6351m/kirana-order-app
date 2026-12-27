import json
import os
import re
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


def _clarify_question(language: str, kind: str, name: str = "", unit: str = "") -> str:
    if kind == "whole_unit":
        if language == "hi":
            return f"कृपया {name} के लिए पूरा नंबर बताएं ({unit})।"
        if language == "hinglish":
            return f"Please {name} ke liye whole number {unit} bataiye."
        return f"Please specify a whole number of {unit} for {name}."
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
        f"You are an order-understanding parser for the kirana store '{store_name}'.\n"
        "Your ONLY job is to convert the customer's latest message into strict JSON.\n"
        "Never calculate prices, discounts, stock changes, or totals.\n\n"
        f"STORE PRODUCTS (ONLY these exist):\n{json.dumps(catalog, ensure_ascii=False)}\n\n"
        f"CURRENT OPEN ORDER:\n{json.dumps(order_view, ensure_ascii=False)}\n\n"
        f"PENDING QUESTION:\n{json.dumps(pending, ensure_ascii=False)}\n\n"
        "RULES:\n"
        "1. Understand English, Hindi (Devanagari), and Hinglish (Hindi in English letters).\n"
        '2. Set "language" to "hi" (Devanagari Hindi), "hinglish" (Hindi in English letters), or "en" (English).\n'
        "3. Return ONLY a JSON object with keys: language, actions, question.\n"
        '   Allowed action objects:\n'
        '   - {"type": "add", "product_id": <int>, "qty": <number>}\n'
        '   - {"type": "set_qty", "product_id": <int>, "qty": <number>}\n'
        '   - {"type": "remove", "product_id": <int>}\n'
        '   - {"type": "cancel"}\n'
        '   - {"type": "confirm_pending"}\n'
        '   - {"type": "reject_pending"}\n'
        '   - {"type": "show"}\n'
        '   - {"type": "bargain"}\n'
        '   - {"type": "unavailable", "item": "<short name>"}\n'
        '   - {"type": "other"}\n'
        "4. Use product_id strictly from STORE PRODUCTS. Never invent IDs or substitute products.\n"
        "5. Pack/unit conversions:\n"
        '   - "1 litre doodh" / "1 L milk" with "Milk 500 ml" (unit packet) => qty 2\n'
        '   - "aadha litre doodh" / "500 ml milk" with "Milk 500 ml" => qty 1\n'
        '   - "1.5 litre doodh" => qty 3\n'
        '   - "aadha kilo" / "half kg" => 0.5, "pav kilo" / "250 g" => 0.25, "dedh kilo" => 1.5, "dhai kilo" => 2.5\n'
        '   - "1 dozen eggs" / "ek darjan ande" => 12\n'
        "6. Ambiguous or incomplete requests: NEVER guess.\n"
        '   - If multiple products match (e.g. "tel dena" / "oil" when both Sunflower oil and Groundnut oil exist) or quantity is missing for add/set_qty, set "actions": [] and write a short polite "question" in the customer\'s language.\n'
        '   - Exception: for removing an item already in CURRENT OPEN ORDER (e.g. "sugar hata do", "remove sugar"), use {"type": "remove", "product_id": <id>}.\n'
        "7. Fixed prices / bargaining: If the customer asks for a discount or names a lower/custom price (e.g. \"40 me de do\", \"40 ma aapo\", \"2 kg sugar at 40\", \"discount\"), return actions [{\"type\": \"bargain\"}] and do NOT add items at a custom price.\n"
        "8. Unavailable items: If the customer asks for something not in STORE PRODUCTS (e.g. pizza, or bread when this store has no bread), return [{\"type\": \"unavailable\", \"item\": \"<item>\"}].\n"
        "9. Pending question:\n"
        "   - If PENDING QUESTION has type \"insufficient_stock\": yes/ok/haan/theek hai/de do => [{\"type\": \"confirm_pending\"}]; no/nahi/rehne do => [{\"type\": \"reject_pending\"}]; a specific number => use add or set_qty matching pending mode.\n"
        "   - If PENDING QUESTION has type \"clarify\": combine it with recent chat history to resolve the customer's answer (e.g. \"1 sunflower\" => add 1 packet of Sunflower oil 1 L).\n"
        "10. For clear order messages (e.g. \"2 kg sugar\", \"1 litre doodh\"), emit the action immediately with \"question\": null.\n"
        "11. Do NOT output price, total, or amount fields.\n"
        "12. For greeting or unrelated text, return [{\"type\": \"other\"}] with a short helpful \"question\" in the customer's language.\n"
    )


def validate_llm_payload(raw: Any, products: list[dict[str, Any]]) -> ParsedMessage:
    if not isinstance(raw, dict):
        raise LLMError("LLM payload must be a JSON object")

    raw_lang = raw.get("language", "en")
    language = raw_lang.strip().lower() if isinstance(raw_lang, str) else "en"
    if language not in ALLOWED_LANGUAGES:
        language = "en"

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
    for turn in history[-10:]:
        role = turn.get("role")
        content = turn.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_text})

    payload = {
        "model": resolved_model,
        "messages": messages,
        "temperature": 0,
        "max_completion_tokens": 1024,
        "response_format": {"type": "json_object"},
    }

    try:
        response = httpx.post(
            f"{resolved_base}/chat/completions",
            headers={"Authorization": f"Bearer {resolved_key}"},
            json=payload,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM network error: {type(exc).__name__}") from exc

    if response.status_code != 200:
        raise LLMError(f"LLM API returned HTTP {response.status_code}")

    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM returned empty content")
        parsed_json = json.loads(_strip_code_fence(content))
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("LLM returned invalid JSON response") from exc

    return validate_llm_payload(parsed_json, products)
