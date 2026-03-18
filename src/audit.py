"""
src/audit.py — Audit Logging & Rate Limiting
=============================================
Records user actions to the audit_log table.
Provides session-level rate limiting to prevent abuse.

RATE LIMIT:
  Max 20 sensitive actions per 60-second window per browser session.
  Sensitive actions: form_submit, refresh_data, pdf_export, admin_upload,
                     admin_create_user, admin_delete_user.
  Page navigation and read-only views do not count against the limit.

AUDIT LOG:
  Every sensitive action is written to audit_log in SQLite.
  Admins can view the log in the Admin panel.
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

DB_PATH = Path(__file__).parent.parent / "data" / "submissions.db"

_RATE_LIMIT_MAX    = 20   # max sensitive actions
_RATE_LIMIT_WINDOW = 60   # rolling window in seconds


# ─── DB helper ────────────────────────────────────────────────────────────────

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


# ─── Table setup ──────────────────────────────────────────────────────────────

def init_audit_table() -> None:
    """Create the audit_log table if it does not exist."""
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT    NOT NULL,
                username  TEXT    NOT NULL,
                role      TEXT    NOT NULL,
                action    TEXT    NOT NULL,
                details   TEXT    DEFAULT ''
            )
        """)
        conn.commit()


# ─── Logging ──────────────────────────────────────────────────────────────────

def log_action(username: str, role: str, action: str, details: str = "") -> None:
    """
    Insert one audit record.

    Common action values:
      login, logout, form_submit, refresh_data, pdf_export,
      admin_upload, admin_delete_mapping, admin_create_user, admin_delete_user
    """
    init_audit_table()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO audit_log (timestamp, username, role, action, details) "
            "VALUES (?, ?, ?, ?, ?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), username, role, action, details),
        )
        conn.commit()


def get_recent_logs(limit: int = 200) -> pd.DataFrame:
    """Return the most recent audit records, newest first."""
    init_audit_table()
    with _connect() as conn:
        df = pd.read_sql_query(
            "SELECT timestamp, username, role, action, details "
            "FROM audit_log ORDER BY id DESC LIMIT ?",
            conn,
            params=(limit,),
        )
    return df


# ─── Rate limiter ─────────────────────────────────────────────────────────────

def check_rate_limit() -> bool:
    """
    Enforce a rolling-window rate limit for the current browser session.

    Maintains a list of action timestamps in st.session_state["rl_ts"].
    Prunes entries older than _RATE_LIMIT_WINDOW seconds on every call.

    Returns:
        True  — action is allowed (within limit)
        False — action is blocked (limit exceeded)

    Call this before every sensitive action. Only record the timestamp
    when returning True so blocked attempts don't reset the window.
    """
    now    = datetime.now()
    cutoff = now - timedelta(seconds=_RATE_LIMIT_WINDOW)

    # Initialise timestamp list if first sensitive action this session
    if "rl_ts" not in st.session_state:
        st.session_state["rl_ts"] = []

    # Prune expired timestamps outside the rolling window
    st.session_state["rl_ts"] = [t for t in st.session_state["rl_ts"] if t > cutoff]

    if len(st.session_state["rl_ts"]) >= _RATE_LIMIT_MAX:
        return False   # blocked

    # Record this action and allow it
    st.session_state["rl_ts"].append(now)
    return True
