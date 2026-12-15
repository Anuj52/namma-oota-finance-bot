# DATA AUDIT REPORT — Namma Oota Kitchens (Sep–Nov 2026)

**Source:** `Restaurant chain dummy data Sep-Nov 2026.xlsx`  
**As-of Date:** `2026-11-30`

## 1. Sheet Inventory & Header Structure

| Sheet Name | Raw Rows | Raw Cols | Header Row (1-idx) | Data Rows | Non-Data Rows to Strip |
|---|---:|---:|---:|---:|---|
| Readme | 1000 | 1 | 5 | 995 | Rows 1-4 metadata/title |
| Summary | 1000 | 5 | 4 | 996 | Rows 1-3 title/section header; multi-table report |
| Outlets | 1000 | 12 | 1 | 999 | None |
| Daily sales | 2947 | 20 | 1 | 2946 | None |
| Catering invoices | 1000 | 18 | 1 | 999 | None |
| Aggregator payouts | 1000 | 19 | 1 | 999 | None |
| Vendors | 1000 | 12 | 1 | 999 | None |
| Purchase invoices | 1000 | 19 | 1 | 999 | None |
| Vendor payables | 1000 | 13 | 3 | 996 | Rows 1-2 ('As of' metadata + blank); last row 'Total' footer |
| Petty cash | 1000 | 7 | 1 | 999 | None |
| Cash-UPI variance | 1000 | 11 | 1 | 999 | None |
| Bank accounts | 1000 | 8 | 1 | 999 | None |
| Bank statement | 2088 | 7 | 1 | 2086 | Row 2 'OPENING BALANCE' |

## 2. Messy-Data & Collision Registry

| Category | Sheet | Count | Sample Excel Rows / Details | Planned Normalization Rule (Phase 2) |
|---|---|---:|---|---|
| Mixed string dates | Purchase invoices | 40 | Patterns: {'DD-MM-YYYY': 13, 'DD/MM/YY': 12, 'D Mon YYYY': 15}; Samples: {'DD-MM-YYYY': [4, 9, 19], 'DD/MM/YY': [8, 17, 34], 'D Mon YYYY': [12, 16, 21]} | Parse with `pd.to_datetime(..., dayfirst=True)` -> `YYYY-MM-DD`; keep `raw_invoice_date` |
| Vendor name mismatches | Purchase invoices | 49 | Colliding bill names: {'Green Valley': ['V003', 'V017', 'V049'], 'Shree Balaji': ['V030', 'V037']} | Always join by `Vendor ID`; keep `raw_vendor_name` |
| Non-outlet `Bill to` | Purchase invoices | 43 | {'Central Kitchen - Bommasandra': 31, 'Staff Canteen (CK)': 12} | Map `Central Kitchen - Bommasandra` -> `CK`, `Staff Canteen (CK)` -> `SC` |
| Missing `Vendor GSTIN` | Purchase invoices | 26 | — | Log in `data_quality_log` |
| Paid/Part-paid missing `Payment ref` | Purchase invoices | 10 | — | Log in `data_quality_log` |
| Outlet code instead of name | Petty cash | 24 | `BLR01`–`BLR08` | Normalize via `Outlets` lookup; keep `raw_outlet` |
| Missing bill (`Bill available == 'No'`) | Petty cash | 57 | — | Log in `data_quality_log` |
| Missing `Paid to` | Petty cash | 11 | — | Log in `data_quality_log` |
| Outlet spelling mismatches | Cash-UPI variance | 11 | {'Indira Nagar': {'count': 6, 'rows': [19, 45, 82, 86, 131]}, 'Kormangala': {'count': 1, 'rows': [112]}, 'Malleswaram': {'count': 4, 'rows': [16, 28, 60, 105]}} | Normalize to canonical `outlet_code`; keep `raw_outlet` |
| Missing `Cashier remarks` | Cash-UPI variance | 34 | — | Log in `data_quality_log` |
| Missing `GSTIN` / `Onboarded on` | Vendors | 9 / 15 | — | Log in `data_quality_log` |
| Missing `Received on` | Catering invoices | 16 | Statuses: {'Paid': 15, 'Not due': 12, 'Overdue': 4, 'Part paid': 3} | Log in `data_quality_log` |

## 3. Bank Narration Classification Coverage

| Narration Category | Row Count |
|---|---:|
| UPI MID Settlement | 720 |
| Card MID Settlement | 720 |
| Outlet-tagged Cash Deposit | 161 |
| Cashier-tagged Cash Deposit | 127 |
| Vendor NEFT/IMPS/RTGS | 96 |
| Swiggy NEFT | 96 |
| Zomato NEFT | 94 |
| SI-Rent | 27 |
| Power/Utilities | 24 |
| Catering NEFT | 12 |
| GST Challan | 3 |
| Bulk Salary | 3 |
| Other | 3 |
| Opening Balance | 1 |

**Unmatched narrations:** `0`  
**Unmapped cashier deposits:** `0`

## 4. Cross-Sheet Reconciliation Verification

| Check | Raw Computed | Benchmark (`Summary` / `Vendor payables`) | Max Abs Diff |
|---|---:|---:|---:|
| Daily sales by outlet vs Summary | — | — | ₹0.00 |
| Daily sales by channel vs Summary | — | — | ₹0.00 |
| Purchase invoices by Bill to vs Summary | — | — | ₹0.00 |
| Purchase invoices by Vendor ID vs Vendor payables | — | — | ₹0.00 |
| Vendor payables aging vs recomputed (as of 2026-11-30) | — | — | ₹0.00 |
| Swiggy Bank NEFT vs Aggregator `Amount received` | ₹62,50,597.25 | ₹62,50,597.25 | ₹0.00 |
| Zomato Bank NEFT vs Aggregator `Amount received` | ₹54,98,565.68 | ₹54,98,565.68 | ₹0.00 |
| Bank closing balance vs Summary | ₹1,91,65,031.95 | ₹1,91,65,031.95 | ₹0.00 |

## 5. Proposed Normalized SQLite Tables (Phase 2)

Excluding `Summary` and `Vendor payables` (benchmarks only):
- `outlets`
- `vendors`
- `daily_sales`
- `catering_invoices`
- `aggregator_payouts`
- `purchase_invoices`
- `petty_cash`
- `cash_upi_variance`
- `bank_accounts`
- `bank_statement`
- `data_quality_log`