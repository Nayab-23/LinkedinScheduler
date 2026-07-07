"""
LinkedIn browser automation via Playwright async API.

Public surface
--------------
save_session()             -- visible browser login; writes cookies to disk
send_dm(recipient, msg)    -- headless browser; loads cookies; sends a DM
search_people(query)       -- headless browser; scrapes LinkedIn people search
send_connection_invite()   -- headless browser; sends a connection invite note

Both functions are self-contained: they open their own browser, do their
work, and close it.  Credentials and paths are read from environment
variables (loaded by python-dotenv before these are called).

Environment variables
---------------------
LINKEDIN_EMAIL    -- account email
LINKEDIN_PASSWORD -- account password
COOKIES_PATH      -- path to the JSON cookie file (default: cookies.json)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, async_playwright

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LOGIN_URL = "https://www.linkedin.com/login"
_FEED_URL = "https://www.linkedin.com/feed/"
_MESSAGING_URL = "https://www.linkedin.com/messaging/"
_PEOPLE_SEARCH_URL = "https://www.linkedin.com/search/results/people/"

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
_SEL_MESSAGING_SIDEBAR = (
    "ul.msg-conversations-container__conversations-list, "
    "section.msg-conversations-container__conversations-list, "
    "aside [data-control-name='overlay_conversation_list']"
)
_THREAD_ITEM_SELECTORS = (
    "li.msg-conversation-listitem, "
    "div.msg-conversation-listitem, "
    "li[data-urn*='msg_conversation'], "
    "a[href*='/messaging/thread/'], "
    "a[href*='conversationUrn=']"
)
_MESSAGE_LIST_SELECTORS = (
    "div.msg-s-message-list-container, "
    "main div[role='main'], "
    "section.msg-thread"
)
_SEARCH_RESULT_SELECTORS = (
    "li.reusable-search__result-container, "
    "div.entity-result, "
    "li:has(a[href*='/in/'])"
)

# Typing simulation: random delay in seconds between each character.
_TYPE_DELAY_MIN = 0.05   # 50 ms
_TYPE_DELAY_MAX = 0.15   # 150 ms


def _worker_headless() -> bool:
    """Whether background LinkedIn operations run headless.

    Headless browsing is the single biggest bot-detection signal, so this
    defaults to False (a visible Chrome window). Set WORKER_HEADLESS=true to run
    without a window on a server that has no display.
    """
    return os.environ.get("WORKER_HEADLESS", "false").strip().lower() in {"1", "true", "yes"}

_THREAD_ID_PATTERNS = (
    re.compile(r"msg_conversation:([A-Za-z0-9_-]+)"),
    re.compile(r"/messaging/thread/([A-Za-z0-9_-]+)"),
    re.compile(r"[?&]conversationId=([A-Za-z0-9_-]+)"),
    re.compile(r"[?&]conversationUrn=urn:li:msg_conversation:([A-Za-z0-9_-]+)"),
)

_PROFILE_URL_RE = re.compile(r"^https://www\.linkedin\.com/in/[^/?#]+/?$")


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
    await asyncio.sleep(1)  # allow any client-side redirect to settle

    # Unauthenticated users get redirected away from /feed to a login/authwall.
    url = page.url
    if any(marker in url for marker in ("/login", "/checkpoint", "/authwall", "/uas/login")):
        raise SessionExpiredError(
            "LinkedIn redirected away from the feed — session has expired. "
            "Run save_session() to refresh cookies."
        )

    # Staying on /feed means we are authenticated. LinkedIn's nav markup changes
    # often, so confirm via the URL first and fall back to a feed/search element
    # rather than a brittle nav id.
    if "/feed" in url:
        return

    try:
        await page.wait_for_selector(
            "a[href*='/feed/'], input.search-global-typeahead__input", timeout=8_000
        )
    except Exception as exc:
        raise SessionExpiredError(
            "Could not confirm an authenticated LinkedIn session. "
            "Run save_session() to refresh cookies."
        ) from exc


async def _type_humanlike(page: Page, text: str) -> None:
    """Type *text* character by character with random 50–150 ms inter-key delays."""
    for char in text:
        await page.keyboard.type(char)
        await asyncio.sleep(random.uniform(_TYPE_DELAY_MIN, _TYPE_DELAY_MAX))


def _normalize_whitespace(value: str | None) -> str | None:
    if value is None:
        return None
    collapsed = " ".join(value.split())
    return collapsed or None


def _extract_thread_id(*raw_values: str | None) -> str | None:
    for raw_value in raw_values:
        if not raw_value:
            continue
        decoded = unquote(raw_value)
        for candidate in (raw_value, decoded):
            for pattern in _THREAD_ID_PATTERNS:
                match = pattern.search(candidate)
                if match:
                    return match.group(1)
    return None


def _normalize_profile_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    split = urlsplit(raw_url)
    if split.netloc not in {"www.linkedin.com", "linkedin.com"}:
        return None
    if not split.path.startswith("/in/"):
        return None
    path = split.path.rstrip("/") + "/"
    normalized = urlunsplit(("https", "www.linkedin.com", path, "", ""))
    if not _PROFILE_URL_RE.match(normalized):
        return None
    return normalized


def _linkedin_people_search_url(query: str, page_number: int) -> str:
    return (
        f"{_PEOPLE_SEARCH_URL}?keywords={quote(query)}"
        f"&origin=GLOBAL_SEARCH_HEADER&page={page_number}"
    )


# Reduce the "controlled by automation" fingerprint that LinkedIn checks for.
_LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]


async def _launch_browser(pw, *, headless: bool):
    """Launch a browser, preferring the user's real Google Chrome.

    Playwright's bundled build ("Chrome for Testing") is flagged harder by
    LinkedIn's bot detection, so try the installed Chrome first (channel="chrome")
    and fall back to bundled Chromium only if Chrome isn't available.
    """
    try:
        browser = await pw.chromium.launch(
            headless=headless, channel="chrome", args=_LAUNCH_ARGS
        )
        logger.info("Using installed Google Chrome.")
        return browser
    except PlaywrightError as exc:
        logger.info("Google Chrome unavailable (%s); using bundled Chromium.", exc)
        return await pw.chromium.launch(headless=headless, args=_LAUNCH_ARGS)


@asynccontextmanager
async def _authenticated_page(*, headless: bool) -> AsyncIterator[Page]:
    cookies = _load_cookies_from_disk()

    async with async_playwright() as pw:
        browser = await _launch_browser(pw, headless=headless)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=_USER_AGENT,
        )
        await context.add_cookies(cookies)
        page = await context.new_page()

        try:
            await _assert_logged_in(page)
            yield page
        finally:
            await browser.close()


async def _click_first_visible_button(page: Page, names: list[re.Pattern[str]]) -> bool:
    for name in names:
        for role in ("button", "menuitem"):
            button = page.get_by_role(role, name=name).first
            try:
                if not await button.count():
                    continue
                await button.wait_for(state="visible", timeout=1_000)
                await button.click(timeout=5_000)
                return True
            except Exception:
                continue
    return False


async def _wait_for_messaging_sidebar(page: Page) -> None:
    try:
        await page.wait_for_selector(_SEL_MESSAGING_SIDEBAR, timeout=10_000)
    except Exception:
        await page.wait_for_selector(_THREAD_ITEM_SELECTORS, timeout=10_000)


async def _conversation_locator(page: Page):
    locator = page.locator(_THREAD_ITEM_SELECTORS)
    count = await locator.count()
    if count == 0:
        raise RuntimeError("No inbox conversation threads were found in the LinkedIn sidebar.")
    return locator


async def _scrape_thread_summary(item) -> dict[str, Any]:
    data = await item.evaluate(
        """
        (el) => {
          const pick = (root, selectors) => {
            for (const selector of selectors) {
              const node = root.querySelector(selector);
              if (node) return node;
            }
            return null;
          };
          const text = (node) => node ? node.textContent.replace(/\\s+/g, " ").trim() : null;
          const anchors = Array.from(el.querySelectorAll("a[href]"));
          const hrefs = anchors.map((anchor) => anchor.href).filter(Boolean);
          const profileAnchor = anchors.find((anchor) => anchor.href.includes("/in/")) || null;
          const previewNode = pick(el, [
            ".msg-conversation-card__message-snippet",
            ".msg-conversation-listitem__message-snippet",
            "[class*='message-snippet']",
            "p",
          ]);
          const nameNode = pick(el, [
            ".msg-conversation-card__participant-names",
            ".msg-conversation-listitem__participant-names",
            "[class*='participant-name']",
            "h3",
            "h4",
            "strong",
          ]);
          const timeNode = pick(el, [
            "time",
            ".msg-conversation-card__time-stamp",
            ".msg-conversation-listitem__time-stamp",
            "[class*='time-stamp']",
          ]);

          return {
            raw_id_candidates: [
              el.getAttribute("data-id"),
              el.getAttribute("data-urn"),
              el.getAttribute("data-conversation-id"),
              ...hrefs,
            ].filter(Boolean),
            contact_name: text(nameNode),
            contact_profile_url: profileAnchor ? profileAnchor.href : null,
            last_message_text: text(previewNode),
            last_message_time: timeNode ? (timeNode.getAttribute("datetime") || text(timeNode)) : null,
          };
        }
        """
    )
    return {
        "contact_name": _normalize_whitespace(data.get("contact_name")),
        "contact_profile_url": data.get("contact_profile_url"),
        "last_message_text": _normalize_whitespace(data.get("last_message_text")),
        "last_message_time": _normalize_whitespace(data.get("last_message_time")),
        "raw_id_candidates": data.get("raw_id_candidates", []),
    }


async def _open_thread(page: Page, item) -> None:
    await item.scroll_into_view_if_needed()
    try:
        await item.click(timeout=8_000)
    except Exception:
        clickable = item.locator("a, button").first
        if await clickable.count():
            await clickable.click(timeout=8_000)
        else:
            raise
    try:
        await page.wait_for_selector(_MESSAGE_LIST_SELECTORS, timeout=8_000)
    except Exception:
        await asyncio.sleep(1.0)
    try:
        await page.wait_for_load_state("networkidle", timeout=5_000)
    except Exception:
        pass


async def _scrape_active_thread_messages(page: Page) -> list[dict[str, str | None]]:
    messages = await page.evaluate(
        """
        () => {
          const normalize = (value) => {
            if (!value) return null;
            const collapsed = value.replace(/\\s+/g, " ").trim();
            return collapsed || null;
          };
          const pick = (root, selectors) => {
            for (const selector of selectors) {
              const node = root.querySelector(selector);
              if (node) return node;
            }
            return null;
          };
          const root = (() => {
            const selectors = [
              "div.msg-s-message-list-container",
              "section.msg-thread",
              "main",
            ];
            for (const selector of selectors) {
              const node = document.querySelector(selector);
              if (node) return node;
            }
            return document.body;
          })();

          const groupSelectors = [
            "li.msg-s-message-list__event",
            "div.msg-s-message-group",
            "li[class*='msg-s-message']",
          ];
          const groups = [];
          for (const selector of groupSelectors) {
            const nodes = Array.from(root.querySelectorAll(selector));
            if (nodes.length) {
              groups.push(...nodes);
              break;
            }
          }

          const seen = new Set();
          const output = [];
          for (const group of groups) {
            const senderNode = pick(group, [
              ".msg-s-message-group__name",
              "[data-anonymize='person-name']",
              "h3",
              "h4",
              "strong",
            ]);
            const sender = normalize(senderNode ? senderNode.textContent : null);
            const bubbleCandidates = Array.from(
              group.querySelectorAll(
                ".msg-s-event-listitem__body, .msg-s-event-listitem__message-bubble, p, div[dir='ltr']"
              )
            );
            const bubbles = bubbleCandidates.length ? bubbleCandidates : [group];

            for (const bubble of bubbles) {
              const textValue = normalize(bubble.textContent);
              if (!textValue) continue;
              if (sender && textValue === sender) continue;

              const container = bubble.closest("li, div") || group;
              const timeNode = pick(container, ["time", "[data-time]", "[class*='time']"]);
              const timeValue = normalize(
                timeNode ? (timeNode.getAttribute("datetime") || timeNode.textContent) : null
              );
              const key = `${sender || ""}|${timeValue || ""}|${textValue}`;
              if (seen.has(key)) continue;
              seen.add(key);

              output.push({
                sender,
                text: textValue,
                time: timeValue,
              });
            }
          }
          return output;
        }
        """
    )
    return [
        {
            "sender": _normalize_whitespace(message.get("sender")),
            "text": _normalize_whitespace(message.get("text")),
            "time": _normalize_whitespace(message.get("time")),
        }
        for message in messages
        if _normalize_whitespace(message.get("text"))
    ]


async def poll_inbox() -> list[dict[str, Any]]:
    """
    Scrape the LinkedIn messaging inbox and return the visible conversation
    threads plus the currently visible message history for each thread.
    """
    async with _authenticated_page(headless=_worker_headless()) as page:
        logger.info("Navigating to LinkedIn messaging inbox.")
        await page.goto(_MESSAGING_URL, wait_until="domcontentloaded", timeout=30_000)
        await _wait_for_messaging_sidebar(page)

        conversations = await _conversation_locator(page)
        count = await conversations.count()
        scraped_threads: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for index in range(count):
            item = conversations.nth(index)
            try:
                summary = await _scrape_thread_summary(item)
                await _open_thread(page, item)

                active_url = page.url
                thread_id = _extract_thread_id(active_url, *summary["raw_id_candidates"])
                if not thread_id:
                    logger.warning(
                        "Skipping inbox thread at index %d because no conversation ID was found.",
                        index,
                    )
                    continue
                if thread_id in seen_ids:
                    continue

                messages = await _scrape_active_thread_messages(page)
                scraped_threads.append(
                    {
                        "conversation_id": thread_id,
                        "contact_name": summary["contact_name"],
                        "contact_profile_url": summary["contact_profile_url"],
                        "last_message_text": summary["last_message_text"],
                        "last_message_time": summary["last_message_time"],
                        "thread": messages,
                    }
                )
                seen_ids.add(thread_id)
            except PlaywrightError as exc:
                logger.error("Playwright error while scraping inbox thread %d: %s", index, exc)
            except Exception as exc:
                logger.error("Failed to scrape inbox thread %d: %s", index, exc)

        return scraped_threads


async def search_people(query: str, *, max_pages: int = 2) -> list[dict[str, str | None]]:
    """
    Run a LinkedIn people search and return visible profile results.

    LinkedIn controls result ranking and visibility. The caller should still
    filter candidates before sending invites.
    """
    async with _authenticated_page(headless=_worker_headless()) as page:
        results: list[dict[str, str | None]] = []
        seen_urls: set[str] = set()

        for page_number in range(1, max_pages + 1):
            search_url = _linkedin_people_search_url(query, page_number)
            logger.info("Searching LinkedIn people: %s", query)
            await page.goto(search_url, wait_until="domcontentloaded", timeout=30_000)
            try:
                # Result cards use rotating obfuscated class names, so key off the
                # one stable thing: profile links in the results list.
                await page.wait_for_selector("a[href*='/in/']", timeout=12_000)
            except Exception:
                logger.info("No people search results found for query: %s", query)
                continue

            for _ in range(3):
                await page.mouse.wheel(0, 900)
                await asyncio.sleep(0.5)

            # Each result card is a <div> (class names change often), containing a
            # profile link plus text lines: name, connection degree, headline,
            # location. Walk up from each profile link to its card and parse the
            # lines, using the name to reject inline mutual-connection links.
            rows = await page.evaluate(
                """
                () => {
                  const normalize = (value) => {
                    if (!value) return null;
                    const collapsed = value.replace(/\\s+/g, " ").trim();
                    return collapsed || null;
                  };
                  const degree = /(^•|\\b1st\\b|\\b2nd\\b|\\b3rd\\b)/;
                  const junk = /^(Connect|Message|Follow|Pending|Save|View|Following)\\b/i;

                  // Each result's profile link wraps the whole card, so its own text
                  // holds the lines: name, connection degree, headline, location,
                  // action button, and a "Current: <role> at <employer>" line.
                  // There can be several links per person; keep the richest one.
                  const byHref = new Map();
                  for (const anchor of document.querySelectorAll("a[href*='/in/']")) {
                    const href = (anchor.href || "").split("?")[0];
                    if (!/\\/in\\//.test(href) || href.includes("/search/results/")) continue;
                    const lines = (anchor.innerText || "")
                      .split("\\n").map((s) => s.trim()).filter(Boolean);
                    const prev = byHref.get(href);
                    if (!prev || lines.length > prev.length) byHref.set(href, lines);
                  }

                  const out = [];
                  for (const [href, lines] of byHref) {
                    if (lines.length < 2) continue;
                    const name = normalize(lines[0]);
                    if (!name || degree.test(name)) continue;   // skip non-result links

                    const di = lines.findIndex((l) => degree.test(l));
                    let headline = di >= 0 ? lines[di + 1] : lines[1];
                    let location = di >= 0 ? lines[di + 2] : lines[2];
                    if (headline && junk.test(headline)) headline = null;
                    if (location && junk.test(location)) location = null;

                    const currentLine = lines.find((l) => /^Current:/i.test(l));
                    const current = currentLine
                      ? currentLine.replace(/^Current:\\s*/i, "")
                      : null;

                    out.push({
                      profile_url: href,
                      name: name,
                      headline: normalize(headline),
                      location: normalize(location),
                      current: normalize(current),
                    });
                  }
                  return out;
                }
                """
            )

            for row in rows:
                profile_url = _normalize_profile_url(row.get("profile_url"))
                if not profile_url or profile_url in seen_urls:
                    continue
                results.append(
                    {
                        "profile_url": profile_url,
                        "name": _normalize_whitespace(row.get("name")),
                        "headline": _normalize_whitespace(row.get("headline")),
                        "location": _normalize_whitespace(row.get("location")),
                        "current": _normalize_whitespace(row.get("current")),
                    }
                )
                seen_urls.add(profile_url)

        return results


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
    email = os.environ.get("LINKEDIN_EMAIL", "").strip()
    password = os.environ.get("LINKEDIN_PASSWORD", "").strip()
    path     = _cookies_path()

    missing = [
        name
        for name, value in (
            ("LINKEDIN_EMAIL", email),
            ("LINKEDIN_PASSWORD", password),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Missing required environment variable(s): "
            + ", ".join(missing)
            + ". Create a .env file from .env.example and fill in the values."
        )

    logger.info("Starting visible browser for session capture.")

    async with async_playwright() as pw:
        browser = await _launch_browser(pw, headless=False)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=_USER_AGENT,
        )
        page = await context.new_page()

        logger.info("Navigating to %s", _LOGIN_URL)
        await page.goto(_LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)

        # The login form is not always present: LinkedIn may already consider the
        # browser authenticated and redirect straight to the feed, or show a
        # checkpoint/CAPTCHA. Only auto-fill when the email field actually appears;
        # otherwise let the human complete login in the visible window.
        email_field = page.locator(_SEL_EMAIL)
        try:
            await email_field.wait_for(state="visible", timeout=8_000)
            logger.info("Login form detected — submitting credentials.")
            await page.fill(_SEL_EMAIL, email)
            await page.fill(_SEL_PASSWORD, password)
            await page.click(_SEL_SUBMIT)
        except PlaywrightError:
            logger.info(
                "No login form shown (already signed in, or a checkpoint/CAPTCHA "
                "is up). Waiting for the LinkedIn feed…"
            )

        logger.info(
            "Waiting up to 3 minutes for login to finish. If LinkedIn shows a "
            "CAPTCHA, 2FA, or checkpoint, complete it in the browser window."
        )
        # Poll for either the authenticated nav bar or a feed URL, so a change to
        # LinkedIn's markup can't hang this. A human can clear 2FA/CAPTCHA in the
        # visible window during this window.
        authenticated = False
        for _ in range(180):
            if "/feed" in page.url:
                authenticated = True
                break
            try:
                if await page.locator(_SEL_NAV).count():
                    authenticated = True
                    break
            except PlaywrightError:
                pass
            await asyncio.sleep(1)

        if not authenticated:
            screenshot = "login_failed.png"
            await page.screenshot(path=screenshot)
            await browser.close()
            raise RuntimeError(
                "LinkedIn login did not complete within 3 minutes. Possible causes: "
                "wrong credentials, an unsolved CAPTCHA/2FA, or an account checkpoint. "
                "Finish the login in the browser window on the next run, or inspect "
                f"the screenshot saved to '{screenshot}'."
            )

        # Give the feed a moment to settle so all session cookies are set.
        await asyncio.sleep(2)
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
    async with _authenticated_page(headless=_worker_headless()) as page:
        # ── 1. Navigate to the recipient's profile ────────────────────
        logger.info("Navigating to profile: %s", recipient_url)
        await page.goto(
            recipient_url, wait_until="domcontentloaded", timeout=30_000
        )

        # ── 2. Click the Message button ───────────────────────────────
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

        # ── 3. Type the message with human-like delays ─────────────────
        try:
            msg_input = page.locator(_SEL_MSG_INPUT)
            await msg_input.wait_for(state="visible", timeout=10_000)
            await msg_input.click()
            await _type_humanlike(page, message)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to type message for '{recipient_url}': {exc}"
            ) from exc

        # ── 4. Send ───────────────────────────────────────────────────
        try:
            send_btn = page.locator(_SEL_MSG_SEND)
            await send_btn.wait_for(state="enabled", timeout=5_000)
            await send_btn.click()
            logger.info("DM sent to %s", recipient_url)
        except Exception as exc:
            raise RuntimeError(
                f"Failed to click Send for '{recipient_url}': {exc}"
            ) from exc


async def send_connection_invite_on_page(page: Page, profile_url: str, note: str) -> str:
    """Send a LinkedIn connection invite using an already-authenticated page.

    Keeping the page open lets callers send a batch without opening a fresh
    browser window or tab for every target.
    """
    if len(note) > 300:
        raise ValueError("LinkedIn invite notes must be 300 characters or fewer.")

    logger.info("Opening profile for connection invite: %s", profile_url)
    await page.goto(profile_url, wait_until="domcontentloaded", timeout=30_000)
    try:
        await page.wait_for_load_state("networkidle", timeout=8_000)
    except Exception:
        pass

    pending = page.get_by_role("button", name=re.compile(r"^(Pending|Requested)$", re.I)).first
    try:
        if await pending.count():
            await pending.wait_for(state="visible", timeout=1_000)
            return "skipped"
    except Exception:
        pass

    connect_names = [
        re.compile(r"^Connect$", re.I),
        re.compile(r"^Invite .* to connect$", re.I),
    ]
    clicked_connect = await _click_first_visible_button(page, connect_names)
    if not clicked_connect:
        more_clicked = await _click_first_visible_button(page, [re.compile(r"^More$", re.I)])
        if more_clicked:
            clicked_connect = await _click_first_visible_button(page, connect_names)

    if not clicked_connect:
        return "skipped"

    add_note_clicked = await _click_first_visible_button(
        page,
        [
            re.compile(r"^Add a note$", re.I),
            re.compile(r"^Add note$", re.I),
        ],
    )
    if not add_note_clicked:
        return "skipped"

    note_box = page.locator("textarea[name='message'], textarea#custom-message").first
    try:
        await note_box.wait_for(state="visible", timeout=5_000)
        await note_box.fill(note)
    except Exception as exc:
        raise RuntimeError(f"Could not fill connection note for '{profile_url}': {exc}") from exc

    sent = await _click_first_visible_button(
        page,
        [
            re.compile(r"^Send$", re.I),
            re.compile(r"^Send invitation$", re.I),
        ],
    )
    if not sent:
        raise RuntimeError(f"Could not find enabled Send button for '{profile_url}'.")

    await asyncio.sleep(random.uniform(1.0, 2.0))
    logger.info("Connection invite sent to %s", profile_url)
    return "sent"


async def send_connection_invite(profile_url: str, note: str) -> str:
    """
    Send a LinkedIn connection invite with a note.

    Returns "sent" when LinkedIn accepts the invite and "skipped" when the
    profile is already connected/pending or no Connect action is available.
    """
    async with _authenticated_page(headless=_worker_headless()) as page:
        return await send_connection_invite_on_page(page, profile_url, note)


async def _fill_first_visible(page: Page, selectors: list[str], value: str, timeout: int = 5_000) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            if not await locator.count():
                continue
            await locator.wait_for(state="visible", timeout=timeout)
            await locator.fill(value)
            return True
        except Exception:
            continue
    return False


async def _fill_textbox_by_name(page: Page, names: list[re.Pattern[str]], value: str) -> bool:
    for name in names:
        textbox = page.get_by_role("textbox", name=name).first
        try:
            if not await textbox.count():
                continue
            await textbox.wait_for(state="visible", timeout=2_000)
            await textbox.fill(value)
            return True
        except Exception:
            continue
    return False


async def send_premium_message_on_page(
    page: Page,
    profile_url: str,
    *,
    subject: str,
    body: str,
) -> str:
    """Send a Premium/InMail-style message from an already-authenticated page.

    Returns "sent" when LinkedIn accepts the message and "skipped" when the
    profile has no available Message/InMail action.
    """
    subject = subject.strip()
    body = body.strip()
    if not subject:
        raise ValueError("InMail subject cannot be blank.")
    if not body:
        raise ValueError("InMail body cannot be blank.")
    if len(subject) > 200:
        raise ValueError("LinkedIn InMail subjects must be 200 characters or fewer.")
    if len(body) > 1900:
        raise ValueError("LinkedIn InMail bodies must be 1,900 characters or fewer.")

    logger.info("Opening profile for Premium message: %s", profile_url)
    await page.goto(profile_url, wait_until="domcontentloaded", timeout=30_000)
    try:
        await page.wait_for_load_state("networkidle", timeout=8_000)
    except Exception:
        pass

    message_names = [
        re.compile(r"^Message$", re.I),
        re.compile(r"^InMail$", re.I),
        re.compile(r"^Send message$", re.I),
        re.compile(r"^Message .*", re.I),
    ]
    clicked_message = await _click_first_visible_button(page, message_names)
    if not clicked_message:
        more_clicked = await _click_first_visible_button(page, [re.compile(r"^More$", re.I)])
        if more_clicked:
            clicked_message = await _click_first_visible_button(page, message_names)

    if not clicked_message:
        return "skipped"

    subject_filled = await _fill_first_visible(
        page,
        [
            "input[name='subject']",
            "input[placeholder*='Subject']",
            "input[aria-label*='Subject']",
            "textarea[placeholder*='Subject']",
            "textarea[aria-label*='Subject']",
        ],
        subject,
    )
    if not subject_filled:
        subject_filled = await _fill_textbox_by_name(page, [re.compile(r"subject", re.I)], subject)

    body_filled = await _fill_first_visible(
        page,
        [
            "div.msg-form__contenteditable",
            "div[contenteditable='true'][role='textbox']",
            "div[contenteditable='true']",
            "textarea[name='message']",
            "textarea[aria-label*='message' i]",
            "textarea[placeholder*='message' i]",
        ],
        body,
    )
    if not body_filled:
        body_filled = await _fill_textbox_by_name(
            page,
            [
                re.compile(r"message", re.I),
                re.compile(r"write.*message", re.I),
                re.compile(r"type.*message", re.I),
            ],
            body,
        )

    if not body_filled:
        raise RuntimeError(f"Could not find the message body field for '{profile_url}'.")

    if not subject_filled:
        logger.info("No InMail subject field was visible for %s; sending message body only.", profile_url)

    sent = await _click_first_visible_button(
        page,
        [
            re.compile(r"^Send$", re.I),
            re.compile(r"^Send message$", re.I),
            re.compile(r"^Send InMail$", re.I),
        ],
    )
    if not sent:
        raise RuntimeError(f"Could not find enabled Send button for '{profile_url}'.")

    await asyncio.sleep(random.uniform(1.0, 2.0))
    logger.info("Premium message sent to %s", profile_url)
    return "sent"


async def send_premium_message(profile_url: str, *, subject: str, body: str) -> str:
    """Send a Premium/InMail-style message with a standalone browser context."""
    async with _authenticated_page(headless=_worker_headless()) as page:
        return await send_premium_message_on_page(
            page,
            profile_url,
            subject=subject,
            body=body,
        )


@asynccontextmanager
async def authenticated_worker_page() -> AsyncIterator[Page]:
    """Yield one authenticated worker page for a batch operation."""
    async with _authenticated_page(headless=_worker_headless()) as page:
        yield page
