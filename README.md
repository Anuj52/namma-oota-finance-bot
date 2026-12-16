# Namma Oota Finance Assistant (`namma-oota-finance-bot`)

An accurate, auditable, zero-hallucination AI finance assistant for **Namma Oota Kitchens Pvt Ltd** (8 Bengaluru outlets `BLR01`–`BLR08` + Central Kitchen `CK` & Staff Canteen, covering **1 Sep 2026 – 30 Nov 2026**).

- **Live Telegram Bot:** `https://t.me/namma_oota_finance_bot` (`@namma_oota_finance_bot`)
- **Demo Video:** https://drive.google.com/file/d/1h9mP08o5hx39XxtTa0xYkmTIubJokje6/view?usp=sharing
- **GitHub Repo:** `https://github.com/Anuj52/namma-oota-finance-bot`

---

## Architecture & Zero-Hallucination Math

```text
Telegram User (Text / Voice Note / /pdf / /audit / /reset)
        │
        ▼
  src/bot.py  (python-telegram-bot v22+, auto-ingests finance.db on startup)
        │  ├── Voice notes ──▶ src/voice.py (Groq Whisper / Gemini native audio / OpenAI Whisper)
        │  └── PDF export  ──▶ src/pdf_generator.py (fpdf2)
        ▼
  src/agent.py (OpenAI SDK or Native google-genai tool-calling loop, max 12 iterations)
        │  ├── run_sql            ──▶ src/db.py (read-only URI mode, SELECT/WITH only) ──▶ data/finance.db
        │  ├── check_data_quality ──▶ data_quality_log (386 logged anomalies)
        │  └── prepare_pdf_report ──▶ structured PDF spec
        ▼
  data/state.db (persistent per-chat conversation memory)
```

### Why the Math Never Hallucinates
1. **No raw spreadsheet rows in LLM prompts:** Excel tabs are normalized by `src/ingest.py` into 11 relational SQLite tables in `data/finance.db`, each carrying `source_sheet` and 1-indexed `source_row` provenance.
2. **All arithmetic happens in SQLite:** Sums, differences, percentages, and aging buckets are computed deterministically inside read-only SQL (`ROUND(..., 2)`) via `src/db.py` (`file:...?mode=ro` + strict `SELECT`/`WITH` validation).
3. **`Summary` and `Vendor payables` are excluded from live queries:** They are never ingested into `finance.db` and are used strictly as ground-truth benchmarks in `tests/verify_numbers.py`.

---

## Messy-Data Catches & Business Assumptions

All detected anomalies are logged transparently in `data_quality_log` (386 rows) and inspectable via `/audit`:

- **Vendor Name Collisions (49 bill mismatches):** Shortened bill names like `"Green Valley"` (`V003`, `V017`, `V049`) and `"Shree Balaji"` (`V030`, `V037`) collide across multiple vendors. All joins and groupings use canonical `vendor_id` (`V001`–`V100`), never `raw_vendor_name`.
- **Mixed Indian Date Formats (40 rows):** `Purchase invoices` mixes Excel datetimes (110 rows) with string formats (`DD-MM-YYYY`, `DD/MM/YY`, `D Mon YYYY`; 40 rows). Parsed deterministically with `dayfirst=True` to ISO `YYYY-MM-DD`, preserving `raw_invoice_date`.
- **Outlet Normalization:** Normalized 24 `Petty cash` rows using outlet codes (`BLR01`–`BLR08`) and 11 `Cash-UPI variance` spelling typos (`Indira Nagar`, `Kormangala`, `Malleswaram`) to canonical `outlet_code`, retaining `raw_outlet`.
- **Bank & Aggregator Reconciliation:** Classified 100% of 2,086 `Bank statement` narrations (0 unmatched), extracted UTRs from `NEFT CR-SWIGGY/ZOMATO` narrations, mapped cashier-tagged cash deposits via `Outlets.Cashiers`, and flagged 2 `Not received` Zomato payouts (`ZMT189047360927`, `ZMT189053691004`) plus 7 `Short received` settlements.

### Locked Business Rules (`RULES.md`)
- **As-of Date ("today"):** `2026-11-30`
- **"Last month":** `Nov-2026` (November 2026)
- **"This week" (cash-flow planning):** `2026-12-01` to `2026-12-07`
- **Overdue Vendor Payables:** `balance_due > 0 AND due_date < '2026-11-30'` (bills due on `2026-11-30` count as `Not yet due` per `Vendor payables`)
- **Aggregator Reconciliation:** Separates calendar-month POS `Daily sales` from `payout_date` bank credits, weekly period cut-offs, settlement deductions (commission, 18% GST on commission, ads/promotions, penalties, TDS 194-O), and `Not received` / `Short received` cash gaps.

---

## Verification & Local Setup

### 1. Install Dependencies & Configure `.env`
```bash
pip install -r requirements.txt
cp .env.example .env
# Fill in TELEGRAM_BOT_TOKEN, LLM_API_KEY, LLM_MODEL (e.g. gemini-3.5-flash-lite), and optional GROQ_API_KEY
```

### 2. Build Databases & Run All Tests
```bash
# Rebuild data/finance.db and data/state.db from Excel
python -m src.ingest

# Run offline reconciliation (₹0.01 tolerance vs Summary & Vendor payables) + unit tests
pytest -v tests/verify_numbers.py tests/test_agent_unit.py tests/test_phase4_unit.py

# Run live 6-question LLM evaluation (requires LLM_API_KEY in .env)
python -u -m tests.eval_agent
```

### 3. Run Locally or Deploy (Railway / Render)
```bash
# Terminal CLI
python -m src.agent

# Telegram Bot
python -m src.bot
```
For **Railway** or **Render**, `Procfile` (`worker: python -m src.bot`) and `runtime.txt` (`python-3.12.3`) are included. Set your environment variables (`TELEGRAM_BOT_TOKEN`, `LLM_API_KEY`, `LLM_MODEL`, optional `GROQ_API_KEY`); the worker automatically runs `ingest_all()` on startup if `data/finance.db` is not present.

---

## Bot Commands & Features
- **Natural-language Q&A & Follow-up Memory:** Multi-turn context persisted in `data/state.db`
- **Voice Notes:** Automatic transcription via Groq Whisper (or Gemini native audio / OpenAI Whisper fallback)
- **`/start`:** Welcome message with clickable starter question buttons
- **`/pdf`:** Export the latest breakdown as an executive PDF report (`fpdf2`)
- **`/audit`:** Summary of `data_quality_log` anomalies
- **`/reset`:** Clear conversation memory for the current chat

---

## How AI Coding Tools Were Used
This project was built using a phased, rule-driven workflow (`RULES.md` + `DATA_AUDIT.md`) with an AI coding assistant for repository scaffolding, deterministic ETL (`src/ingest.py`), tool-calling agent orchestration (`src/agent.py`), Telegram/voice/PDF integration, and test authoring. Every financial number, date-parsing rule, and edge case was programmatically verified against the raw Excel workbook via `tests/verify_numbers.py` (`₹0.01` tolerance) and `tests/eval_agent.py` (`6/6` live checks passing).
