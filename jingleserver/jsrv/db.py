"""SQLite persistence for jingleserver: users (signed in with Discord), sessions, and agent devices.

Uses stdlib sqlite3 directly (no ORM) since the schema is small and both the
FastAPI app and the CLI need to open the same file independently, including
while the service is stopped.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discord_id TEXT UNIQUE NOT NULL,
    username TEXT NOT NULL,
    display_name TEXT NOT NULL,
    avatar TEXT,
    role TEXT NOT NULL CHECK(role IN ('admin', 'poet', 'viewer')),
    created_at INTEGER NOT NULL,
    last_login_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT UNIQUE NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER
);
"""


def init_db(db_path: Path | None = None) -> None:
    config.ensure_dirs()
    with _connect(db_path) as conn:
        _drop_password_users(conn)
        conn.executescript(_SCHEMA)


def _drop_password_users(conn: sqlite3.Connection) -> None:
    """Accounts from before Discord sign-in (username + password) can't sign in any more, so
    the old users table is dropped (signing them out) and recreated in the new shape."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
    if "password_hash" in columns:
        conn.execute("DELETE FROM sessions")
        conn.execute("DROP TABLE users")


@contextmanager
def _connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path or config.DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# --- users -----------------------------------------------------------------

def upsert_discord_user(
    discord_id: str, username: str, display_name: str, avatar: str | None, role: str
) -> sqlite3.Row:
    """Create the user on first sign-in; afterwards refresh their name, avatar, and role from Discord."""
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT INTO users (discord_id, username, display_name, avatar, role, created_at, last_login_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(discord_id) DO UPDATE SET username = excluded.username, "
            "display_name = excluded.display_name, avatar = excluded.avatar, role = excluded.role, "
            "last_login_at = excluded.last_login_at",
            (discord_id, username, display_name, avatar, role, now, now),
        )
        return conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone()


def demote_other_admins(admin_discord_id: str) -> int:
    """Keep to a single admin: anyone stored as admin who isn't the configured account (e.g.
    after the setting changed) becomes a viewer, including in sessions that are still open."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE users SET role = 'viewer' WHERE role = 'admin' AND discord_id != ?", (admin_discord_id,)
        )
        return cur.rowcount


def get_user_by_id(user_id: int) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users() -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM users ORDER BY username").fetchall()


def delete_user(name_or_discord_id: str) -> bool:
    """By Discord username or Discord ID. Their sessions go with them (ON DELETE CASCADE)."""
    with _connect() as conn:
        cur = conn.execute(
            "DELETE FROM users WHERE username = ? OR discord_id = ?", (name_or_discord_id, name_or_discord_id)
        )
        return cur.rowcount > 0


# --- sessions ----------------------------------------------------------------

def create_session(session_id: str, user_id: int, ttl_hours: int) -> None:
    now = int(time.time())
    with _connect() as conn:
        conn.execute(
            "INSERT INTO sessions (id, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (session_id, user_id, now, now + ttl_hours * 3600),
        )


def get_session_user(session_id: str) -> sqlite3.Row | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id "
            "WHERE sessions.id = ? AND sessions.expires_at > ?",
            (session_id, int(time.time())),
        ).fetchone()
        return row


def delete_session(session_id: str) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


def delete_sessions_for_user(user_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# --- devices -----------------------------------------------------------------

def create_device(label: str, token_hash: str) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO devices (label, token_hash, created_at) VALUES (?, ?, ?)",
            (label, token_hash, int(time.time())),
        )


def get_device_by_token_hash(token_hash: str) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM devices WHERE token_hash = ?", (token_hash,)).fetchone()


def touch_device(device_id: int) -> None:
    with _connect() as conn:
        conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (int(time.time()), device_id))


def list_devices() -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute("SELECT * FROM devices ORDER BY label").fetchall()


def delete_device(label: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("DELETE FROM devices WHERE label = ?", (label,))
        return cur.rowcount > 0
