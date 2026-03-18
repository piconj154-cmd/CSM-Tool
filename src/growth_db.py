"""
src/growth_db.py — Growth Tracker Database Layer
=================================================
Manages two new SQLite tables:
  growth_opportunities — each row is one pipeline deal
  site_locations       — admin-managed list for the location dropdown

Uses the same submissions.db file as the rest of the app.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

DB_PATH = Path(__file__).parent.parent / "data" / "submissions.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_growth_tables() -> None:
    """
    Create growth_opportunities and site_locations tables if they don't exist.
    Seeds a handful of default site locations on the very first run.
    Safe to call on every page load.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS growth_opportunities (
                id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name          TEXT    NOT NULL,
                csm                  TEXT    NOT NULL,
                business_type        TEXT    NOT NULL,
                other_business_type  TEXT    DEFAULT '',
                headcount            INTEGER DEFAULT 0,
                hours_per_week       REAL    DEFAULT 0,
                site_location        TEXT    DEFAULT '',
                rate_status          TEXT    DEFAULT 'Not negotiated',
                negotiation_progress INTEGER DEFAULT 0,
                rate                 REAL    DEFAULT 0,
                is_closed            INTEGER DEFAULT 0,
                expected_close_date  TEXT    DEFAULT '',
                weekly_revenue       REAL    DEFAULT 0,
                annual_revenue       REAL    DEFAULT 0,
                in_year_revenue      REAL    DEFAULT 0,
                forecast_revenue     REAL    DEFAULT 0,
                created_at           TEXT    NOT NULL,
                updated_at           TEXT    NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS site_locations (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT    NOT NULL UNIQUE,
                created_at TEXT    NOT NULL
            )
        """)
        # Migrations: add new columns to existing databases
        existing_cols = [row[1] for row in conn.execute("PRAGMA table_info(growth_opportunities)")]
        if "expected_close_date" not in existing_cols:
            conn.execute(
                "ALTER TABLE growth_opportunities ADD COLUMN expected_close_date TEXT DEFAULT ''"
            )
        if "forecast_revenue" not in existing_cols:
            conn.execute(
                "ALTER TABLE growth_opportunities ADD COLUMN forecast_revenue REAL DEFAULT 0"
            )
        conn.commit()

        # Seed default locations if the table is empty
        count = conn.execute("SELECT COUNT(*) FROM site_locations").fetchone()[0]
        if count == 0:
            defaults = [
                "Remote", "New York, NY", "Miami, FL",
                "Mexico City", "Bogotá", "Buenos Aires",
                "São Paulo", "London",
            ]
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for loc in defaults:
                conn.execute(
                    "INSERT OR IGNORE INTO site_locations (name, created_at) VALUES (?, ?)",
                    (loc, now),
                )
            conn.commit()


# ─── Site Locations ───────────────────────────────────────────────────────────

def get_site_locations() -> list:
    """Return sorted list of site location names."""
    init_growth_tables()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT name FROM site_locations ORDER BY name"
        ).fetchall()
    return [r[0] for r in rows]


def add_site_location(name: str) -> None:
    """Add a new site location (silently ignores duplicates)."""
    init_growth_tables()
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO site_locations (name, created_at) VALUES (?, ?)",
            (name.strip(), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()


def delete_site_location(name: str) -> None:
    """Remove a site location by name."""
    with _connect() as conn:
        conn.execute("DELETE FROM site_locations WHERE name = ?", (name,))
        conn.commit()


# ─── Growth Opportunities ─────────────────────────────────────────────────────

def save_opportunity(data: dict) -> int:
    """
    INSERT or UPDATE a growth opportunity.

    If data contains a non-None 'id' key → UPDATE that row (edit existing).
    Otherwise → INSERT a new row (new opportunity).

    Returns the row id.
    """
    init_growth_tables()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    value_cols = [
        "client_name", "csm", "business_type", "other_business_type",
        "headcount", "hours_per_week", "site_location",
        "rate_status", "negotiation_progress", "rate", "is_closed",
        "expected_close_date",
        "weekly_revenue", "annual_revenue", "in_year_revenue", "forecast_revenue",
    ]

    opp_id = data.get("id")

    if opp_id:
        # UPDATE — overwrite all value columns, stamp updated_at
        set_clause = ", ".join(f"{c} = ?" for c in value_cols) + ", updated_at = ?"
        values = [data.get(c) for c in value_cols] + [now, opp_id]
        with _connect() as conn:
            conn.execute(
                f"UPDATE growth_opportunities SET {set_clause} WHERE id = ?",
                values,
            )
            conn.commit()
        return int(opp_id)
    else:
        # INSERT — new opportunity, stamp both created_at and updated_at
        all_cols = value_cols + ["created_at", "updated_at"]
        placeholders = ", ".join("?" for _ in all_cols)
        col_sql = ", ".join(all_cols)
        values = [data.get(c) for c in value_cols] + [now, now]
        with _connect() as conn:
            cursor = conn.execute(
                f"INSERT INTO growth_opportunities ({col_sql}) VALUES ({placeholders})",
                values,
            )
            conn.commit()
            return cursor.lastrowid


def get_all_opportunities() -> pd.DataFrame:
    """Return all growth opportunities, newest first."""
    init_growth_tables()
    with _connect() as conn:
        df = pd.read_sql_query(
            "SELECT * FROM growth_opportunities ORDER BY updated_at DESC",
            conn,
        )
    return df


def get_opportunities_for_csm(csm_name: str) -> pd.DataFrame:
    """Return opportunities for one CSM, newest first."""
    init_growth_tables()
    with _connect() as conn:
        df = pd.read_sql_query(
            "SELECT * FROM growth_opportunities WHERE csm = ? ORDER BY updated_at DESC",
            conn,
            params=(csm_name,),
        )
    return df


def delete_opportunity(opp_id: int) -> None:
    """Permanently delete one opportunity by id."""
    with _connect() as conn:
        conn.execute("DELETE FROM growth_opportunities WHERE id = ?", (opp_id,))
        conn.commit()
