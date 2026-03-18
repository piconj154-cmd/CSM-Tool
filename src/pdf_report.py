"""
src/pdf_report.py — PDF Report Generator
=========================================
Builds a professional PDF snapshot of the dashboard using reportlab.

Called from app.py:
    from src.pdf_report import generate_pdf_report
    pdf_bytes = generate_pdf_report(df)   # df = fully enriched DataFrame
    st.download_button("Download", data=pdf_bytes, ...)

Sections in the PDF:
  1. Title + generation date
  2. KPI summary (total accounts, risk counts, total ARR)
  3. Client Health table — sorted worst → best health score
  4. Renewal Risk table — sorted highest → lowest risk score
"""

import io
from datetime import date

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# ─── Color constants ──────────────────────────────────────────────────────────
# Header background for all tables — dark navy
_HEADER_BG = colors.HexColor("#2c3e50")

# Alternating row backgrounds (subtle grey / white)
_ROW_ODD  = colors.white
_ROW_EVEN = colors.HexColor("#f4f6f7")

# Status cell text colors — darker shades for readability on tinted rows
_HEALTH_TEXT = {
    "Green":  colors.HexColor("#1a7a40"),
    "Yellow": colors.HexColor("#9a7d0a"),
    "Red":    colors.HexColor("#a93226"),
}
_RISK_TEXT = {
    "Low":    colors.HexColor("#1a7a40"),
    "Medium": colors.HexColor("#9a7d0a"),
    "High":   colors.HexColor("#a93226"),
}

# Status row background tints — light pastels
_HEALTH_BG = {
    "Green":  colors.HexColor("#d5f5e3"),
    "Yellow": colors.HexColor("#fef9e7"),
    "Red":    colors.HexColor("#fadbd8"),
}
_RISK_BG = {
    "Low":    colors.HexColor("#d5f5e3"),
    "Medium": colors.HexColor("#fef9e7"),
    "High":   colors.HexColor("#fadbd8"),
}


# ─── Shared table helpers ─────────────────────────────────────────────────────

def _base_table_style() -> list:
    """
    Return the common TableStyle commands used by all tables:
    dark header, grid lines, padding, font size, vertical alignment.
    """
    return [
        ("BACKGROUND",    (0, 0), (-1, 0), _HEADER_BG),
        ("TEXTCOLOR",     (0, 0), (-1, 0), colors.white),
        ("FONTNAME",      (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE",      (0, 0), (-1, -1), 8),
        ("GRID",          (0, 0), (-1, -1), 0.4, colors.HexColor("#dddddd")),
        ("LEFTPADDING",   (0, 0), (-1, -1), 5),
        ("RIGHTPADDING",  (0, 0), (-1, -1), 5),
        ("TOPPADDING",    (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
    ]


def _apply_row_colors(
    style: list,
    rows: list,
    status_col: int,
    bg_map: dict,
    text_map: dict,
) -> None:
    """
    Append row-level color commands to an existing style list (mutates in place).

    For each data row:
      - Row background = color from bg_map keyed on the status cell value
        (falls back to alternating white/grey if status not in map)
      - Status cell text = bold + colored from text_map
    """
    for i, row in enumerate(rows[1:], start=1):
        status = row[status_col]
        # Background: use status tint, fall back to alternating grey/white
        bg = bg_map.get(status, _ROW_ODD if i % 2 == 1 else _ROW_EVEN)
        style.append(("BACKGROUND", (0, i),          (-1, i),          bg))
        # Status cell: bold + colored text so it stands out
        style.append(("TEXTCOLOR",  (status_col, i), (status_col, i),  text_map.get(status, colors.black)))
        style.append(("FONTNAME",   (status_col, i), (status_col, i),  "Helvetica-Bold"))


def _days_str(days) -> str:
    """Format days-to-renewal as '44d', 'Overdue 8d', or 'N/A'."""
    if days is None:
        return "N/A"
    days = int(days)
    return f"Overdue {abs(days)}d" if days < 0 else f"{days}d"


# ─── Main report builder ──────────────────────────────────────────────────────

def generate_pdf_report(df: pd.DataFrame) -> bytes:
    """
    Build a multi-section PDF report from the enriched dashboard DataFrame.

    Args:
        df: Fully enriched DataFrame (output of enrich_all / get_dashboard_data).

    Returns:
        Raw PDF bytes — pass directly to st.download_button(data=...).
    """
    buf = io.BytesIO()
    styles = getSampleStyleSheet()

    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),  # wider than portrait — better for wide tables
        rightMargin=0.45 * inch,
        leftMargin=0.45 * inch,
        topMargin=0.45 * inch,
        bottomMargin=0.45 * inch,
        title="CSM Dashboard Report",
    )

    story = []  # list of Flowable objects that reportlab renders top to bottom

    # ── 1. Title ──────────────────────────────────────────────────────────────
    story.append(Paragraph("CSM Dashboard Report", styles["Title"]))
    story.append(Paragraph(
        f"Generated on {date.today().strftime('%B %d, %Y')}  ·  {len(df)} accounts shown",
        styles["Normal"],
    ))
    story.append(Spacer(1, 0.1 * inch))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#cccccc")))
    story.append(Spacer(1, 0.15 * inch))

    # ── 2. KPI Summary table ──────────────────────────────────────────────────
    story.append(Paragraph("Summary", styles["Heading2"]))

    at_risk    = int((df["health_label"] == "Red").sum())
    high_risk  = int((df["renewal_risk_label"] == "High").sum())
    total_arr  = df["contract_value"].sum()
    ai_flagged = int(df["ai_discussion"].isin(["yes", "exploring"]).sum())
    avg_health = df["health_score"].mean()

    kpi_rows = [
        ["Metric", "Value"],
        ["Total Accounts",           str(len(df))],
        ["At-Risk Clients (Red)",    str(at_risk)],
        ["High Renewal Risk",        str(high_risk)],
        ["Total ARR",                f"${total_arr:,.0f}"],
        ["AI Implementation Risk",   f"{ai_flagged} account(s)"],
        ["Avg. Health Score",        f"{avg_health:.1f} / 100"],
    ]

    kpi_style = _base_table_style()
    kpi_style.append(("FONTSIZE", (0, 0), (-1, -1), 10))  # slightly larger for the summary
    for i in range(1, len(kpi_rows)):
        kpi_style.append(("BACKGROUND", (0, i), (-1, i), _ROW_ODD if i % 2 == 1 else _ROW_EVEN))

    kpi_table = Table(kpi_rows, colWidths=[3.0 * inch, 2.2 * inch])
    kpi_table.setStyle(TableStyle(kpi_style))
    story.append(kpi_table)
    story.append(Spacer(1, 0.25 * inch))

    # ── 3. Client Health table ─────────────────────────────────────────────────
    story.append(Paragraph("Client Health", styles["Heading2"]))

    # Status is at column index 3 — used by _apply_row_colors
    health_headers = [
        "Account", "CSM", "Industry", "Status", "Score",
        "Utilization", "Engagement", "Exec Support", "NPS",
    ]
    health_rows = [health_headers]
    for _, r in df.sort_values("health_score").iterrows():
        health_rows.append([
            str(r.get("client_name", "")),
            str(r.get("csm_owner", "")),
            str(r.get("industry", "")),
            str(r.get("health_label", "")),                          # Status
            f"{r.get('health_score', 0):.1f}",
            f"{int(r.get('utilization_pct', 0))}%",
            str(r.get("engagement_level", "")).capitalize(),
            str(r.get("exec_support", "")).capitalize(),
            f"{r.get('nps_score', 0):.1f}",
        ])

    h_style = _base_table_style()
    _apply_row_colors(h_style, health_rows, status_col=3, bg_map=_HEALTH_BG, text_map=_HEALTH_TEXT)
    h_table = Table(
        health_rows,
        colWidths=[1.7*inch, 1.1*inch, 1.0*inch, 0.75*inch, 0.55*inch,
                   0.8*inch,  0.9*inch, 0.9*inch,  0.5*inch],
        repeatRows=1,  # repeat header row on each page if table spans pages
    )
    h_table.setStyle(TableStyle(h_style))
    story.append(h_table)
    story.append(Spacer(1, 0.25 * inch))

    # ── 4. Renewal Risk table ──────────────────────────────────────────────────
    story.append(Paragraph("Renewal Risk", styles["Heading2"]))

    # Risk is at column index 2 — used for color coding below
    _ai_labels = {"yes": "Yes — Implementing", "exploring": "Exploring", "no": "No"}

    renewal_headers = [
        "Account", "CSM", "Risk", "Score", "Days to Renewal",
        "ARR", "AI Discussion", "Exec Support", "Auto-Renew",
    ]
    renewal_rows = [renewal_headers]
    for _, r in df.sort_values("renewal_score").iterrows():
        renewal_rows.append([
            str(r.get("client_name", "")),
            str(r.get("csm_owner", "")),
            str(r.get("renewal_risk_label", "")),                    # Risk
            f"{r.get('renewal_score', 0):.1f}",
            _days_str(r.get("days_to_renewal")),
            f"${r.get('contract_value', 0):,.0f}",
            _ai_labels.get(str(r.get("ai_discussion", "no")).lower(), "No"),
            str(r.get("exec_support", "")).capitalize(),
            "Yes" if str(r.get("auto_renewal", "no")).lower() in ("yes", "true", "1") else "No",
        ])

    r_style = _base_table_style()
    # Risk uses its own color maps (different from health)
    _apply_row_colors(r_style, renewal_rows, status_col=2, bg_map=_RISK_BG, text_map=_RISK_TEXT)
    r_table = Table(
        renewal_rows,
        colWidths=[1.7*inch, 1.1*inch, 0.75*inch, 0.55*inch, 1.0*inch,
                   0.85*inch, 1.5*inch, 0.9*inch,  0.75*inch],
        repeatRows=1,
    )
    r_table.setStyle(TableStyle(r_style))
    story.append(r_table)

    # Build the PDF — writes all Flowables into buf
    doc.build(story)
    return buf.getvalue()
