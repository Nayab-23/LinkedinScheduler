"""
SQLite-backed message queue for the LinkedIn DM scheduler.

Schema
------
scheduled_messages
  id            INTEGER PRIMARY KEY AUTOINCREMENT
  recipient_url TEXT    NOT NULL  -- LinkedIn profile URL of the recipient
  message       TEXT    NOT NULL  -- body of the DM
  send_at       TEXT    NOT NULL  -- ISO-8601 datetime string (UTC) for delivery
  status        TEXT    NOT NULL  -- 'pending' | 'sent' | 'failed'
  created_at    TEXT    NOT NULL  -- ISO-8601 datetime string (UTC) of insertion

The database path is read from the DB_PATH environment variable at call time
(default: "scheduler.db"), so python-dotenv must be loaded before these
functions are called.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Generator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _db_path() -> str:
    """Return the database path from the environment (evaluated lazily per call)."""
    return os.environ.get("DB_PATH", "scheduler.db")


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connect() -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def init_db() -> None:
    """
    Create the scheduled_messages table (and its index) if they do not exist.
    Safe to call multiple times — uses CREATE IF NOT EXISTS.
    """
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_messages (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_url TEXT    NOT NULL,
                message       TEXT    NOT NULL,
                send_at       TEXT    NOT NULL,
                status        TEXT    NOT NULL DEFAULT 'pending',
                created_at    TEXT    NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_status_send_at
            ON scheduled_messages (status, send_at)
            """
        )


def add_message(recipient_url: str, message: str, send_at: datetime) -> int:
    """
    Insert a new scheduled DM into the queue with status 'pending'.

    Parameters
    ----------
    recipient_url:
        Full LinkedIn profile URL of the intended recipient,
        e.g. "https://www.linkedin.com/in/johndoe/".
    message:
        Text body of the DM.
    send_at:
        Timezone-aware datetime (UTC) at which the message should be sent.
        A naive datetime is rejected to prevent silent timezone bugs.

    Returns
    -------
    The integer rowid of the newly created record.
    """
    if send_at.tzinfo is None:
        raise ValueError("send_at must be a timezone-aware datetime (UTC).")

    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO scheduled_messages
                (recipient_url, message, send_at, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (recipient_url, message, send_at.isoformat(), _now_utc()),
        )
        return cursor.lastrowid  # type: ignore[return-value]


def get_due_messages() -> list[sqlite3.Row]:
    """
    Return all rows where status = 'pending' and send_at <= now (UTC).

    Results are ordered oldest send_at first, so messages are delivered
    in the order they were originally scheduled.
    """
    now = _now_utc()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM scheduled_messages
            WHERE  status = 'pending'
            AND    send_at <= ?
            ORDER  BY send_at ASC
            """,
            (now,),
        ).fetchall()
    return rows


def mark_status(message_id: int, status: str) -> None:
    """
    Update the status column of a single row.

    Parameters
    ----------
    message_id: primary-key id of the row to update.
    status:     one of 'pending', 'sent', or 'failed'.

    Raises
    ------
    ValueError  if status is not one of the three allowed values.
    """
    allowed = {"pending", "sent", "failed"}
    if status not in allowed:
        raise ValueError(f"status must be one of {allowed!r}, got {status!r}.")

    with _connect() as conn:
        conn.execute(
            "UPDATE scheduled_messages SET status = ? WHERE id = ?",
            (status, message_id),
        )
