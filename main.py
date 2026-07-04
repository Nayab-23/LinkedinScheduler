"""
LinkedIn DM Scheduler — entry point.

Usage
-----
    python main.py

On startup:
  1. Loads .env before anything reads env vars.
  2. Validates required environment variables and fails fast if any are missing.
  3. Calls init_db() to create the scheduler/outreach tables if they don't exist.
  4. Starts an APScheduler AsyncIOScheduler that fires dispatch_due_messages()
     every 60 seconds and poll_linkedin_inbox() every 8 minutes
     (and runs both once immediately at launch).
  5. Runs until SIGINT (Ctrl-C) or SIGTERM, then shuts down cleanly.
"""

# load_dotenv() MUST run before any os.environ reads, so it is the
# very first statement after stdlib imports.
import asyncio
import json
import logging
import os
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

from openai import AsyncOpenAI

from env_loader import load_env

load_env()  # populate os.environ from .env before anything else

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # noqa: E402

from linkedin import SessionExpiredError, poll_inbox, send_dm  # noqa: E402
from db import (  # noqa: E402
    get_conversation,
    get_conversations_needing_draft,
    get_due_messages,
    init_db,
    mark_status,
    save_draft,
    upsert_conversation,
)

# ---------------------------------------------------------------------------
# Logging — timestamps on every line via %(asctime)s
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("scheduler")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Seconds between each poll for due messages.
POLL_INTERVAL: int = 60
INBOX_POLL_INTERVAL_MINUTES: int = 8
DEFAULT_OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
DEFAULT_PERSONALITY_PATH = Path(os.environ.get("PERSONALITY_MD_PATH", "/home/pi/personality.md"))

_REQUIRED_ENV_VARS = ("LINKEDIN_EMAIL", "LINKEDIN_PASSWORD", "COOKIES_PATH", "DB_PATH")


def _validate_env() -> None:
    """Raise EnvironmentError listing every missing variable so the operator
    can fix them all in one go rather than discovering them one by one."""
    missing = [v for v in _REQUIRED_ENV_VARS if not os.environ.get(v)]
    if missing:
        raise EnvironmentError(
            "Missing required environment variable(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in the values."
        )


# ---------------------------------------------------------------------------
# Scheduler job
# ---------------------------------------------------------------------------

async def dispatch_due_messages() -> None:
    """
    Poll the queue and deliver every message whose send_at has passed.

    Logged events
    -------------
    INFO     — poll result (how many messages are due)
    INFO     — each message attempt and its outcome
    ERROR    — per-message send failure (message marked 'failed'; batch continues)
    CRITICAL — session expired (batch aborted; operator must run save_session())
    """
    logger.info("Polling for due messages…")
    due = get_due_messages()

    if not due:
        logger.info("No messages due — nothing to send.")
        return

    logger.info("%d message(s) due.", len(due))

    for row in due:
        msg_id: int       = row["id"]
        recipient: str    = row["recipient_url"]
        message: str      = row["message"]
        send_at: str      = row["send_at"]

        logger.info(
            "[id=%d] Sending to '%s' (scheduled %s)…", msg_id, recipient, send_at
        )
        try:
            await send_dm(recipient, message)
            mark_status(msg_id, "sent")
            logger.info("[id=%d] Sent successfully.", msg_id)

        except SessionExpiredError as exc:
            # All remaining messages would fail for the same reason — abort.
            mark_status(msg_id, "failed")
            logger.critical(
                "[id=%d] Session expired — batch aborted. "
                "Run save_session() to refresh cookies. Detail: %s",
                msg_id,
                exc,
            )
            break

        except Exception as exc:  # noqa: BLE001
            # Per-message failure (wrong selector, not a 1st-degree connection, etc.)
            mark_status(msg_id, "failed")
            logger.error(
                "[id=%d] Failed to send to '%s': %s",
                msg_id,
                recipient,
                exc,
            )


async def generate_draft(conversation_id: str) -> None:
    """
    Generate and persist an AI draft reply for a LinkedIn conversation.
    """
    logger.info("Generating draft for conversation '%s'…", conversation_id)

    conversation = get_conversation(conversation_id)
    if conversation is None:
        raise ValueError(f"Conversation '{conversation_id}' was not found.")

    thread_json_raw = conversation["thread_json"] or "[]"
    try:
        thread_data = json.loads(thread_json_raw)
        thread_json_formatted = json.dumps(thread_data, indent=2, ensure_ascii=False)
    except json.JSONDecodeError:
        logger.warning(
            "Conversation '%s' has invalid thread_json; sending raw string to OpenAI.",
            conversation_id,
        )
        thread_json_formatted = thread_json_raw

    personality_md_content = ""
    try:
        personality_md_content = DEFAULT_PERSONALITY_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.warning(
            "Personality file not found at '%s'; proceeding with empty personality context.",
            DEFAULT_PERSONALITY_PATH,
        )

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY is not set.")

    system_prompt = (
        "You are drafting a LinkedIn reply on behalf of Nayab. "
        "Here is his personality and background for context — use it to make the reply "
        "sound natural and like him, but keep replies concise and human. "
        "Do not mention you are an AI. Here is his profile: "
        f"{personality_md_content}"
    )
    user_prompt = (
        "Here is the full LinkedIn conversation thread:\n"
        f"{thread_json_formatted}\n\n"
        "Draft a short, natural reply to the most recent message. "
        "Be conversational. Do not use filler phrases like 'Great question!' or "
        "'Absolutely!'. Match the tone of the conversation."
    )

    client = AsyncOpenAI(api_key=api_key)
    response = await client.chat.completions.create(
        model=DEFAULT_OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    draft_text = (response.choices[0].message.content or "").strip()
    if not draft_text:
        raise RuntimeError(f"OpenAI returned an empty draft for conversation '{conversation_id}'.")

    generated_at = datetime.now(timezone.utc).isoformat()
    draft_id = save_draft(
        conversation_id=conversation_id,
        draft_text=draft_text,
        generated_at=generated_at,
        tone="professional",
    )
    logger.info(
        "Saved draft %d for conversation '%s' using model '%s'.",
        draft_id,
        conversation_id,
        DEFAULT_OPENAI_MODEL,
    )


async def poll_linkedin_inbox() -> None:
    """
    Scrape visible LinkedIn inbox threads, persist any new/changed
    conversations, and trigger draft generation for rows flagged as
    needs_draft = 1.
    """
    logger.info("Polling LinkedIn inbox for new conversations…")

    try:
        threads = await poll_inbox()
    except SessionExpiredError as exc:
        logger.critical(
            "LinkedIn inbox polling aborted because the saved session expired. "
            "Run save_session() to refresh cookies. Detail: %s",
            exc,
        )
        return
    except Exception as exc:  # noqa: BLE001
        logger.error("LinkedIn inbox poll failed: %s", exc)
        return

    updated_count = 0
    for thread in threads:
        conversation_id = thread["conversation_id"]
        changed = upsert_conversation(
            conversation_id=conversation_id,
            contact_name=thread.get("contact_name"),
            contact_profile_url=thread.get("contact_profile_url"),
            last_message_text=thread.get("last_message_text"),
            last_message_time=thread.get("last_message_time"),
            thread_json=json.dumps(thread.get("thread", [])),
        )
        if changed:
            updated_count += 1

    logger.info(
        "LinkedIn inbox poll complete: %d thread(s) scraped, %d flagged for draft generation.",
        len(threads),
        updated_count,
    )

    for conversation_id in get_conversations_needing_draft():
        try:
            await generate_draft(conversation_id)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Draft generation failed for conversation '%s': %s",
                conversation_id,
                exc,
            )


# ---------------------------------------------------------------------------
# Scheduler setup
# ---------------------------------------------------------------------------

def _build_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        dispatch_due_messages,
        trigger="interval",
        seconds=POLL_INTERVAL,
        id="dispatch_due_messages",
        name="Dispatch due LinkedIn DMs",
        max_instances=1,       # never run two dispatches in parallel
        coalesce=True,         # skip accumulated missed fires, run once
        misfire_grace_time=30,
    )
    scheduler.add_job(
        poll_linkedin_inbox,
        trigger="interval",
        minutes=INBOX_POLL_INTERVAL_MINUTES,
        id="poll_linkedin_inbox",
        name="Poll LinkedIn inbox",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
    )
    return scheduler


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    # ── 1. Validate env ───────────────────────────────────────────────────
    _validate_env()

    db_path    = os.environ["DB_PATH"]
    email_hint = os.environ["LINKEDIN_EMAIL"]

    # ── 2. Initialise database ────────────────────────────────────────────
    logger.info("Initialising database at '%s'.", db_path)
    init_db()
    logger.info("Database ready.")

    # ── 3. Start scheduler ────────────────────────────────────────────────
    scheduler = _build_scheduler()
    scheduler.start()
    logger.info(
        "Scheduler started (account: %s, message poll: %ds, inbox poll: %dmin). "
        "Press Ctrl-C to stop.",
        email_hint,
        POLL_INTERVAL,
        INBOX_POLL_INTERVAL_MINUTES,
    )

    # ── 4. Immediate first runs so we don't wait a full interval ──────────
    await dispatch_due_messages()
    await poll_linkedin_inbox()

    # ── 5. Block until SIGINT / SIGTERM ───────────────────────────────────
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_stop() -> None:
        logger.info("Shutdown signal received.")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _request_stop)

    await stop_event.wait()

    # ── 6. Graceful shutdown ──────────────────────────────────────────────
    scheduler.shutdown(wait=False)
    logger.info("Scheduler stopped. Goodbye.")


if __name__ == "__main__":
    asyncio.run(main())
