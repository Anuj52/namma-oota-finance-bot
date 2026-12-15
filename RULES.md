# Engineering Rules — Restaurant Finance Assistant (Namma Oota Kitchens)

You MUST obey these rules on every phase. Violating any rule invalidates the phase.

## 1. Accuracy & Zero-Hallucination Math

- **NEVER compute numbers inside an LLM prompt.** Every financial figure returned to a user MUST come from deterministic Python or read-only SQLite execution.
- **NEVER hardcode answers to sample questions.** Every answer must be calculated live from transactional tables.
- **NEVER query the `Summary` sheet for live user answers.** `Summary` and `Vendor payables` are reconciliation benchmarks used ONLY in automated tests (`tests/verify_numbers.py`).
- **Exact reconciliation threshold:** Every aggregated total in SQLite must match the workbook's `Summary` and `Vendor payables` sheets within `₹0.01`.

## 2. Canonical Joins & Messy-Data Transparency

- **Always join by Master IDs, never raw free-text names:**
  - Outlets -> `outlet_code` (`BLR01`–`BLR08`, `CK`)
  - Vendors -> `vendor_id` (`V001`–`V100`) — NEVER group by `Vendor name (as on bill)` because shortened names like `"Green Valley"` and `"Shree Balaji"` collide across multiple distinct vendors.
  - Aggregators -> `restaurant_id` mapped via `Outlets` (`Swiggy restaurant ID` / `Zomato restaurant ID`), and bank reconciliation via `UTR` = `Ref no`.
  - Bank settlements -> Paytm UPI MID (`PTM...`), Card MID (`388...`), `Ref no`, and cashier-to-outlet mapping from `Outlets.Cashiers`.
- **Preserve raw values + provenance:** Every database table MUST carry `source_sheet TEXT` and `source_row INTEGER` (1-indexed Excel row number). Whenever a value is normalized (outlet typo, vendor alias, mixed date string), retain the original in a `raw_*` column.
- **Never silently hide anomalies:** Every normalization, missing reference/GSTIN, missing petty-cash bill, short/unreceived payout, or cash-UPI variance MUST be logged in `data_quality_log`.
- **Date parsing rule:** Indian financial dataset (`1 Sep 2026` – `30 Nov 2026`). Always parse string dates with `dayfirst=True` so `02/09/26` becomes `2026-09-02` (never Feb 9).

## 3. Canonical Business Rules (Locked for All Phases)

- **As-of date ("today"):** `2026-11-30` (matches `Vendor payables` and `Summary` closing date).
- **"Last month":** `Nov-2026` (latest complete month in dataset). Always state the explicit month name in replies.
- **"This week" (cash-flow planning):** `2026-12-01` to `2026-12-07` (first week after closing balance on `2026-11-30`).
- **Overdue vendor definition:** `balance_due > 0` AND `due_date < '2026-11-30'`. (Bills due exactly on `2026-11-30` count as "Not yet due" per `Vendor payables`—call them out separately if relevant.)
- **Zomato / Swiggy monthly reconciliation:** Distinguish clearly between (a) POS `Daily sales` for the calendar month, (b) `Aggregator payouts` credited in that calendar month (`payout_date`), and (c) order-period cut-off overlaps + deductions (commission, GST on commission, ads, penalties, TDS 194-O) + `Short received` / `Not received` cash gaps.
- **Currency formatting:** Format all INR amounts in Indian numbering (`₹19,16,503.95` or `₹1,91,65,031.95`) and preserve exact 2-decimal precision for paise.

## 4. Workflow Discipline

- **Work strictly ONE phase at a time.** Do NOT create files belonging to future phases.
- **Run every verification command yourself** and paste the real terminal output. Never claim something works without running it.
- **Keep `data/raw_data.xlsx` immutable.** Never overwrite or edit the source Excel file.
- **Keep secrets out of Git.** Never hardcode API keys or tokens; use `.env` and list `.env` in `.gitignore`.
- **Stop at the Phase Exit Gate** and wait for user approval before starting the next phase.
