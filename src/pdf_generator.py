"""Phase 4: Executive PDF Report Generator using fpdf2."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fpdf import FPDF
from fpdf.enums import Align
from fpdf.fonts import FontFace

from src.config import AS_OF_DATE, OUTPUT_DIR


def _latin1_safe(text: Any) -> str:
    """Convert Unicode symbols (e.g. ₹, em-dash, bullets) to Latin-1-safe equivalents for Helvetica."""
    s = str(text if text is not None else "")
    replacements = {
        "₹": "Rs. ",
        "—": "-",
        "–": "-",
        "−": "-",
        "•": "-",
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "…": "...",
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    return s.encode("latin-1", errors="replace").decode("latin-1")


def _detect_numeric_columns(headers: list[str], rows: list[list[Any]]) -> list[bool]:
    is_numeric_col: list[bool] = []
    for col_idx in range(len(headers)):
        sample_vals = [str(r[col_idx]).strip() for r in rows if col_idx < len(r) and str(r[col_idx]).strip()]
        num_hits = sum(
            1
            for v in sample_vals
            if any(ch.isdigit() for ch in v)
            and (
                v.startswith(("₹", "Rs", "-", "+"))
                or v.replace(",", "").replace(".", "").replace("%", "").lstrip("+-").isdigit()
            )
        )
        is_numeric_col.append(bool(sample_vals) and num_hits >= len(sample_vals) / 2)
    return is_numeric_col


def generate_pdf_report(pdf_spec: dict[str, Any], output_path: str | Path | None = None) -> Path:
    """Render a structured pdf_spec dict into a clean PDF file and return its Path."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if output_path is None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = OUTPUT_DIR / f"namma_oota_report_{stamp}.pdf"
    else:
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    usable_width = pdf.w - pdf.l_margin - pdf.r_margin

    # Header
    pdf.set_font("Helvetica", "B", 15)
    pdf.multi_cell(usable_width, 8, _latin1_safe(pdf_spec.get("title", "Namma Oota Kitchens - Finance Report")), new_x="LMARGIN", new_y="NEXT")

    subtitle = pdf_spec.get("subtitle") or f"Data as of {AS_OF_DATE}"
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(usable_width, 6, _latin1_safe(subtitle), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)

    # Summary Bullets
    bullets = pdf_spec.get("summary_bullets") or []
    if bullets:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(usable_width, 7, "Key Takeaways", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9.5)
        for b in bullets:
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(usable_width, 5.5, _latin1_safe(f"- {b}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    # Table (using fpdf2 table() for automatic wrapping, alignment & clean padding)
    headers = pdf_spec.get("table_headers") or []
    rows = pdf_spec.get("table_rows") or []
    if headers and rows:
        is_num = _detect_numeric_columns(headers, rows)
        col_alignments = tuple(Align.R if flag else Align.L for flag in is_num)

        # Compute proportional column widths based on max text length
        max_lens = []
        for c_idx, h in enumerate(headers):
            col_strs = [_latin1_safe(h)] + [_latin1_safe(r[c_idx]) if c_idx < len(r) else "" for r in rows]
            max_lens.append(max(min(max(len(s) for s in col_strs), 36), 8))
        total_len = sum(max_lens) or 1
        col_widths = [usable_width * (w / total_len) for w in max_lens]

        headings_style = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(40, 60, 90))
        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(0, 0, 0)
        with pdf.table(
            width=usable_width,
            col_widths=col_widths,
            text_align=col_alignments,
            headings_style=headings_style,
            line_height=5.0,
            padding=(1.5, 2.0, 1.5, 2.0),
            borders_layout="ALL",
            cell_fill_color=(242, 245, 250),
            cell_fill_mode="ROWS",
        ) as table:
            hdr_row = table.row()
            for h in headers:
                hdr_row.cell(_latin1_safe(h))
            for r in rows:
                data_row = table.row()
                for c_idx in range(len(headers)):
                    val = r[c_idx] if c_idx < len(r) else ""
                    data_row.cell(_latin1_safe(val))
        pdf.ln(4)

    # Sources Note
    sources = pdf_spec.get("sources_note") or ""
    if sources:
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.set_text_color(80, 80, 80)
        pdf.multi_cell(usable_width, 5, _latin1_safe(f"Sources & Data Notes: {sources}"), new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(out_path))
    return out_path
