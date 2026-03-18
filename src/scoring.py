"""
src/scoring.py — Scoring Engine
================================
WHAT CHANGED from the original version:
  - "Usage" (monthly_usage_pct) renamed to "Utilization" (utilization_pct)
    Definition: how much of the hired agent headcount is actively being used.

  - "Engagement" no longer uses days_since_last_contact (a number).
    Now uses engagement_level (high / medium / low) — filled in by the CSM.

  - dim_ai (AI product interest) removed from health score.
    Replaced by dim_exec_support (executive support level: strong/medium/weak).

  - sig_ai_risk added to renewal risk scoring.
    Logic: if a client is discussing AI implementation in their operations
    (e.g. chatbots, automation), they may reduce hired headcount → churn risk.
    yes → very high risk (score 10) | exploring → moderate (40) | no → safe (100)

  - Renewal weights redistributed across 8 signals (was 7).

HEALTH SCORE WEIGHTS (must sum to 100):
  dim_utilization  25%   — are agents being fully utilised?
  dim_engagement   25%   — how engaged is the client relationship?
  dim_support      20%   — ticket and escalation load
  dim_nps          15%   — net promoter score
  dim_onboarding    5%   — has onboarding been completed?
  dim_exec_support 10%   — strength of executive sponsor engagement

RENEWAL RISK WEIGHTS (must sum to 100):
  sig_window        20%  — days until contract end
  sig_headcount     15%  — org headcount growth/contraction
  sig_exec          15%  — executive sponsor strength
  sig_ai_risk       15%  — AI implementation discussion (churn signal)
  sig_sentiment     10%  — support interaction tone
  sig_auto_renewal  10%  — contract auto-renews?
  sig_invoices      10%  — overdue invoice count
  sig_qbr            5%  — recency of last QBR

SCORE CONVENTIONS:
  - Every individual scorer returns 0–100.
  - 100 always means "perfect / lowest risk".
  - 0 always means "worst case / highest risk".
  - The composite score is a weighted sum: score = Σ (dimension × weight/100).
  - Label thresholds:
      Health:  Green ≥ 75 | Yellow 50–74 | Red < 50
      Renewal: Low ≥ 67   | Medium 34–66 | High < 34
"""

from datetime import date, datetime

# ─── Weight dictionaries ──────────────────────────────────────────────────────

HEALTH_WEIGHTS = {
    "dim_utilization":  25,
    "dim_engagement":   25,
    "dim_support":      20,
    "dim_nps":          15,
    "dim_onboarding":    5,
    "dim_exec_support": 10,
}

RENEWAL_WEIGHTS = {
    "sig_window":       20,
    "sig_headcount":    15,
    "sig_exec":         15,
    "sig_ai_risk":      15,
    "sig_sentiment":    10,
    "sig_auto_renewal": 10,
    "sig_invoices":     10,
    "sig_qbr":           5,
}


# ══════════════════════════════════════════════════════════════════════════════
#  HEALTH SCORERS
# ══════════════════════════════════════════════════════════════════════════════

def score_utilization(utilization_pct: float) -> float:
    """
    Agent utilisation rate (0–100 %).
    High utilisation means clients are actively using all agents they hired.
    Low utilisation is a churn signal — they are paying for unused capacity.

    The raw percentage is passed through directly (85% → score 85).
    """
    return round(max(0.0, min(100.0, float(utilization_pct))), 1)


def score_engagement_level(engagement_level: str) -> float:
    """
    CSM-assessed engagement quality (high / medium / low).
    Replaces the old days_since_last_contact numeric field.

    high   → 100  (frequent, meaningful contact)
    medium →  65  (regular cadence but not highly engaged)
    low    →  15  (infrequent or superficial contact)
    """
    mapping = {"high": 100.0, "medium": 65.0, "low": 15.0}
    return mapping.get(str(engagement_level).strip().lower(), 15.0)


def score_support(open_tickets: int, escalations: int) -> float:
    """
    Support health based on open ticket and escalation count.
    Starts at 100, penalises 8 points per open ticket and 20 per escalation.
    Escalations carry a larger penalty because they signal deeper problems.

    Example: 2 tickets + 1 escalation → 100 - 16 - 20 = 64
    """
    penalty = (int(open_tickets) * 8) + (int(escalations) * 20)
    return max(0.0, round(100.0 - penalty, 1))


def score_nps(nps_score: float) -> float:
    """
    Net Promoter Score (0–10 input scale) converted to 0–100.
    Example: NPS 9 → score 90.
    """
    return round(max(0.0, min(10.0, float(nps_score))) * 10, 1)


def score_onboarding(onboarding_complete: str) -> float:
    """
    Binary: onboarding finished = 100, not finished = 0.
    Accepts 'yes', 'true', or '1' as truthy.
    """
    return 100.0 if str(onboarding_complete).strip().lower() in ("yes", "true", "1") else 0.0


def score_exec_support(exec_support: str) -> float:
    """
    Executive sponsor engagement level (strong / medium / weak).
    Replaces the old binary exec_sponsor_engaged (yes/no).

    strong  → 100  (exec is a champion, attends QBRs, approves budgets)
    medium  →  50  (exec is aware and occasionally engaged)
    weak    →   0  (no exec contact — renewal has no internal air cover)
    """
    mapping = {"strong": 100.0, "medium": 50.0, "weak": 0.0}
    return mapping.get(str(exec_support).strip().lower(), 0.0)


def calculate_health_score(row: dict) -> dict:
    """
    Composite health score for one account.
    Takes a dict of raw field values, returns a dict with all dim_ scores
    plus health_score (0–100) and health_label (Green/Yellow/Red).

    Missing fields default to worst-case values so the score degrades
    gracefully when a CSM hasn't submitted data yet.
    """
    scores = {
        "dim_utilization":  score_utilization(row.get("utilization_pct", 0)),
        "dim_engagement":   score_engagement_level(row.get("engagement_level", "low")),
        "dim_support":      score_support(
                                row.get("open_tickets", 0),
                                row.get("escalations_last_90d", 0),
                            ),
        "dim_nps":          score_nps(row.get("nps_score", 0)),
        "dim_onboarding":   score_onboarding(row.get("onboarding_complete", "no")),
        "dim_exec_support": score_exec_support(row.get("exec_support", "weak")),
    }
    composite = sum(scores[k] * (HEALTH_WEIGHTS[k] / 100) for k in scores)
    scores["health_score"] = round(composite, 1)
    scores["health_label"] = health_label(composite)
    return scores


def health_label(score: float) -> str:
    """Map numeric health score to colour label."""
    if score >= 75:
        return "Green"
    elif score >= 50:
        return "Yellow"
    return "Red"


# ══════════════════════════════════════════════════════════════════════════════
#  RENEWAL RISK SCORERS
# ══════════════════════════════════════════════════════════════════════════════

def score_renewal_window(contract_end: str, today: date = None) -> float:
    """
    Days remaining until contract end. Further away = higher score = lower risk.

    Expired        →   0
    ≤ 30 days      →   5   (this month — act immediately)
    ≤ 60 days      →  20   (2 months — urgent)
    ≤ 90 days      →  40   (this quarter — monitor closely)
    ≤ 180 days     →  65   (6 months — plan ahead)
    ≤ 365 days     →  85   (within a year — comfortable window)
    > 365 days     → 100   (more than a year — low urgency)
    """
    today = today or date.today()
    try:
        end = datetime.strptime(str(contract_end).strip(), "%Y-%m-%d").date()
    except ValueError:
        return 50.0
    days = (end - today).days
    if days < 0:
        return 0.0
    elif days <= 30:
        return 5.0
    elif days <= 60:
        return 20.0
    elif days <= 90:
        return 40.0
    elif days <= 180:
        return 65.0
    elif days <= 365:
        return 85.0
    return 100.0


def score_headcount_change(headcount_change_pct: float) -> float:
    """
    Client org headcount trend over the past year.
    A shrinking client has less budget, fewer users, and weaker internal
    support for keeping the contract.

    ≤ −20% →   0  (severe contraction)
    ≤ −10% →  20
      < 0% →  45  (slight contraction — watch)
       0%  →  60  (flat — neutral)
    ≤ +10% →  80  (moderate growth)
     > 10% → 100  (strong growth — expansion opportunity)
    """
    pct = float(headcount_change_pct)
    if pct <= -20:
        return 0.0
    elif pct <= -10:
        return 20.0
    elif pct < 0:
        return 45.0
    elif pct == 0:
        return 60.0
    elif pct <= 10:
        return 80.0
    return 100.0


def score_exec_support_renewal(exec_support: str) -> float:
    """
    Same exec support field used in health scoring, applied to renewal risk.
    Without a strong exec sponsor, renewals lack internal authority.
    Reuses score_exec_support() — defined once, used in both models.
    """
    return score_exec_support(exec_support)


def score_ai_risk(ai_discussion: str) -> float:
    """
    AI IMPLEMENTATION RISK — new signal unique to renewal scoring.

    If a client is discussing AI in their operations, they may be planning
    to automate tasks currently handled by hired BPO agents. This directly
    threatens the headcount they pay for, making them a churn risk.

    yes        →  10  (actively implementing AI — high headcount reduction risk)
    exploring  →  40  (evaluating AI — moderate and growing risk)
    no         → 100  (no AI discussion — this signal is neutral/safe)

    Note: this score is INVERTED from the old ai_interest field.
    Old: adopting AI was a POSITIVE health signal (customer engagement).
    New: discussing AI operations replacement is a NEGATIVE renewal signal.
    """
    mapping = {"yes": 10.0, "exploring": 40.0, "no": 100.0}
    return mapping.get(str(ai_discussion).strip().lower(), 100.0)


def score_support_sentiment(support_sentiment: str) -> float:
    """Tone of support interactions. Positive = safer renewal."""
    mapping = {"positive": 100.0, "neutral": 50.0, "negative": 0.0}
    return mapping.get(str(support_sentiment).strip().lower(), 50.0)


def score_auto_renewal(auto_renewal: str) -> float:
    """
    Auto-renewing contracts have a much higher close rate — the client must
    actively cancel rather than actively renew.
    """
    return 100.0 if str(auto_renewal).strip().lower() in ("yes", "true", "1") else 0.0


def score_overdue_invoices(invoices_overdue: int) -> float:
    """
    Overdue invoices signal budget problems or passive dissatisfaction.
    0 → 100 | 1 → 60 | 2 → 25 | 3+ → 0
    """
    n = max(0, int(invoices_overdue))
    return {0: 100.0, 1: 60.0, 2: 25.0}.get(n, 0.0)


def score_qbr_recency(last_qbr_date: str, today: date = None) -> float:
    """
    Recency of last Quarterly Business Review.
    QBRs are where CSMs demonstrate value — missed QBRs lead to disengagement.

    ≤ 30 days  → 100  | ≤ 60 days  → 80  | ≤ 90 days  → 60
    ≤ 180 days →  30  | > 180 days →  0
    """
    today = today or date.today()
    try:
        qbr = datetime.strptime(str(last_qbr_date).strip(), "%Y-%m-%d").date()
    except ValueError:
        return 0.0
    days = (today - qbr).days
    if days <= 30:
        return 100.0
    elif days <= 60:
        return 80.0
    elif days <= 90:
        return 60.0
    elif days <= 180:
        return 30.0
    return 0.0


def calculate_renewal_risk(row: dict) -> dict:
    """
    Composite renewal risk score for one account.
    Returns all sig_ scores plus renewal_score (0–100) and renewal_risk_label.

    Higher score = SAFER renewal (counter-intuitive naming, but consistent
    with the health model where higher always = better).
    """
    scores = {
        "sig_window":       score_renewal_window(row.get("contract_end", "")),
        "sig_headcount":    score_headcount_change(row.get("headcount_change_pct", 0)),
        "sig_exec":         score_exec_support_renewal(row.get("exec_support", "weak")),
        "sig_ai_risk":      score_ai_risk(row.get("ai_discussion", "no")),
        "sig_sentiment":    score_support_sentiment(row.get("support_sentiment", "neutral")),
        "sig_auto_renewal": score_auto_renewal(row.get("auto_renewal", "no")),
        "sig_invoices":     score_overdue_invoices(row.get("invoices_overdue", 0)),
        "sig_qbr":          score_qbr_recency(row.get("last_qbr_date", "")),
    }
    composite = sum(scores[k] * (RENEWAL_WEIGHTS[k] / 100) for k in scores)
    scores["renewal_score"] = round(composite, 1)
    scores["renewal_risk_label"] = renewal_risk_label(composite)
    return scores


def renewal_risk_label(score: float) -> str:
    """Map numeric renewal score to risk label. Higher score = lower risk."""
    if score >= 67:
        return "Low"
    elif score >= 34:
        return "Medium"
    return "High"
