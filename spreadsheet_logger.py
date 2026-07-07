"""Append successful outreach sends to a spreadsheet-friendly CSV file."""

from __future__ import annotations

import csv
import os
from pathlib import Path


HEADERS = ["Company Name", "Person Name", "Who reached out"]
DEFAULT_REACHED_OUT_BY = "Saksham"


def _spreadsheet_path() -> Path:
    return Path(os.environ.get("OUTREACH_SPREADSHEET_PATH", "outreach_spreadsheet.csv"))


def _reached_out_by() -> str:
    return os.environ.get("OUTREACH_REACHED_OUT_BY", DEFAULT_REACHED_OUT_BY).strip() or DEFAULT_REACHED_OUT_BY


def append_outreach_send(*, company_name: str, person_name: str | None) -> None:
    """Append one successful send to the configured CSV spreadsheet.

    The CSV format is intentional: it opens cleanly in Excel, Numbers, and
    Google Sheets, and it avoids adding a heavyweight dependency to the worker.
    """
    path = _spreadsheet_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    should_write_header = not path.exists() or path.stat().st_size == 0

    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if should_write_header:
            writer.writerow(HEADERS)
        writer.writerow([company_name, person_name or "LinkedIn member", _reached_out_by()])
