"""
User accounts, login verification, and password hashing.

Passwords are SHA-256 hashed with a static salt.
Default credentials on first run: admin / Admin123! — change on first login.
"""

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

DB_PATH = Path(__file__).parent.parent / "data" / "submissions.db"

_SALT = "csm_tooling_v1_salt"


# ─── Internal DB helper ───────────────────────────────────────────────────────

def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


# ─── Password hashing ─────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """Return the SHA-256 hex digest of salt+password."""
    return hashlib.sha256((_SALT + password).encode()).hexdigest()


# ─── Table setup ──────────────────────────────────────────────────────────────

def init_users_table() -> None:
    """
    Create the users table if it doesn't exist and seed a default admin
    account on the very first run.

    Safe to call multiple times — uses IF NOT EXISTS.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                username      TEXT    NOT NULL UNIQUE,
                password_hash TEXT    NOT NULL,
                role          TEXT    NOT NULL CHECK(role IN ('Admin', 'CSM')),
                csm_name      TEXT    DEFAULT '',
                created_at    TEXT    NOT NULL
            )
        """)
        conn.commit()

        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, csm_name, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("admin", hash_password("Admin123!"), "Admin", "",
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            )
            conn.commit()


# ─── Auth operations ──────────────────────────────────────────────────────────

def verify_login(username: str, password: str) -> Optional[dict]:
    """
    Verify credentials. Returns a user dict on success, None on failure.

    The returned dict has keys: username, role, csm_name.
    Usernames are stored lowercase — comparison is case-insensitive.
    """
    init_users_table()
    with _connect() as conn:
        row = conn.execute(
            "SELECT username, role, csm_name FROM users "
            "WHERE username = ? AND password_hash = ?",
            (username.strip().lower(), hash_password(password)),
        ).fetchone()
    if row is None:
        return None
    return {"username": row[0], "role": row[1], "csm_name": row[2]}


def get_all_users() -> pd.DataFrame:
    """Return all users (no password hashes) for the Admin panel."""
    init_users_table()
    with _connect() as conn:
        df = pd.read_sql_query(
            "SELECT id, username, role, csm_name, created_at "
            "FROM users ORDER BY role, username",
            conn,
        )
    return df


def create_user(username: str, password: str, role: str, csm_name: str = "") -> None:
    """
    Insert a new user. Raises ValueError if the username already exists.

    username is stored lowercase.
    csm_name must match a csm_owner value in the admin mapping / sample data
    for CSM-role users to see their accounts on the dashboard.
    """
    init_users_table()
    with _connect() as conn:
        try:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, csm_name, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    username.strip().lower(),
                    hash_password(password),
                    role,
                    csm_name.strip(),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            raise ValueError(f"Username '{username}' already exists.")


def delete_user(username: str) -> None:
    """Delete a user by username."""
    with _connect() as conn:
        conn.execute("DELETE FROM users WHERE username = ?", (username,))
        conn.commit()


def change_password(username: str, new_password: str) -> None:
    """Replace a user's password hash."""
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE username = ?",
            (hash_password(new_password), username),
        )
        conn.commit()
