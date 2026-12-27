# Kirana Order App — NOTES.md

> Source of truth: `Kriyalo task kirana store app.pdf`  
> Reference guide: `Kirana_App_Project_Report.pdf`

## Project Rules (Always Follow)
- **Stack:** Python FastAPI, SQLite, plain HTML/CSS/JS, single Docker container on port `8000`.
- **LLM boundary:** LLM only converts a customer message into structured JSON. Python decides product validity, price, stock, totals, and DB writes.
- **Tenant isolation:** Every database query on store data filters by `store_id`.
- **Workflow:** One step at a time, then stop. Explain code in simple Gujarati written in English letters (Gujlish).
- **Verification:** After each step, run tests, show real output, and update this file.
- **Docker contract:** `docker compose up` starts on port `8000`; `docker compose down -v` clears all data. Empty DB seeds from `data/stores.csv` and `data/products.csv`.
- **API contract:**
  - `POST /message` with `{"id", "store", "from", "text"}` -> `{"reply": "..."}`
  - `GET /orders.csv` with `X-API-Key` header (invalid/missing -> HTTP `401`) -> CSV columns `order_id,customer,product,qty,amount,status`

## Disagreements / Gaps Between Report PDF and Task PDF (Following Task PDF)
1. **Missing `name` column in `stores` table:** Task PDF `data/stores.csv` has `store,name,email,password,api_key`. Report PDF schema omitted `name`. We will include `name` in `stores`.
2. **Missing `store_id` filter in report's `add_item` snippet:** Report PDF wrote `SELECT price FROM products WHERE id=?` without `AND store_id=?`. We will always filter by `store_id`.
3. **LLM call inside DB transaction in report's `/message` snippet:** Report PDF code snippet wraps `handle(...)` inside `with transaction() as db:`, conflicting with its own note to run LLM calls outside the DB transaction. We will call the LLM **before** opening the write transaction.
4. **Duplicate product update in `add_item`:** Report PDF text says to update the existing `order_items` row when the same product is added again, but its snippet only does `INSERT`. We will merge/update the existing row in the same order.
5. **External units/amounts in `/orders.csv`:** Report PDF stores price in paisa and qty in thousandths (`0.5 kg = 500`), but doesn't remind to convert back for `/orders.csv`. Task PDF requires external `qty` in product file units (e.g., `2`, `0.5`) and `amount` in rupees (e.g., `92`).
6. **`order_items` tenant isolation:** Report PDF schema has no `store_id` column on `order_items`. We will include `store_id` on `order_items` so every query on store data can filter directly by `store_id`.
7. **Chat/UI language:** Report PDF mockups use Gujlish (`Message lakho...`, `4 j chhe, 4 lau?`), while Task PDF requires understanding English, Hindi, and Hinglish (Hindi in English letters) with an English example reply (`Done! 2 kg Sugar, total Rs 92.`). We will keep the UI clean in English and make chat replies match the customer's language (English/Hinglish/Hindi).
8. **Optional WhatsApp:** Only consider after everything required is complete and tested.

## Step-by-Step Plan (One Step at a Time)
- [x] **Step 0:** Read both PDFs, compare differences, create `NOTES.md` (no code yet).
- [x] **Step 1:** Folder structure, `requirements.txt` (pinned), `Dockerfile`, `docker-compose.yml`, `.env.example`, `.gitignore`, `data/stores.csv`, `data/products.csv`, minimal `app/main.py` with `GET /health`, and `tests/test_health.py`.
- [x] **Step 2:** SQLite schema (`app/db.py`) + CSV seeder (`app/seed.py`) with password hashing, trimmed CSV reading, integer paise/thousandths, empty-DB-only seeding, FastAPI lifespan startup hook, and unit tests (`tests/test_db_seed.py`).
- [x] **Step 3:** Order rules engine (`app/orders.py`) — atomic stock update, price from DB, integer math (paisa + milli-units, `ROUND_HALF_UP`), `add`, `set_qty`, `remove`, `cancel`, `show total`, `mark done`, duplicate `order_items` merge, removing last item cancels order (keeping last qty, no `qty=0` rows), unit rules (whole numbers for packet/piece, decimals allowed for kg), strict `store_id` filtering on every query, both `*_tx` and standalone wrappers + unit tests (`tests/test_orders.py`, including concurrent last-stock race and cross-store product/order attempts).
- [x] **Step 4:** Groq LLM message parser (`app/llm.py`) + `POST /message` (`app/main.py`) — strict JSON schema, store-scoped products/history/pending, LLM called outside DB transaction, idempotent `(store_id, msg_id)` with in-transaction re-check for concurrent duplicates, `from` preserved verbatim, unknown store returns `404`, English/Hindi/Hinglish replies, LLM failure returns retry prompt without caching. Mocked tests (`tests/test_message.py`) + live Docker Groq verification.
- [x] **Step 5:** `GET /orders.csv` endpoint — `X-API-Key` auth with `hmac.compare_digest` (`401` on wrong/missing), strict `store_id` filter across all joined tables, exact columns `order_id,customer,product,qty,amount,status`, clean unit & rupee formatting, cancelled orders kept with last item qty (no `qty=0` rows), CSV formula injection protection (`_csv_safe`), unit tests (`tests/test_orders_csv.py`), and live Docker verification.
- [x] **Step 6:** Store owner auth, APIs & UI (`app/auth.py`, `app/main.py`, `app/static/`) — signup/login/logout with signed `HttpOnly` `SameSite=Lax` cookie, unique slug & API key on signup, CSRF header (`X-CSRF-Token`) on all state-changing owner endpoints, dashboard showing customer link & own `api_key`, products add/edit (rejects negative values, duplicates, fractional packet/piece stock), orders list & `Mark done`, `store_id` strictly from session, mobile-first `#0f7a5a` HTML/CSS/JS using only `textContent` (zero `innerHTML`) + cross-store isolation tests (`tests/test_owner.py`).
- [x] **Step 7:** Public customer chat page (`/s/{store_slug}`) + `GET /api/stores/{store_slug}` — 10-digit phone entry gate, mobile-first `#0f7a5a` chat calling `POST /message` with unique `id` per message and safe retry `id` reuse on failure, `Send` disabled while waiting, `textContent` only (zero `innerHTML`), friendly `404` "Store not found" page, placeholder `SESSION_SECRET="change-me-to-a-long-random-string"` treated as unset (`app/auth.py`) + tests (`tests/test_chat_page.py`).
- [ ] **Step 8:** Full end-to-end tests (including Docker `down -v` then `up`, CSV reload, concurrent last-stock test, multi-store isolation, Hindi/Hinglish chat), README (with run steps, decisions, assumptions, AI mistake & fix, risks), and prep notes for the 5-min demo video.

## Confirmed Decisions (Approved by User)
1. **LLM provider:** Groq. Env vars: `LLM_API_KEY`, `LLM_BASE_URL` (default `https://api.groq.com/openai/v1`), `LLM_MODEL` (default updated to `openai/gpt-oss-120b` after verifying `llama-3.3-70b-versatile` is no longer offered by Groq). App starts even if `LLM_API_KEY` is empty.
2. **Removing the last item:** Cancels the order (`status = 'cancelled'`). Keeps its item row with the **last quantity** — **no `qty=0` rows** in DB or `/orders.csv`.
3. **Cancelled orders in `/orders.csv`:** Stay in `/orders.csv` with `status = cancelled`.
4. **Open order grouping:** Follow-up messages join the same open `new` order (e.g., `"2 kg sugar"` then `"1 sunflower"` -> one `order_id`, total Rs 247).
5. **Store API key visibility:** Show the store's own `api_key` on its dashboard after login (stored so owner can view it, matched safely with `hmac.compare_digest` on `GET /orders.csv`).
6. **Chat reply language:** Reply in the customer's language: **English, Hindi, or Hinglish**.
7. **Phone numbers:** Web chat page requires a **10-digit** phone number. `POST /message` keeps the `"from"` value **as sent** (trimmed only).
8. **Step 1 health endpoint:** Minimal `app/main.py` with `GET /health`.
9. **All report fixes & other assumptions below are approved.**

## Assumptions & Implementation Details
- **Internal numeric storage:** Price stored in paisa (`int`, Rs 46 -> `4600`), qty stored in milli-units (`int`, 0.5 kg -> `500`, 2 packet -> `2000`), line amount in paisa = `round(price_paisa * qty_milli / 1000)` (converted to clean rupees in `/orders.csv` and replies).
- **CSV `amount` & `qty` format:** Output as integer if whole number (e.g. `2`, `92`), or decimals otherwise (e.g. `0.5`, `22.5`).
- **Multiple items per order in `/orders.csv`:** One row per line item, sharing the same `order_id`.
- **Active order per customer:** A customer (`store_id`, `phone`) has at most one active `new` order at a time. New additions/edits/removals apply to that `new` order; once owner marks it `done` or customer cancels it, the next order starts a fresh `order_id`.
- **Clear message = save immediately:** If product, unit/variant, qty, and stock are all clear, save immediately and reply with item summary + total (no extra confirmation step).
- **Insufficient stock:** Do not modify stock/order for that item; save a pending question with how much is left and ask customer whether to take the available qty.
- **Ambiguous products / units:** e.g. `"tel dena"` asks which oil (Sunflower vs Groundnut) and how many packets. `"1 litre doodh"` maps to 2 packets of `Milk 500 ml` (since unit is `packet`).
- **Unit rules:** `kg` allows decimals (`0.5`, `1.5`, etc.); `packet` and `piece` require whole numbers.
- **Bargaining / fixed prices:** Ignore customer price demands, never change DB price, politely say prices are fixed.
- **Idempotency:** `messages` table keyed by `(store_id, msg_id)`. Duplicate `msg_id` for the same store returns the exact previously saved reply without re-running LLM or modifying stock. LLM/system failures are **not** cached so retries work.
- **Cross-store safety:** Internal integer `store_id` used everywhere; every table storing store data (`products`, `orders`, `order_items`, `chats`, `messages`) carries `store_id`. Owner APIs derive `store_id` solely from the signed session cookie.
- **Auth & secrets:** Passwords hashed with stdlib `hashlib.scrypt` / `pbkdf2_hmac`. `SESSION_SECRET` loaded from env with a safe fallback for local container restarts if unset (documented in README as a risk/note).
- **Store link format:** `/s/{store_slug}` for customers (e.g. `/s/sharma-kirana`).
- **LLM failure fallback:** Do not save or alter any order; return a polite "try again shortly" message and do **not** save to `messages` idempotency cache.
- **No WhatsApp yet:** Excluded from core steps; can be added only after Step 9 passes if desired.

## Unclear / Questions for User
*(All initial questions answered on 2026-12-27.)*

## AI Mistakes & Fixes Log (for final README)
- **Stale default Groq model (`llama-3.3-70b-versatile`):** Initially defaulted `LLM_MODEL` to `llama-3.3-70b-versatile` from memory/older guides. When verifying against Groq's live `/openai/v1/models` endpoint inside the container, `MODEL_PRESENT: False` (shut down on free/developer tier on Aug 16, 2026). Updated default in `app/llm.py`, `docker-compose.yml`, and `.env.example` to `openai/gpt-oss-120b`.
- **Reasoning tokens starving JSON output on `openai/gpt-oss-120b`:** With a longer prompt, Groq returned HTTP `400 (output_parse_failed)` with `failed_generation: ""` because reasoning tokens ate the 1024-token budget. Fixed by setting `reasoning_effort: "low"` for `gpt-oss` models (cut reasoning to 17 tokens, ~0.18s latency) and compacting the system prompt (~1,850 -> ~700 tokens) + adding bounded HTTP `429` retries so rapid bursts stay under Groq's 8,000 TPM limit.
- **Devanagari reply drift after multi-turn Hindi history:** When a customer sent Devanagari (`"2 किलो चीनी"`) followed by Roman Hinglish (`"aadha kilo moong dal"`), the LLM occasionally returned `language: "hi"`. Fixed deterministically in `app/main.py`: if the customer's latest text contains no Devanagari characters, map `"hi"` -> `"hinglish"`.

## Progress Log
- **2026-12-27 (Step 0):** Read both PDFs fully, noted all differences between Task PDF and Report PDF, created `NOTES.md`.
- **2026-12-27 (Step 1):** Created folder structure (`app/`, `app/static/`, `data/`, `tests/`), `requirements.txt` (pinned: `fastapi==0.168.5`, `uvicorn==0.58.0`, `httpx==0.29.0`, `pytest==9.2.0`), `Dockerfile`, `docker-compose.yml` (port 8000, named volume `dbdata:/app/db`, read-only `./data:/app/data:ro`), `.env.example`, `.gitignore`, `data/stores.csv`, `data/products.csv`, minimal `app/main.py` (`GET /health`), and `tests/test_health.py`.
  - **Checks run:** `docker compose config` passed cleanly. `python -m pytest -v` passed (`2 passed, 1 warning in 13.57s`) against local env (`fastapi 0.143.0`, `uvicorn 0.49.0`, `httpx 0.28.1`, `pytest 9.1.1`).
  - **Docker verified by user:** Docker Desktop running and `GET /health` works.
- **2026-12-27 (Step 2):** Verified `data/stores.csv` (2 stores) and `data/products.csv` (14 products) match Task PDF 100%. Added `app/db.py` (tables `stores` with `name`, `products`, `orders`, `order_items` with `store_id` + composite FKs + `CHECK (qty > 0)`, `chats`, `messages` keyed by `(store_id, msg_id)`, partial unique index ensuring one `new` order per `(store_id, phone)`, `BEGIN IMMEDIATE` transaction helper, exact `Decimal` paise/milli-unit helpers, `scrypt` password hashing), `app/seed.py` (seeds only when `stores` is empty, trims spaces, handles UTF-8 BOM, rolls back on error), wired `seed_from_csv()` into `app/main.py` lifespan, and added `tests/test_db_seed.py`.
  - **Checks run:** `python -m pytest -v` passed (`8 passed, 1 warning in 26.92s`).
- **2026-12-27 (Step 3):** Added `app/orders.py` (`add_item`, `set_item_qty`, `remove_item`, `cancel_order`, `get_open_order`, `mark_order_done` + `*_tx` helpers) and `tests/test_orders.py` (9 tests including concurrent last-stock test with `ThreadPoolExecutor` + `Barrier` and cross-store rejection tests).
  - **Checks run:** `python -m pytest -v` passed (`17 passed, 1 warning in 36.55s`).
- **2026-12-27 (Step 4):** Added `app/llm.py` (Groq OpenAI-compatible JSON parser, Python validation rejecting cross-store IDs & fractional packet/piece quantities, ignores any LLM price fields), updated `app/main.py` with `POST /message` (3-phase flow: read context -> LLM outside tx -> `BEGIN IMMEDIATE` re-check + `app/orders.py` + save chat/message), updated default `LLM_MODEL` to `openai/gpt-oss-120b` in `docker-compose.yml`, `.env.example`, and `app/llm.py`, and added `tests/test_message.py` (6 mocked tests including concurrent duplicate `id` race and uncached LLM failure).
  - **Checks run:** `python -m pytest -v` passed (`23 passed, 1 warning in 102.26s`). Live Groq `/models` inside container showed `llama-3.3-70b-versatile` missing (`MODEL_PRESENT: False`) and `openai/gpt-oss-120b` available. Rebuilt via `docker compose up --build -d` and tested live with `$env:LLM_MODEL="openai/gpt-oss-120b"`: `"2 kg sugar"` -> `Done! 2 kg Sugar, total Rs 92.`, `"1 litre doodh"` -> `Ho gaya! 2 packet Milk 500 ml add kar diya. Total Rs 160.`, `"tel dena"` -> `Which oil do you want? Sunflower oil or Groundnut oil?`, duplicate `live-1` -> exact cached reply, unknown store -> `404`.
  - **Follow-up note:** Update `LLM_MODEL=openai/gpt-oss-120b` in your local `.env` (not modified by agent). Small prompt polish possible: for `"tel dena"`, model asked in English instead of Hinglish and didn't ask for quantity yet.
- **2026-12-27 (Step 4 Chat Polish & Live Verification):** Updated `app/llm.py` (`tel dena` Hinglish rule asking both variant and packet count, `reasoning_effort="low"` for `gpt-oss` models, compacted system prompt to reduce token usage under Groq's 8,000 TPM limit, bounded HTTP `429` retry, safe Groq error code logging). Added deterministic Roman-vs-Devanagari guard in `app/main.py`. Added 2 new tests in `tests/test_message.py`.
  - **Checks run:** `python -m pytest -v` passed (`25 passed, 1 warning in 87.64s`). Rebuilt via `docker compose up --build -d`. Confirmed `MODEL: openai/gpt-oss-120b` active from user's `.env`. Live 9-message run (`v4-s1..s7` on `sharma-kirana` / `5000000921` and `v4-p1..p2` on `patel-store` / `5000000922`) succeeded 9/9 with exact order rows and stock restoration. Note: `live-4` in the earlier run returned `404` intentionally because it sent `"store": "no-store"` to test unknown-store handling.
- **2026-12-27 (Step 5):** Added `GET /orders.csv` to `app/main.py` (`X-API-Key` lookup using `hmac.compare_digest`, `401` on missing/blank/invalid key, strict `store_id` filter on `order_items`/`orders`/`products`, exact columns `order_id,customer,product,qty,amount,status`, cancelled orders preserved, CSV formula injection escaping with leading `'`) and added `tests/test_orders_csv.py` (4 tests).
  - **Checks run:** `python -m pytest -v` passed (`29 passed, 1 warning in 66.41s`). Rebuilt via `docker compose up --build -d`. Verified live `401` (missing & wrong key), Sharma CSV (orders 1–4 including cancelled #4, zero Patel rows), and Patel CSV (order #5 only, zero Sharma rows).
- **2026-12-27 (Step 6):** Added `app/auth.py` (HMAC-SHA256 signed `HttpOnly`/`SameSite=Lax` cookie, random fallback secret if `SESSION_SECRET` unset, CSRF token verification, unique slug & API key generation), owner auth/products/orders APIs in `app/main.py` (`store_id` strictly from session, rejects negative price/stock, duplicate names, fractional packet/piece stock, CSRF checked on all mutations), mobile-first `#0f7a5a` UI (`app/static/styles.css`, `login.html`, `signup.html`, `auth.js`, `owner.html`, `owner.js` — zero `innerHTML`), and `tests/test_owner.py` (5 tests proving cross-store isolation, CSRF, validation, tampered cookie rejection).
  - **Checks run:** `python -m pytest -v` passed (`34 passed, 1 warning in 22.06s`). Rebuilt via `docker compose up --build -d`.
- **2026-12-27 (Step 7):** Added `GET /s/{store_slug}`, `GET /api/stores/{store_slug}` (returns only `slug` and `name`), `app/static/chat.html`, `app/static/chat.js`, `app/static/store_not_found.html`, and chat CSS in `app/static/styles.css`. Updated `app/auth.py` so placeholder `SESSION_SECRET="change-me-to-a-long-random-string"` is treated as unset. Added `tests/test_chat_page.py` (4 tests).
  - **Checks run:** `python -m pytest -v` passed (`38 passed, 1 warning in 21.41s`). Rebuilt via `docker compose up --build -d`.
