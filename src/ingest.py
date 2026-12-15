"""Phase 2: Deterministic ETL pipeline from Excel workbook into finance.db and state.db."""

from __future__ import annotations

import datetime
import re
import sqlite3
from typing import Any

import openpyxl
import pandas as pd

from src.config import AS_OF_DATE, DATA_FILE, FINANCE_DB, STATE_DB


def _to_iso_date(val: Any) -> str | None:
    """Convert Excel datetime or string date (dayfirst=True) to YYYY-MM-DD."""
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return None
    if isinstance(val, (datetime.datetime, datetime.date, pd.Timestamp)):
        return pd.Timestamp(val).strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return None
    ts = pd.to_datetime(s, dayfirst=True, errors="raise")
    return ts.strftime("%Y-%m-%d")


def _clean_str(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return None
    s = str(val).strip()
    return s if s and s.lower() != "nan" else None


def _clean_id_str(val: Any) -> str | None:
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return None
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _clean_float(val: Any, default: float | None = None) -> float | None:
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return default
    return float(val)


def _clean_int(val: Any, default: int | None = None) -> int | None:
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return default
    return int(round(float(val)))


def classify_bank_narration(narration: str) -> str:
    """Classify a bank statement narration into its canonical category."""
    n = str(narration).strip()
    if n == "OPENING BALANCE":
        return "Opening Balance"
    if re.match(r"^UPI SETTLEMENT MID PTM\d+", n, re.IGNORECASE):
        return "UPI MID Settlement"
    if re.match(r"^MERCHANT SETTL \d+", n, re.IGNORECASE):
        return "Card MID Settlement"
    if re.match(r"^NEFT CR-SWIGGY", n, re.IGNORECASE):
        return "Swiggy NEFT"
    if re.match(r"^NEFT CR-ZOMATO", n, re.IGNORECASE):
        return "Zomato NEFT"
    if re.match(r"^NEFT CR-.*CATERING", n, re.IGNORECASE) or re.match(r"^NEFT.*NO/CAT/", n, re.IGNORECASE):
        return "Catering NEFT"
    if re.match(r"^CASH DEP\s+", n, re.IGNORECASE):
        return "Outlet-tagged Cash Deposit"
    if re.match(r"^CASH DEPOSIT BY ", n, re.IGNORECASE):
        return "Cashier-tagged Cash Deposit"
    if re.match(r"^(NEFT|IMPS|RTGS)[\s/-]", n, re.IGNORECASE):
        return "Vendor NEFT/IMPS/RTGS"
    if re.match(r"^BULK SALARY", n, re.IGNORECASE):
        return "Bulk Salary"
    if re.match(r"^SI-RENT", n, re.IGNORECASE):
        return "SI-Rent"
    if re.match(r"^(BILLPAY-BESCOM|BESCOM|BWSSB|POWER|ELECTRICITY|UTILITY)", n, re.IGNORECASE):
        return "Power/Utilities"
    if re.match(r"^GST\s+CHALLAN", n, re.IGNORECASE):
        return "GST Challan"
    if re.match(r"^(CHGS-|BANK CHARGES|SMS ALERT|CHQ|INTEREST|TDS)", n, re.IGNORECASE):
        return "Other"
    return "UNMATCHED"


def init_state_db() -> None:
    """Initialize writable state.db for chat history and session state."""
    STATE_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(STATE_DB)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            chat_id TEXT PRIMARY KEY,
            voice_reply INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.commit()
    conn.close()


def create_finance_schema(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE outlets (
            outlet_code TEXT PRIMARY KEY,
            outlet_name TEXT NOT NULL,
            address TEXT,
            format TEXT,
            seats INTEGER,
            swiggy_restaurant_id TEXT,
            zomato_restaurant_id TEXT,
            upi_mid TEXT,
            card_mid TEXT,
            outlet_manager TEXT,
            cashiers TEXT,
            pos_system TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE daily_sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_date TEXT NOT NULL,
            day_of_week TEXT,
            month TEXT NOT NULL,
            outlet_code TEXT NOT NULL,
            outlet_name TEXT NOT NULL,
            channel TEXT NOT NULL,
            orders INTEGER,
            gross_sales REAL,
            discounts REAL,
            loyalty_redeemed REAL,
            net_sales REAL,
            gst_5pct REAL,
            total_billed REAL,
            cash_collected REAL,
            upi_collected REAL,
            card_collected REAL,
            aggregator_or_credit_collected REAL,
            aggregator_commission REAL,
            gst_on_commission REAL,
            penalties REAL,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE catering_invoices (
            invoice_no TEXT PRIMARY KEY,
            invoice_date TEXT,
            event_date TEXT,
            client_name TEXT,
            outlet_code TEXT,
            outlet_name TEXT,
            pax INTEGER,
            rate_per_plate REAL,
            gross_amount REAL,
            discount REAL,
            net_amount REAL,
            gst_5pct REAL,
            invoice_total REAL,
            credit_days INTEGER,
            due_date TEXT,
            amount_received REAL,
            received_on TEXT,
            balance_due REAL,
            status TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE aggregator_payouts (
            settlement_id TEXT PRIMARY KEY,
            aggregator TEXT NOT NULL,
            restaurant_id TEXT NOT NULL,
            outlet_code TEXT NOT NULL,
            outlet_name TEXT NOT NULL,
            period_from TEXT,
            period_to TEXT,
            orders INTEGER,
            net_order_value REAL,
            commission REAL,
            gst_on_commission REAL,
            penalties REAL,
            ads_promotions REAL,
            tds_194o REAL,
            payout_expected REAL,
            payout_date TEXT,
            payout_month TEXT,
            amount_received REAL,
            utr TEXT,
            difference REAL,
            status TEXT,
            remarks TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE vendors (
            vendor_id TEXT PRIMARY KEY,
            vendor_name TEXT NOT NULL,
            category TEXT,
            status TEXT,
            gstin TEXT,
            area TEXT,
            credit_days INTEGER,
            contact_person TEXT,
            phone TEXT,
            bank_name TEXT,
            account_no TEXT,
            onboarded_on TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE purchase_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_invoice_no TEXT NOT NULL,
            invoice_date TEXT NOT NULL,
            raw_invoice_date TEXT,
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            raw_vendor_name TEXT NOT NULL,
            vendor_gstin TEXT,
            bill_to TEXT NOT NULL,
            outlet_code TEXT,
            category TEXT,
            description TEXT,
            taxable_value REAL,
            gst_rate REAL,
            cgst REAL,
            sgst REAL,
            igst REAL,
            invoice_total REAL,
            due_date TEXT NOT NULL,
            amount_paid REAL,
            balance_due REAL,
            payment_status TEXT,
            payment_ref TEXT,
            days_overdue_as_of_nov30 INTEGER,
            overdue_bucket TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE petty_cash (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_date TEXT NOT NULL,
            outlet_code TEXT NOT NULL,
            outlet_name TEXT NOT NULL,
            raw_outlet TEXT NOT NULL,
            item TEXT,
            paid_to TEXT,
            amount REAL,
            bill_available TEXT,
            paid_by_cashier TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE cash_upi_variance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_date TEXT NOT NULL,
            outlet_code TEXT NOT NULL,
            outlet_name TEXT NOT NULL,
            raw_outlet TEXT NOT NULL,
            cashier TEXT,
            cash_as_per_pos REAL,
            upi_as_per_pos REAL,
            cash_counted_at_closing REAL,
            upi_as_per_app REAL,
            cash_difference REAL,
            upi_difference REAL,
            net_difference REAL,
            cashier_remarks TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE bank_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_name TEXT NOT NULL,
            bank TEXT,
            branch TEXT,
            account_no TEXT,
            ifsc TEXT,
            account_type TEXT,
            used_for TEXT,
            opening_balance REAL,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE bank_statement (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            txn_date TEXT NOT NULL,
            value_date TEXT,
            narration TEXT NOT NULL,
            ref_no TEXT,
            withdrawal_dr REAL,
            deposit_cr REAL,
            balance REAL,
            category TEXT NOT NULL,
            outlet_code TEXT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL
        );

        CREATE TABLE data_quality_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_sheet TEXT NOT NULL,
            source_row INTEGER NOT NULL,
            issue_type TEXT NOT NULL,
            severity TEXT NOT NULL,
            raw_value TEXT,
            normalized_value TEXT,
            details TEXT
        );

        CREATE INDEX idx_daily_sales_date ON daily_sales(sale_date);
        CREATE INDEX idx_daily_sales_outlet ON daily_sales(outlet_code, month);
        CREATE INDEX idx_agg_payouts_outlet ON aggregator_payouts(outlet_code, aggregator, status);
        CREATE INDEX idx_agg_payouts_utr ON aggregator_payouts(utr);
        CREATE INDEX idx_purchase_vendor ON purchase_invoices(vendor_id, payment_status);
        CREATE INDEX idx_purchase_due ON purchase_invoices(due_date, balance_due);
        CREATE INDEX idx_bank_cat ON bank_statement(category, txn_date);
        CREATE INDEX idx_bank_ref ON bank_statement(ref_no);

        CREATE VIEW v_monthly_outlet_sales AS
        SELECT
            month,
            outlet_code,
            outlet_name,
            channel,
            SUM(orders) AS orders,
            ROUND(SUM(gross_sales), 2) AS gross_sales,
            ROUND(SUM(discounts), 2) AS discounts,
            ROUND(SUM(net_sales), 2) AS net_sales,
            ROUND(SUM(gst_5pct), 2) AS gst_5pct,
            ROUND(SUM(total_billed), 2) AS total_billed,
            ROUND(SUM(aggregator_commission), 2) AS aggregator_commission,
            ROUND(SUM(gst_on_commission), 2) AS gst_on_commission,
            ROUND(SUM(penalties), 2) AS penalties,
            MIN(source_row) AS min_source_row,
            MAX(source_row) AS max_source_row,
            COUNT(*) AS row_count
        FROM daily_sales
        GROUP BY month, outlet_code, outlet_name, channel;

        CREATE VIEW v_aggregator_reconciliation AS
        SELECT
            a.settlement_id,
            a.aggregator,
            a.outlet_code,
            a.outlet_name,
            a.period_from,
            a.period_to,
            a.payout_date,
            a.payout_month,
            a.net_order_value,
            a.commission,
            a.gst_on_commission,
            a.penalties,
            a.ads_promotions,
            a.tds_194o,
            a.payout_expected,
            a.amount_received,
            a.difference,
            ROUND(COALESCE(a.amount_received, 0) - a.payout_expected, 2) AS net_variance,
            a.status,
            a.remarks,
            b.deposit_cr AS bank_deposit_cr,
            a.source_sheet,
            a.source_row
        FROM aggregator_payouts a
        LEFT JOIN bank_statement b
            ON a.utr IS NOT NULL AND b.narration LIKE '%' || a.utr;

        CREATE VIEW v_vendor_payables_live AS
        SELECT
            p.vendor_id,
            p.vendor_name,
            v.category,
            v.credit_days,
            COUNT(*) AS bill_count,
            ROUND(SUM(p.invoice_total), 2) AS invoiced_total,
            ROUND(SUM(p.amount_paid), 2) AS amount_paid,
            ROUND(SUM(p.balance_due), 2) AS outstanding,
            ROUND(SUM(CASE WHEN p.overdue_bucket = 'Not yet due' THEN p.balance_due ELSE 0 END), 2) AS not_yet_due,
            ROUND(SUM(CASE WHEN p.overdue_bucket = 'Overdue 1-30 days' THEN p.balance_due ELSE 0 END), 2) AS overdue_1_30,
            ROUND(SUM(CASE WHEN p.overdue_bucket = 'Overdue 31-60 days' THEN p.balance_due ELSE 0 END), 2) AS overdue_31_60,
            ROUND(SUM(CASE WHEN p.overdue_bucket = 'Overdue 61-90 days' THEN p.balance_due ELSE 0 END), 2) AS overdue_61_90,
            ROUND(SUM(CASE WHEN p.overdue_bucket = 'Overdue 90+ days' THEN p.balance_due ELSE 0 END), 2) AS overdue_90_plus,
            ROUND(SUM(CASE WHEN p.balance_due > 0 AND p.due_date < '2026-11-30' THEN p.balance_due ELSE 0 END), 2) AS total_overdue
        FROM purchase_invoices p
        LEFT JOIN vendors v ON p.vendor_id = v.vendor_id
        GROUP BY p.vendor_id, p.vendor_name, v.category, v.credit_days;

        CREATE VIEW v_bank_cashflow_summary AS
        SELECT
            strftime('%Y-%m', txn_date) AS txn_month,
            category AS txn_category,
            CASE WHEN CAST(strftime('%d', txn_date) AS INTEGER) <= 7 THEN 1 ELSE 0 END AS is_week_1,
            COUNT(*) AS txn_count,
            ROUND(SUM(COALESCE(withdrawal_dr, 0)), 2) AS total_dr,
            ROUND(SUM(COALESCE(deposit_cr, 0)), 2) AS total_cr
        FROM bank_statement
        GROUP BY txn_month, category, is_week_1;
    """)


def ingest_all() -> dict[str, int]:
    """Rebuild finance.db from Excel workbook and return row counts per table."""
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"Workbook not found: {DATA_FILE}")

    FINANCE_DB.parent.mkdir(parents=True, exist_ok=True)
    if FINANCE_DB.exists():
        FINANCE_DB.unlink()

    init_state_db()
    conn = sqlite3.connect(FINANCE_DB)
    create_finance_schema(conn)
    cur = conn.cursor()

    dq_logs: list[tuple[str, int, str, str, str | None, str | None, str]] = []

    def log_dq(sheet: str, row: int, issue_type: str, severity: str, raw_val: Any, norm_val: Any, details: str) -> None:
        dq_logs.append((
            sheet,
            row,
            issue_type,
            severity,
            None if raw_val is None else str(raw_val),
            None if norm_val is None else str(norm_val),
            details,
        ))

    xl = pd.ExcelFile(DATA_FILE)

    # 1. Outlets
    df_outlets = pd.read_excel(xl, sheet_name="Outlets")
    df_outlets = df_outlets[df_outlets["Outlet code"].notna()].copy()
    outlet_name_to_code: dict[str, str] = {}
    outlet_code_to_name: dict[str, str] = {}
    rest_id_to_outlet: dict[str, tuple[str, str]] = {}
    upi_mid_to_code: dict[str, str] = {}
    card_mid_to_code: dict[str, str] = {}
    cashier_to_code: dict[str, str] = {}

    for idx, r in df_outlets.iterrows():
        srow = int(idx) + 2
        code = _clean_str(r["Outlet code"])
        name = _clean_str(r["Outlet"])
        swiggy_id = _clean_id_str(r["Swiggy restaurant ID"])
        zomato_id = _clean_id_str(r["Zomato restaurant ID"])
        upi_mid = _clean_str(r["UPI MID"])
        card_mid = _clean_id_str(r["Card MID"])
        cashiers = _clean_str(r["Cashiers"])

        outlet_name_to_code[name.lower()] = code
        outlet_code_to_name[code] = name
        if swiggy_id:
            rest_id_to_outlet[swiggy_id] = (code, name)
        if zomato_id:
            rest_id_to_outlet[zomato_id] = (code, name)
        if upi_mid:
            upi_mid_to_code[upi_mid] = code
        if card_mid:
            card_mid_to_code[card_mid] = code
        if cashiers:
            for c in cashiers.split(","):
                cashier_to_code[c.strip().lower()] = code

        cur.execute("""
            INSERT INTO outlets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            code, name, _clean_str(r["Address"]), _clean_str(r["Format"]),
            _clean_int(r["Seats"]), swiggy_id, zomato_id, upi_mid, card_mid,
            _clean_str(r["Outlet manager"]), cashiers, _clean_str(r["POS"]),
            "Outlets", srow,
        ))

    # Helper for outlet typo normalization
    outlet_aliases = {
        "indira nagar": ("BLR02", "Indiranagar"),
        "kormangala": ("BLR01", "Koramangala"),
        "malleswaram": ("BLR07", "Malleshwaram"),
    }

    def resolve_outlet(raw: str) -> tuple[str, str, bool]:
        s = raw.strip()
        if s in outlet_code_to_name:
            return s, outlet_code_to_name[s], True
        low = s.lower()
        if low in outlet_name_to_code:
            c = outlet_name_to_code[low]
            return c, outlet_code_to_name[c], False
        if low in outlet_aliases:
            c, n = outlet_aliases[low]
            return c, n, True
        raise ValueError(f"Unknown outlet reference: {raw!r}")

    # 2. Daily sales
    df_daily = pd.read_excel(xl, sheet_name="Daily sales")
    df_daily = df_daily[df_daily["Date"].notna()].copy()
    daily_rows = []
    for idx, r in df_daily.iterrows():
        srow = int(idx) + 2
        daily_rows.append((
            _to_iso_date(r["Date"]),
            _clean_str(r["Day"]),
            _clean_str(r["Month"]),
            _clean_str(r["Outlet code"]),
            _clean_str(r["Outlet"]),
            _clean_str(r["Channel"]),
            _clean_int(r["Orders"]),
            _clean_float(r["Gross sales"]),
            _clean_float(r["Discounts"]),
            _clean_float(r["Loyalty redeemed"]),
            _clean_float(r["Net sales"]),
            _clean_float(r["GST @5%"]),
            _clean_float(r["Total billed"]),
            _clean_float(r["Cash"]),
            _clean_float(r["UPI"]),
            _clean_float(r["Card"]),
            _clean_float(r["Collected by aggregator / on credit"]),
            _clean_float(r["Aggregator commission"]),
            _clean_float(r["GST on commission"]),
            _clean_float(r["Penalties"]),
            "Daily sales",
            srow,
        ))
    cur.executemany("""
        INSERT INTO daily_sales (
            sale_date, day_of_week, month, outlet_code, outlet_name, channel,
            orders, gross_sales, discounts, loyalty_redeemed, net_sales, gst_5pct,
            total_billed, cash_collected, upi_collected, card_collected,
            aggregator_or_credit_collected, aggregator_commission, gst_on_commission,
            penalties, source_sheet, source_row
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, daily_rows)

    # 3. Catering invoices
    df_cat = pd.read_excel(xl, sheet_name="Catering invoices")
    df_cat = df_cat[df_cat["Invoice no"].notna()].copy()
    for idx, r in df_cat.iterrows():
        srow = int(idx) + 2
        billed_outlet = _clean_str(r["Billed by outlet"])
        oc, oname, _ = resolve_outlet(billed_outlet)
        rec_on = _to_iso_date(r["Received on"])
        if rec_on is None:
            log_dq("Catering invoices", srow, "missing_received_on", "info", None, None, f"Invoice {r['Invoice no']} has blank Received on (status={r['Status']})")
        cur.execute("""
            INSERT INTO catering_invoices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _clean_str(r["Invoice no"]),
            _to_iso_date(r["Invoice date"]),
            _to_iso_date(r["Event date"]),
            _clean_str(r["Client"]),
            oc, oname,
            _clean_int(r["Pax"]),
            _clean_float(r["Rate per plate"]),
            _clean_float(r["Gross"]),
            _clean_float(r["Discount"]),
            _clean_float(r["Net"]),
            _clean_float(r["GST @5%"]),
            _clean_float(r["Invoice total"]),
            _clean_int(r["Credit days"]),
            _to_iso_date(r["Due date"]),
            _clean_float(r["Amount received"]),
            rec_on,
            _clean_float(r["Balance"]),
            _clean_str(r["Status"]),
            "Catering invoices",
            srow,
        ))

    # 4. Aggregator payouts
    df_agg = pd.read_excel(xl, sheet_name="Aggregator payouts")
    df_agg = df_agg[df_agg["Settlement ID"].notna()].copy()
    for idx, r in df_agg.iterrows():
        srow = int(idx) + 2
        rid = _clean_id_str(r["Restaurant ID"])
        oc, oname = rest_id_to_outlet[rid]
        p_date = _to_iso_date(r["Payout date"])
        p_month = p_date[:7] if p_date else None
        amt_rec = _clean_float(r["Amount received"], default=None)
        status = _clean_str(r["Status"])
        if status in ("Short received", "Not received"):
            log_dq("Aggregator payouts", srow, f"aggregator_{status.lower().replace(' ', '_')}", "warning",
                   r["Amount received"], r["Payout expected"],
                   f"{r['Settlement ID']} ({oc} {r['Aggregator']}): diff={r['Difference']}, remarks={r['Remarks']}")
        cur.execute("""
            INSERT INTO aggregator_payouts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _clean_str(r["Settlement ID"]),
            _clean_str(r["Aggregator"]),
            rid, oc, oname,
            _to_iso_date(r["Period from"]),
            _to_iso_date(r["Period to"]),
            _clean_int(r["Orders"]),
            _clean_float(r["Net order value"]),
            _clean_float(r["Commission"]),
            _clean_float(r["GST on commission (18%)"]),
            _clean_float(r["Penalties"]),
            _clean_float(r["Ads / promotions"]),
            _clean_float(r["TDS 194-O"]),
            _clean_float(r["Payout expected"]),
            p_date, p_month, amt_rec,
            _clean_str(r["UTR"]),
            _clean_float(r["Difference"]),
            status,
            _clean_str(r["Remarks"]),
            "Aggregator payouts",
            srow,
        ))

    # 5. Vendors
    df_vendors = pd.read_excel(xl, sheet_name="Vendors")
    df_vendors = df_vendors[df_vendors["Vendor ID"].notna()].copy()
    vendor_canonical_names: dict[str, str] = {}
    for idx, r in df_vendors.iterrows():
        srow = int(idx) + 2
        vid = _clean_str(r["Vendor ID"])
        vname = _clean_str(r["Vendor name"])
        vendor_canonical_names[vid] = vname
        gstin = _clean_str(r["GSTIN"])
        onboarded = _to_iso_date(r["Onboarded on"])
        if gstin is None:
            log_dq("Vendors", srow, "missing_vendor_gstin", "info", None, None, f"Vendor {vid} ({vname}) missing GSTIN")
        if onboarded is None:
            log_dq("Vendors", srow, "missing_onboarded_on", "info", None, None, f"Vendor {vid} ({vname}) missing Onboarded on")
        cur.execute("""
            INSERT INTO vendors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            vid, vname, _clean_str(r["Category"]), _clean_str(r["Status"]),
            gstin, _clean_str(r["Area"]), _clean_int(r["Credit days"]),
            _clean_str(r["Contact person"]), _clean_str(r["Phone"]),
            _clean_str(r["Bank"]), _clean_id_str(r["Account no"]), onboarded,
            "Vendors", srow,
        ))

    # 6. Purchase invoices (read raw Invoice date via openpyxl to preserve exact raw string)
    wb_ro = openpyxl.load_workbook(DATA_FILE, data_only=True, read_only=True)
    ws_pi = wb_ro["Purchase invoices"]
    pi_headers = list(next(ws_pi.iter_rows(min_row=1, max_row=1, values_only=True)))
    inv_date_col = pi_headers.index("Invoice date")
    raw_inv_dates_by_row: dict[int, str | None] = {}
    for r_idx, row in enumerate(ws_pi.iter_rows(min_row=2, values_only=True), start=2):
        if not row or len(row) <= inv_date_col or all(x is None for x in row):
            continue
        val = row[inv_date_col]
        raw_inv_dates_by_row[r_idx] = val.strip() if isinstance(val, str) else None
    wb_ro.close()

    df_pi = pd.read_excel(xl, sheet_name="Purchase invoices")
    df_pi = df_pi[df_pi["Vendor invoice no"].notna()].copy()
    as_of_ts = pd.Timestamp(AS_OF_DATE)

    for idx, r in df_pi.iterrows():
        srow = int(idx) + 2
        inv_date = _to_iso_date(r["Invoice date"])
        raw_inv_date = raw_inv_dates_by_row.get(srow)
        if raw_inv_date is not None:
            log_dq("Purchase invoices", srow, "mixed_string_date", "info", raw_inv_date, inv_date, "Normalized string date with dayfirst=True")

        vid = _clean_str(r["Vendor ID"])
        canonical_vname = vendor_canonical_names[vid]
        raw_vname = _clean_str(r["Vendor name (as on bill)"])
        if raw_vname != canonical_vname:
            log_dq("Purchase invoices", srow, "vendor_name_mismatch", "warning", raw_vname, canonical_vname, f"Joined via Vendor ID {vid}")

        vgstin = _clean_str(r["Vendor GSTIN"])
        if vgstin is None:
            log_dq("Purchase invoices", srow, "missing_vendor_gstin", "info", None, None, f"Invoice {r['Vendor invoice no']} ({vid})")

        bill_to = _clean_str(r["Bill to"])
        if bill_to in ("Central Kitchen - Bommasandra", "Staff Canteen (CK)"):
            oc = "CK"
        else:
            oc, _, _ = resolve_outlet(bill_to)

        due_date = _to_iso_date(r["Due date"])
        bal_due = _clean_float(r["Balance due"], 0.0)
        pay_status = _clean_str(r["Payment status"])
        pay_ref = _clean_str(r["Payment ref"])
        if pay_status in ("Paid", "Part paid") and pay_ref is None:
            log_dq("Purchase invoices", srow, "missing_payment_ref", "warning", None, None, f"Invoice {r['Vendor invoice no']} status={pay_status} missing Payment ref")

        if bal_due <= 0:
            days_overdue = 0
            bucket = "Paid"
        else:
            delta = (as_of_ts - pd.Timestamp(due_date)).days
            days_overdue = max(0, int(delta))
            if delta <= 0:
                bucket = "Not yet due"
            elif delta <= 30:
                bucket = "Overdue 1-30 days"
            elif delta <= 60:
                bucket = "Overdue 31-60 days"
            elif delta <= 90:
                bucket = "Overdue 61-90 days"
            else:
                bucket = "Overdue 90+ days"

        cur.execute("""
            INSERT INTO purchase_invoices (
                vendor_invoice_no, invoice_date, raw_invoice_date, vendor_id, vendor_name,
                raw_vendor_name, vendor_gstin, bill_to, outlet_code, category, description,
                taxable_value, gst_rate, cgst, sgst, igst, invoice_total, due_date,
                amount_paid, balance_due, payment_status, payment_ref,
                days_overdue_as_of_nov30, overdue_bucket, source_sheet, source_row
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _clean_str(r["Vendor invoice no"]), inv_date, raw_inv_date, vid, canonical_vname,
            raw_vname, vgstin, bill_to, oc, _clean_str(r["Category"]), _clean_str(r["Description"]),
            _clean_float(r["Taxable value"]), _clean_float(r["GST rate"]),
            _clean_float(r["CGST"]), _clean_float(r["SGST"]), _clean_float(r["IGST"]),
            _clean_float(r["Invoice total"]), due_date,
            _clean_float(r["Amount paid"]), bal_due, pay_status, pay_ref,
            days_overdue, bucket, "Purchase invoices", srow,
        ))

    # 7. Petty cash
    df_petty = pd.read_excel(xl, sheet_name="Petty cash")
    df_petty = df_petty[df_petty["Date"].notna()].copy()
    for idx, r in df_petty.iterrows():
        srow = int(idx) + 2
        raw_out = _clean_str(r["Outlet"])
        oc, oname, was_norm = resolve_outlet(raw_out)
        if was_norm:
            log_dq("Petty cash", srow, "outlet_code_instead_of_name", "info", raw_out, oname, f"Normalized to {oc}")
        paid_to = _clean_str(r["Paid to"])
        if paid_to is None:
            log_dq("Petty cash", srow, "missing_paid_to", "info", None, None, f"Item: {r['Item']}")
        bill_avail = _clean_str(r["Bill available"])
        if bill_avail == "No":
            log_dq("Petty cash", srow, "missing_petty_cash_bill", "warning", "No", None, f"{oc} {r['Item']} ₹{r['Amount']}")
        cur.execute("""
            INSERT INTO petty_cash (
                txn_date, outlet_code, outlet_name, raw_outlet, item, paid_to,
                amount, bill_available, paid_by_cashier, source_sheet, source_row
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _to_iso_date(r["Date"]), oc, oname, raw_out,
            _clean_str(r["Item"]), paid_to, _clean_float(r["Amount"]),
            bill_avail, _clean_str(r["Paid by (cashier)"]), "Petty cash", srow,
        ))

    # 8. Cash-UPI variance
    df_var = pd.read_excel(xl, sheet_name="Cash-UPI variance")
    df_var = df_var[df_var["Date"].notna()].copy()
    for idx, r in df_var.iterrows():
        srow = int(idx) + 2
        raw_out = _clean_str(r["Outlet"])
        oc, oname, was_norm = resolve_outlet(raw_out)
        if was_norm:
            log_dq("Cash-UPI variance", srow, "outlet_spelling_mismatch", "warning", raw_out, oname, f"Normalized to {oc}")
        remarks = _clean_str(r["Cashier remarks"])
        if remarks is None:
            log_dq("Cash-UPI variance", srow, "missing_cashier_remarks", "info", None, None, f"{oc} {r['Cashier']} net_diff={r['Net difference']}")
        net_diff = _clean_float(r["Net difference"], 0.0)
        if abs(net_diff) > 0.01:
            log_dq("Cash-UPI variance", srow, "nonzero_cash_upi_variance", "warning", net_diff, None, f"{oc} {r['Cashier']} on {_to_iso_date(r['Date'])}")
        cur.execute("""
            INSERT INTO cash_upi_variance (
                txn_date, outlet_code, outlet_name, raw_outlet, cashier,
                cash_as_per_pos, upi_as_per_pos, cash_counted_at_closing, upi_as_per_app,
                cash_difference, upi_difference, net_difference, cashier_remarks,
                source_sheet, source_row
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _to_iso_date(r["Date"]), oc, oname, raw_out, _clean_str(r["Cashier"]),
            _clean_float(r["Cash as per POS"]), _clean_float(r["UPI as per POS"]),
            _clean_float(r["Cash counted at closing"]), _clean_float(r["UPI as per payment app report"]),
            _clean_float(r["Cash difference"]), _clean_float(r["UPI difference"]), net_diff,
            remarks, "Cash-UPI variance", srow,
        ))

    # 9. Bank accounts
    df_ba = pd.read_excel(xl, sheet_name="Bank accounts")
    df_ba = df_ba[df_ba["Account"].notna()].copy()
    for idx, r in df_ba.iterrows():
        srow = int(idx) + 2
        cur.execute("""
            INSERT INTO bank_accounts (
                account_name, bank, branch, account_no, ifsc, account_type,
                used_for, opening_balance, source_sheet, source_row
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            _clean_str(r["Account"]), _clean_str(r["Bank"]), _clean_str(r["Branch"]),
            _clean_str(r["Account no"]), _clean_str(r["IFSC"]), _clean_str(r["Type"]),
            _clean_str(r["Used for"]), _clean_float(r["Opening balance 1 Sep 2026"]),
            "Bank accounts", srow,
        ))

    # 10. Bank statement (strip OPENING BALANCE row)
    df_bank = pd.read_excel(xl, sheet_name="Bank statement")
    df_bank = df_bank[df_bank["Txn date"].notna()].copy()
    bank_rows = []
    for idx, r in df_bank.iterrows():
        srow = int(idx) + 2
        narr = _clean_str(r["Narration"])
        if narr == "OPENING BALANCE":
            continue
        cat = classify_bank_narration(narr)
        if cat == "UNMATCHED":
            raise ValueError(f"Unmatched bank narration at row {srow}: {narr!r}")

        # Resolve outlet_code where possible
        oc = None
        if cat == "UPI MID Settlement":
            m = re.search(r"(PTM\d+)", narr)
            if m:
                oc = upi_mid_to_code.get(m.group(1))
        elif cat == "Card MID Settlement":
            m = re.search(r"MERCHANT SETTL (\d+)", narr)
            if m:
                oc = card_mid_to_code.get(m.group(1))
        elif cat == "Cashier-tagged Cash Deposit":
            m = re.match(r"^CASH DEPOSIT BY ([A-Za-z]+)", narr, re.IGNORECASE)
            if m:
                oc = cashier_to_code.get(m.group(1).lower())
        elif cat == "Outlet-tagged Cash Deposit":
            m = re.search(r"\b(BLR0[1-8])\b", narr)
            if m:
                oc = m.group(1)
        elif cat in ("Power/Utilities", "SI-Rent"):
            m = re.search(r"\b(BLR0[1-8]|CK)\b", narr)
            if m:
                oc = m.group(1)

        bank_rows.append((
            _to_iso_date(r["Txn date"]),
            _to_iso_date(r["Value date"]),
            narr,
            _clean_str(r["Ref no"]),
            _clean_float(r["Withdrawal (Dr)"]),
            _clean_float(r["Deposit (Cr)"]),
            _clean_float(r["Balance"]),
            cat,
            oc,
            "Bank statement",
            srow,
        ))
    cur.executemany("""
        INSERT INTO bank_statement (
            txn_date, value_date, narration, ref_no, withdrawal_dr,
            deposit_cr, balance, category, outlet_code, source_sheet, source_row
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, bank_rows)

    # 11. Data quality log
    cur.executemany("""
        INSERT INTO data_quality_log (
            source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """, dq_logs)

    conn.commit()

    # Collect counts
    tables = [
        "outlets", "daily_sales", "catering_invoices", "aggregator_payouts",
        "vendors", "purchase_invoices", "petty_cash", "cash_upi_variance",
        "bank_accounts", "bank_statement", "data_quality_log",
    ]
    counts = {}
    for t in tables:
        counts[t] = cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]

    conn.close()
    return counts


def main() -> None:
    counts = ingest_all()
    print("=== INGESTION COMPLETE ===")
    for table, cnt in counts.items():
        print(f"  {table}: {cnt} rows")
    print(f"Databases ready: {FINANCE_DB}, {STATE_DB}")


if __name__ == "__main__":
    main()
