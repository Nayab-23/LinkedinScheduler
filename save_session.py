"""
One-time session setup script.

Opens a visible browser window, logs into LinkedIn using the credentials
in your .env file, and saves the session cookies to COOKIES_PATH.

Run this once before starting the scheduler, and again whenever main.py
logs a CRITICAL "Session expired" message.

Usage
-----
    python save_session.py
"""

import asyncio
import logging
import sys

from dotenv import load_dotenv

load_dotenv()  # must run before linkedin reads LINKEDIN_EMAIL / LINKEDIN_PASSWORD

from linkedin import save_session  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)

if __name__ == "__main__":
    try:
        asyncio.run(save_session())
        print("\nSession saved. You can now run main.py.")
    except RuntimeError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        sys.exit(1)
