"""
src/utils.py — Formatting, Colors, and UI Helpers
===================================================
WHAT CHANGED:
  - HEALTH_COLORS / RISK_COLORS unchanged
  - Added AI_DISCUSSION_LABELS for human-readable AI risk display
  - Added ENGAGEMENT_LABELS, EXEC_SUPPORT_LABELS for clean table display
  - recommended_actions() unchanged
  - New: ai_risk_note() — contextual warning text for AI-discussing clients
"""

import io
import pandas as pd


# ─── Color palettes ───────────────────────────────────────────────────────────

HEALTH_COLORS = {
    "Green":  "#2ecc71",
    "Yellow": "#f1c40f",
    "Red":    "#e74c3c",
}

RISK_COLORS = {
    "Low":    "#2ecc71",
    "Medium": "#f1c40f",
    "High":   "#e74c3c",
}

HEALTH_EMOJI = {"Green": "🟢", "Yellow": "🟡", "Red": "🔴"}
RISK_EMOJI   = {"Low":   "🟢", "Medium": "🟡", "High": "🔴"}

# ─── Field display labels ─────────────────────────────────────────────────────
# Used to convert raw CSV/DB values to clean, human-readable text in the UI.
# Tables show these labels instead of the raw codes.

AI_DISCUSSION_LABELS = {
    "yes":       "Yes — Implementing",
    "exploring": "Exploring",
    "no":        "No",
}

ENGAGEMENT_LABELS = {
    "high":   "High",
    "medium": "Medium",
    "low":    "Low",
}

EXEC_SUPPORT_LABELS = {
    "strong": "Strong",
    "medium": "Medium",
    "weak":   "Weak",
}

SENTIMENT_LABELS = {
    "positive": "Positive",
    "neutral":  "Neutral",
    "negative": "Negative",
}

ONBOARDING_LABELS = {
    "yes":  "Complete",
    "no":   "Incomplete",
    "true": "Complete",
}

# ─── Formatters ───────────────────────────────────────────────────────────────

def fmt_currency(value: float) -> str:
    """Format as dollar amount: 185000 → '$185,000'"""
    return f"${value:,.0f}"


def fmt_score(score: float) -> str:
    """Format to one decimal: 92.4"""
    return f"{score:.1f}"


def fmt_pct(value: float) -> str:
    """Format as percentage: 85 → '85%'"""
    return f"{int(value)}%"


def days_label(days) -> str:
    """
    44 → '44d'   |   -8 → 'Overdue 8d'   |   None → 'N/A'
    """
    if days is None:
        return "N/A"
    days = int(days)
    if days < 0:
        return f"Overdue {abs(days)}d"
    return f"{days}d"


def fmt_field(value: str, label_map: dict) -> str:
    """
    Convert a raw field value to its display label using a mapping dict.
    Falls back to the raw value capitalised if not found in the map.
    Example: fmt_field("in_pilot", AI_DISCUSSION_LABELS) → "Exploring"
    """
    return label_map.get(str(value).strip().lower(), str(value).capitalize())


# ─── CSV export ───────────────────────────────────────────────────────────────

def to_csv_download(df: pd.DataFrame) -> bytes:
    """Convert a DataFrame to UTF-8 CSV bytes for st.download_button()."""
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8")


# ─── AI Risk contextual warning ───────────────────────────────────────────────

def ai_risk_note(ai_discussion: str) -> str:
    """
    Return a short warning string based on the client's AI discussion status.
    Displayed in the urgent renewals panel and account detail view.

    yes       → strong warning (actively implementing AI)
    exploring → moderate note (evaluating AI impact)
    no        → empty string (no note needed)
    """
    val = str(ai_discussion).strip().lower()
    if val == "yes":
        return "⚠️ Actively implementing AI — assess headcount reduction risk now"
    elif val == "exploring":
        return "ℹ️ Exploring AI implementation — monitor headcount plans"
    return ""


# ─── Recommended actions ──────────────────────────────────────────────────────
# Edit these strings to match your team's internal playbook language.

_ACTIONS = {
    "High": [
        "Schedule executive business review within 2 weeks",
        "Loop in your manager before next client touchpoint",
        "Prepare a value realization deck showing ROI",
        "Identify an internal champion — do not rely on a single contact",
    ],
    "Medium": [
        "Schedule a check-in call within 30 days",
        "Send a mid-year utilization and outcomes summary",
        "Confirm renewal intent at next touchpoint",
    ],
    "Low": [
        "Maintain regular cadence",
        "Identify an upsell or expansion opportunity",
    ],
}


def recommended_actions(risk_label: str) -> list:
    """Return the action list for the given renewal risk label."""
    return _ACTIONS.get(risk_label, [])
