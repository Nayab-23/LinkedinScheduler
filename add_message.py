"""
CLI helper — add a scheduled LinkedIn DM to the queue.

Usage
-----
    python add_message.py \\
        --recipient "https://www.linkedin.com/in/johndoe/" \\
        --message   "Hey, great to connect!" \\
        --send_at   "2024-03-15 09:30:00"

The --send_at value is interpreted as UTC.
Supported formats:
    YYYY-MM-DD HH:MM:SS   (e.g. "2024-03-15 09:30:00")
    YYYY-MM-DD HH:MM      (e.g. "2024-03-15 09:30")
    YYYY-MM-DDTHH:MM:SS   (e.g. "2024-03-15T09:30:00")
    YYYY-MM-DDTHH:MM      (e.g. "2024-03-15T09:30")
"""

import argparse
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()  # must run before queue._db_path() reads DB_PATH from env

from queue import add_message, init_db  # noqa: E402

# ---------------------------------------------------------------------------
# Datetime parsing
# ---------------------------------------------------------------------------

_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
)


def _parse_send_at(value: str) -> datetime:
    """
    Try each supported format in order.  Returns a UTC-aware datetime.
    Raises argparse.ArgumentTypeError with a helpful message on failure.
    """
    for fmt in _DATETIME_FORMATS:
        try:
            naive = datetime.strptime(value.strip(), fmt)
            return naive.replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    formats_hint = "\n    ".join(_DATETIME_FORMATS)
    raise argparse.ArgumentTypeError(
        f"Cannot parse '{value}' as a datetime.\n"
        f"  Accepted formats (all interpreted as UTC):\n    {formats_hint}"
    )


# ---------------------------------------------------------------------------
# URL validation
# ---------------------------------------------------------------------------

_LINKEDIN_PROFILE_PREFIX = "https://www.linkedin.com/in/"


def _validate_recipient(url: str) -> str:
    """Return the stripped URL or raise ArgumentTypeError."""
    url = url.strip()
    if not url.startswith(_LINKEDIN_PROFILE_PREFIX):
        raise argparse.ArgumentTypeError(
            f"'{url}' does not look like a LinkedIn profile URL.\n"
            f"  Expected format: {_LINKEDIN_PROFILE_PREFIX}<username>/"
        )
    # Ensure there is something after the prefix (not just a bare /in/)
    slug = url[len(_LINKEDIN_PROFILE_PREFIX):].strip("/")
    if not slug:
        raise argparse.ArgumentTypeError(
            "The LinkedIn URL is missing a profile slug.\n"
            f"  Expected format: {_LINKEDIN_PROFILE_PREFIX}<username>/"
        )
    return url


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="add_message",
        description="Schedule a LinkedIn DM to be sent at a specific time (UTC).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  python add_message.py \\\n'
            '      --recipient "https://www.linkedin.com/in/johndoe/" \\\n'
            '      --message   "Hey, great to connect!" \\\n'
            '      --send_at   "2024-03-15 09:30:00"\n'
        ),
    )
    parser.add_argument(
        "--recipient",
        required=True,
        metavar="URL",
        type=_validate_recipient,
        help="Full LinkedIn profile URL of the recipient "
             "(e.g. https://www.linkedin.com/in/johndoe/).",
    )
    parser.add_argument(
        "--message",
        required=True,
        metavar="TEXT",
        help="Text body of the DM.",
    )
    parser.add_argument(
        "--send_at",
        required=True,
        metavar="DATETIME",
        type=_parse_send_at,
        help='UTC datetime to send the message, e.g. "2024-03-15 09:30:00".',
    )
    return parser


# ---------------------------------------------------------------------------
# Semantic validation (post-parse)
# ---------------------------------------------------------------------------

def _validate_message(text: str) -> str:
    """Strip and reject blank messages."""
    text = text.strip()
    if not text:
        print("Error: --message cannot be empty or whitespace only.", file=sys.stderr)
        sys.exit(1)
    return text


def _validate_future(send_at: datetime) -> None:
    """Reject datetimes that are already in the past."""
    now = datetime.now(timezone.utc)
    if send_at <= now:
        delta = now - send_at
        print(
            f"Error: --send_at '{send_at.strftime('%Y-%m-%d %H:%M:%S')} UTC' "
            f"is {_format_delta(delta)} in the past.\n"
            "  The scheduler only delivers future-dated messages. "
            "Please provide a future datetime.",
            file=sys.stderr,
        )
        sys.exit(1)


def _format_delta(delta) -> str:
    """Human-readable representation of a timedelta, e.g. '5 minutes 3 seconds'."""
    total = int(delta.total_seconds())
    days, remainder = divmod(total, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if seconds or not parts:
        parts.append(f"{seconds} second{'s' if seconds != 1 else ''}")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    # Post-parse semantic validation.
    message  = _validate_message(args.message)
    send_at  = args.send_at        # already a UTC-aware datetime from _parse_send_at
    recipient = args.recipient     # already validated by _validate_recipient

    _validate_future(send_at)

    # Ensure the database and table exist before inserting.
    try:
        init_db()
    except Exception as exc:
        print(f"Error: could not initialise database — {exc}", file=sys.stderr)
        sys.exit(1)

    # Insert the row.
    try:
        row_id = add_message(recipient, message, send_at)
    except Exception as exc:
        print(f"Error: failed to add message to queue — {exc}", file=sys.stderr)
        sys.exit(1)

    # Confirmation.
    send_at_str = send_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    now         = datetime.now(timezone.utc)
    time_until  = _format_delta(send_at - now)

    print(
        f"\n  Message queued successfully!\n"
        f"\n"
        f"  ID         : {row_id}\n"
        f"  Recipient  : {recipient}\n"
        f"  Send at    : {send_at_str}  (in {time_until})\n"
        f"  Message    : {message[:80]}{'…' if len(message) > 80 else ''}\n"
    )


if __name__ == "__main__":
    main()
