"""
src/data_processing.py — Data Pipeline
========================================
WHAT CHANGED:
  - Required columns updated to match new field names
    (utilization_pct, engagement_level, exec_support, ai_discussion)
  - New functions for the two-source data flow:
      merge_admin_with_submissions() — joins admin mapping + CSM form data
      fill_missing_csm_data()        — safe defaults when CSM hasn't submitted yet
      prepare_data()                 — full pipeline for live (admin + DB) mode
  - get_dashboard_data() determines which mode to use (live vs demo)

DATA SOURCES:
  Demo mode  → data/sample_data.csv (all columns pre-filled, no DB needed)
  Live mode  → data/admin_mapping.csv  +  data/submissions.db
               Admin file has contract/org data.
               DB has CSM-submitted operational metrics.
               They are joined on client_name before enrichment.

ENRICHMENT PIPELINE (enrich_all):
  Raw DataFrame
    → enrich_with_health_scores()   adds dim_* columns + health_score + health_label
    → enrich_with_renewal_scores()  adds sig_* columns + renewal_score + renewal_risk_label
    → days_to_renewal column added
  Result: ~33-column DataFrame ready for the dashboard.
"""

from datetime import date, datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from src.scoring import calculate_health_score, calculate_renewal_risk

# ─── File paths ───────────────────────────────────────────────────────────────

SAMPLE_DATA_PATH    = Path(__file__).parent.parent / "data" / "sample_data.csv"
ADMIN_MAPPING_PATH  = Path(__file__).parent.parent / "data" / "admin_mapping.csv"

# ─── Required column lists ────────────────────────────────────────────────────

REQUIRED_HEALTH_COLS = [
    "client_name", "utilization_pct", "engagement_level",
    "open_tickets", "escalations_last_90d", "nps_score",
    "onboarding_complete", "exec_support",
]

REQUIRED_RENEWAL_COLS = [
    "client_name", "contract_end", "auto_renewal", "last_qbr_date",
    "exec_support", "headcount_change_pct", "support_sentiment",
    "invoices_overdue", "ai_discussion",
]

# ─── Default values for missing CSM data ─────────────────────────────────────
# When an admin-mapped client has no CSM submission yet, these defaults fill
# in so the scoring engine doesn't crash. They represent a neutral/unknown state.
# All health scores will be low for un-submitted clients, signalling the CSM
# to fill in their data.

CSM_FIELD_DEFAULTS = {
    # CSM form fields
    "utilization_pct":      50.0,     # neutral — data not yet collected
    "onboarding_complete":  "no",
    "engagement_level":     "low",    # worst-case until CSM confirms
    "exec_support":         "weak",   # worst-case until CSM confirms
    "ai_discussion":        "no",     # assume no AI risk until flagged
    "open_tickets":         0,
    "escalations_last_90d": 0,
    "nps_score":            5.0,      # neutral midpoint
    "last_qbr_date":        "",       # unknown → QBR score = 0
    "support_sentiment":    "neutral",
    "notes":                "",
    # Admin fields (safe fallbacks if column missing)
    "headcount_change_pct": 0.0,
    "invoices_overdue":     0,
    "auto_renewal":         "no",
    "contract_value":       0,
}

# CSM-submitted columns — only these are pulled from the submissions DB
# when merging with admin mapping. All other columns come from the admin file.
CSM_SUBMITTED_COLS = [
    "client_name", "utilization_pct", "onboarding_complete",
    "engagement_level", "exec_support", "ai_discussion",
    "open_tickets", "escalations_last_90d", "nps_score",
    "last_qbr_date", "support_sentiment", "invoices_overdue", "notes",
]


# ══════════════════════════════════════════════════════════════════════════════
#  LOADING
# ══════════════════════════════════════════════════════════════════════════════

def load_data(source) -> pd.DataFrame:
    """
    Load a CSV into a pandas DataFrame.
    'source' can be a file path string, pathlib.Path, or a Streamlit upload.

    Column names are normalised: stripped of whitespace, lowercased,
    spaces replaced with underscores — so 'Client Name' → 'client_name'.
    """
    df = pd.read_csv(source)
    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    return df


def validate_columns(df: pd.DataFrame, required: list) -> tuple:
    """Return (is_valid: bool, missing_columns: list)."""
    missing = [c for c in required if c not in df.columns]
    return len(missing) == 0, missing


# ══════════════════════════════════════════════════════════════════════════════
#  MERGING (live mode: admin mapping + CSM submissions)
# ══════════════════════════════════════════════════════════════════════════════

def merge_admin_with_submissions(
    admin_df: pd.DataFrame,
    submissions_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Left-join admin mapping with latest CSM submissions on client_name.

    Result: every admin-mapped client appears, with CSM columns filled where
    a submission exists and NaN where no submission has been made yet.

    Only CSM_SUBMITTED_COLS are pulled from the submissions DataFrame so that
    admin columns (contract dates, ARR, etc.) are never accidentally overwritten.
    """
    if submissions_df is None or submissions_df.empty:
        return admin_df.copy()

    # Keep only the CSM-specific columns from submissions (+ the join key)
    sub_cols = [c for c in CSM_SUBMITTED_COLS if c in submissions_df.columns]
    return admin_df.merge(submissions_df[sub_cols], on="client_name", how="left")


def fill_missing_csm_data(df: pd.DataFrame) -> pd.DataFrame:
    """
    Replace NaN values in CSM-submitted fields with safe scoring defaults.
    Called after merging so clients without submissions still score (poorly).
    """
    df = df.copy()
    for col, default in CSM_FIELD_DEFAULTS.items():
        if col in df.columns:
            df[col] = df[col].fillna(default)
    return df


# ══════════════════════════════════════════════════════════════════════════════
#  ENRICHMENT (scoring)
# ══════════════════════════════════════════════════════════════════════════════

def enrich_with_health_scores(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add health dimension columns (dim_*) + health_score + health_label.
    Converts the DataFrame to row dicts → runs scoring → pastes results back.
    """
    score_rows = [calculate_health_score(row) for row in df.to_dict("records")]
    scores_df = pd.DataFrame(score_rows)
    return pd.concat([df.reset_index(drop=True), scores_df.reset_index(drop=True)], axis=1)


def enrich_with_renewal_scores(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add renewal signal columns (sig_*) + renewal_score + renewal_risk_label.
    Same pattern as enrich_with_health_scores.
    """
    score_rows = [calculate_renewal_risk(row) for row in df.to_dict("records")]
    scores_df = pd.DataFrame(score_rows)
    return pd.concat([df.reset_index(drop=True), scores_df.reset_index(drop=True)], axis=1)


def _days_to_renewal(contract_end: str) -> Optional[int]:
    """
    Calendar days from today until contract_end.
    Negative value = contract has already expired.
    Returns None if the date is unparseable.
    """
    try:
        end = datetime.strptime(str(contract_end).strip(), "%Y-%m-%d").date()
        return (end - date.today()).days
    except ValueError:
        return None


def enrich_all(df: pd.DataFrame) -> pd.DataFrame:
    """
    Full enrichment pipeline.
    Input:  raw DataFrame with original CSV columns
    Output: same DataFrame + all dim_*, sig_*, score, label, and days_to_renewal columns

    Column count grows from ~20 (raw) to ~33 (enriched).
    """
    df = enrich_with_health_scores(df)
    df = enrich_with_renewal_scores(df)
    df["days_to_renewal"] = df["contract_end"].apply(_days_to_renewal)
    return df


# ══════════════════════════════════════════════════════════════════════════════
#  TOP-LEVEL DATA BUILDERS
# ══════════════════════════════════════════════════════════════════════════════

def prepare_data(
    admin_df: pd.DataFrame,
    submissions_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Full live-mode pipeline:
      merge admin data + CSM submissions → fill missing fields → enrich.
    """
    merged = merge_admin_with_submissions(admin_df, submissions_df)
    merged = fill_missing_csm_data(merged)
    return enrich_all(merged)


def get_client_list() -> pd.DataFrame:
    """
    Return a DataFrame of (client_name, csm_owner) for the CSM Input form.
    Uses admin_mapping.csv if it exists, falls back to sample_data.csv.
    """
    source = ADMIN_MAPPING_PATH if ADMIN_MAPPING_PATH.exists() else SAMPLE_DATA_PATH
    df = load_data(source)
    return df[["client_name", "csm_owner"]].drop_duplicates().sort_values("client_name")


def get_filter_options(df: pd.DataFrame) -> dict:
    """Extract unique values for the sidebar filter widgets."""
    return {
        "csm_owners":    sorted(df["csm_owner"].dropna().unique().tolist()),
        "industries":    sorted(df["industry"].dropna().unique().tolist()),
        "health_labels": ["Green", "Yellow", "Red"],
        "risk_labels":   ["Low", "Medium", "High"],
    }
