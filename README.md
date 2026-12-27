# Kirana Order App

One small multi-store web app for kirana stores. Customers order by chatting in English, Hindi, or Hinglish; owners manage products, view orders, mark orders done, and export orders as CSV. Each store's data is strictly isolated.

## Quick Start (Docker)

```bash
cp .env.example .env
# Add your Groq API key to LLM_API_KEY in .env (do not commit .env)
docker compose up --build
```

- App runs on `http://localhost:8000`
- Reset all data and re-seed from `data/stores.csv` and `data/products.csv`:
  ```bash
  docker compose down -v
  docker compose up
  ```
- Run tests:
  ```bash
  python -m pytest -v
  ```

### Environment Variables (for Graders / Testing)

The container starts even without a `.env` file or `LLM_API_KEY` (`GET /health` returns `{"status": "ok", "llm_configured": false}`). Without a key, `POST /message` saves nothing, does not cache the failed message ID, and asks the customer to resend.

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_API_KEY` | *(empty)* | Groq API key (required for real chat parsing) |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | OpenAI-compatible API base URL |
| `LLM_MODEL` | `openai/gpt-oss-120b` | Active Groq model |
| `SESSION_SECRET` | *(random per boot)* | Secret for signing owner session cookies (placeholder values are treated as unset) |

You can pass `LLM_API_KEY` in `.env` or directly in the shell: `LLM_API_KEY=your_key docker compose up`.

### Key URLs & APIs

- Owner login / signup / dashboard: `http://localhost:8000/login`, `/signup`, `/owner`
- Seeded demo owners: `sharma@example.com` / `sharma-pass-1`, `patel@example.com` / `patel-pass-1`
- Customer chat link: `http://localhost:8000/s/sharma-kirana`, `http://localhost:8000/s/patel-store`
- Chat API: `POST /message` with `{"id", "store", "from", "text"}` → `{"reply"}` (unknown store → `404`)
- Orders export: `GET /orders.csv` with header `X-API-Key: <store_api_key>` (invalid/missing → `401`)
- Health check: `GET /health`

## Key Decisions & Why

- **LLM only parses intent to JSON; Python owns all business rules.** The model never sets prices, checks stock, calculates totals, or writes to SQLite. Fixed prices cannot be bypassed by bargaining in chat.
- **Exact integer math.** Prices are stored in integer paise (Rs 46 → `4600`) and quantities in integer thousandths (`0.5 kg` → `500`), eliminating float rounding bugs.
- **Atomic stock updates.** Stock checks and deductions run inside a single SQLite `BEGIN IMMEDIATE` transaction with `UPDATE products SET stock = stock - ? WHERE id = ? AND store_id = ? AND stock >= ?`. Two simultaneous buyers cannot both claim the last stock.
- **Multi-tenant isolation at every layer.** Every table with store data (`products`, `orders`, `order_items`, `chats`, `messages`) carries `store_id`. `order_items` uses composite foreign keys to `orders(id, store_id)` and `products(id, store_id)`, and owner endpoints take `store_id` strictly from the signed `HttpOnly` session cookie.
- **Idempotency outside the LLM lock.** `POST /message` calls Groq outside any DB transaction, then re-checks `(store_id, msg_id)` inside `BEGIN IMMEDIATE` so concurrent duplicate copies only apply once. LLM errors are never cached.
- **Web security basics.** Passwords hashed with stdlib `scrypt`, `X-API-Key` matched via `hmac.compare_digest`, `HttpOnly` + `SameSite=Lax` signed cookie + `X-CSRF-Token` on all owner mutations, CSV formula-injection escaping (`_csv_safe`), and DOM rendering with `textContent` only (no `innerHTML`).
- **Simple stack.** FastAPI, SQLite, plain HTML/CSS/JS, one Docker container — no build step, easy to run and review.

## Assumptions

- Multi-item orders appear as multiple rows in `/orders.csv` sharing the same `order_id`.
- A customer has at most one open (`new`) order per store; follow-up messages merge into it until marked `done` or `cancelled`.
- Removing the last item of an open order cancels it while keeping the item row with its last quantity (no `qty=0` rows). Cancelled orders remain in `/orders.csv` with `status=cancelled`.
- `kg` allows decimals (`0.5`); `packet` and `piece` require whole numbers. `"1 litre doodh"` maps to `2` packets of `Milk 500 ml`.
- Clear messages are saved immediately; ambiguous or low-stock messages ask and wait.
- Replies match the customer's language (English, Hindi Devanagari, or Roman Hinglish).
- The web chat page requires a 10-digit phone number; `POST /message` keeps `"from"` verbatim as sent.
- Each store's own `api_key` is displayed on its owner dashboard after login.

## One Real AI Mistake & How It Was Found

During live testing on `sharma-kirana`, after sending `"tel dena"` (the bot asked which oil and how many packets), the customer replied **`"Sunflower oil 1 L"`** — and the app mistakenly added **1 packet** instead of asking how many packets. The LLM treated `"1 L"` inside the product name as a quantity.

We caught it by inspecting the real SQLite `chats` and `order_items` rows for that test phone number. We fixed it in two layers inside `app/llm.py`:
1. Added an explicit prompt rule separating sizes embedded in product names (`Sunflower oil 1 L`, `Milk 500 ml`) from pack conversions (`1 litre doodh` = 2 packets).
2. Added a deterministic Python validator (`is_missing_explicit_qty()`) that intercepts `add` whenever the user typed a sized product name without a separate quantity and asks how many packets they want.

*(Also caught during live Groq checks: the initially defaulted `llama-3.3-70b-versatile` model had been shut down on Groq's free/dev tier, so we switched to `openai/gpt-oss-120b` with `reasoning_effort="low"` and a compact prompt after seeing HTTP 400 `output_parse_failed` and HTTP 429 rate limits.)*

## What Can Still Go Wrong

- **Groq free-tier rate limits / downtime:** Under heavy bursts, requests queue for retries (20/20 succeeded in our burst test, with later calls taking ~6–10s waiting on `Retry-After`) or may return a retry message if Groq is unreachable.
- **Unverified `from` phone on `POST /message`:** Because `/message` has no OTP login (matching the tester API contract), someone could send orders using another person's phone number.
- **SQLite scaling:** Great for a small single-container deployment, but many concurrent stores writing heavily should move to PostgreSQL.
- **Unset `SESSION_SECRET`:** Without a fixed `SESSION_SECRET` in `.env`, a random secret is generated per boot, which logs out owners on container restart.
- **Natural-language edge cases:** Unusual slang or multi-sentence edits can still occasionally confuse the LLM or drift reply language (`burst-10` and `burst-17` replied in Hinglish to `"1 kg sugar"`, though the saved order was exact).
- **WhatsApp Cloud API:** Intentionally left out (marked optional in the task).
