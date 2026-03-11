"""
LinkedIn DM Scheduler — entry point.

Usage
-----
    python main.py

On startup:
  1. Loads .env via python-dotenv (must happen before anything reads env vars).
  2. Validates required environment variables and fails fast if any are missing.
  3. Calls init_db() to create the scheduled_messages table if it doesn't exist.
  4. Starts an APScheduler AsyncIOScheduler that fires dispatch_due_messages()
     every 60 seconds (and once immediately at launch).
  5. Runs until SIGINT (Ctrl-C) or SIGTERM, then shuts down cleanly.
"""

# load_dotenv() MUST run before any os.environ reads, so it is the
# very first statement after stdlib imports.
import asyncio
import logging
import os
import signal
import sys

from dotenv import load_dotenv

load_dotenv()  # populate os.environ from .env before anything else

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # noqa: E402

from linkedin import SessionExpiredError, send_dm  # noqa: E402
from queue import get_due_messages, init_db, mark_status  # noqa: E402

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
        "Scheduler started (account: %s, poll interval: %ds). "
        "Press Ctrl-C to stop.",
        email_hint,
        POLL_INTERVAL,
    )

    # ── 4. Immediate first dispatch so we don't wait a full interval ──────
    await dispatch_due_messages()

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
