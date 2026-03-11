"""
LinkedIn browser automation via Playwright async API.

Public surface
--------------
save_session()             -- visible browser login; writes cookies to disk
send_dm(recipient, msg)    -- headless browser; loads cookies; sends a DM

Both functions are self-contained: they open their own browser, do their
work, and close it.  Credentials and paths are read from environment
variables (loaded by python-dotenv before these are called).

Environment variables
---------------------
LINKEDIN_EMAIL    -- account email
LINKEDIN_PASSWORD -- account password
COOKIES_PATH      -- path to the JSON cookie file (default: cookies.json)
"""

import asyncio
import json
import logging
import os
import random
from pathlib import Path

from playwright.async_api import Page, async_playwright

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LOGIN_URL = "https://www.linkedin.com/login"
_FEED_URL = "https://www.linkedin.com/feed/"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# CSS selectors — update these if LinkedIn changes its markup.
_SEL_EMAIL    = 'input[name="session_key"]'
_SEL_PASSWORD = 'input[name="session_password"]'
_SEL_SUBMIT   = 'button[type="submit"]'
_SEL_NAV      = "#global-nav"                    # present only when authenticated
_SEL_MSG_BTN  = 'button.message-anywhere-button' # "Message" CTA on a profile page
_SEL_MSG_INPUT = 'div.msg-form__contenteditable'
_SEL_MSG_SEND  = 'button.msg-form__send-button'

# Typing simulation: random delay in seconds between each character.
_TYPE_DELAY_MIN = 0.05   # 50 ms
_TYPE_DELAY_MAX = 0.15   # 150 ms


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class SessionExpiredError(Exception):
    """
    Raised when the saved cookies are missing, unreadable, or no longer
    accepted by LinkedIn.  The caller should log this and skip further
    sends until save_session() has been run again.
    """


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _cookies_path() -> Path:
    return Path(os.environ.get("COOKIES_PATH", "cookies.json"))


def _load_cookies_from_disk() -> list[dict]:
    """
    Read the cookie file and return its contents.

    Raises
    ------
    SessionExpiredError  if the file is missing or cannot be parsed.
    """
    path = _cookies_path()
    if not path.exists():
        raise SessionExpiredError(
            f"Cookie file not found at '{path}'. "
            "Run save_session() once to create it."
        )
    try:
        return json.loads(path.read_text())
    except Exception as exc:
        raise SessionExpiredError(
            f"Could not parse cookie file '{path}': {exc}"
        ) from exc


async def _assert_logged_in(page: Page) -> None:
    """
    Navigate to the LinkedIn feed and confirm the session is authenticated.

    Raises
    ------
    SessionExpiredError  if the page redirects to login or the nav bar is absent.
    """
    await page.goto(_FEED_URL, wait_until="domcontentloaded", timeout=30_000)

    # LinkedIn redirects unauthenticated users to /login or /checkpoint.
    if "/login" in page.url or "/checkpoint" in page.url:
        raise SessionExpiredError(
            "LinkedIn redirected to the login page — session has expired. "
            "Run save_session() to refresh cookies."
        )

    try:
        await page.wait_for_selector(_SEL_NAV, timeout=8_000)
    except Exception as exc:
        raise SessionExpiredError(
            "LinkedIn navigation bar not found — session may be expired. "
            "Run save_session() to refresh cookies."
        ) from exc


async def _type_humanlike(page: Page, text: str) -> None:
    """Type *text* character by character with random 50–150 ms inter-key delays."""
    for char in text:
        await page.keyboard.type(char)
        await asyncio.sleep(random.uniform(_TYPE_DELAY_MIN, _TYPE_DELAY_MAX))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def save_session() -> None:
    """
    Open a **visible** browser window, log into LinkedIn with the credentials
    stored in LINKEDIN_EMAIL / LINKEDIN_PASSWORD, and write the resulting
    session cookies to COOKIES_PATH.

    Call this once manually (or whenever the scheduler reports a
    SessionExpiredError) before running main.py.

    Raises
    ------
    RuntimeError  if login fails (e.g. wrong password, CAPTCHA, 2FA prompt).
                  A screenshot is saved to login_failed.png to aid debugging.
    """
    email    = os.environ["LINKEDIN_EMAIL"]
    password = os.environ["LINKEDIN_PASSWORD"]
    path     = _cookies_path()

    logger.info("Starting visible browser for session capture.")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=_USER_AGENT,
        )
        page = await context.new_page()

        logger.info("Navigating to %s", _LOGIN_URL)
        await page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)

        await page.fill(_SEL_EMAIL, email)
        await page.fill(_SEL_PASSWORD, password)
        await page.click(_SEL_SUBMIT)

        try:
            # Wait for the nav bar — confirms a successful login.
            await page.wait_for_selector(_SEL_NAV, timeout=30_000)
        except Exception as exc:
            screenshot = "login_failed.png"
            await page.screenshot(path=screenshot)
            await browser.close()
            raise RuntimeError(
                "LinkedIn login failed. Possible causes: wrong credentials, "
                "CAPTCHA challenge, or 2FA prompt. "
                f"Screenshot saved to '{screenshot}' for inspection."
            ) from exc

        cookies = await context.cookies()
        path.write_text(json.dumps(cookies, indent=2))
        logger.info(
            "Session saved: %d cookies written to '%s'.", len(cookies), path
        )
        await browser.close()


async def send_dm(recipient_url: str, message: str) -> None:
    """
    Load saved cookies into a **headless** browser, navigate to
    *recipient_url*, click the Message button, type *message* with
    realistic per-character delays, click Send, then close the browser.

    Parameters
    ----------
    recipient_url:
        Full LinkedIn profile URL of the recipient,
        e.g. ``"https://www.linkedin.com/in/johndoe/"``.
    message:
        Text body of the DM.

    Raises
    ------
    SessionExpiredError
        Cookies file is missing, unreadable, or the session is no longer valid.
        The scheduler should stop the current batch and alert the operator.
    RuntimeError
        The Message button was not found (recipient may not be a 1st-degree
        connection) or the send action failed.
    """
    cookies = _load_cookies_from_disk()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=_USER_AGENT,
        )
        await context.add_cookies(cookies)
        page = await context.new_page()

        try:
            # ── 1. Verify the session is still valid ──────────────────────
            await _assert_logged_in(page)

            # ── 2. Navigate to the recipient's profile ────────────────────
            logger.info("Navigating to profile: %s", recipient_url)
            await page.goto(
                recipient_url, wait_until="domcontentloaded", timeout=30_000
            )

            # ── 3. Click the Message button ───────────────────────────────
            try:
                msg_btn = page.locator(_SEL_MSG_BTN).first
                await msg_btn.wait_for(state="visible", timeout=10_000)
                await msg_btn.click()
            except Exception as exc:
                raise RuntimeError(
                    f"Message button not found on '{recipient_url}'. "
                    "The recipient might not be a 1st-degree connection, "
                    "or the selector needs updating."
                ) from exc

            # ── 4. Type the message with human-like delays ─────────────────
            try:
                msg_input = page.locator(_SEL_MSG_INPUT)
                await msg_input.wait_for(state="visible", timeout=10_000)
                await msg_input.click()
                await _type_humanlike(page, message)
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to type message for '{recipient_url}': {exc}"
                ) from exc

            # ── 5. Send ───────────────────────────────────────────────────
            try:
                send_btn = page.locator(_SEL_MSG_SEND)
                await send_btn.wait_for(state="enabled", timeout=5_000)
                await send_btn.click()
                logger.info("DM sent to %s", recipient_url)
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to click Send for '{recipient_url}': {exc}"
                ) from exc

        finally:
            await browser.close()
