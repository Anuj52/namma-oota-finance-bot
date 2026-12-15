"""Phase 1: Deep programmatic audit of Restaurant chain dummy data Sep-Nov 2026.xlsx."""

from __future__ import annotations

import datetime
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import openpyxl
import pandas as pd

from src.config import AS_OF_DATE, DATA_FILE

AUDIT_MD_PATH = Path(__file__).resolve().parent.parent / "DATA_AUDIT.md"


def format_inr(amount: float | int) -> str:
    """Format a number in Indian numbering system with 2 decimal places."""
    if pd.isna(amount):
        return "₹0.00"
    neg = amount < 0
    val = abs(float(amount))
    integer_part, dec_part = f"{val:.2f}".split(".")
    if len(integer_part) > 3:
        last3 = integer_part[-3:]
        rest = integer_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        formatted_int = ",".join(reversed(groups)) + "," + last3
    else:
        formatted_int = integer_part
    sign = "-" if neg else ""
    return f"{sign}₹{formatted_int}.{dec_part}"


def parse_indian_date(val: Any) -> tuple[pd.Timestamp | None, str]:
    """Parse Excel datetime or string date with dayfirst=True. Returns (Timestamp, raw_type_label)."""
    if isinstance(val, (datetime.datetime, datetime.date, pd.Timestamp)):
        return pd.Timestamp(val), "datetime"
    if pd.isna(val) or str(val).strip() == "":
        return None, "missing"
    s = str(val).strip()
    ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.isna(ts):
        return None, f"unparseable:{s}"
    return ts, f"str:{s}"


def classify_date_pattern(s: str) -> str:
    """Classify a string date into a structural pattern."""
    s = s.strip()
    if re.fullmatch(r"\d{2}-\d{2}-\d{4}", s):
        return "DD-MM-YYYY"
    if re.fullmatch(r"\d{2}/\d{2}/\d{4}", s):
        return "DD/MM/YYYY"
    if re.fullmatch(r"\d{2}/\d{2}/\d{2}", s):
        return "DD/MM/YY"
    if re.fullmatch(r"\d{2}-[A-Za-z]{3}-\d{4}", s):
        return "DD-Mon-YYYY"
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3}\s+\d{4}", s):
        return "D Mon YYYY"
    return f"Other({s})"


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


def inspect_workbook() -> dict[str, Any]:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"Data file not found: {DATA_FILE}")

    wb = openpyxl.load_workbook(DATA_FILE, data_only=True, read_only=True)
    sheet_names = wb.sheetnames

    # 1. Sheet Inventory
    header_map = {
        "Readme": (5, "Rows 1-4 metadata/title"),
        "Summary": (4, "Rows 1-3 title/section header; multi-table report"),
        "Outlets": (1, "None"),
        "Daily sales": (1, "None"),
        "Catering invoices": (1, "None"),
        "Aggregator payouts": (1, "None"),
        "Vendors": (1, "None"),
        "Purchase invoices": (1, "None"),
        "Vendor payables": (3, "Rows 1-2 ('As of' metadata + blank); last row 'Total' footer"),
        "Petty cash": (1, "None"),
        "Cash-UPI variance": (1, "None"),
        "Bank accounts": (1, "None"),
        "Bank statement": (1, "Row 2 'OPENING BALANCE'"),
    }

    inventory = []
    for name in sheet_names:
        ws = wb[name]
        rows = list(ws.iter_rows(values_only=True))
        raw_rows = len(rows)
        raw_cols = max((len(r) for r in rows), default=0)
        hdr_row, non_data = header_map.get(name, (1, "Unknown"))
        if name == "Vendor payables":
            data_rows = max(0, raw_rows - hdr_row - 1)  # minus Total footer
        elif name == "Bank statement":
            data_rows = max(0, raw_rows - hdr_row - 1)  # minus OPENING BALANCE
        else:
            data_rows = max(0, raw_rows - hdr_row)
        inventory.append({
            "sheet": name,
            "raw_rows": raw_rows,
            "raw_cols": raw_cols,
            "header_row": hdr_row,
            "data_rows": data_rows,
            "non_data": non_data,
        })
    wb.close()

    # Load operational sheets with pandas
    df_outlets = pd.read_excel(DATA_FILE, sheet_name="Outlets", header=0)
    df_daily = pd.read_excel(DATA_FILE, sheet_name="Daily sales", header=0)
    df_catering = pd.read_excel(DATA_FILE, sheet_name="Catering invoices", header=0)
    df_agg = pd.read_excel(DATA_FILE, sheet_name="Aggregator payouts", header=0)
    df_vendors = pd.read_excel(DATA_FILE, sheet_name="Vendors", header=0)
    df_purchases = pd.read_excel(DATA_FILE, sheet_name="Purchase invoices", header=0)
    df_vp = pd.read_excel(DATA_FILE, sheet_name="Vendor payables", header=2)
    df_vp = df_vp[df_vp["Vendor ID"].notna() & (df_vp["Vendor ID"] != "Total")].copy()
    df_petty = pd.read_excel(DATA_FILE, sheet_name="Petty cash", header=0)
    df_var = pd.read_excel(DATA_FILE, sheet_name="Cash-UPI variance", header=0)
    df_bank_acct = pd.read_excel(DATA_FILE, sheet_name="Bank accounts", header=0)
    df_bank = pd.read_excel(DATA_FILE, sheet_name="Bank statement", header=0)
    df_summary = pd.read_excel(DATA_FILE, sheet_name="Summary", header=None)

    # 2. Master Entity & Join Integrity
    outlet_names = set(df_outlets["Outlet"].astype(str).str.strip())
    outlet_codes = set(df_outlets["Outlet code"].astype(str).str.strip())

    # Map Restaurant ID -> Outlet
    rest_to_outlet = {}
    for _, r in df_outlets.iterrows():
        if pd.notna(r["Swiggy restaurant ID"]):
            rest_to_outlet[str(int(r["Swiggy restaurant ID"])) if isinstance(r["Swiggy restaurant ID"], float) else str(r["Swiggy restaurant ID"]).strip()] = r["Outlet"]
        if pd.notna(r["Zomato restaurant ID"]):
            rest_to_outlet[str(int(r["Zomato restaurant ID"])) if isinstance(r["Zomato restaurant ID"], float) else str(r["Zomato restaurant ID"]).strip()] = r["Outlet"]

    # Daily sales checks
    daily_nulls = int(df_daily.isna().sum().sum())
    daily_dups = int(df_daily.duplicated(subset=["Date", "Outlet code", "Channel"]).sum())
    daily_min = pd.to_datetime(df_daily["Date"]).min().strftime("%Y-%m-%d")
    daily_max = pd.to_datetime(df_daily["Date"]).max().strftime("%Y-%m-%d")

    # Aggregator payouts checks
    df_agg["Rest_ID_str"] = df_agg["Restaurant ID"].apply(lambda x: str(int(x)) if isinstance(x, float) else str(x).strip())
    df_agg["Mapped_Outlet"] = df_agg["Rest_ID_str"].map(rest_to_outlet)
    agg_unmapped = int(df_agg["Mapped_Outlet"].isna().sum())
    agg_breakdown = df_agg.groupby(["Aggregator", "Status"], dropna=False).agg(
        count=("Settlement ID", "count"),
        expected=("Payout expected", "sum"),
        received=("Amount received", "sum"),
        diff=("Difference", "sum"),
    ).reset_index()

    agg_issues = []
    for idx, r in df_agg[df_agg["Status"].isin(["Short received", "Not received"])].iterrows():
        agg_issues.append({
            "excel_row": idx + 2,
            "settlement_id": r["Settlement ID"],
            "aggregator": r["Aggregator"],
            "outlet": r["Mapped_Outlet"],
            "period": f"{pd.to_datetime(r['Period from']).strftime('%Y-%m-%d')} to {pd.to_datetime(r['Period to']).strftime('%Y-%m-%d')}",
            "payout_date": pd.to_datetime(r["Payout date"]).strftime("%Y-%m-%d") if pd.notna(r["Payout date"]) else "N/A",
            "expected": float(r["Payout expected"]),
            "received": float(r["Amount received"]),
            "diff": float(r["Difference"]),
            "status": r["Status"],
            "remarks": str(r["Remarks"]) if pd.notna(r["Remarks"]) else "",
        })

    # Vendors checks
    vendor_status_counts = df_vendors["Status"].value_counts(dropna=False).to_dict()
    vendor_missing_gstin = int(df_vendors["GSTIN"].isna().sum())
    vendor_missing_onboarded = int(df_vendors["Onboarded on"].isna().sum())

    # 3. Messy-Data & Collision Audit
    # Purchase invoices
    inv_date_types = Counter()
    inv_str_patterns = Counter()
    inv_unparseable = []
    inv_out_of_range = []
    inv_str_sample_rows = defaultdict(list)

    # Read raw Invoice date from openpyxl to preserve exact Python types
    wb_ro = openpyxl.load_workbook(DATA_FILE, data_only=True, read_only=True)
    ws_pi = wb_ro["Purchase invoices"]
    pi_headers = [c for c in next(ws_pi.iter_rows(min_row=1, max_row=1, values_only=True))]
    inv_date_col_idx = pi_headers.index("Invoice date")
    for r_idx, row in enumerate(ws_pi.iter_rows(min_row=2, values_only=True), start=2):
        if not row or len(row) <= inv_date_col_idx or all(x is None for x in row):
            continue
        val = row[inv_date_col_idx]
        if isinstance(val, (datetime.datetime, datetime.date)):
            inv_date_types["Excel datetime"] += 1
            ts = pd.Timestamp(val)
        elif isinstance(val, str):
            inv_date_types["String"] += 1
            pat = classify_date_pattern(val)
            inv_str_patterns[pat] += 1
            if len(inv_str_sample_rows[pat]) < 3:
                inv_str_sample_rows[pat].append(r_idx)
            ts = pd.to_datetime(val.strip(), dayfirst=True, errors="coerce")
            if pd.isna(ts):
                inv_unparseable.append((r_idx, val))
        else:
            inv_date_types[f"Other({type(val).__name__})"] += 1
            ts = pd.NaT
        if pd.notna(ts) and not (pd.Timestamp("2026-09-01") <= ts <= pd.Timestamp("2026-11-30")):
            inv_out_of_range.append((r_idx, str(ts.date())))
    wb_ro.close()

    # Vendor name collisions
    vendor_map = df_vendors.set_index("Vendor ID")["Vendor name"].to_dict()
    df_purchases["Canonical_Vendor"] = df_purchases["Vendor ID"].map(vendor_map)
    df_purchases["Vendor_Mismatch"] = df_purchases["Vendor name (as on bill)"].astype(str).str.strip() != df_purchases["Canonical_Vendor"].astype(str).str.strip()
    mismatch_df = df_purchases[df_purchases["Vendor_Mismatch"]].copy()
    bill_name_to_vids = df_purchases.groupby("Vendor name (as on bill)")["Vendor ID"].unique().to_dict()
    colliding_bill_names = {k: sorted(list(v)) for k, v in bill_name_to_vids.items() if len(v) > 1}

    # Bill to locations
    bill_to_counts = df_purchases["Bill to"].value_counts(dropna=False).to_dict()
    non_outlet_bill_to = {k: v for k, v in bill_to_counts.items() if k not in outlet_names}

    pi_missing_gstin = int(df_purchases["Vendor GSTIN"].isna().sum())
    pi_paid_missing_ref = df_purchases[df_purchases["Payment status"].isin(["Paid", "Part paid"]) & df_purchases["Payment ref"].isna()]

    # Petty cash
    petty_code_rows = df_petty[df_petty["Outlet"].isin(outlet_codes)]
    petty_no_bill = int((df_petty["Bill available"] == "No").sum())
    petty_missing_paid_to = int(df_petty["Paid to"].isna().sum())

    # Cash-UPI variance
    var_mismatches = df_var[~df_var["Outlet"].isin(outlet_names)]
    var_mismatch_summary = var_mismatches.groupby("Outlet").apply(
        lambda g: {"count": len(g), "rows": [int(i + 2) for i in g.index[:5]]}, include_groups=False
    ).to_dict()
    var_missing_remarks = int(df_var["Cashier remarks"].isna().sum())
    var_cash_diff = float(df_var["Cash difference"].sum())
    var_upi_diff = float(df_var["UPI difference"].sum())
    var_net_diff = float(df_var["Net difference"].sum())

    # Catering invoices
    cat_status_counts = df_catering["Status"].value_counts(dropna=False).to_dict()
    cat_missing_received_on = int(df_catering["Received on"].isna().sum())
    cat_balance_sum = float(df_catering["Balance"].sum())

    # Bank statement
    opening_bal = float(df_bank.loc[0, "Balance"])
    closing_bal = float(df_bank.loc[len(df_bank) - 1, "Balance"])
    df_bank["Category"] = df_bank["Narration"].apply(classify_bank_narration)
    bank_cat_counts = df_bank["Category"].value_counts().to_dict()
    bank_unmatched = df_bank[df_bank["Category"] == "UNMATCHED"]

    # Cashier mapping check
    cashier_to_outlet = {}
    for _, r in df_outlets.iterrows():
        if pd.notna(r["Cashiers"]):
            for c in str(r["Cashiers"]).split(","):
                cashier_to_outlet[c.strip().lower()] = r["Outlet code"]

    cashier_deposits = df_bank[df_bank["Category"] == "Cashier-tagged Cash Deposit"]
    unmapped_cashiers = []
    for idx, r in cashier_deposits.iterrows():
        m = re.match(r"^CASH DEPOSIT BY ([A-Za-z]+)", str(r["Narration"]).strip(), re.IGNORECASE)
        if m:
            cname = m.group(1).lower()
            if cname not in cashier_to_outlet:
                unmapped_cashiers.append((idx + 2, r["Narration"]))

    # 4. Cross-Sheet Reconciliation Pre-Check
    # 4a. Daily sales vs Summary (Net sales by outlet: rows 4..11 in 0-indexed df_summary)
    summary_outlet_sales = df_summary.iloc[4:12, [0, 1, 2, 3, 4]].copy()
    summary_outlet_sales.columns = ["Outlet", "Sep-2026", "Oct-2026", "Nov-2026", "Total"]
    daily_by_outlet = df_daily.pivot_table(index="Outlet", columns="Month", values="Net sales", aggfunc="sum").reset_index()
    daily_by_outlet["Total"] = daily_by_outlet[["Sep-2026", "Oct-2026", "Nov-2026"]].sum(axis=1)
    merged_outlet = summary_outlet_sales.merge(daily_by_outlet, on="Outlet", suffixes=("_sum", "_raw"))
    max_outlet_sales_diff = 0.0
    for col in ["Sep-2026", "Oct-2026", "Nov-2026", "Total"]:
        diff = (merged_outlet[f"{col}_sum"].astype(float) - merged_outlet[f"{col}_raw"].astype(float)).abs().max()
        max_outlet_sales_diff = max(max_outlet_sales_diff, float(diff))

    # 4b. Daily sales by channel vs Summary (rows 16..19 in 0-indexed df_summary)
    summary_chan_sales = df_summary.iloc[16:20, [0, 1, 2, 3, 4]].copy()
    summary_chan_sales.columns = ["Channel", "Sep-2026", "Oct-2026", "Nov-2026", "Total"]
    daily_by_chan = df_daily.pivot_table(index="Channel", columns="Month", values="Net sales", aggfunc="sum").reset_index()
    daily_by_chan["Total"] = daily_by_chan[["Sep-2026", "Oct-2026", "Nov-2026"]].sum(axis=1)
    merged_chan = summary_chan_sales.merge(daily_by_chan, on="Channel", suffixes=("_sum", "_raw"))
    max_chan_sales_diff = 0.0
    for col in ["Sep-2026", "Oct-2026", "Nov-2026", "Total"]:
        diff = (merged_chan[f"{col}_sum"].astype(float) - merged_chan[f"{col}_raw"].astype(float)).abs().max()
        max_chan_sales_diff = max(max_chan_sales_diff, float(diff))

    # 4c. Purchase invoices by Bill to vs Summary (rows 25..34 in 0-indexed df_summary)
    summary_purch = df_summary.iloc[25:35, [0, 2, 3, 4]].copy()
    summary_purch.columns = ["Bill to", "Invoice total", "Amount paid", "Balance due"]
    pi_by_loc = df_purchases.groupby("Bill to")[["Invoice total", "Amount paid", "Balance due"]].sum().reset_index()
    merged_pi_loc = summary_purch.merge(pi_by_loc, on="Bill to", suffixes=("_sum", "_raw"))
    max_pi_loc_diff = 0.0
    for col in ["Invoice total", "Amount paid", "Balance due"]:
        diff = (merged_pi_loc[f"{col}_sum"].astype(float) - merged_pi_loc[f"{col}_raw"].astype(float)).abs().max()
        max_pi_loc_diff = max(max_pi_loc_diff, float(diff))

    # 4d. Purchase invoices by Vendor ID vs Vendor payables
    pi_by_vendor = df_purchases.groupby("Vendor ID")[["Invoice total", "Amount paid", "Balance due"]].sum().reset_index()
    merged_vp = df_vp.merge(pi_by_vendor, on="Vendor ID", how="outer").fillna(0)
    max_vp_diff = max(
        float((merged_vp["Invoiced"].astype(float) - merged_vp["Invoice total"].astype(float)).abs().max()),
        float((merged_vp["Paid"].astype(float) - merged_vp["Amount paid"].astype(float)).abs().max()),
        float((merged_vp["Outstanding"].astype(float) - merged_vp["Balance due"].astype(float)).abs().max()),
    )

    # 4e. Vendor payables aging vs recomputed from Purchase invoices as of 2026-11-30
    as_of = pd.Timestamp(AS_OF_DATE)
    df_purchases["Due_dt"] = pd.to_datetime(df_purchases["Due date"])
    df_purchases["Days_overdue"] = (as_of - df_purchases["Due_dt"]).dt.days
    aging_raw = {"Not yet due": 0.0, "Overdue 1-30 days": 0.0, "Overdue 31-60 days": 0.0, "Overdue 61-90 days": 0.0, "Overdue 90+ days": 0.0}
    for _, r in df_purchases[df_purchases["Balance due"] > 0].iterrows():
        d = r["Days_overdue"]
        bal = float(r["Balance due"])
        if d <= 0:
            aging_raw["Not yet due"] += bal
        elif d <= 30:
            aging_raw["Overdue 1-30 days"] += bal
        elif d <= 60:
            aging_raw["Overdue 31-60 days"] += bal
        elif d <= 90:
            aging_raw["Overdue 61-90 days"] += bal
        else:
            aging_raw["Overdue 90+ days"] += bal

    aging_vp = {k: float(df_vp[k].sum()) for k in aging_raw}
    max_aging_diff = max(abs(aging_raw[k] - aging_vp[k]) for k in aging_raw)

    # 4f. Bank statement Swiggy/Zomato vs Aggregator payouts Amount received
    bank_swiggy = float(df_bank[df_bank["Category"] == "Swiggy NEFT"]["Deposit (Cr)"].sum())
    bank_zomato = float(df_bank[df_bank["Category"] == "Zomato NEFT"]["Deposit (Cr)"].sum())
    agg_swiggy = float(df_agg[df_agg["Aggregator"] == "Swiggy"]["Amount received"].sum())
    agg_zomato = float(df_agg[df_agg["Aggregator"] == "Zomato"]["Amount received"].sum())

    # 4g. Summary Open Balances
    summary_open = {}
    for i in range(37, len(df_summary)):
        label = str(df_summary.iloc[i, 0]).strip() if pd.notna(df_summary.iloc[i, 0]) else ""
        raw_val = df_summary.iloc[i, 1]
        if label and isinstance(raw_val, (int, float)) and pd.notna(raw_val):
            summary_open[label] = float(raw_val)

    raw_open = {
        "Vendor payables outstanding": float(df_purchases["Balance due"].sum()),
        "Catering receivable": cat_balance_sum,
        "Aggregator payouts not yet received": float(df_agg[df_agg["Status"] == "Not received"]["Payout expected"].sum()),
        "Aggregator short receipts": float(df_agg[df_agg["Status"] == "Short received"]["Difference"].sum()),
        "Bank closing balance": closing_bal,
    }

    return {
        "inventory": inventory,
        "outlets": df_outlets,
        "daily": {"nulls": daily_nulls, "dups": daily_dups, "min": daily_min, "max": daily_max, "rows": len(df_daily)},
        "agg": {"unmapped": agg_unmapped, "breakdown": agg_breakdown, "issues": agg_issues},
        "vendors": {"status": vendor_status_counts, "missing_gstin": vendor_missing_gstin, "missing_onboarded": vendor_missing_onboarded},
        "purchases": {
            "date_types": dict(inv_date_types),
            "str_patterns": dict(inv_str_patterns),
            "str_sample_rows": dict(inv_str_sample_rows),
            "unparseable": inv_unparseable,
            "out_of_range": inv_out_of_range,
            "mismatch_count": len(mismatch_df),
            "colliding_names": colliding_bill_names,
            "non_outlet_bill_to": non_outlet_bill_to,
            "missing_gstin": pi_missing_gstin,
            "paid_missing_ref": len(pi_paid_missing_ref),
        },
        "petty": {"code_rows": len(petty_code_rows), "no_bill": petty_no_bill, "missing_paid_to": petty_missing_paid_to},
        "variance": {
            "mismatch_summary": var_mismatch_summary,
            "missing_remarks": var_missing_remarks,
            "cash_diff": var_cash_diff,
            "upi_diff": var_upi_diff,
            "net_diff": var_net_diff,
        },
        "catering": {"status": cat_status_counts, "missing_received_on": cat_missing_received_on, "balance_sum": cat_balance_sum},
        "bank": {
            "opening_bal": opening_bal,
            "closing_bal": closing_bal,
            "categories": bank_cat_counts,
            "unmatched_count": len(bank_unmatched),
            "unmapped_cashiers": unmapped_cashiers,
        },
        "recon": {
            "max_outlet_sales_diff": max_outlet_sales_diff,
            "max_chan_sales_diff": max_chan_sales_diff,
            "max_pi_loc_diff": max_pi_loc_diff,
            "max_vp_diff": max_vp_diff,
            "max_aging_diff": max_aging_diff,
            "aging_raw": aging_raw,
            "aging_vp": aging_vp,
            "bank_swiggy": bank_swiggy,
            "agg_swiggy": agg_swiggy,
            "bank_zomato": bank_zomato,
            "agg_zomato": agg_zomato,
            "summary_open": summary_open,
            "raw_open": raw_open,
        },
    }


def write_audit_md(res: dict[str, Any]) -> None:
    lines = [
        "# DATA AUDIT REPORT — Namma Oota Kitchens (Sep–Nov 2026)",
        "",
        f"**Source:** `{DATA_FILE.name}`  ",
        f"**As-of Date:** `{AS_OF_DATE}`",
        "",
        "## 1. Sheet Inventory & Header Structure",
        "",
        "| Sheet Name | Raw Rows | Raw Cols | Header Row (1-idx) | Data Rows | Non-Data Rows to Strip |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for item in res["inventory"]:
        lines.append(
            f"| {item['sheet']} | {item['raw_rows']} | {item['raw_cols']} | {item['header_row']} | {item['data_rows']} | {item['non_data']} |"
        )

    lines.extend([
        "",
        "## 2. Messy-Data & Collision Registry",
        "",
        "| Category | Sheet | Count | Sample Excel Rows / Details | Planned Normalization Rule (Phase 2) |",
        "|---|---|---:|---|---|",
        f"| Mixed string dates | Purchase invoices | {res['purchases']['date_types'].get('String', 0)} | Patterns: {res['purchases']['str_patterns']}; Samples: {res['purchases']['str_sample_rows']} | Parse with `pd.to_datetime(..., dayfirst=True)` -> `YYYY-MM-DD`; keep `raw_invoice_date` |",
        f"| Vendor name mismatches | Purchase invoices | {res['purchases']['mismatch_count']} | Colliding bill names: {res['purchases']['colliding_names']} | Always join by `Vendor ID`; keep `raw_vendor_name` |",
        f"| Non-outlet `Bill to` | Purchase invoices | {sum(res['purchases']['non_outlet_bill_to'].values())} | {res['purchases']['non_outlet_bill_to']} | Map `Central Kitchen - Bommasandra` -> `CK`, `Staff Canteen (CK)` -> `SC` |",
        f"| Missing `Vendor GSTIN` | Purchase invoices | {res['purchases']['missing_gstin']} | — | Log in `data_quality_log` |",
        f"| Paid/Part-paid missing `Payment ref` | Purchase invoices | {res['purchases']['paid_missing_ref']} | — | Log in `data_quality_log` |",
        f"| Outlet code instead of name | Petty cash | {res['petty']['code_rows']} | `BLR01`–`BLR08` | Normalize via `Outlets` lookup; keep `raw_outlet` |",
        f"| Missing bill (`Bill available == 'No'`) | Petty cash | {res['petty']['no_bill']} | — | Log in `data_quality_log` |",
        f"| Missing `Paid to` | Petty cash | {res['petty']['missing_paid_to']} | — | Log in `data_quality_log` |",
        f"| Outlet spelling mismatches | Cash-UPI variance | {sum(v['count'] for v in res['variance']['mismatch_summary'].values())} | {res['variance']['mismatch_summary']} | Normalize to canonical `outlet_code`; keep `raw_outlet` |",
        f"| Missing `Cashier remarks` | Cash-UPI variance | {res['variance']['missing_remarks']} | — | Log in `data_quality_log` |",
        f"| Missing `GSTIN` / `Onboarded on` | Vendors | {res['vendors']['missing_gstin']} / {res['vendors']['missing_onboarded']} | — | Log in `data_quality_log` |",
        f"| Missing `Received on` | Catering invoices | {res['catering']['missing_received_on']} | Statuses: {res['catering']['status']} | Log in `data_quality_log` |",
        "",
        "## 3. Bank Narration Classification Coverage",
        "",
        "| Narration Category | Row Count |",
        "|---|---:|",
    ])
    for cat, cnt in sorted(res["bank"]["categories"].items(), key=lambda x: -x[1]):
        lines.append(f"| {cat} | {cnt} |")
    lines.append(f"\n**Unmatched narrations:** `{res['bank']['unmatched_count']}`  ")
    lines.append(f"**Unmapped cashier deposits:** `{len(res['bank']['unmapped_cashiers'])}`")

    lines.extend([
        "",
        "## 4. Cross-Sheet Reconciliation Verification",
        "",
        "| Check | Raw Computed | Benchmark (`Summary` / `Vendor payables`) | Max Abs Diff |",
        "|---|---:|---:|---:|",
        f"| Daily sales by outlet vs Summary | — | — | {format_inr(res['recon']['max_outlet_sales_diff'])} |",
        f"| Daily sales by channel vs Summary | — | — | {format_inr(res['recon']['max_chan_sales_diff'])} |",
        f"| Purchase invoices by Bill to vs Summary | — | — | {format_inr(res['recon']['max_pi_loc_diff'])} |",
        f"| Purchase invoices by Vendor ID vs Vendor payables | — | — | {format_inr(res['recon']['max_vp_diff'])} |",
        f"| Vendor payables aging vs recomputed (as of {AS_OF_DATE}) | — | — | {format_inr(res['recon']['max_aging_diff'])} |",
        f"| Swiggy Bank NEFT vs Aggregator `Amount received` | {format_inr(res['recon']['bank_swiggy'])} | {format_inr(res['recon']['agg_swiggy'])} | {format_inr(abs(res['recon']['bank_swiggy'] - res['recon']['agg_swiggy']))} |",
        f"| Zomato Bank NEFT vs Aggregator `Amount received` | {format_inr(res['recon']['bank_zomato'])} | {format_inr(res['recon']['agg_zomato'])} | {format_inr(abs(res['recon']['bank_zomato'] - res['recon']['agg_zomato']))} |",
        f"| Bank closing balance vs Summary | {format_inr(res['recon']['raw_open']['Bank closing balance'])} | {format_inr(res['recon']['summary_open'].get('Bank closing balance', 0))} | {format_inr(abs(res['recon']['raw_open']['Bank closing balance'] - res['recon']['summary_open'].get('Bank closing balance', 0)))} |",
        "",
        "## 5. Proposed Normalized SQLite Tables (Phase 2)",
        "",
        "Excluding `Summary` and `Vendor payables` (benchmarks only):",
        "- `outlets`",
        "- `vendors`",
        "- `daily_sales`",
        "- `catering_invoices`",
        "- `aggregator_payouts`",
        "- `purchase_invoices`",
        "- `petty_cash`",
        "- `cash_upi_variance`",
        "- `bank_accounts`",
        "- `bank_statement`",
        "- `data_quality_log`",
    ])
    AUDIT_MD_PATH.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    res = inspect_workbook()
    write_audit_md(res)
    print("=== DATA AUDIT COMPLETE ===")
    print(f"Sheets audited: {len(res['inventory'])}")
    print(f"Daily sales: {res['daily']['rows']} rows, {res['daily']['min']} to {res['daily']['max']}, nulls={res['daily']['nulls']}, dups={res['daily']['dups']}")
    print(f"Aggregator unmapped Restaurant IDs: {res['agg']['unmapped']}")
    print(f"Aggregator Short/Not received count: {len(res['agg']['issues'])}")
    print(f"Purchase invoice date types: {res['purchases']['date_types']}, unparseable={len(res['purchases']['unparseable'])}, out_of_range={len(res['purchases']['out_of_range'])}")
    print(f"Purchase vendor name mismatches: {res['purchases']['mismatch_count']}, collisions={res['purchases']['colliding_names']}")
    print(f"Bank unmatched narrations: {res['bank']['unmatched_count']}, unmapped cashiers: {len(res['bank']['unmapped_cashiers'])}")
    print(f"Max recon diffs -> Outlet sales: {res['recon']['max_outlet_sales_diff']:.2f}, Chan sales: {res['recon']['max_chan_sales_diff']:.2f}, PI loc: {res['recon']['max_pi_loc_diff']:.2f}, VP: {res['recon']['max_vp_diff']:.2f}, Aging: {res['recon']['max_aging_diff']:.2f}")
    print(f"Swiggy Bank vs Agg diff: {abs(res['recon']['bank_swiggy'] - res['recon']['agg_swiggy']):.2f}")
    print(f"Zomato Bank vs Agg diff: {abs(res['recon']['bank_zomato'] - res['recon']['agg_zomato']):.2f}")
    print(f"Wrote: {AUDIT_MD_PATH}")


if __name__ == "__main__":
    main()
