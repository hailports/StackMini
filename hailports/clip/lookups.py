"""Read-only record checks before a draft. Off unless the user turns them on.

A provider may run a SELECT or a record read. It must not insert, update,
delete, deploy, or assign. A miss, a timeout, or any error returns no text,
and the draft stays the same as with lookups off.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path


FACTS_LABEL = "Facts I looked up (read-only):"
CAP = 2000
TIMEOUT_S = 8.0

_ON = {"on", "true", "yes", "1"}
_PREFIX = {
    "001": "Account",
    "003": "Contact",
    "005": "User",
    "006": "Opportunity",
    "00D": "Organization",
    "00G": "Group",
    "00Q": "Lead",
    "00T": "Task",
    "00U": "Event",
    "00e": "Profile",
    "02i": "Asset",
    "0PG": "PermissionSetGroup",
    "0PS": "PermissionSet",
    "0Pa": "PermissionSetAssignment",
    "500": "Case",
    "701": "Campaign",
    "800": "Contract",
}
_LIGHTNING = re.compile(
    r"(?i)((?:https?://[^\s\"'<>]+)?/lightning/r/([A-Za-z0-9_]+)/([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)(?:/view)?)"
)
_SFID = re.compile(r"\b([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)\b")
_LABELED = re.compile(
    r"(?i)\b((?:ticket|case|asset|incident|issue|sr)\s*[:#]?\s*(?:[A-Z][A-Z0-9]+-\d+|\d{5,12}))\b"
)
_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{2,8})\b")
_SERIAL = re.compile(
    r"(?i)\b((?:serial(?:\s*number)?|s/n|sn)\s*[:#]?\s*[A-Z0-9][A-Z0-9-]{4,})\b"
)
_ERROR = re.compile(r"(?i)\b(?:error|exception|fault)\s*[:#-]?\s*([A-Z][A-Z0-9_]{3,80})\b")
_ERROR_QUOTED = re.compile(r"(?i)\b(?:error|exception|fault)\s*[:#-]?\s*\"([^\"]{4,120})\"")
_GENERIC = re.compile(
    r"(?i)\b(?:i'll|i will|let me|i'm going to|im going to)\s+(?:just\s+)?take a look\b"
    r"|\b(?:i'll|i will)\s+(?:just\s+)?look into it\b"
    r"|\b(?:i'll|i will)\s+check it out\b"
)
_DONE = re.compile(
    r"(?i)\b(?:i|we)\s+(?:already\s+)?(?:have\s+)?(?:updated|assigned|added|granted|fixed|deployed|removed|changed)\b"
)
_ACCESS_OFFER = re.compile(
    r"(?i)\b(?:"
    r"(?:i'll|i will|let me|i can|i could)\s+(?:just\s+)?(?:go ahead and\s+)?"
    r"(?:assign|add|grant|share|reactivate|enable|give)\b"
    r"|which (?:permission set )?group should i add\b"
    r"|want me to (?:go ahead|add|assign|grant|share|reactivate|enable)\b"
    r"|should i (?:add|assign|grant|share|reactivate|enable)\b"
    r")"
)
_LOGIN_THEIR = re.compile(
    r"(?i)\btheir\s+([A-Za-z][A-Za-z0-9]*(?:[ '-][A-Za-z][A-Za-z0-9]*){0,3})\s+login\b"
)
_LOGIN_FOR = re.compile(
    r"(?i)\bfor the\s+([A-Za-z][A-Za-z0-9]*(?:[ '-][A-Za-z][A-Za-z0-9]*){0,3})\s+login\b"
)
_WRITE = re.compile(
    r"(?i)\b(insert|update|delete|upsert|merge|undelete|create|drop|alter|truncate)\b|;|--|/\*"
)
_ALLOWED = (
    ("org", "display"),
    ("org", "list"),
    ("data", "get", "record"),
    ("data", "query"),
)
_BANNED_ARG = {"deploy", "delete", "create", "update", "upsert", "apex", "project", "assign"}


class Anchor:
    def __init__(self, kind: str, exact: str, obj: str = "", record_id: str = ""):
        self.kind = kind
        self.exact = exact
        self.obj = obj
        self.record_id = record_id


class LookupProvider:
    """One read-only source. Jira and ADO can subclass this later."""

    name = ""

    def ready(self) -> bool:
        return False

    def facts(self, text: str, deadline: float) -> str:
        return ""


def _flag(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str) and value.strip().lower() in _ON:
        return True
    return False


def lookups_enabled(cfg: dict | None, home: Path | None = None) -> bool:
    """True only for `lookups: on` (or the menu file the toggle writes)."""
    cfg = cfg or {}
    if "lookups" in cfg:
        return _flag(cfg.get("lookups"))
    paiste = cfg.get("paiste")
    if isinstance(paiste, dict) and "lookups" in paiste:
        return _flag(paiste.get("lookups"))
    path = (home or Path.home()) / ".config" / "paiste" / "lookups"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return _flag(raw.strip().splitlines()[0] if raw.strip() else "")


def sf_checksum(id15: str) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
    suffix = []
    for chunk in range(3):
        flags = 0
        for bit in range(5):
            char = id15[chunk * 5 + bit]
            if "A" <= char <= "Z":
                flags += 1 << bit
        suffix.append(alphabet[flags])
    return id15 + "".join(suffix)


def valid_sf_id(value: str) -> bool:
    if not value or not value.isalnum():
        return False
    if len(value) == 18:
        return value[:3] in _PREFIX and sf_checksum(value[:15]) == value
    if len(value) == 15:
        return value[:3] in _PREFIX
    return False


def guard_select(query: str) -> str:
    """Allow one SELECT. Anything else is refused before a process starts."""
    text = " ".join((query or "").split())
    if not text or _WRITE.search(text) or not re.match(r"(?i)select\b", text):
        raise ValueError("not a select")
    return text


def find_anchors(text: str) -> list[Anchor]:
    """Record links, CRM ids, ticket ids, serials, and error text."""
    raw = text or ""
    found: list[Anchor] = []
    spans: list[tuple[int, int]] = []

    def add(kind: str, exact: str, start: int, end: int, obj: str = "", record_id: str = "") -> None:
        exact = (exact or "").strip()
        if not exact or any(exact == item.exact for item in found):
            return
        if any(not (end <= left or start >= right) for left, right in spans):
            return
        spans.append((start, end))
        found.append(Anchor(kind, exact, obj, record_id))

    for match in _LIGHTNING.finditer(raw):
        obj = match.group(2)
        record_id = match.group(3)
        if not valid_sf_id(record_id) or not re.fullmatch(r"[A-Za-z0-9_]{1,80}", obj):
            continue
        add("url", match.group(1), match.start(1), match.end(1), obj, record_id)
    for match in _SFID.finditer(raw):
        record_id = match.group(1)
        if not valid_sf_id(record_id):
            continue
        if any(record_id in item.exact for item in found if item.kind == "url"):
            continue
        add("sfid", record_id, match.start(1), match.end(1), _PREFIX.get(record_id[:3], ""), record_id)
    for match in _LABELED.finditer(raw):
        add("ticket", match.group(1), match.start(1), match.end(1))
    for match in _KEY.finditer(raw):
        add("ticket", match.group(1), match.start(1), match.end(1))
    for match in _SERIAL.finditer(raw):
        add("serial", match.group(1), match.start(1), match.end(1))
    for match in _ERROR.finditer(raw):
        add("error", match.group(1), match.start(1), match.end(1))
    for match in _ERROR_QUOTED.finditer(raw):
        add("error", match.group(1), match.start(1), match.end(1))
    return found


def _greeting(reply: str) -> str:
    match = re.match(r"(?i)\s*hey\s+([A-Za-z]+)\s+--", reply or "")
    if not match:
        return ""
    return "hey " + match.group(1) + " --"


def _is_raw_id(token: str) -> bool:
    if not token or not token.isalnum() or len(token) not in (15, 18):
        return False
    if valid_sf_id(token):
        return True
    return token[:3] in _PREFIX


def _human(anchors: list[Anchor]) -> list[Anchor]:
    return [anchor for anchor in anchors if anchor.kind not in {"url", "sfid"}]


def _join(bits: list[str]) -> str:
    if not bits:
        return ""
    if len(bits) == 1:
        return bits[0]
    if len(bits) == 2:
        return bits[0] + " and " + bits[1]
    return ", ".join(bits[:-1]) + ", and " + bits[-1]


def _focus(anchors: list[Anchor]) -> list[str]:
    """Human names and numbers. A link or a raw id becomes 'the asset', never the path."""
    spoken = [anchor.exact for anchor in _human(anchors)]
    if spoken:
        return spoken
    labels: list[str] = []
    for anchor in anchors:
        if anchor.obj and anchor.kind in {"url", "sfid"}:
            label = "the " + anchor.obj.lower()
            if label not in labels:
                labels.append(label)
    return labels


def _scrub(text: str) -> str:
    """Drop raw ids, lightning paths, and 'I have not' filler. Leave a real sentence alone."""
    out = _LIGHTNING.sub(" ", text or "")
    out = _SFID.sub(lambda match: " " if _is_raw_id(match.group(1)) else match.group(0), out)
    out = " ".join(out.split())
    parts = re.split(r"(?<=[.?!])\s+", out)
    kept = [part for part in parts if part and not re.search(r"(?i)\bi have not\b", part)]
    out = " ".join(kept).strip()
    out = re.sub(r"(?i)\bi'll open\s*,\s*", "", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def _broken(text: str) -> bool:
    body = text or ""
    if re.search(r"(?i)\bi'll open\b(?:\s*[,.]|\s*$)", body):
        return True
    if re.search(r"(?i)\b(?:name|owner|account|user) is\s*(?:[.,]|$)", body):
        return True
    if re.search(r"(?i)\bid\s*[.,]", body):
        return True
    for part in re.split(r"(?<=[.?!])\s+", body):
        words = re.findall(r"[A-Za-z']+", part)
        if not words or len(words) > 6:
            continue
        if re.search(r"(?i)\b(i'll|i|is|has|have|sits|check|found|assigning|want|failed|stuck|will|can|thanks)\b", part):
            continue
        return True
    return False


def _names(text: str, anchors: list[Anchor]) -> bool:
    body = text or ""
    for anchor in _human(anchors):
        if anchor.exact not in body:
            return False
    return True


def _natural(sources: str, anchors: list[Anchor], greet: str) -> str:
    """One plain sentence in the replier's words. Names the item. Does not claim a change."""
    prefix = (greet + " ") if greet else ""
    low_s = (sources or "").lower()
    human = _human(anchors)
    serials = [anchor.exact for anchor in human if anchor.kind == "serial"]
    errors = [anchor.exact for anchor in human if anchor.kind == "error"]
    tickets = [anchor.exact for anchor in human if anchor.kind == "ticket"]
    if "permission" in low_s:
        who = "the dealer's " if "dealer" in low_s else ""
        focus = _join((tickets or serials or errors or _focus(anchors))[:4]) or "the record"
        return f"{prefix}thanks, I'll check {who}permission set assignments on {focus} and get back to you."
    if serials and errors:
        where = (", " + tickets[0]) if tickets else ""
        return f"{prefix}I'll check the {errors[0]} error on {serials[0]}{where}."
    if tickets and not serials and not errors and "dealer login" in low_s:
        return f"{prefix}thanks, I'll check the dealer login on {_join(tickets)} and get back to you."
    named = _join(serials[:1] or errors[:1] or tickets[:1] or _focus(anchors)[:1])
    if named:
        return f"{prefix}thanks, I'll check {named} and get back to you."
    return f"{prefix}thanks, I'll check that and get back to you."


def _ticket_ask(who: str = "") -> str:
    label = (who or "").strip()
    if label and label.lower() != "unnamed":
        return (
            "that access change needs a helpdesk ticket -- "
            f"can you open one for the {label} login?"
        )
    return "that access change needs a helpdesk ticket -- can you open one?"


def _login_who(text: str) -> str:
    match = _LOGIN_THEIR.search(text or "") or _LOGIN_FOR.search(text or "")
    if not match:
        return ""
    who = match.group(1).strip()
    low = who.lower()
    if low in {"the", "their", "a", "an", "this", "that", "dealer"}:
        return ""
    if re.search(r"(?i)\b(permission|access|group|set|user|account)\b", who):
        return ""
    return who


def _reticket(text: str, greet: str) -> str:
    """Keep the cause; replace an access-change offer with the helpdesk ticket ask."""
    who = _login_who(text)
    ask = _ticket_ask(who)
    prefix = (greet + " ") if greet else ""
    parts = re.split(r"(?<=[.?!])\s+", (text or "").strip())
    kept = [part for part in parts if part and not _ACCESS_OFFER.search(part)]
    body = " ".join(kept).strip()
    if greet and body.lower().rstrip(" -") == greet.lower().rstrip(" -"):
        body = ""
    if not body:
        return prefix + ask
    if ask.lower() in body.lower():
        return body
    if body[-1] not in ".!?":
        body += "."
    return body + " " + ask


def _access_gate(text: str, sources: str, anchors: list[Anchor], facts: str, greet: str) -> str:
    """Never leave an access-change offer in the paste."""
    if not _ACCESS_OFFER.search(text or ""):
        return text
    greet = greet or _greeting(text)
    if (facts or "").strip():
        woven = _weave(sources, anchors, facts, greet)
        if woven and not _is_raw_paste(woven):
            return woven
    return _reticket(text, greet)


def _parse_facts(facts: str) -> dict:
    text = facts or ""
    records = []
    record_re = re.compile(
        r"(?i)\b(account|asset|case|contact|user|lead|opportunity)\s+"
        r"([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)\s+name is\s+"
        r"(.+?)(?:\s+owner is\s+([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?))?"
        r"(?:\s+account is\s+([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?))?\."
    )
    for match in record_re.finditer(text):
        records.append({
            "obj": match.group(1).lower(),
            "id": match.group(2),
            "name": (match.group(3) or "").strip(),
            "owner": (match.group(4) or "").strip(),
            "account": (match.group(5) or "").strip(),
        })
    accounts = {
        match.group(1): match.group(2).strip()
        for match in re.finditer(
            r"(?i)\baccount\s+([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)\s+name is\s+([^.]+)\.",
            text,
        )
    }
    users = {
        match.group(2): match.group(1).strip()
        for match in re.finditer(
            r"(?i)\bactive user\s+(.+?)\s+id\s+([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)\.",
            text,
        )
    }
    missing = [
        match.group(1)
        for match in re.finditer(
            r"(?i)\buser\s+([A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?)\s+has no permission set assignment and no permission set group\.",
            text,
        )
    ]
    assigned = [
        (match.group(1).strip(), match.group(2).strip(), match.group(3).strip())
        for match in re.finditer(
            r"(?i)\buser\s+(.+?)\s+permission set\s+(.+?)\s+permission set group\s+([^.]+)\.",
            text,
        )
    ]
    return {
        "records": records,
        "accounts": accounts,
        "users": users,
        "missing": missing,
        "assigned": assigned,
        "missing_record": re.search(r"(?i)\bwas not returned\.", text) is not None,
    }


def _weave(sources: str, anchors: list[Anchor], facts: str, greet: str) -> str:
    """Cause and fix in one or two sentences. Only names that were actually read."""
    parsed = _parse_facts(facts)
    if not (parsed["records"] or parsed["missing"] or parsed["assigned"] or parsed["accounts"]):
        return ""
    prefix = (greet + " ") if greet else ""
    low = (sources or "").lower()
    permission = re.search(r"\b(permission|permissions|access|visible|visibility)\b", low) is not None
    primary = next((row for row in parsed["records"] if row["obj"] != "account"), None)
    if primary is None and parsed["records"]:
        primary = parsed["records"][0]
    obj = primary["obj"] if primary else ""
    item = ""
    for exact in _focus(anchors):
        if obj and exact.lower().startswith(obj):
            item = exact
            break
    if not item:
        spoken = _focus(anchors)
        item = spoken[0] if spoken else ("the " + obj if obj else "the record")
    account_name = ""
    if primary and primary.get("account"):
        account_name = parsed["accounts"].get(primary["account"], "")
    if account_name.lower() == "unnamed":
        account_name = ""
    if permission and parsed["missing"] and not parsed["missing_record"] and primary and primary.get("name"):
        who = parsed["users"].get(parsed["missing"][0], "")
        if who and who.lower() != "unnamed":
            if account_name:
                head = f"{item} sits on the {account_name} account"
            else:
                head = item
            return (
                f"{prefix}{head}, and their {who} login has no permission set group. "
                f"{_ticket_ask(who)}"
            )
    if permission and parsed["assigned"] and not parsed["missing"] and primary and primary.get("name"):
        who, perm, group = parsed["assigned"][0]
        if _is_raw_id(who):
            who = parsed["users"].get(who, "")
        if who and who.lower() != "unnamed":
            have = []
            if perm and perm.lower() != "none":
                have.append("the " + perm + " permission set")
            if group and group.lower() != "none":
                have.append("the " + group + " group")
            what = " and ".join(have) if have else "a permission set"
            where = f" on the {account_name} account" if account_name else ""
            return f"{prefix}found it. {item} is{where}, and {who} has {what}."
    if primary and primary.get("name") and not parsed["missing_record"] and not _is_raw_id(primary["name"]):
        where = f" on the {account_name} account" if account_name else ""
        return f"{prefix}found it. {item} is {primary['name']}{where}."
    return ""


def concrete_reply(reply: str, sources: str, facts: str = "") -> str:
    """Name the item in a normal sentence. Leave a reply that already does that."""
    anchors = find_anchors(sources)
    body = (reply or "").strip()
    if not body:
        return body
    if not anchors and not (facts or "").strip():
        return _access_gate(body, sources, anchors, facts, _greeting(body))
    generic = _GENERIC.search(body) is not None
    done = _DONE.search(body) is not None
    cleaned = _scrub(body)
    have_facts = bool((facts or "").strip())
    sharp = (
        not generic
        and not done
        and bool(cleaned)
        and _names(cleaned, anchors)
        and not _broken(cleaned)
        and not _is_raw_paste(cleaned)
        and "i have not" not in cleaned.lower()
    )
    greet = _greeting(body)
    if sharp:
        return _access_gate(cleaned, sources, anchors, facts, greet)
    if have_facts:
        woven = _weave(sources, anchors, facts, greet)
        if woven and not _is_raw_paste(woven):
            return woven
    if anchors:
        return _access_gate(_natural(sources, anchors, greet), sources, anchors, facts, greet)
    return _access_gate(cleaned or body, sources, anchors, facts, greet)


def _is_raw_paste(text: str) -> bool:
    if "/lightning/" in (text or "").lower():
        return True
    return any(_is_raw_id(match.group(1)) for match in _SFID.finditer(text or ""))


def apply_facts(messages: list[dict], facts: str) -> list[dict]:
    """Put the read-only block at the front of the user turn. Empty facts add nothing."""
    block = (facts or "").strip()
    if not block:
        return messages
    note = (
        "Weave these facts into one or two natural sentences that give the cause. "
        "Use the human name or number, never a raw CRM id and never a /lightning/ path. "
        "If permission or access is missing, say that access change needs a helpdesk ticket. "
        "Do not offer, promise, or claim to assign a permission set or group, add or reactivate a user, "
        "grant access, or share. "
        "Do not claim a change was already made, and do not say that you have not changed anything. "
        "Do not invent a fact beyond this block.\n"
        + block
    )
    out = [dict(item) for item in messages]
    for item in out:
        if item.get("role") == "user":
            item["content"] = note + "\n\n" + str(item.get("content") or "")
            return out
    out.append({"role": "user", "content": note})
    return out


def _which_sf() -> str | None:
    return shutil.which("sf")


def _default_run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class CrmProvider(LookupProvider):
    name = "crm"

    def __init__(self, run=None, which=None):
        self._run = run or _default_run
        self._which = which or _which_sf

    def ready(self) -> bool:
        return self._which() is not None

    def facts(self, text: str, deadline: float) -> str:
        try:
            return self._facts(text or "", deadline)
        except (OSError, subprocess.TimeoutExpired, TimeoutError, ValueError, json.JSONDecodeError):
            return ""

    def _left(self, deadline: float) -> float:
        left = deadline - time.monotonic()
        if left <= 0.05:
            raise TimeoutError()
        return left

    def _argv_ok(self, argv: list[str]) -> bool:
        if len(argv) < 3 or Path(argv[0]).name != "sf":
            return False
        rest = argv[1:]
        if any(part.lower() in _BANNED_ARG for part in rest):
            return False
        return any(tuple(rest[: len(prefix)]) == prefix for prefix in _ALLOWED)

    def _call(self, argv: list[str], deadline: float) -> dict | None:
        if not self._argv_ok(argv):
            raise ValueError("not a read")
        if argv[1:3] == ["data", "query"]:
            try:
                query = argv[argv.index("--query") + 1]
            except (ValueError, IndexError) as exc:
                raise ValueError("not a select") from exc
            guard_select(query)
        done = self._run(argv, self._left(deadline))
        if done.returncode != 0:
            return None
        doc = json.loads(done.stdout or "{}")
        if not isinstance(doc, dict):
            return None
        status = doc.get("status", 0)
        if status not in (0, "0", None):
            return None
        return doc

    def _rows(self, doc: dict | None) -> list[dict] | None:
        if doc is None:
            return None
        result = doc.get("result", doc)
        if isinstance(result, dict) and isinstance(result.get("records"), list):
            return [row for row in result["records"] if isinstance(row, dict)]
        if isinstance(result, dict) and (result.get("Id") or result.get("id") or result.get("alias")):
            return [result]
        if isinstance(result, list):
            return [row for row in result if isinstance(row, dict)]
        return []

    def _org_ok(self, deadline: float) -> bool:
        doc = self._call(["sf", "org", "display", "--json"], deadline)
        rows = self._rows(doc)
        if not rows:
            return False
        row = rows[0]
        return bool(row.get("id") or row.get("Id") or row.get("alias") or row.get("username"))

    def _targets(self, text: str) -> list[Anchor]:
        picked: list[Anchor] = []
        seen: set[str] = set()
        for anchor in find_anchors(text):
            if anchor.kind not in {"url", "sfid"} or not anchor.record_id or not anchor.obj:
                continue
            if anchor.record_id in seen:
                continue
            seen.add(anchor.record_id)
            picked.append(anchor)
            if len(picked) == 3:
                break
        return picked

    def _clean(self, value: object) -> str:
        if not isinstance(value, (str, int, float, bool)):
            return ""
        text = str(value).strip()
        if not text or "@" in text or len(text) > 80:
            return ""
        return text

    def _record_line(self, anchor: Anchor, row: dict) -> str:
        name = self._clean(row.get("Name"))
        owner = self._clean(row.get("OwnerId"))
        account = self._clean(row.get("AccountId"))
        bits = [anchor.obj.lower(), anchor.record_id]
        if name:
            bits.append("name is " + name)
        if owner:
            bits.append("owner is " + owner)
        if account:
            bits.append("account is " + account)
        return " ".join(bits) + "."

    def _facts(self, text: str, deadline: float) -> str:
        targets = self._targets(text)
        if not targets or not self._org_ok(deadline):
            return ""
        lines: list[str] = []
        owners: list[str] = []
        accounts: list[str] = []
        for anchor in targets:
            doc = self._call(
                [
                    "sf", "data", "get", "record",
                    "--sobject", anchor.obj,
                    "--record-id", anchor.record_id,
                    "--json",
                ],
                deadline,
            )
            rows = self._rows(doc)
            if rows is None:
                return ""
            if not rows:
                lines.append(anchor.obj.lower() + " " + anchor.record_id + " was not returned.")
                continue
            row = rows[0]
            lines.append(self._record_line(anchor, row))
            owner = self._clean(row.get("OwnerId"))
            account = self._clean(row.get("AccountId"))
            if owner and valid_sf_id(owner):
                owners.append(owner)
            if account and valid_sf_id(account):
                accounts.append(account)
        if not _asks_permission(text):
            return " ".join(lines)[:CAP]
        for account in accounts[:2]:
            doc = self._call(
                ["sf", "data", "query", "--query", guard_select(
                    "SELECT Id, Name FROM Account WHERE Id = '" + account + "'"
                ), "--json"],
                deadline,
            )
            rows = self._rows(doc)
            if rows is None:
                return ""
            if rows:
                name = self._clean(rows[0].get("Name")) or "unnamed"
                lines.append("account " + account + " name is " + name + ".")
        user_ids = []
        if owners or accounts:
            where = []
            if owners:
                where.append("Id = '" + owners[0] + "'")
            if accounts:
                where.append("Contact.AccountId = '" + accounts[0] + "'")
            query = (
                "SELECT Id, Name, IsActive FROM User WHERE IsActive = true AND ("
                + " OR ".join(where)
                + ") LIMIT 10"
            )
            doc = self._call(
                ["sf", "data", "query", "--query", guard_select(query), "--json"],
                deadline,
            )
            rows = self._rows(doc)
            if rows is None:
                return ""
            for row in rows:
                uid = self._clean(row.get("Id"))
                name = self._clean(row.get("Name")) or "unnamed"
                if uid:
                    user_ids.append(uid)
                    lines.append("active user " + name + " id " + uid + ".")
        if not user_ids and owners:
            user_ids = owners[:3]
        if user_ids:
            quoted = ", ".join("'" + uid + "'" for uid in user_ids[:10])
            query = (
                "SELECT AssigneeId, Assignee.Name, PermissionSet.Label, PermissionSetGroup.MasterLabel "
                "FROM PermissionSetAssignment WHERE AssigneeId IN (" + quoted + ") LIMIT 40"
            )
            doc = self._call(
                ["sf", "data", "query", "--query", guard_select(query), "--json"],
                deadline,
            )
            rows = self._rows(doc)
            if rows is None:
                return ""
            if not rows:
                for uid in user_ids[:10]:
                    lines.append(
                        "user " + uid + " has no permission set assignment and no permission set group."
                    )
            else:
                seen_users = set()
                for row in rows:
                    uid = self._clean(row.get("AssigneeId")) or "unknown"
                    seen_users.add(uid)
                    assignee = row.get("Assignee") if isinstance(row.get("Assignee"), dict) else {}
                    who = self._clean(assignee.get("Name")) or uid
                    perm = row.get("PermissionSet") if isinstance(row.get("PermissionSet"), dict) else {}
                    group = row.get("PermissionSetGroup") if isinstance(row.get("PermissionSetGroup"), dict) else {}
                    label = self._clean(perm.get("Label")) or "none"
                    group_label = self._clean(group.get("MasterLabel")) or "none"
                    lines.append(
                        "user " + who + " permission set " + label + " permission set group " + group_label + "."
                    )
                for uid in user_ids:
                    if uid not in seen_users:
                        lines.append(
                            "user " + uid + " has no permission set assignment and no permission set group."
                        )
        return " ".join(lines)[:CAP]


def _asks_permission(text: str) -> bool:
    return re.search(
        r"(?i)\b(permission|permissions|access|can't see|cannot see|cant see|not visible|visibility)\b",
        text or "",
    ) is not None


def providers() -> list[LookupProvider]:
    return [CrmProvider()]


_EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![\w-])")
# Dealer numbers are 8 digits and start with 0 (00000002). Plain 8-digit runs elsewhere are not taken.
_DEALER_LABELED = re.compile(
    r"(?i)\b(?:dealer|account)\s*(?:number|no\.?|num|#)?\s*[:#-]?\s*(0\d{4,7})\b"
)
_DEALER_BARE = re.compile(r"(?<![\d/.$-])(0{4,7}\d{1,4})(?![\d/.%-])")
_BULLETIN = re.compile(r"(?i)\bbulletins?\b")
_BULLETIN_LIST = "Bulletin_Contacts"
DIR_TIMEOUT_S = 25.0
DIR_CAP = 3500


_HEADER = re.compile(r"(?im)^[ \t>]*(?:from|to|cc|bcc|sent|date|subject|reply-to)\s*:.*$")
_SUBJECT_NOUN = re.compile(r"(?i)\b(?:service account|account|mailbox|address|contact|user|email address)\b")
_SIGLINE = re.compile(r"(?i)\b(?:email|e-mail|mobile|phone|tel|fax)\s*[:|]")


def find_emails(text: str, limit: int = 3) -> list[str]:
    """Addresses the message talks about, only those written inside a sentence. Header lines
    (From, To, Cc), <angle> addresses, signature lines and an address alone on its line name who
    wrote to whom, not what the ask is about."""
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in (text or "").splitlines():
        if _HEADER.match(raw) or _SIGLINE.search(raw) or re.search(r"(?i)\b(?:from|to|cc)\s*:", raw):
            continue
        line = re.sub(r"<[^<>]*@[^<>]*>", " ", raw)
        found = [m.group(1).strip(".").lower() for m in _EMAIL.finditer(line)]
        if not found:
            continue
        rest = re.sub(r"[()\[\],;:\"']", " ", _EMAIL.sub(" ", line))
        rest = re.sub(r"(?i)\b(?:online|offline|available|away|busy)\b\s*$", " ", rest.strip())
        if len(re.findall(r"[A-Za-z]{2,}", rest)) < 4:
            continue
        for email in found:
            if email not in seen:
                seen.add(email)
                candidates.append((email, line))
    # When one mention is named as the subject ("service account (x@...)"), look that one up only.
    named = [e for e, line in candidates if _SUBJECT_NOUN.search(line)]
    picked = named or [e for e, _ in candidates]
    return picked[:limit]


def find_dealer_numbers(text: str, limit: int = 2) -> list[str]:
    out: list[str] = []
    for pattern in (_DEALER_LABELED, _DEALER_BARE):
        for match in pattern.finditer(text or ""):
            num = match.group(1)
            if len(num) < 8:
                num = num.zfill(8)
            if num not in out:
                out.append(num)
            if len(out) >= limit:
                return out
    return out


def _soql_str(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _paiste(cfg: dict | None) -> dict:
    p = (cfg or {}).get("paiste")
    return p if isinstance(p, dict) else {}


class DirectoryLookup:
    """Read-only CRM lookups by email address or dealer number.

    Contact by email (deleted rows included) and its account; account by dealer number and its
    contacts; when the thread is about bulletins, the "Bulletin Contacts" list view filters and
    whether each contact meets them. SELECT and GET only. Any failure returns no text.
    """

    def __init__(self, cfg: dict | None = None, run=None, which=None):
        self.cfg = cfg or {}
        self.crm = CrmProvider(run=run, which=which)
        paiste = _paiste(cfg)
        self.org = str(paiste.get("lookup_org") or os.environ.get("PAISTY_LOOKUP_ORG") or "").strip()
        self.ssh = str(paiste.get("lookup_ssh") or os.environ.get("PAISTY_LOOKUP_SSH") or "").strip()
        self._org_checked = False

    # -- transport -----------------------------------------------------------------
    def _argv(self, rest: list[str]) -> list[str]:
        argv = ["sf"] + rest
        if self.org and "-o" not in rest and "--target-org" not in rest and rest[:2] != ["org", "list"]:
            argv += ["-o", self.org]
        if self.ssh:
            remote = "export PATH=/opt/homebrew/bin:/usr/local/bin:$PATH; " + " ".join(shlex.quote(a) for a in argv)
            return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", self.ssh, remote]
        return argv

    @staticmethod
    def _rest_ok(rest: list[str]) -> bool:
        if tuple(rest[:3]) != ("api", "request", "rest") or len(rest) < 4:
            return False
        url = rest[3]
        if not re.fullmatch(r"/services/data/v\d+\.\d+/sobjects/Contact/listviews(?:/[A-Za-z0-9]{15,18}/describe)?", url):
            return False
        for i, part in enumerate(rest):
            if part in ("-X", "--method") and (i + 1 >= len(rest) or rest[i + 1].upper() != "GET"):
                return False
            if part in ("-b", "--body", "-f", "--file"):
                return False
        return True

    def _exec(self, rest: list[str], deadline: float) -> object:
        if tuple(rest[:3]) == ("api", "request", "rest"):
            if not self._rest_ok(rest):
                raise ValueError("not a read")
        else:
            probe = ["sf"] + rest
            if not self.crm._argv_ok(probe):
                raise ValueError("not a read")
            if rest[:2] == ["data", "query"]:
                guard_select(rest[rest.index("--query") + 1])
        left = deadline - time.monotonic()
        if left <= 0.05:
            raise TimeoutError()
        done = self.crm._run(self._argv(rest), left)
        if done.returncode != 0:
            return None
        text = done.stdout or ""
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [-1])
        if start < 0:
            return None
        doc = json.loads(text[start:])
        if isinstance(doc, dict) and doc.get("status", 0) not in (0, "0", None):
            return None
        return doc

    def query(self, soql: str, deadline: float, all_rows: bool = False) -> list[dict] | None:
        rest = ["data", "query", "--query", guard_select(soql), "--json"]
        if all_rows:
            rest.append("--all-rows")
        doc = self._exec(rest, deadline)
        if doc is None:
            return None
        return self.crm._rows(doc if isinstance(doc, dict) else None)

    def _model_host(self) -> str:
        """No sf on this machine: use the ssh host of a configured ssh model (the ssh host), if any."""
        models = _paiste(self.cfg).get("models")
        for item in (models.values() if isinstance(models, dict) else []):
            if isinstance(item, dict) and item.get("via") == "ssh" and str(item.get("ssh_host") or "").strip():
                return str(item["ssh_host"]).strip()
        return ""

    def _pick_org(self, deadline: float) -> None:
        """No org configured: use the local default org, else the one connected prod org. When this
        machine has no sf or no orgs, try the ssh host of a configured ssh model (the ssh host)."""
        if self._org_checked:
            return
        self._org_checked = True
        # An explicit lookup_org still needs a machine that can run sf; a machine whose sf is a
        # broken wrapper (no node) falls through to the ssh host like one with no sf at all.
        for hop in ([self.ssh] if self.ssh else ["", self._model_host()]):
            self.ssh = hop
            if hop == "" and not self._local_sf_runs():
                continue
            try:
                doc = self._exec(["org", "display", "--json"], deadline)
                if isinstance(doc, dict) and isinstance(doc.get("result"), dict) and doc["result"].get("username"):
                    return
                listed = self._exec(["org", "list", "--json"], deadline)
            except (OSError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError):
                continue
            result = listed.get("result") if isinstance(listed, dict) else None
            if not isinstance(result, dict):
                continue
            prod: set[str] = set()
            for group in result.values():
                if not isinstance(group, list):
                    continue
                for org in group:
                    if not isinstance(org, dict) or org.get("connectedStatus") != "Connected":
                        continue
                    alias = str(org.get("alias") or "")
                    if alias.endswith("-prod") and not alias.endswith("-prod-svc"):
                        prod.add(alias)
            if self.org:
                return  # configured org, on a machine (or ssh host) that answered
            if len(prod) == 1:
                self.org = next(iter(prod))
                return
        self.ssh = ""

    def _local_sf_runs(self) -> bool:
        if not self.crm._which():
            return False
        try:
            done = self.crm._run(["sf", "--version"], 10.0)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0

    # -- lookups -------------------------------------------------------------------
    def facts(self, text: str, deadline: float) -> str:
        emails = find_emails(text)
        dealers = find_dealer_numbers(text)
        if not emails and not dealers:
            return ""
        try:
            self._pick_org(deadline)
            return self._facts(text, emails, dealers, deadline)
        except (OSError, subprocess.TimeoutExpired, TimeoutError, ValueError, json.JSONDecodeError):
            return ""

    def _facts(self, text: str, emails: list[str], dealers: list[str], deadline: float) -> str:
        lines: list[str] = []
        bulletin = bool(_BULLETIN.search(text or ""))
        contact_fields = (
            "Id, Name, Email, IsDeleted, AccountId, Account.Name, Account.Dealer_Number__c, "
            "Contact_Status__c, RecordTypeId, RecordType.Name, Opt_in_for_bulletins__c, "
            "MailingCountryCode, HasOptedOutOfEmail, LastModifiedDate"
        )
        seen_contacts: dict[str, dict] = {}
        missing_emails: list[str] = []
        for email in emails:
            rows = self.query(
                "SELECT " + contact_fields + " FROM Contact WHERE Email = " + _soql_str(email) + " LIMIT 5",
                deadline, all_rows=True)
            if rows is None:
                continue
            if not rows:
                lines.append("CRM contact with email " + email
                             + ": none found, including deleted contacts.")
                missing_emails.append(email)
                continue
            for row in rows:
                seen_contacts[str(row.get("Id"))] = row
                lines.append(self._contact_line(row, prefix="CRM contact with email " + email))
        for dealer in dealers:
            rows = self.query(
                "SELECT Id, Name, Dealer_Number__c, RecordType.Name, Status__c FROM Account WHERE Dealer_Number__c = "
                + _soql_str(dealer) + " LIMIT 5", deadline)
            if rows is None:
                continue
            if not rows:
                lines.append("CRM account with dealer number " + dealer + ": none found.")
                continue
            for acct in rows[:3]:
                rt = acct.get("RecordType") if isinstance(acct.get("RecordType"), dict) else {}
                lines.append(
                    "CRM account with dealer number " + dealer + ": " + str(acct.get("Name") or "unnamed")
                    + " (record type " + str(rt.get("Name") or "?") + ", status " + str(acct.get("Status__c") or "?") + ")."
                )
                cons = self.query(
                    "SELECT " + contact_fields + " FROM Contact WHERE AccountId = " + _soql_str(str(acct.get("Id")))
                    + " LIMIT 15", deadline, all_rows=True)
                if cons is None:
                    lines.append("  contacts on that account: lookup did not complete.")
                    continue
                if not cons:
                    lines.append("  contacts on that account: none.")
                    continue
                lines.append("  contacts on that account (" + str(len(cons)) + "):")
                for row in cons:
                    seen_contacts.setdefault(str(row.get("Id")), row)
                    lines.append("  - " + self._contact_line(row))
        if bulletin:
            lines.extend(self._bulletin(missing_emails, seen_contacts, deadline))
        body = "\n".join(line for line in lines if line.strip())
        if len(body) > DIR_CAP:
            body = body[:DIR_CAP].rsplit("\n", 1)[0]
        return body

    @staticmethod
    def _g(row: dict, *path: str) -> str:
        cur: object = row
        for key in path:
            if not isinstance(cur, dict):
                return ""
            cur = cur.get(key)
        if cur is None or isinstance(cur, (dict, list)):
            return ""
        return str(cur)

    def _contact_line(self, row: dict, prefix: str = "") -> str:
        bits = [str(row.get("Name") or "unnamed")]
        if row.get("Email"):
            bits.append(str(row.get("Email")))
        acct = self._g(row, "Account", "Name")
        dealer = self._g(row, "Account", "Dealer_Number__c")
        if acct:
            bits.append("account " + acct + (" (dealer " + dealer + ")" if dealer else ""))
        rt = self._g(row, "RecordType", "Name")
        if rt:
            bits.append("record type " + rt)
        bits.append("contact status " + (self._g(row, "Contact_Status__c") or "blank"))
        bits.append("opt in for bulletins " + (self._g(row, "Opt_in_for_bulletins__c") or "blank"))
        bits.append("mailing country " + (self._g(row, "MailingCountryCode") or "blank"))
        bits.append("email opt out " + ("true" if row.get("HasOptedOutOfEmail") else "false"))
        if row.get("IsDeleted"):
            bits.append("DELETED")
        line = "; ".join(bits)
        return (prefix + ": " + line) if prefix else line

    # -- bulletin list view ----------------------------------------------------------
    def _bulletin(self, emails: list[str], contacts: dict[str, dict], deadline: float) -> list[str]:
        views = self.query(
            "SELECT Id, Name FROM ListView WHERE SobjectType = 'Contact' AND DeveloperName = '" + _BULLETIN_LIST + "'",
            deadline)
        if not views:
            return []
        view_id = str(views[0].get("Id") or "")
        if not re.fullmatch(r"[A-Za-z0-9]{15,18}", view_id):
            return []
        doc = self._exec(
            ["api", "request", "rest",
             "/services/data/v62.0/sobjects/Contact/listviews/" + view_id + "/describe", "-X", "GET"],
            deadline)
        if not isinstance(doc, dict):
            return []
        where = doc.get("whereCondition")
        filters = _flatten_where(where)
        if not filters:
            return []
        out = ['CRM list view "Bulletin Contacts" (Contact) filters: ' + filters + "."]
        fields = _where_fields(where)
        for email in emails:
            out.append("No CRM contact has email " + email
                       + ", so it is not on the Bulletin Contacts list.")
        if not contacts:
            return out
        # Re-read the contacts with every field the list view filters on.
        ids = [cid for cid in contacts if re.fullmatch(r"[A-Za-z0-9]{15,18}", cid)][:15]
        rows = list(contacts.values())
        extra = [f for f in fields if "__r" not in f and f not in ("Id",)]
        if ids and extra:
            got = self.query(
                "SELECT Id, " + ", ".join(sorted(set(extra + ["Name", "Email", "RecordType.Name"]))) + " FROM Contact WHERE Id IN ("
                + ", ".join(_soql_str(i) for i in ids) + ")", deadline, all_rows=True)
            if got:
                rows = got
        for row in rows:
            ok, why = _meets(where, row)
            who = str(row.get("Name") or "unnamed")
            if row.get("Email"):
                who += " (" + str(row.get("Email")) + ")"
            if ok is None:
                out.append("  " + who + ": could not evaluate against the Bulletin Contacts filters.")
            elif ok:
                out.append("  " + who + ": meets the Bulletin Contacts filters.")
            else:
                uniq = list(dict.fromkeys(why))
                out.append("  " + who + ": does not meet the Bulletin Contacts filters (" + "; ".join(uniq) + ").")
        return out


def _cond_text(c: dict) -> str:
    vals = c.get("values") or []
    vals = [str(v).strip("'") for v in vals]
    op = str(c.get("operator") or "")
    words = {"equals": "=", "notEqual": "!=", "includes": "includes", "excludes": "excludes",
             "lessThan": "<", "greaterThan": ">", "contains": "contains"}.get(op, op)
    return str(c.get("field") or "") + " " + words + " " + ", ".join(vals)


def _flatten_where(c: object) -> str:
    if not isinstance(c, dict):
        return ""
    if "conditions" in c:
        conj = " " + str(c.get("conjunction") or "and").upper() + " "
        parts = [_flatten_where(x) for x in c.get("conditions") or []]
        parts = [p for p in parts if p]
        text = conj.join(parts)
        return "(" + text + ")" if len(parts) > 1 else text
    return _cond_text(c)


def _where_fields(c: object) -> list[str]:
    if not isinstance(c, dict):
        return []
    if "conditions" in c:
        out: list[str] = []
        for x in c.get("conditions") or []:
            out.extend(_where_fields(x))
        return out
    f = str(c.get("field") or "")
    return [f] if f else []


def _meets(c: object, row: dict) -> tuple[bool | None, list[str]]:
    """Evaluate a list-view whereCondition against a contact row. None = cannot evaluate."""
    if not isinstance(c, dict):
        return None, []
    if "conditions" in c:
        conj = str(c.get("conjunction") or "and").lower()
        results = [_meets(x, row) for x in c.get("conditions") or []]
        if any(r[0] is None for r in results):
            return None, [w for r in results for w in r[1]]
        ok = all(r[0] for r in results) if conj == "and" else any(r[0] for r in results)
        why = [w for r in results for w in r[1]]
        return ok, why
    field = str(c.get("field") or "")
    if not field or "." in field:
        return None, []
    op = str(c.get("operator") or "")
    vals = [str(v).strip("'") for v in (c.get("values") or [])]
    raw = row.get(field)
    if isinstance(raw, bool):
        have = "true" if raw else "false"
    elif raw is None:
        have = ""
    else:
        have = str(raw)
    want = [v.lower() for v in vals]
    if op == "equals":
        ok = have.lower() in want
    elif op == "notEqual":
        ok = have.lower() not in want
    elif op == "includes":
        parts = [p.strip().lower() for p in have.split(";")]
        ok = any(v in parts for v in want)
    else:
        return None, []
    shown = have or "blank"
    if field == "RecordTypeId" and isinstance(row.get("RecordType"), dict) and row["RecordType"].get("Name"):
        shown = str(row["RecordType"]["Name"])
    label = _FIELD_LABELS.get(field, field)
    return ok, ([] if ok else [label + " is " + shown])


_FIELD_LABELS = {
    "Contact_Status__c": "contact status",
    "RecordTypeId": "record type",
    "Opt_in_for_bulletins__c": "opt in for bulletins",
    "MailingCountryCode": "mailing country",
    "HasOptedOutOfEmail": "email opt out",
}


def collect_facts(
    text: str,
    timeout_s: float = TIMEOUT_S,
    found: list[LookupProvider] | None = None,
) -> str:
    """One capped block, or empty when nothing read-only came back in time."""
    deadline = time.monotonic() + timeout_s
    ready = found if found is not None else [item for item in providers() if item.ready()]
    if not ready:
        return ""
    chunks: list[str] = []
    try:
        for provider in ready:
            if time.monotonic() >= deadline:
                return ""
            piece = provider.facts(text, deadline).strip()
            if piece:
                chunks.append(piece)
    except (OSError, subprocess.TimeoutExpired, TimeoutError, ValueError, json.JSONDecodeError):
        return ""
    if not chunks:
        return ""
    body = "\n".join(chunks).strip()
    if len(body) > CAP:
        cut = body[:CAP]
        body = cut.rsplit("\n", 1)[0].strip() or cut.strip()
    return FACTS_LABEL + "\n" + body


_OFFER_SENTENCE = re.compile(
    r"(?i)^\s*(?:(?:want|would you like) me to\b|should i\b|do you want me to\b|let me know if you(?:'d| would) like me to\b"
    r"|i(?:'ll| will| can)\s+(?:check|look|confirm|verify|dig|investigate|review)\b)[^.?!\n]*[.?!]?\s*$"
)


def drop_lookup_offers(reply: str, facts: str) -> str:
    """When a read-only lookup already answered, drop a closing offer to check/look into it."""
    body = (reply or "").strip()
    if not body or not (facts or "").strip():
        return reply
    paras = body.split("\n")
    # Work from the end: drop trailing offer sentences/lines, keep everything before.
    while paras:
        last = paras[-1].strip()
        if not last:
            paras.pop()
            continue
        sentences = re.split(r"(?<=[.?!])\s+", last)
        if sentences and all(_OFFER_SENTENCE.match(x) for x in sentences if x.strip()):
            paras.pop()
            continue
        if len(sentences) > 1 and _OFFER_SENTENCE.match(sentences[-1]):
            paras[-1] = " ".join(sentences[:-1]).rstrip()
            continue
        break
    out = "\n".join(paras).strip()
    return out if out else reply


def directory_facts(cfg: dict | None, text: str, home: Path | None = None,
                    timeout_s: float = DIR_TIMEOUT_S) -> str:
    """Read-only CRM facts for email addresses and dealer numbers in the thread.
    Off unless lookups are on. Empty on any miss or error."""
    if not lookups_enabled(cfg, home):
        return ""
    if not find_emails(text) and not find_dealer_numbers(text):
        return ""
    try:
        body = DirectoryLookup(cfg).facts(text, time.monotonic() + timeout_s).strip()
    except Exception:  # a lookup failure must never stop the draft
        return ""
    if not body:
        return ""
    return FACTS_LABEL + "\n" + body


def facts_for_draft(cfg: dict | None, text: str, home: Path | None = None) -> str:
    if not lookups_enabled(cfg, home):
        return ""
    try:
        base = collect_facts(text)
    except (OSError, subprocess.TimeoutExpired, TimeoutError, ValueError, json.JSONDecodeError):
        base = ""
    extra = directory_facts(cfg, text, home)
    if base and extra:
        return base + "\n" + extra.split("\n", 1)[1]
    return base or extra
