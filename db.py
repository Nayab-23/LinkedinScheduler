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

outreach_targets
  id              INTEGER PRIMARY KEY AUTOINCREMENT
  company         TEXT    NOT NULL
  profile_url     TEXT    NOT NULL UNIQUE
  name            TEXT
  headline        TEXT
  location        TEXT
  search_query    TEXT
  invite_message  TEXT    NOT NULL
  status          TEXT    NOT NULL  -- 'pending'|'approved'|'rejected'|'sent'|'failed'|'skipped'
  created_at      TEXT    NOT NULL
  updated_at      TEXT    NOT NULL
  last_error      TEXT

The database path is read from the DB_PATH environment variable at call time
(default: "scheduler.db"), so python-dotenv must be loaded before these
functions are called.
"""

from __future__ import annotations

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


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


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
    Create the scheduler and outreach tables if they do not exist.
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id                  TEXT PRIMARY KEY,
                contact_name        TEXT,
                contact_profile_url TEXT,
                last_message_text   TEXT,
                last_message_time   TEXT,
                thread_json         TEXT,
                handled             INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        if "needs_draft" not in _table_columns(conn, "conversations"):
            conn.execute(
                """
                ALTER TABLE conversations
                ADD COLUMN needs_draft INTEGER NOT NULL DEFAULT 0
                """
            )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_conversations_needs_draft
            ON conversations (needs_draft, handled)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drafts (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT    NOT NULL,
                draft_text      TEXT    NOT NULL,
                generated_at    TEXT    NOT NULL,
                tone            TEXT    NOT NULL DEFAULT 'professional',
                FOREIGN KEY (conversation_id) REFERENCES conversations(id)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_drafts_conversation_id
            ON drafts (conversation_id)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS outreach_targets (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                company         TEXT    NOT NULL,
                profile_url     TEXT    NOT NULL UNIQUE,
                name            TEXT,
                headline        TEXT,
                location        TEXT,
                search_query    TEXT,
                invite_message  TEXT    NOT NULL,
                status          TEXT    NOT NULL DEFAULT 'pending',
                created_at      TEXT    NOT NULL,
                updated_at      TEXT    NOT NULL,
                last_error      TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_outreach_targets_status
            ON outreach_targets (status, company, id)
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


def upsert_conversation(
    *,
    conversation_id: str,
    contact_name: str | None,
    contact_profile_url: str | None,
    last_message_text: str | None,
    last_message_time: str | None,
    thread_json: str,
) -> bool:
    """
    Insert a new conversation or flag an existing one for draft generation
    when the latest message preview changes.

    Returns
    -------
    True if needs_draft was set to 1 for this conversation, else False.
    """
    normalized_last_message = (last_message_text or "").strip()

    with _connect() as conn:
        existing = conn.execute(
            """
            SELECT id, last_message_text
            FROM conversations
            WHERE id = ?
            """,
            (conversation_id,),
        ).fetchone()

        if existing is None:
            conn.execute(
                """
                INSERT INTO conversations (
                    id,
                    contact_name,
                    contact_profile_url,
                    last_message_text,
                    last_message_time,
                    thread_json,
                    handled,
                    needs_draft
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, 1)
                """,
                (
                    conversation_id,
                    contact_name,
                    contact_profile_url,
                    last_message_text,
                    last_message_time,
                    thread_json,
                ),
            )
            return True

        previous_last_message = (existing["last_message_text"] or "").strip()
        if previous_last_message == normalized_last_message:
            return False

        conn.execute(
            """
            UPDATE conversations
            SET contact_name = ?,
                contact_profile_url = ?,
                last_message_text = ?,
                last_message_time = ?,
                thread_json = ?,
                handled = 0,
                needs_draft = 1
            WHERE id = ?
            """,
            (
                contact_name,
                contact_profile_url,
                last_message_text,
                last_message_time,
                thread_json,
                conversation_id,
            ),
        )
        return True


def get_conversations_needing_draft() -> list[str]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id
            FROM conversations
            WHERE needs_draft = 1
            ORDER BY COALESCE(last_message_time, '') DESC, id ASC
            """
        ).fetchall()
    return [str(row["id"]) for row in rows]


def clear_needs_draft(conversation_id: str) -> None:
    with _connect() as conn:
        conn.execute(
            """
            UPDATE conversations
            SET needs_draft = 0
            WHERE id = ?
            """,
            (conversation_id,),
        )


def get_conversation(conversation_id: str) -> sqlite3.Row | None:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM conversations
            WHERE id = ?
            """,
            (conversation_id,),
        ).fetchone()
    return row


def save_draft(
    *,
    conversation_id: str,
    draft_text: str,
    generated_at: str,
    tone: str = "professional",
) -> int:
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO drafts (
                conversation_id,
                draft_text,
                generated_at,
                tone
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                conversation_id,
                draft_text,
                generated_at,
                tone,
            ),
        )
        conn.execute(
            """
            UPDATE conversations
            SET needs_draft = 0
            WHERE id = ?
            """,
            (conversation_id,),
        )
        return cursor.lastrowid  # type: ignore[return-value]


def upsert_outreach_target(
    *,
    company: str,
    profile_url: str,
    name: str | None,
    headline: str | None,
    location: str | None,
    search_query: str,
    invite_message: str,
) -> bool:
    """
    Insert a prospect into the outreach queue.

    Returns True when a new row was inserted. Existing profile URLs are left
    untouched so a previously sent/failed/skipped prospect is not reset.
    """
    now = _now_utc()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO outreach_targets (
                company,
                profile_url,
                name,
                headline,
                location,
                search_query,
                invite_message,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                company,
                profile_url,
                name,
                headline,
                location,
                search_query,
                invite_message,
                now,
                now,
            ),
        )
        return cursor.rowcount == 1


def get_outreach_targets_by_status(status: str, limit: int) -> list[sqlite3.Row]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM outreach_targets
            WHERE status = ?
            ORDER BY company ASC, id ASC
            LIMIT ?
            """,
            (status, limit),
        ).fetchall()
    return rows


def list_outreach_targets() -> list[sqlite3.Row]:
    """Return every outreach target, newest first, for the dashboard review queue."""
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT *
            FROM outreach_targets
            ORDER BY id DESC
            """
        ).fetchall()
    return rows


def mark_outreach_status(target_id: int, status: str, last_error: str | None = None) -> None:
    allowed = {"pending", "approved", "rejected", "sent", "failed", "skipped"}
    if status not in allowed:
        raise ValueError(f"status must be one of {allowed!r}, got {status!r}.")

    with _connect() as conn:
        conn.execute(
            """
            UPDATE outreach_targets
            SET status = ?,
                last_error = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (status, last_error, _now_utc(), target_id),
        )


def outreach_counts_by_status() -> dict[str, int]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM outreach_targets
            GROUP BY status
            ORDER BY status ASC
            """
        ).fetchall()
    return {str(row["status"]): int(row["count"]) for row in rows}
