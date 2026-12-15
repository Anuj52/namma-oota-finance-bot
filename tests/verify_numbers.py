"""Phase 2 Hard Accuracy Gate: Verify finance.db against raw Excel Summary & Vendor payables."""

from __future__ import annotations

import sqlite3

import pandas as pd
import pytest

from src.config import DATA_FILE, FINANCE_DB, STATE_DB
from src.db import (
    append_chat_message,
    clear_chat_history,
    get_chat_history,
    get_data_quality_summary,
    get_schema_context,
    run_readonly_query,
)

TOLERANCE = 0.01


@pytest.fixture(scope="module")
def excel_summary() -> pd.DataFrame:
    return pd.read_excel(DATA_FILE, sheet_name="Summary", header=None)


@pytest.fixture(scope="module")
def excel_vendor_payables() -> pd.DataFrame:
    df = pd.read_excel(DATA_FILE, sheet_name="Vendor payables", header=2)
    return df[df["Vendor ID"].notna() & (df["Vendor ID"] != "Total")].copy()


def test_databases_exist_and_no_benchmark_tables() -> None:
    assert FINANCE_DB.exists(), "finance.db does not exist"
    assert STATE_DB.exists(), "state.db does not exist"
    res = run_readonly_query(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    table_names = {r["name"] for r in res["rows"]}
    assert "summary" not in table_names
    assert "vendor_payables" not in table_names
    expected = {
        "outlets", "daily_sales", "catering_invoices", "aggregator_payouts",
        "vendors", "purchase_invoices", "petty_cash", "cash_upi_variance",
        "bank_accounts", "bank_statement", "data_quality_log",
    }
    assert expected.issubset(table_names)


def test_net_sales_by_outlet_matches_summary(excel_summary: pd.DataFrame) -> None:
    summary_df = excel_summary.iloc[4:12, [0, 1, 2, 3, 4]].copy()
    summary_df.columns = ["outlet_name", "Sep-2026", "Oct-2026", "Nov-2026", "Total"]

    res = run_readonly_query("""
        SELECT outlet_name, month, ROUND(SUM(net_sales), 2) AS net_sales
        FROM daily_sales
        GROUP BY outlet_name, month
    """)
    db_map = {(r["outlet_name"], r["month"]): float(r["net_sales"]) for r in res["rows"]}

    for _, row in summary_df.iterrows():
        outlet = str(row["outlet_name"]).strip()
        total_db = 0.0
        for m in ("Sep-2026", "Oct-2026", "Nov-2026"):
            expected = float(row[m])
            actual = db_map[(outlet, m)]
            total_db += actual
            assert abs(actual - expected) <= TOLERANCE, f"{outlet} {m}: {actual} vs {expected}"
        assert abs(total_db - float(row["Total"])) <= TOLERANCE, f"{outlet} Total mismatch"


def test_net_sales_by_channel_matches_summary(excel_summary: pd.DataFrame) -> None:
    summary_df = excel_summary.iloc[16:20, [0, 1, 2, 3, 4]].copy()
    summary_df.columns = ["channel", "Sep-2026", "Oct-2026", "Nov-2026", "Total"]

    res = run_readonly_query("""
        SELECT channel, month, ROUND(SUM(net_sales), 2) AS net_sales
        FROM daily_sales
        GROUP BY channel, month
    """)
    db_map = {(r["channel"], r["month"]): float(r["net_sales"]) for r in res["rows"]}

    for _, row in summary_df.iterrows():
        chan = str(row["channel"]).strip()
        total_db = 0.0
        for m in ("Sep-2026", "Oct-2026", "Nov-2026"):
            expected = float(row[m])
            actual = db_map[(chan, m)]
            total_db += actual
            assert abs(actual - expected) <= TOLERANCE, f"{chan} {m}: {actual} vs {expected}"
        assert abs(total_db - float(row["Total"])) <= TOLERANCE, f"{chan} Total mismatch"


def test_purchases_by_location_matches_summary(excel_summary: pd.DataFrame) -> None:
    summary_df = excel_summary.iloc[25:35, [0, 1, 2, 3, 4]].copy()
    summary_df.columns = ["bill_to", "invoices", "invoice_total", "amount_paid", "balance_due"]

    res = run_readonly_query("""
        SELECT bill_to,
               COUNT(*) AS invoices,
               ROUND(SUM(invoice_total), 2) AS invoice_total,
               ROUND(SUM(amount_paid), 2) AS amount_paid,
               ROUND(SUM(balance_due), 2) AS balance_due
        FROM purchase_invoices
        GROUP BY bill_to
    """)
    db_map = {r["bill_to"]: r for r in res["rows"]}

    for _, row in summary_df.iterrows():
        loc = str(row["bill_to"]).strip()
        db_row = db_map[loc]
        assert db_row["invoices"] == int(row["invoices"]), f"{loc} invoice count mismatch"
        assert abs(db_row["invoice_total"] - float(row["invoice_total"])) <= TOLERANCE
        assert abs(db_row["amount_paid"] - float(row["amount_paid"])) <= TOLERANCE
        assert abs(db_row["balance_due"] - float(row["balance_due"])) <= TOLERANCE


def test_vendor_payables_and_aging_match(excel_vendor_payables: pd.DataFrame) -> None:
    res = run_readonly_query("""
        SELECT vendor_id,
               COUNT(*) AS num_bills,
               ROUND(SUM(invoice_total), 2) AS invoiced,
               ROUND(SUM(amount_paid), 2) AS paid,
               ROUND(SUM(balance_due), 2) AS outstanding,
               ROUND(SUM(CASE WHEN overdue_bucket = 'Not yet due' THEN balance_due ELSE 0 END), 2) AS not_yet_due,
               ROUND(SUM(CASE WHEN overdue_bucket = 'Overdue 1-30 days' THEN balance_due ELSE 0 END), 2) AS od_1_30,
               ROUND(SUM(CASE WHEN overdue_bucket = 'Overdue 31-60 days' THEN balance_due ELSE 0 END), 2) AS od_31_60,
               ROUND(SUM(CASE WHEN overdue_bucket = 'Overdue 61-90 days' THEN balance_due ELSE 0 END), 2) AS od_61_90,
               ROUND(SUM(CASE WHEN overdue_bucket = 'Overdue 90+ days' THEN balance_due ELSE 0 END), 2) AS od_90_plus
        FROM purchase_invoices
        GROUP BY vendor_id
    """)
    db_map = {r["vendor_id"]: r for r in res["rows"]}

    for _, row in excel_vendor_payables.iterrows():
        vid = str(row["Vendor ID"]).strip()
        db_row = db_map[vid]
        assert db_row["num_bills"] == int(row["No. of bills"])
        assert abs(db_row["invoiced"] - float(row["Invoiced"])) <= TOLERANCE
        assert abs(db_row["paid"] - float(row["Paid"])) <= TOLERANCE
        assert abs(db_row["outstanding"] - float(row["Outstanding"])) <= TOLERANCE
        assert abs(db_row["not_yet_due"] - float(row["Not yet due"])) <= TOLERANCE
        assert abs(db_row["od_1_30"] - float(row["Overdue 1-30 days"])) <= TOLERANCE
        assert abs(db_row["od_31_60"] - float(row["Overdue 31-60 days"])) <= TOLERANCE
        assert abs(db_row["od_61_90"] - float(row["Overdue 61-90 days"])) <= TOLERANCE
        assert abs(db_row["od_90_plus"] - float(row["Overdue 90+ days"])) <= TOLERANCE


def test_open_balances_and_bank_reconciliation(excel_summary: pd.DataFrame) -> None:
    open_map = {}
    for i in range(37, len(excel_summary)):
        lbl = excel_summary.iloc[i, 0]
        val = excel_summary.iloc[i, 1]
        if pd.notna(lbl) and isinstance(val, (int, float)) and pd.notna(val):
            open_map[str(lbl).strip()] = float(val)

    vp_out = run_readonly_query("SELECT ROUND(SUM(balance_due), 2) AS v FROM purchase_invoices")["rows"][0]["v"]
    cat_rec = run_readonly_query("SELECT ROUND(SUM(balance_due), 2) AS v FROM catering_invoices")["rows"][0]["v"]
    agg_not_rec = run_readonly_query(
        "SELECT ROUND(SUM(payout_expected), 2) AS v FROM aggregator_payouts WHERE status IN ('Not received', 'Pending - not yet due')"
    )["rows"][0]["v"]
    agg_short = run_readonly_query(
        "SELECT ROUND(SUM(payout_expected - amount_received), 2) AS v FROM aggregator_payouts WHERE status = 'Short received'"
    )["rows"][0]["v"]
    bank_close = run_readonly_query(
        "SELECT balance FROM bank_statement ORDER BY id DESC LIMIT 1"
    )["rows"][0]["balance"]

    assert abs(vp_out - open_map["Vendor payables outstanding"]) <= TOLERANCE
    assert abs(cat_rec - open_map["Catering receivable"]) <= TOLERANCE
    assert abs(agg_not_rec - open_map["Aggregator payouts not yet received"]) <= TOLERANCE
    assert abs(agg_short - open_map["Aggregator short receipts"]) <= TOLERANCE
    assert abs(bank_close - open_map["Bank closing balance"]) <= TOLERANCE

    # Bank closing = opening + deposits - withdrawals
    opening = run_readonly_query(
        "SELECT opening_balance FROM bank_accounts WHERE account_name = 'Main operating account'"
    )["rows"][0]["opening_balance"]
    totals = run_readonly_query(
        "SELECT ROUND(SUM(COALESCE(deposit_cr, 0)) - SUM(COALESCE(withdrawal_dr, 0)), 2) AS net FROM bank_statement"
    )["rows"][0]["net"]
    assert abs((opening + totals) - bank_close) <= TOLERANCE


def test_aggregator_utr_matches_bank_statement() -> None:
    res = run_readonly_query("""
        SELECT a.aggregator,
               ROUND(SUM(COALESCE(a.amount_received, 0)), 2) AS agg_rec,
               ROUND(SUM(COALESCE(b.deposit_cr, 0)), 2) AS bank_rec
        FROM aggregator_payouts a
        LEFT JOIN bank_statement b ON b.narration LIKE '%' || a.utr
        WHERE a.amount_received IS NOT NULL
        GROUP BY a.aggregator
    """)
    for row in res["rows"]:
        assert abs(row["agg_rec"] - row["bank_rec"]) <= TOLERANCE


def test_readonly_sql_guards_and_state_helpers() -> None:
    for bad_sql in [
        "",
        "DELETE FROM outlets",
        "DROP TABLE outlets",
        "INSERT INTO outlets VALUES ('X')",
        "SELECT 1; DROP TABLE outlets",
        "PRAGMA table_info(outlets)",
    ]:
        with pytest.raises(ValueError):
            run_readonly_query(bad_sql)

    schema_txt = get_schema_context()
    assert "purchase_invoices" in schema_txt
    assert "aggregator_payouts" in schema_txt

    dq = get_data_quality_summary()
    assert len(dq) > 0

    test_chat = "__pytest_chat__"
    clear_chat_history(test_chat)
    append_chat_message(test_chat, "user", "hello")
    hist = get_chat_history(test_chat)
    assert len(hist) == 1 and hist[0]["content"] == "hello"
    clear_chat_history(test_chat)
