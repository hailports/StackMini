"""Small, data-free helpers for a local chat CLI.

Three pure functions, all unit-tested in tests/test_chat_window.py:

- resolve_relative_window(question, now=None, tz="America/Chicago")
    Turn a relative time phrase in a chat question into an explicit date window.
- strip_leading_punct(text)
    Drop stray punctuation left at the very start of a reply (e.g. ". what's up?").
- should_idle_quit(idle_s, partial_line, drafts_waiting)
    Decide whether an idle interactive prompt should exit so background work can
    have the model, or just re-arm its timer and keep the session.

Relative-window convention ("today" is the local date in ``tz``, never UTC):

    "last week", "this last week", "the last week",
    "past week", "this past week", "the past week"  -> rolling 7 days: today-6 .. today
    "past N days" / "last N days"                    -> today-(N-1) .. today
    "this week"                                      -> Monday of this week .. today
    "previous week", "the week before"               -> previous calendar week, Mon..Sun
    "week before last"                               -> calendar week two back, Mon..Sun
    "N weeks ago"                                    -> calendar week N back, Mon..Sun
    "yesterday" / "today"                            -> that single day

Every result carries a ``label`` that names the window with explicit dates, e.g.
``last 7 days (2026-11-16 to 2026-11-22)``, so an answer can state exactly which
days it covered.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = "America/Chicago"

_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "fourteen": 14, "thirty": 30,
}
_NUM = r"(\d{1,3}|" + "|".join(sorted(_NUM_WORDS, key=len, reverse=True)) + r")"

_DAYS_RE = re.compile(r"(?i)\b(?:the\s+)?(?:past|last)\s+" + _NUM + r"\s+days?\b")
_WEEKS_AGO_RE = re.compile(r"(?i)\b" + _NUM + r"\s+weeks?\s+ago\b")
_WEEK_BEFORE_LAST_RE = re.compile(r"(?i)\bweek\s+before\s+last\b")
_PREVIOUS_WEEK_RE = re.compile(r"(?i)\b(?:previous\s+week|the\s+week\s+before)\b")
_ROLLING_WEEK_RE = re.compile(r"(?i)\b(?:this\s+|the\s+)?(?:last|past)\s+week\b")
_THIS_WEEK_RE = re.compile(r"(?i)\bthis\s+week\b")
_YESTERDAY_RE = re.compile(r"(?i)\byesterday\b")
_TODAY_RE = re.compile(r"(?i)\btoday\b")


def _num(raw: str) -> int:
    raw = raw.lower()
    return _NUM_WORDS[raw] if raw in _NUM_WORDS else int(raw)


def local_today(now: datetime | None = None, tz: str = DEFAULT_TZ) -> date:
    """The calendar date in ``tz``. A naive ``now`` is read as already local."""
    zone = ZoneInfo(tz)
    if now is None:
        return datetime.now(zone).date()
    if now.tzinfo is None:
        return now.replace(tzinfo=zone).date()
    return now.astimezone(zone).date()


def calendar_week(d: date, back: int = 0) -> tuple[date, date]:
    """Monday..Sunday of the week containing ``d``, shifted ``back`` weeks earlier."""
    monday = d - timedelta(days=d.weekday()) - timedelta(days=7 * back)
    return monday, monday + timedelta(days=6)


def _win(kind: str, name: str, start: date, end: date) -> dict:
    return {
        "kind": kind,
        "name": name,
        "start": start,
        "end": end,
        "label": f"{name} ({start.isoformat()} to {end.isoformat()})",
    }


def resolve_relative_window(
    question: str, now: datetime | None = None, tz: str = DEFAULT_TZ
) -> dict | None:
    """Return {kind, name, start, end, label} for a relative time phrase, or None.

    ``start``/``end`` are inclusive local dates. See the module docstring for the
    convention. Absolute dates and month names are left to the caller.
    """
    q = re.sub(r"\s+", " ", (question or "").replace("’", "'")).strip()
    if not q:
        return None
    today = local_today(now, tz)

    m = _DAYS_RE.search(q)
    if m:
        n = max(1, _num(m.group(1)))
        return _win("rolling", f"last {n} days", today - timedelta(days=n - 1), today)

    m = _WEEKS_AGO_RE.search(q)
    if m:
        n = max(1, _num(m.group(1)))
        start, end = calendar_week(today, n)
        name = "the previous week" if n == 1 else f"{n} weeks ago"
        return _win("calendar", name, start, end)

    if _WEEK_BEFORE_LAST_RE.search(q):
        start, end = calendar_week(today, 2)
        return _win("calendar", "the week before last", start, end)

    if _PREVIOUS_WEEK_RE.search(q):
        start, end = calendar_week(today, 1)
        return _win("calendar", "the previous week", start, end)

    if _ROLLING_WEEK_RE.search(q):
        return _win("rolling", "last 7 days", today - timedelta(days=6), today)

    if _THIS_WEEK_RE.search(q):
        start, _ = calendar_week(today, 0)
        return _win("this_week", "this week", start, today)

    if _YESTERDAY_RE.search(q):
        d = today - timedelta(days=1)
        return _win("day", "yesterday", d, d)

    if _TODAY_RE.search(q):
        return _win("day", "today", today, today)
    return None


# Stray characters a reply should never open with. A single "-", "*", "+", "#",
# ">", "`", "|" or a digit is markdown/content and is kept.
_STRAY_LEAD = ".,;:!?…—–"


def strip_leading_punct(text: str) -> str:
    """Remove stray punctuation/whitespace at the very start of ``text``.

    Kept: markdown list markers ("- item", "* item", "1. item"), headings, quotes,
    code fences, tables, a leading decimal (".5"). Removed: ". ", ", ", "; ", ": ",
    "! ", "? ", "... ", "-- ", em/en dashes. Only the start is touched; "..." later
    in the text is left alone.
    """
    if not text:
        return text or ""
    t = text
    while True:
        s = t.lstrip()
        if not s:
            return ""
        if s.startswith("---"):
            return s  # markdown rule / front matter
        if s.startswith("--"):
            t = s[2:]
            continue
        c = s[0]
        if c in _STRAY_LEAD:
            if c == "." and len(s) > 1 and s[1].isdigit():
                return s
            t = s[1:]
            continue
        return s


def should_idle_quit(idle_s: float, partial_line: str | bool, drafts_waiting: bool | None) -> bool:
    """True only when an idle prompt should exit so queued background work can run.

    - a disabled timer (idle_s <= 0) never quits
    - anything typed but not yet sent (partial_line truthy) never quits
    - quit only when drafts_waiting is exactly True; False or None (unknown) keeps the session
    """
    if not idle_s or idle_s <= 0:
        return False
    if isinstance(partial_line, str):
        if partial_line.strip():
            return False
    elif partial_line:
        return False
    return drafts_waiting is True
