"""
src/growth_calc.py — Revenue Calculation Functions
===================================================

REVENUE ASSUMPTIONS:
  Weekly Revenue  = Headcount × Hours per week × Hourly Rate
  Annual Revenue  = Weekly Revenue × 52 weeks
  In-Year Revenue = Revenue expected within the current calendar year
  Forecast Revenue = Date-aware in-year estimate using the expected close date

IN-YEAR LOGIC:
  The in-year estimate answers: "How much of this deal's value will we
  actually capture before Dec 31 of this year?"

  Closed deal:
    The contract is confirmed. Revenue flows from today until year-end.
    Formula: Annual Revenue × (weeks remaining in year / 52)

  Open deal:
    Not yet confirmed. We weight by negotiation probability.
    Formula: Annual Revenue × (negotiation_progress / 100)
                            × (weeks remaining in year / 52)
    A deal at 75% progress with 26 weeks left would contribute:
      annual × 0.75 × 0.50 = 37.5% of annual revenue as in-year estimate.

  If rate is 0 (not yet agreed), all revenue fields return 0.
  This is by design — revenue cannot be calculated without a rate.

FORECAST LOGIC (date-aware):
  Uses the expected_close_date field to produce a more precise estimate.

  Closed deal:
    Revenue flows from max(expected_close_date, today) to Dec 31.
    Formula: Annual × (days_from_start_to_Dec31 / 365)

  Open deal:
    Revenue only starts after the expected close date, weighted by probability.
    Formula: Annual × (prob/100) × max(0, days_from_close_to_Dec31 / 365)
    If no expected_close_date is set → forecast_revenue = 0.

  This is more accurate than in_year_revenue for deals with known timelines
  because it accounts for when (not just whether) the deal will close.
"""

from calendar import monthrange
from datetime import date
from typing import Optional

import pandas as pd


def calc_weekly_revenue(headcount: int, hours_per_week: float, rate: float) -> float:
    """
    Weekly Revenue = Headcount × Hours/week × Hourly Rate.
    Returns 0.0 when rate is not set (0 or None).
    """
    if not rate or rate <= 0:
        return 0.0
    return round(float(headcount) * float(hours_per_week) * float(rate), 2)


def calc_annual_revenue(weekly_revenue: float) -> float:
    """Annual Revenue = Weekly Revenue × 52 weeks."""
    return round(float(weekly_revenue) * 52, 2)


def _weeks_remaining_in_year() -> float:
    """Calendar weeks from today to Dec 31 of the current year (min 0)."""
    today    = date.today()
    year_end = date(today.year, 12, 31)
    return max(0.0, (year_end - today).days / 7.0)


def calc_in_year_revenue(
    annual_revenue: float,
    is_closed: bool,
    negotiation_progress: int,
) -> float:
    """
    Estimate revenue expected within the current calendar year.
    See module docstring for the full logic explanation.
    """
    if annual_revenue <= 0:
        return 0.0

    year_weight = _weeks_remaining_in_year() / 52.0

    if is_closed:
        return round(float(annual_revenue) * year_weight, 2)
    else:
        probability = int(negotiation_progress) / 100.0
        return round(float(annual_revenue) * probability * year_weight, 2)


def calc_forecast_revenue(
    annual_revenue: float,
    is_closed: bool,
    negotiation_progress: int,
    expected_close_date: Optional[str],
) -> float:
    """
    Date-aware in-year revenue estimate using expected_close_date.

    Closed deal:
        Revenue flows from max(expected_close_date, today) to Dec 31.
        Falls back to today if no close date is set.

    Open deal:
        Revenue starts flowing only after the expected close date,
        probability-weighted by negotiation_progress / 100.
        Returns 0 if no expected_close_date is set (unknown timeline).

    See module docstring for full explanation.
    """
    if annual_revenue <= 0:
        return 0.0

    today    = date.today()
    year_end = date(today.year, 12, 31)

    def _parse(ds: Optional[str]) -> Optional[date]:
        try:
            return date.fromisoformat(str(ds).strip())
        except (ValueError, TypeError, AttributeError):
            return None

    if is_closed:
        parsed    = _parse(expected_close_date)
        start     = max(parsed, today) if parsed else today
        days_left = max(0, (year_end - start).days)
        return round(float(annual_revenue) * (days_left / 365.0), 2)
    else:
        close = _parse(expected_close_date)
        if close is None:
            return 0.0
        days_after_close = max(0, (year_end - close).days)
        probability      = max(0, min(100, int(negotiation_progress))) / 100.0
        return round(float(annual_revenue) * probability * (days_after_close / 365.0), 2)


def build_monthly_forecast(records: list) -> pd.DataFrame:
    """
    Build a month-by-month revenue forecast from a list of opportunity dicts.

    For each opportunity, distributes revenue across the months between its
    expected close date and December 31. Closed deals contribute to
    confirmed_rev; open deals contribute probability-weighted to weighted_rev.

    Open deals without an expected_close_date are excluded (timeline unknown).

    Returns a DataFrame with columns:
        month          — "YYYY-MM" label, current month through December
        confirmed_rev  — revenue from closed deals in that month
        weighted_rev   — probability-weighted revenue from open deals
        total_rev      — confirmed_rev + weighted_rev
    """
    today    = date.today()
    year_end = date(today.year, 12, 31)

    months = [f"{today.year}-{m:02d}" for m in range(today.month, 13)]
    confirmed: dict = {m: 0.0 for m in months}
    weighted:  dict = {m: 0.0 for m in months}

    def _parse(ds) -> Optional[date]:
        try:
            return date.fromisoformat(str(ds).strip())
        except (ValueError, TypeError, AttributeError):
            return None

    for rec in records:
        annual    = float(rec.get("annual_revenue", 0) or 0)
        is_closed = bool(rec.get("is_closed", False))
        prog      = int(rec.get("negotiation_progress", 0) or 0)
        prob      = prog / 100.0

        if annual <= 0:
            continue

        close_str  = rec.get("expected_close_date", "") or ""
        close_date = _parse(close_str)

        if is_closed:
            start = max(close_date, today) if close_date else today
        else:
            if close_date is None:
                continue  # can't forecast open deals without a close date
            start = close_date
            if start > year_end:
                continue  # deal closes after this year

        weekly_rev = annual / 52.0

        for month_str in months:
            yr, mo   = int(month_str[:4]), int(month_str[5:])
            m_start  = date(yr, mo, 1)
            m_end    = date(yr, mo, monthrange(yr, mo)[1])

            if m_end < start:
                continue  # this month is entirely before the deal starts

            active_start = max(m_start, start)
            active_end   = min(m_end, year_end)
            active_weeks = max(0, (active_end - active_start).days + 1) / 7.0
            month_rev    = weekly_rev * active_weeks

            if is_closed:
                confirmed[month_str] += month_rev
            else:
                weighted[month_str] += month_rev * prob

    rows = [
        {
            "month":         m,
            "confirmed_rev": round(confirmed[m], 2),
            "weighted_rev":  round(weighted[m], 2),
            "total_rev":     round(confirmed[m] + weighted[m], 2),
        }
        for m in months
    ]
    return pd.DataFrame(rows)


def recalculate(data: dict) -> dict:
    """
    Given a raw opportunity dict with user-entered fields, return the same
    dict with weekly_revenue, annual_revenue, in_year_revenue, and
    forecast_revenue filled in.

    Call this before every save_opportunity() call so the DB always holds
    up-to-date calculated values.
    """
    hc     = int(data.get("headcount", 0) or 0)
    hrs    = float(data.get("hours_per_week", 0) or 0)
    rate   = float(data.get("rate", 0) or 0)
    prog   = int(data.get("negotiation_progress", 0) or 0)
    closed = bool(data.get("is_closed", False))
    ecd    = data.get("expected_close_date") or None

    weekly   = calc_weekly_revenue(hc, hrs, rate)
    annual   = calc_annual_revenue(weekly)
    in_year  = calc_in_year_revenue(annual, closed, prog)
    forecast = calc_forecast_revenue(annual, closed, prog, ecd)

    data["weekly_revenue"]   = weekly
    data["annual_revenue"]   = annual
    data["in_year_revenue"]  = in_year
    data["forecast_revenue"] = forecast
    return data
