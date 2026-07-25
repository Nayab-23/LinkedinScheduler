"""
LinkedIn company outreach pipeline.

Examples
--------
    python3 outreach.py discover --companies "Acme AI,Bay Robotics" --max-pages 1
    python3 outreach.py discover --companies-file companies.txt --max-pages 1
    python3 outreach.py status
    python3 outreach.py send --limit 5
    python3 outreach.py run --max-pages 1 --limit 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import sys
from typing import Iterable

from env_loader import load_env

load_env()

from db import (  # noqa: E402
    get_outreach_targets_by_status,
    init_db,
    list_outreach_targets,
    mark_outreach_status,
    outreach_counts_by_status,
    upsert_outreach_target,
)
from spreadsheet_logger import append_outreach_send  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("outreach")

LOCATION_TERMS = (
    "san francisco",
    "sfo",
    "sf bay area",
    "bay area",
    "san jose",
    "sj",
    "palo alto",
    "mountain view",
    "sunnyvale",
    "menlo park",
    "redwood city",
    "san mateo",
    "santa clara",
    "fremont",
    "oakland",
    "berkeley",
    "silicon valley",
)

ROLE_TERMS = (
    "manager",
    "senior manager",
    "director",
    "vp",
    "vice president",
    "head of",
    "head",
    "lead",
    "leader",
    "chief",
    "principal",
    "officer",
)

AREA_TERMS = (
    "marketing",
    "pr",
    "public relations",
    "communications",
    "hr",
    "human resources",
    "people",
    "business technology",
    "business tech",
    "gtm",
    "go-to-market",
    "go to market",
    "growth",
    "demand generation",
    "demand gen",
    "revenue",
    "revenue operations",
    "revops",
    "commercial strategy",
    "commercialization",
    "market development",
    "sales strategy",
    "partnership",
    "partnerships",
    "university",
    "universities",
    "campus",
    "education",
)

SEARCH_PATTERNS = (
    "{company} marketing manager San Francisco Bay Area",
    "{company} communications director San Francisco Bay Area",
    "{company} HR senior manager San Francisco Bay Area",
    "{company} business technology director San Francisco Bay Area",
    "{company} university partnerships VP San Francisco Bay Area",
    "{company} campus partnerships director San Francisco Bay Area",
    "{company} marketing San Jose Palo Alto director",
    "{company} go-to-market VP San Francisco Bay Area",
    "{company} GTM director San Francisco Bay Area",
    "{company} growth demand generation leader San Francisco Bay Area",
    "{company} revenue operations commercial strategy leader San Francisco Bay Area",
)
DEFAULT_INMAIL_SUBJECT_TEMPLATE = "Quick question for {company}"


def _validate_env() -> None:
    required = ("LINKEDIN_EMAIL", "LINKEDIN_PASSWORD", "COOKIES_PATH", "DB_PATH")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise EnvironmentError(
            "Missing required environment variable(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in the values."
        )


def _contains_any(value: str | None, terms: Iterable[str]) -> bool:
    haystack = (value or "").casefold()
    return any(term.casefold() in haystack for term in terms)


def _candidate_matches(company: str, candidate: dict[str, str | None]) -> bool:
    headline = candidate.get("headline") or ""
    location = candidate.get("location") or ""
    current = candidate.get("current") or ""
    # A profile's employer often shows only in the "Current: … at <company>" line,
    # not the headline, so match role/company/function across both.
    role_text = f"{headline} {current}"

    if company.casefold() not in role_text.casefold():
        return False
    if not _contains_any(role_text, ROLE_TERMS):
        return False
    if not _contains_any(role_text, AREA_TERMS):
        return False
    if location and not _contains_any(location, LOCATION_TERMS):
        return False
    return True


def _outreach_message(company: str, template: str | None = None) -> str:
    if template:
        message = _render_company_template(template, company).strip()
    else:
        message = (
            f"Hey, I'm Saksham from SJSU! We're continuing our consulting program this Spring "
            f"through the Marketing Association and would love to see if {company} is open to "
            "being a client. We've worked with Tesla, LinkedIn, Adobe & more. Happy to share details!"
        )
    if not message:
        raise ValueError(f"Outreach message for {company} is empty.")
    if len(message) > 1900:
        raise ValueError(f"Outreach message for {company} is too long for LinkedIn InMail.")
    return message


def _render_company_template(template: str, company: str) -> str:
    return template.replace("{{company}}", company).replace("{company}", company)


def _inmail_subject(company: str, subject_template: str | None = None) -> str:
    template = subject_template or os.environ.get("INMAIL_SUBJECT_TEMPLATE", DEFAULT_INMAIL_SUBJECT_TEMPLATE)
    subject = _render_company_template(template, company).strip()
    if not subject:
        raise ValueError("INMAIL_SUBJECT_TEMPLATE rendered an empty subject.")
    if len(subject) > 200:
        raise ValueError(f"InMail subject for {company} is too long for LinkedIn.")
    return subject


def _queries_for(company: str) -> list[str]:
    return [pattern.format(company=company) for pattern in SEARCH_PATTERNS]


def _parse_companies(raw: str | None, file_path: str | None) -> list[str]:
    values: list[str] = []
    if raw:
        values.extend(raw.split(","))
    if file_path:
        with open(file_path, "r", encoding="utf-8") as file:
            values.extend(file.readlines())

    companies: list[str] = []
    seen: set[str] = set()
    for value in values:
        company = value.strip()
        if not company:
            continue
        key = company.casefold()
        if key in seen:
            continue
        seen.add(key)
        companies.append(company)
    return companies


async def discover(companies: list[str], max_pages: int, message_template: str | None = None) -> int:
    from linkedin import search_people  # imported lazily so DB-only commands avoid Playwright

    init_db()
    if not companies:
        raise ValueError("Provide at least one company with --companies or --companies-file.")

    inserted_count = 0

    for company in companies:
        invite_message = _outreach_message(company, message_template)
        for query in _queries_for(company):
            candidates = await search_people(query, max_pages=max_pages)
            matched = 0
            for candidate in candidates:
                if not _candidate_matches(company, candidate):
                    continue
                inserted = upsert_outreach_target(
                    company=company,
                    profile_url=candidate["profile_url"] or "",
                    name=candidate.get("name"),
                    headline=candidate.get("headline"),
                    location=candidate.get("location"),
                    search_query=query,
                    invite_message=invite_message,
                )
                if inserted:
                    inserted_count += 1
                    matched += 1
            logger.info(
                "%s — query matched %d new target(s): %s",
                company,
                matched,
                query,
            )

    logger.info("Discovery complete: %d new pending target(s).", inserted_count)
    return inserted_count


async def send(
    limit: int,
    dry_run: bool,
    status: str = "pending",
    channel: str = "invite",
    subject_template: str | None = None,
) -> dict[str, int]:
    from linkedin import (  # imported lazily so DB-only commands avoid Playwright
        SessionExpiredError,
        authenticated_worker_page,
        send_connection_invite_on_page,
        send_premium_message_on_page,
    )

    if channel not in {"invite", "inmail"}:
        raise ValueError("channel must be one of: invite, inmail.")

    init_db()
    targets = get_outreach_targets_by_status(status, limit)
    logger.info("Loaded %d %s outreach target(s).", len(targets), status)

    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for target in targets:
        target_id = int(target["id"])
        profile_url = str(target["profile_url"])
        note = str(target["invite_message"])
        label = target["name"] or profile_url

        if dry_run:
            logger.info("[dry-run] Would send %s to %s at %s", channel, label, profile_url)
            continue

    if dry_run or not targets:
        return counts

    try:
        page_context = authenticated_worker_page()
        async with page_context as page:
            for target in targets:
                target_id = int(target["id"])
                profile_url = str(target["profile_url"])
                note = str(target["invite_message"])
                label = target["name"] or profile_url

                try:
                    if channel == "inmail":
                        result = await send_premium_message_on_page(
                            page,
                            profile_url,
                            subject=_inmail_subject(str(target["company"]), subject_template),
                            body=note,
                        )
                    else:
                        result = await send_connection_invite_on_page(page, profile_url, note)
                    mark_outreach_status(target_id, result)
                    counts[result] += 1
                    logger.info("[%s] %s — %s", result, target["company"], label)

                    if result == "sent":
                        try:
                            append_outreach_send(
                                company_name=str(target["company"]),
                                person_name=target["name"],
                            )
                        except Exception as exc:  # noqa: BLE001
                            mark_outreach_status(
                                target_id,
                                result,
                                f"Spreadsheet update failed: {str(exc)[:450]}",
                            )
                            logger.error(
                                "Spreadsheet update failed for %s — %s: %s",
                                target["company"],
                                label,
                                exc,
                            )

                    await asyncio.sleep(random.uniform(20.0, 45.0))
                except SessionExpiredError as exc:
                    logger.critical("Session expired. Run save_session.py again. Detail: %s", exc)
                    break
                except Exception as exc:  # noqa: BLE001
                    mark_outreach_status(target_id, "failed", str(exc)[:500])
                    counts["failed"] += 1
                    logger.error("[failed] %s — %s: %s", target["company"], label, exc)
    except SessionExpiredError as exc:
        logger.critical("Session expired. Run save_session.py again. Detail: %s", exc)

    return counts


def print_status() -> None:
    init_db()
    counts = outreach_counts_by_status()
    if not counts:
        print("No outreach targets found.")
        return
    for status, count in counts.items():
        print(f"{status}: {count}")


def export_targets() -> None:
    """Print every outreach target as a JSON array on stdout for the dashboard.

    Emits only JSON (no log lines) so an API route can parse the output directly.
    """
    init_db()
    targets = [dict(row) for row in list_outreach_targets()]
    print(json.dumps(targets))


def set_status(target_id: int, status: str) -> None:
    init_db()
    mark_outreach_status(target_id, status)
    print(f"Target {target_id} marked {status}.")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outreach",
        description="Discover LinkedIn prospects and send targeted connection invites.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    discover_parser = subparsers.add_parser("discover", help="Find matching LinkedIn profiles.")
    discover_parser.add_argument("--max-pages", type=int, default=1)
    discover_parser.add_argument(
        "--companies",
        help='Comma-separated company names, e.g. "Acme AI,Bay Robotics".',
    )
    discover_parser.add_argument(
        "--companies-file",
        help="Path to a text file with one company name per line.",
    )
    discover_parser.add_argument(
        "--message-template",
        help="Outreach message body template. Use {{company}} or {company} for company substitution.",
    )

    send_parser = subparsers.add_parser("send", help="Send pending connection invites.")
    send_parser.add_argument(
        "--limit",
        type=int,
        default=int(os.environ.get("MAX_INVITES_PER_RUN", "5")),
        help="Maximum invites to send in this run.",
    )
    send_parser.add_argument(
        "--status",
        default="pending",
        help="Only send targets in this status (default: pending; the dashboard uses approved).",
    )
    send_parser.add_argument(
        "--channel",
        choices=("invite", "inmail"),
        default=os.environ.get("OUTREACH_SEND_CHANNEL", "invite"),
        help="Send channel: connection invite or Premium/InMail message.",
    )
    send_parser.add_argument(
        "--subject-template",
        help="Premium/InMail subject template. Use {{company}} or {company} for company substitution.",
    )
    send_parser.add_argument("--dry-run", action="store_true")

    run_parser = subparsers.add_parser("run", help="Discover, then send pending invites.")
    run_parser.add_argument("--max-pages", type=int, default=1)
    run_parser.add_argument(
        "--companies",
        help='Comma-separated company names, e.g. "Acme AI,Bay Robotics".',
    )
    run_parser.add_argument(
        "--companies-file",
        help="Path to a text file with one company name per line.",
    )
    run_parser.add_argument(
        "--message-template",
        help="Outreach message body template. Use {{company}} or {company} for company substitution.",
    )
    run_parser.add_argument(
        "--limit",
        type=int,
        default=int(os.environ.get("MAX_INVITES_PER_RUN", "5")),
        help="Maximum invites to send after discovery.",
    )
    run_parser.add_argument(
        "--channel",
        choices=("invite", "inmail"),
        default=os.environ.get("OUTREACH_SEND_CHANNEL", "invite"),
        help="Send channel after discovery.",
    )
    run_parser.add_argument(
        "--subject-template",
        help="Premium/InMail subject template. Use {{company}} or {company} for company substitution.",
    )
    run_parser.add_argument("--dry-run", action="store_true")

    subparsers.add_parser("status", help="Show outreach target counts.")

    subparsers.add_parser("export", help="Print all outreach targets as JSON.")

    set_status_parser = subparsers.add_parser(
        "set-status", help="Update the status of a single outreach target."
    )
    set_status_parser.add_argument("--id", type=int, required=True, dest="target_id")
    set_status_parser.add_argument(
        "--status",
        required=True,
        choices=("pending", "approved", "rejected", "sent", "failed", "skipped"),
    )
    return parser


async def _main_async(args: argparse.Namespace) -> None:
    # Browser-driven commands need LinkedIn credentials; DB-only commands do not.
    if args.command in ("discover", "send", "run"):
        _validate_env()

    if args.command == "discover":
        companies = _parse_companies(args.companies, args.companies_file)
        await discover(
            companies=companies,
            max_pages=args.max_pages,
            message_template=args.message_template,
        )
    elif args.command == "send":
        counts = await send(
            limit=args.limit,
            dry_run=args.dry_run,
            status=args.status,
            channel=args.channel,
            subject_template=args.subject_template,
        )
        logger.info("Send complete: %s", counts)
    elif args.command == "run":
        companies = _parse_companies(args.companies, args.companies_file)
        await discover(
            companies=companies,
            max_pages=args.max_pages,
            message_template=args.message_template,
        )
        counts = await send(
            limit=args.limit,
            dry_run=args.dry_run,
            channel=args.channel,
            subject_template=args.subject_template,
        )
        logger.info("Run complete: %s", counts)
    elif args.command == "status":
        print_status()
    elif args.command == "export":
        export_targets()
    elif args.command == "set-status":
        set_status(args.target_id, args.status)


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    try:
        asyncio.run(_main_async(args))
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
