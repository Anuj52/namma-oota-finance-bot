"""Phase 3: Deterministic Indian Rupee formatting and SQL provenance helpers."""

from __future__ import annotations

import re
from typing import Any


def format_inr(amount: float | int | None, decimals: int = 2) -> str:
    """Format a number in Indian numbering system (e.g., 19165031.95 -> '₹1,91,65,031.95')."""
    if amount is None:
        return "N/A"
    try:
        val = float(amount)
    except (TypeError, ValueError):
        return "N/A"
    if val != val:  # NaN check
        return "N/A"

    neg = val < 0
    abs_val = abs(val)
    if decimals > 0:
        formatted = f"{abs_val:.{decimals}f}"
        integer_part, dec_part = formatted.split(".")
        dec_suffix = f".{dec_part}"
    else:
        integer_part = f"{round(abs_val)}"
        dec_suffix = ""

    if len(integer_part) > 3:
        last3 = integer_part[-3:]
        rest = integer_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        grouped_int = ",".join(reversed(groups)) + "," + last3
    else:
        grouped_int = integer_part

    sign = "-" if neg else ""
    return f"{sign}₹{grouped_int}{dec_suffix}"


_KNOWN_TABLES: dict[str, str] = {
    "outlets": "Outlets",
    "daily_sales": "Daily sales",
    "catering_invoices": "Catering invoices",
    "aggregator_payouts": "Aggregator payouts",
    "vendors": "Vendors",
    "purchase_invoices": "Purchase invoices",
    "petty_cash": "Petty cash",
    "cash_upi_variance": "Cash-UPI variance",
    "bank_accounts": "Bank accounts",
    "bank_statement": "Bank statement",
    "data_quality_log": "Data Quality Log",
}


def summarize_sql_sources(tool_traces: list[dict[str, Any]]) -> str:
    """Summarize which SQLite tables and Excel source sheets were queried during a turn."""
    tables_seen: list[str] = []
    sheets_seen: list[str] = []
    for trace in tool_traces:
        if not trace.get("ok"):
            continue
        q = trace.get("query", "").lower()
        for tbl, sheet in _KNOWN_TABLES.items():
            if re.search(rf"\b{tbl}\b", q):
                if tbl not in tables_seen:
                    tables_seen.append(tbl)
                if sheet not in sheets_seen:
                    sheets_seen.append(sheet)
    if not tables_seen:
        return "No SQL tables queried."
    return f"Tables: {', '.join(tables_seen)} | Excel sheets: {', '.join(sheets_seen)}"
