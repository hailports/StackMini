"""Append-only activity log. Keys and message text are not written."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from hailports.paths import data_dir

_SECRET_MARKS = ("sk-", "api_key", "authorization", "bearer ")


def log_path() -> Path:
    return data_dir() / "activity.jsonl"


def record(kind: str, detail: str, outcome: str) -> None:
    line = {
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kind": kind,
        "detail": _clean(detail),
        "outcome": outcome,
    }
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def _clean(text: str) -> str:
    low = text.lower()
    if any(mark in low for mark in _SECRET_MARKS):
        return "[redacted]"
    return text[:300]
