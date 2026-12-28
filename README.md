Kirana Order App

One small multi-store web app for kirana stores. Customers order by chatting in English, Hindi, or Hinglish; owners manage products, view orders, mark orders done, and export orders as CSV. Each store's data is kept separate.

Quick Start (Docker)
bash
cp .env.example .env
# Add your Groq API key to LLM_API_KEY in .env (do not commit .env)
docker compose up --build
App runs on http://localhost:8000
Reset all data and re-seed from data/stores.csv and data/products.csv:
bash
docker compose down -v
docker compose up
Run tests:
bash
python -m pytest -v
Environment Variables (for Graders / Testing)

The container starts even without a .env file or LLM_API_KEY (GET /health returns {"status": "ok", "llm_configured": false}). Without a key, POST /message saves nothing, does not cache the failed message ID, and asks the customer to resend.

Variable	Default	Purpose
LLM_API_KEY	(empty)	Groq API key (required for real chat parsing)
LLM_BASE_URL	https://api.groq.com/openai/v1	OpenAI-compatible API base URL
LLM_MODEL	openai/gpt-oss-120b	Groq model
SESSION_SECRET	(random per boot)	Signs owner session cookies (placeholder values are treated as unset)

You can pass LLM_API_KEY in .env or directly in the shell: LLM_API_KEY=your_key docker compose up.

Key URLs & APIs
Start page: http://localhost:8000/ (choose Customer or Store Owner)
Owner login / signup / dashboard: /login, /signup, /owner
Seeded demo owners: sharma@example.com / sharma-pass-1, patel@example.com / patel-pass-1
Customer chat link: /s/sharma-kirana, /s/patel-store (or type the store code on the start page)
Chat API: POST /message with {"id", "store", "from", "text"} → {"reply"} (unknown store → 404)
Orders export: GET /orders.csv with header X-API-Key: <store_api_key> (invalid/missing → 401)
Health check: GET /health
Key Decisions & Why
The LLM only turns a message into JSON; Python owns the business rules. The model never sets prices, checks stock, calculates totals, or writes to the database, so bargaining in chat cannot change a price.
Exact integer math. Prices are stored in paise and quantities in thousandths (0.5 kg → 500), so there are no float rounding errors.
Atomic stock updates. Stock is checked and reduced in one SQLite BEGIN IMMEDIATE transaction, so two buyers cannot both get the last item.
Store separation. Store data carries store_id, order_items uses composite foreign keys, and owner endpoints take store_id only from the signed HttpOnly cookie.
Duplicate messages. The LLM is called outside the database transaction, then (store_id, msg_id) is checked again inside it. LLM errors are never cached.
Web security basics. scrypt password hashes, constant-time API key check, CSRF token on owner changes, CSV formula escaping, and textContent only.
Simple stack. FastAPI, SQLite, plain HTML/CSS/JS, one container, no build step.
Assumptions
A multi-item order appears as several rows in /orders.csv with the same order_id.
A customer has at most one open (new) order per store; later messages merge into it.
Removing the last item cancels the order and keeps that item row. Cancelled orders stay in the CSV.
kg allows decimals; packet and piece need whole numbers. "1 litre doodh" means 2 packets of Milk 500 ml.
Clear messages are saved at once; unclear or low-stock ones ask and wait.
The web chat asks for a 10-digit phone number; POST /message keeps from as sent.
Each owner sees their own store's API key on the dashboard.
One Real AI Mistake & How I Found It

The bot asked which oil and how many packets after "tel dena". I replied "Sunflower oil 1 L", and the app added 1 packet although I had not given a number: the AI read "1 L" in the product name as a quantity.

I found it while testing the chat by hand in the browser, and the stored chats and order_items rows confirmed it. The fix in app/llm.py has two parts: a prompt rule about sizes inside product names, and a Python check (is_missing_explicit_qty()) that asks for the number of packets instead.

What Can Still Go Wrong
Groq free-tier rate limits or downtime. In a 20-message burst all succeeded, but some waited about 6–10 s. With more traffic a customer may be asked to resend.
Unverified phone number. /message has no OTP (to match the tester contract), so someone could order with another person's number.
SQLite suits one small container; many busy stores should move to PostgreSQL.
Unset SESSION_SECRET logs owners out when the container restarts.
Language edge cases. Unusual wording can confuse the model, and a reply may come in Hinglish for an English message.
The "Online" badges are decoration, not a real status check.
WhatsApp was not built (optional in the task).