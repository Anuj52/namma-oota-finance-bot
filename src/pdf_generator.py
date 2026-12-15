"""Phase 4: Executive PDF Report Generator using fpdf2."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from fpdf import FPDF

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

    # Header
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 9, _latin1_safe(pdf_spec.get("title", "Namma Oota Kitchens - Finance Report")), new_x="LMARGIN", new_y="NEXT")

    subtitle = pdf_spec.get("subtitle") or f"Data as of {AS_OF_DATE}"
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(0, 6, _latin1_safe(subtitle), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    pdf.ln(3)

    # Summary Bullets
    bullets = pdf_spec.get("summary_bullets") or []
    if bullets:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, "Key Takeaways", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for b in bullets:
            pdf.multi_cell(0, 5.5, _latin1_safe(f"- {b}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    # Table
    headers = pdf_spec.get("table_headers") or []
    rows = pdf_spec.get("table_rows") or []
    if headers and rows:
        usable_width = pdf.w - pdf.l_margin - pdf.r_margin
        col_w = usable_width / max(len(headers), 1)
        pdf.c_margin = 2.0

        # Detect numeric/currency columns for right-alignment
        is_numeric_col: list[bool] = []
        for col_idx in range(len(headers)):
            sample_vals = [str(r[col_idx]).strip() for r in rows if col_idx < len(r) and str(r[col_idx]).strip()]
            num_hits = sum(
                1 for v in sample_vals
                if any(ch.isdigit() for ch in v) and (v.startswith(("₹", "Rs", "-", "+")) or v.replace(",", "").replace(".", "").replace("%", "").lstrip("+-").isdigit())
            )
            is_numeric_col.append(bool(sample_vals) and num_hits >= len(sample_vals) / 2)

        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_fill_color(40, 60, 90)
        pdf.set_text_color(255, 255, 255)
        for col_idx, h in enumerate(headers):
            align = "R" if is_numeric_col[col_idx] else "L"
            pdf.cell(col_w, 7, _latin1_safe(h)[:28], border=1, fill=True, align=align)
        pdf.ln()

        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(0, 0, 0)
        for idx, row in enumerate(rows):
            if idx % 2 == 1:
                pdf.set_fill_color(242, 245, 250)
                fill = True
            else:
                fill = False
            for i in range(len(headers)):
                val = row[i] if i < len(row) else ""
                align = "R" if is_numeric_col[i] else "L"
                pdf.cell(col_w, 6.5, _latin1_safe(val)[:28], border=1, fill=fill, align=align)
            pdf.ln()
        pdf.ln(4)

    # Sources Note
    sources = pdf_spec.get("sources_note") or ""
    if sources:
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "I", 8.5)
        pdf.set_text_color(80, 80, 80)
        pdf.multi_cell(0, 5, _latin1_safe(f"Sources & Data Notes: {sources}"), new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(out_path))
    return out_path
