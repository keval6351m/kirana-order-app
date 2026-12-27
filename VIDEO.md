# Demo Video Outline (5 Minutes Max)

## 0:00 – 1:00 | Store Login, Products & Multi-Store Setup
- Show `docker compose up` running on port `8000` (fresh seeded data from `data/stores.csv` and `data/products.csv`).
- Open `http://localhost:8000/login` and log in as Sharma Kirana (`sharma@example.com` / `sharma-pass-1`).
- Point out the **Customer Order Link** (`/s/sharma-kirana`) and **Store API Key** (`key-sharma`) on the dashboard.
- Switch to **Products**, add a product (or edit stock/price), and show that negative values and duplicate names are blocked.

## 1:00 – 2:30 | Customer Chat (Hindi, Hinglish, Low Stock & Fixed Prices)
- Open `http://localhost:8000/s/sharma-kirana` on a narrow/mobile-width window; enter a 10-digit phone number (e.g. `9876543210`).
- Send:
  1. `2 किलो चीनी` → Hindi reply, saved `2 kg Sugar` (`Rs 92`).
  2. `1 litre doodh` → Hinglish reply, converted to `2 packet Milk 500 ml` (`Total Rs 160`).
  3. `tel dena` → asks both which oil and how many packets.
  4. `Sunflower oil 1 L` → asks how many packets (does NOT add 1 packet).
  5. `2 packet` → adds `2 packet Sunflower oil 1 L` (`Total Rs 470`).
  6. `sugar 40 me do` → refuses discount; prices are fixed.
  7. `sugar hata do` → removes Sugar and returns stock.
- Quickly open `http://localhost:8000/s/patel-store`, send `6 bread` → asks about `4 packet` left → reply `haan` → saves 4 packets (`Rs 180`), stock drops to 0.
- Briefly show `http://localhost:8000/s/unknown-shop` → friendly `Store not found` (`404`).

## 2:30 – 3:30 | Orders Dashboard & `/orders.csv` Isolation
- Back in Sharma Kirana's **Orders** tab, show the order items, total, status, and click **Mark done**.
- Run curl/browser checks:
  - `GET /orders.csv` with a wrong `X-API-Key` → HTTP `401`.
  - `GET /orders.csv` with `key-sharma` → only Sharma orders (`new`, `done`, `cancelled`).
  - `GET /orders.csv` with `key-patel` → only Patel orders (zero data leak).

## 3:30 – 5:00 | How One Message Becomes an Order (Code Walkthrough)
- Walk through `POST /message` in `app/main.py`:
  1. Look up store by slug (`404` if missing) and check `messages(store_id, msg_id)` for duplicates.
  2. Call `parse_message()` in `app/llm.py` **outside** any DB transaction. Mention `is_missing_explicit_qty()` and `validate_llm_payload()` rejecting bad/cross-store product IDs and LLM price fields.
  3. Open `BEGIN IMMEDIATE` transaction, re-check `(store_id, msg_id)` for concurrent duplicates, call `app/orders.py` (`UPDATE products SET stock = stock - ? WHERE id = ? AND store_id = ? AND stock >= ?`), compute amount from DB price in integer paise, save `chats` + `messages`, and reply in the customer's language.
- Mention one real bug caught during testing (`"Sunflower oil 1 L"` treated as qty=1) and how we fixed it.
