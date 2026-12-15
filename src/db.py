"""Phase 2: Read-only SQLite query runner, schema/enum exporter, DQ log lookup, and state.db helpers."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from src.config import FINANCE_DB, STATE_DB

_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|VACUUM|REPLACE|REINDEX|ANALYZE)\b",
    re.IGNORECASE,
)

_SCHEMA_CACHE: str | None = None


def clear_schema_cache() -> None:
    """Clear the cached schema context (useful for tests)."""
    global _SCHEMA_CACHE
    _SCHEMA_CACHE = None


def _validate_readonly_sql(sql: str) -> str:
    """Ensure SQL is a single read-only SELECT or WITH query."""
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("Empty SQL query.")
    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are not allowed.")
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise ValueError("Only SELECT or WITH (CTE) queries are allowed.")
    if _FORBIDDEN_KEYWORDS.search(cleaned):
        raise ValueError("Query contains forbidden write/DDL keyword.")
    return cleaned


def run_readonly_query(sql: str, max_rows: int = 500) -> dict[str, Any]:
    """Execute a validated read-only SQL query against finance.db."""
    cleaned = _validate_readonly_sql(sql)
    if not FINANCE_DB.exists():
        raise FileNotFoundError(f"finance.db not found at {FINANCE_DB}")

    conn = sqlite3.connect(f"file:{FINANCE_DB}?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        cur.execute(cleaned)
        rows = cur.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        if truncated:
            rows = rows[:max_rows]
        columns = [desc[0] for desc in cur.description] if cur.description else []
        data = [dict(r) for r in rows]
        return {
            "columns": columns,
            "rows": data,
            "row_count": len(data),
            "truncated": truncated,
        }
    finally:
        conn.close()


def get_schema_context() -> str:
    """Export live SQLite schema, views, and distinct enum values from finance.db (cached)."""
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is not None:
        return _SCHEMA_CACHE
    if not FINANCE_DB.exists():
        raise FileNotFoundError(f"finance.db not found at {FINANCE_DB}")

    conn = sqlite3.connect(f"file:{FINANCE_DB}?mode=ro", uri=True)
    cur = conn.cursor()
    try:
        views = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name"
        ).fetchall()
        lines: list[str] = []
        if views:
            lines.append("VIEWS (prefer):")
            for (vname,) in views:
                cols = cur.execute(f"PRAGMA table_info({vname})").fetchall()
                lines.append(f"{vname}({', '.join(c[1] for c in cols)})")

        tables = cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        lines.append("TABLES:")
        for (tname,) in tables:
            cols = cur.execute(f"PRAGMA table_info({tname})").fetchall()
            lines.append(f"{tname}({', '.join(c[1] for c in cols)})")

        lines.append("ENUMS:")
        enums = {
            "outlets": "SELECT outlet_code || ':' || outlet_name FROM outlets ORDER BY outlet_code",
            "daily_sales.month": "SELECT DISTINCT month FROM daily_sales ORDER BY month",
            "daily_sales.channel": "SELECT DISTINCT channel FROM daily_sales ORDER BY channel",
            "aggregator_payouts.aggregator": "SELECT DISTINCT aggregator FROM aggregator_payouts ORDER BY aggregator",
            "aggregator_payouts.status": "SELECT DISTINCT status FROM aggregator_payouts ORDER BY status",
            "purchase_invoices.payment_status": "SELECT DISTINCT payment_status FROM purchase_invoices ORDER BY payment_status",
            "purchase_invoices.overdue_bucket": "SELECT DISTINCT overdue_bucket FROM purchase_invoices ORDER BY overdue_bucket",
            "catering_invoices.status": "SELECT DISTINCT status FROM catering_invoices ORDER BY status",
            "bank_statement.category": "SELECT DISTINCT category FROM bank_statement ORDER BY category",
        }
        for label, q in enums.items():
            vals = [str(r[0]) for r in cur.execute(q).fetchall()]
            lines.append(f"- {label}: {', '.join(vals)}")

        _SCHEMA_CACHE = "\n".join(lines)
        return _SCHEMA_CACHE
    finally:
        conn.close()


def run_readonly_batch(queries: list[dict[str, str]], max_rows: int = 500) -> dict[str, Any]:
    """Execute a batch of read-only SQL queries against finance.db in one call."""
    results: list[dict[str, Any]] = []
    ok_count = 0
    error_count = 0
    for idx, item in enumerate(queries):
        name = str(item.get("name") or f"query_{idx + 1}")
        sql = str(item.get("query") or "")
        try:
            res = run_readonly_query(sql, max_rows=max_rows)
            results.append({"name": name, "query": sql, "ok": True, **res, "error": None})
            ok_count += 1
        except Exception as exc:
            results.append({
                "name": name, "query": sql, "ok": False,
                "columns": [], "rows": [], "row_count": 0, "truncated": False, "error": str(exc),
            })
            error_count += 1
    return {"results": results, "ok_count": ok_count, "error_count": error_count}


def auto_warnings_for_queries(queries: list[str], limit: int = 8) -> list[dict[str, Any]]:
    """Return highest-severity data_quality_log rows relevant to the tables/entities in queries."""
    combined = " ".join(queries).lower()
    sheets: list[str] = []
    if "aggregator_payouts" in combined or "v_aggregator_reconciliation" in combined:
        sheets.append("Aggregator payouts")
    if "purchase_invoices" in combined or "v_vendor_payables_live" in combined or "vendors" in combined:
        sheets.extend(["Purchase invoices", "Vendors"])
    if "petty_cash" in combined:
        sheets.append("Petty cash")
    if "cash_upi_variance" in combined:
        sheets.append("Cash-UPI variance")
    if "catering_invoices" in combined:
        sheets.append("Catering invoices")

    if not sheets:
        return []

    sheet_list = ", ".join(f"'{s}'" for s in dict.fromkeys(sheets))
    sql = f"""
        SELECT source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
        FROM data_quality_log
        WHERE source_sheet IN ({sheet_list})
        ORDER BY CASE severity WHEN 'critical' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END, id
        LIMIT {int(limit)}
    """
    return run_readonly_query(sql, max_rows=limit)["rows"]


def get_data_quality_summary() -> list[dict[str, Any]]:
    """Return grouped counts from data_quality_log."""
    res = run_readonly_query("""
        SELECT source_sheet, issue_type, severity, COUNT(*) AS issue_count
        FROM data_quality_log
        GROUP BY source_sheet, issue_type, severity
        ORDER BY issue_count DESC, source_sheet
    """)
    return res["rows"]


def get_data_quality_issues(issue_type: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Return detailed rows from data_quality_log, optionally filtered by issue_type."""
    if issue_type:
        safe_type = issue_type.replace("'", "''")
        sql = f"""
            SELECT source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
            FROM data_quality_log
            WHERE issue_type = '{safe_type}'
            ORDER BY source_sheet, source_row
            LIMIT {int(limit)}
        """
    else:
        sql = f"""
            SELECT source_sheet, source_row, issue_type, severity, raw_value, normalized_value, details
            FROM data_quality_log
            ORDER BY id
            LIMIT {int(limit)}
        """
    return run_readonly_query(sql, max_rows=limit)["rows"]


# --- state.db helpers ---

def append_chat_message(chat_id: str, role: str, content: str) -> None:
    conn = sqlite3.connect(STATE_DB)
    try:
        conn.execute(
            "INSERT INTO chat_history (chat_id, role, content) VALUES (?, ?, ?)",
            (str(chat_id), role, content),
        )
        conn.commit()
    finally:
        conn.close()


def get_chat_history(chat_id: str, limit: int = 10) -> list[dict[str, str]]:
    conn = sqlite3.connect(STATE_DB)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT role, content, created_at FROM chat_history WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (str(chat_id), int(limit)),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]
    finally:
        conn.close()


def clear_chat_history(chat_id: str) -> None:
    conn = sqlite3.connect(STATE_DB)
    try:
        conn.execute("DELETE FROM chat_history WHERE chat_id = ?", (str(chat_id),))
        conn.commit()
    finally:
        conn.close()


def get_voice_reply_pref(chat_id: str) -> bool:
    conn = sqlite3.connect(STATE_DB)
    try:
        row = conn.execute(
            "SELECT voice_reply FROM user_settings WHERE chat_id = ?", (str(chat_id),)
        ).fetchone()
        return bool(row[0]) if row else False
    finally:
        conn.close()


def set_voice_reply_pref(chat_id: str, enabled: bool) -> None:
    conn = sqlite3.connect(STATE_DB)
    try:
        conn.execute(
            """
            INSERT INTO user_settings (chat_id, voice_reply, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(chat_id) DO UPDATE SET voice_reply=excluded.voice_reply, updated_at=datetime('now')
            """,
            (str(chat_id), 1 if enabled else 0),
        )
        conn.commit()
    finally:
        conn.close()
