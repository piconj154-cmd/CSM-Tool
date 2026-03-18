"""
src/database.py — SQLite Persistence Layer
============================================
Stores and retrieves CSM form submissions.

WHY SQLITE:
  - Zero configuration — no server required, no credentials, no setup.
  - The database is a single file: data/submissions.db
  - Safe for small-team use (5–20 CSMs submitting sequentially).
  - For larger teams, swap the connection string for PostgreSQL.

DATA MODEL:
  Each form submission is one row in the 'submissions' table.
  Full history is preserved — the dashboard always reads the LATEST
  submission per client (not all history), using a MAX(id) GROUP BY query.

WORKFLOW:
  1. CSM selects their client in the CSM Input form.
  2. App calls get_latest_for_client() to pre-populate form with last values.
  3. CSM edits fields and clicks Submit.
  4. App calls save_submission() to insert a new row.
  5. Dashboard calls get_latest_submissions() to merge with admin mapping.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

# Location of the SQLite database file
DB_PATH = Path(__file__).parent.parent / "data" / "submissions.db"

# All columns that live in the submissions table (excluding auto-increment id)
SUBMISSION_COLUMNS = [
    "client_name",
    "csm_owner",
    "utilization_pct",
    "onboarding_complete",
    "engagement_level",
    "exec_support",
    "ai_discussion",
    "open_tickets",
    "escalations_last_90d",
    "invoices_overdue",
    "nps_score",
    "last_qbr_date",
    "support_sentiment",
    "notes",
    "submitted_at",
]


def _connect() -> sqlite3.Connection:
    """
    Open a SQLite connection with two important settings:

    timeout=10  — if another connection holds the write lock, SQLite waits up
                  to 10 seconds and retries before raising OperationalError.
                  Without this, rapid Streamlit reruns hit "database is locked"
                  immediately because the previous render's connection may not
                  have been released yet.

    WAL mode    — Write-Ahead Logging lets readers and writers work at the same
                  time. In the default journal mode (DELETE), any write locks
                  out all reads. WAL only blocks concurrent writers, making it
                  far more resilient to Streamlit's aggressive rerun behaviour.
    """
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    """
    Create the submissions table if it does not already exist.
    Safe to call multiple times — uses CREATE TABLE IF NOT EXISTS.
    Also ensures the data/ directory exists.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS submissions (
                id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name          TEXT    NOT NULL,
                csm_owner            TEXT,
                utilization_pct      REAL,
                onboarding_complete  TEXT,
                engagement_level     TEXT,
                exec_support         TEXT,
                ai_discussion        TEXT,
                open_tickets         INTEGER,
                escalations_last_90d INTEGER,
                invoices_overdue     INTEGER,
                nps_score            REAL,
                last_qbr_date        TEXT,
                support_sentiment    TEXT,
                notes                TEXT,
                submitted_at         TEXT    NOT NULL
            )
        """)
        # Migration: add invoices_overdue to any existing DB that was created
        # before this column existed. ALTER TABLE is a no-op if it fails,
        # so existing data is never touched.
        existing_cols = [row[1] for row in conn.execute("PRAGMA table_info(submissions)")]
        if "invoices_overdue" not in existing_cols:
            conn.execute("ALTER TABLE submissions ADD COLUMN invoices_overdue INTEGER DEFAULT 0")
        conn.commit()


def save_submission(data: dict) -> None:
    """
    UPSERT one CSM form submission.

    - If a record already exists for this client_name → UPDATE it in place.
    - If no record exists yet → INSERT a new row.

    This ensures each client has exactly ONE current record so the dashboard
    never shows stale or duplicate data.

    Args:
        data: dict with keys matching SUBMISSION_COLUMNS (minus id/submitted_at).
              submitted_at is set automatically to the current timestamp.
    """
    init_db()
    record = dict(data)
    record["submitted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Only include columns that actually exist in the table
    cols   = [c for c in SUBMISSION_COLUMNS if c in record]
    values = [record.get(c) for c in cols]

    with _connect() as conn:
        # Check whether a record already exists for this client
        existing = conn.execute(
            "SELECT id FROM submissions WHERE client_name = ?",
            (record["client_name"],),
        ).fetchone()

        if existing:
            # UPDATE — overwrite all fields on the existing row
            # Exclude client_name from the SET clause (it's the WHERE key)
            update_cols = [c for c in cols if c != "client_name"]
            set_clause  = ", ".join(f"{c} = ?" for c in update_cols)
            update_vals = [record.get(c) for c in update_cols] + [record["client_name"]]
            conn.execute(
                f"UPDATE submissions SET {set_clause} WHERE client_name = ?",
                update_vals,
            )
        else:
            # INSERT — first submission for this client
            placeholders = ", ".join("?" for _ in cols)
            col_sql      = ", ".join(cols)
            conn.execute(
                f"INSERT INTO submissions ({col_sql}) VALUES ({placeholders})",
                values,
            )

        conn.commit()


def get_latest_submissions() -> pd.DataFrame:
    """
    Return the most recent submission for each client as a DataFrame.

    Uses MAX(id) per client_name because auto-increment id increases with
    each insert, so the highest id is always the newest submission.

    Returns an empty DataFrame (with correct columns) if no submissions exist.
    """
    init_db()
    with _connect() as conn:
        df = pd.read_sql_query(
            """
            SELECT *
            FROM submissions
            WHERE id IN (
                SELECT MAX(id)
                FROM submissions
                GROUP BY client_name
            )
            ORDER BY client_name
            """,
            conn,
        )
    return df


def get_latest_for_client(client_name: str) -> Optional[dict]:
    """
    Return the latest submission for one specific client as a plain dict.
    Returns None if no submission exists for that client yet.

    Used to pre-populate the CSM form with the last known values.
    """
    init_db()
    with _connect() as conn:
        cursor = conn.execute(
            """
            SELECT *
            FROM submissions
            WHERE client_name = ?
            ORDER BY submitted_at DESC
            LIMIT 1
            """,
            (client_name,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        col_names = [description[0] for description in cursor.description]
        return dict(zip(col_names, row))


def get_submission_history(client_name: str) -> pd.DataFrame:
    """
    Return all submissions for a client, newest first.
    Used in the Account Detail tab to show submission history.
    """
    init_db()
    with _connect() as conn:
        df = pd.read_sql_query(
            """
            SELECT *
            FROM submissions
            WHERE client_name = ?
            ORDER BY submitted_at DESC
            """,
            conn,
            params=(client_name,),
        )
    return df


def clear_client_submissions(client_name: str) -> int:
    """
    Delete all submissions for a given client.
    Returns the number of rows deleted.
    Used by the Admin page for data reset.
    """
    init_db()
    with _connect() as conn:
        cursor = conn.execute(
            "DELETE FROM submissions WHERE client_name = ?",
            (client_name,),
        )
        conn.commit()
        return cursor.rowcount
