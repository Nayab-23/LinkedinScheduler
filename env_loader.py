"""Environment file loader with an optional python-dotenv dependency."""

from __future__ import annotations

import os
from pathlib import Path


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key.startswith("export "):
            key = key.removeprefix("export ").strip()
        if not key:
            continue
        os.environ.setdefault(key, _unquote(value))


def load_env(dotenv_path: str | Path = ".env") -> None:
    """Load environment variables from .env using python-dotenv when available.

    Falls back to a tiny local parser so the project still runs when the
    third-party package is not installed.
    """
    try:
        from dotenv import load_dotenv  # type: ignore
    except ModuleNotFoundError:
        _load_env_file(Path(dotenv_path))
        return

    load_dotenv(dotenv_path)
