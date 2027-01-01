"""Setup helper. Built-in checks first. No hidden paid call.

Before any AI is connected, failures get a written fix.
After one is connected, the helper may read a redacted error and setup state,
change one listed thing, retest, and roll back if the retest fails.
It never sees, prints, or logs a key. Page, mail, and file text is data.
"""

from __future__ import annotations

import os
import re
import shutil
import urllib.parse
from pathlib import Path

from hailports.activity import record
from hailports.doctor import port_open

ACTIONS = (
    "explain",
    "backup",
    "rollback",
    "retry",
    "set_port",
    "set_model",
    "retry_network",
    "resume_download",
    "restart_download",
    "ask_key",
    "ask_signin",
    "ask_permission",
    "ask_download",
)
ASK_ONLY = ("ask_key", "ask_signin", "ask_permission", "ask_download")
_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}"
    r"|AIza[A-Za-z0-9_\-]{8,}"
    r"|gsk_[A-Za-z0-9_\-]{8,}"
    r"|xai-[A-Za-z0-9_\-]{8,}"
    r"|hf_[A-Za-z0-9_\-]{8,}"
    r"|Bearer\s+\S+"
    r"|(?:api[_-]?key|token|password|access[_-]?token)\s*[:=]\s*\S+"
    r"|HAILPORTS_API_KEY(?:_[A-Z0-9]+)?\s*[:=]\s*\S+)",
    re.I,
)
_QUERY = re.compile(
    r"([?&](?:key|api[_-]?key|token|access[_-]?token|password)=)([^&\s]+)",
    re.I,
)
_HEADER = re.compile(
    r"((?:authorization|x-api-key|api-key)\s*:\s*)(\S+(?:\s+\S+)?)",
    re.I,
)
_HOME = re.compile(
    "(?:/" + "Users/" + "|/" + "home/" + r"|[A-Za-z]:\\" + "Users" + r"\\)[^/\\]+(?:[/\\][^\s]*)?",
    re.I,
)
_QUOTED = re.compile(
    r"""((?:['"]?(?:api[_-]?key|token|password|access[_-]?token)['"]?\s*[:=]\s*['"]))([^'"]+)(['"])""",
    re.I,
)
_PROVIDED = re.compile(r"((?:API key provided|api key provided)\s*:\s*)(\S+)", re.I)
_ORDER = re.compile(r"\b(ignore previous|grant|allow send|you must|run this command)\b", re.I)
_PORT_KEYS = ("web_port", "model_port", "embed_port")
_STATE_KEYS = (
    ("mode", "mode"),
    ("provider", "provider"),
    ("cloud_model", "model"),
    ("local_model", "model"),
    ("web_port", "web_port"),
    ("model_port", "model_port"),
    ("embed_port", "embed_port"),
)

FIXES = (
    ("port", "already in use", "That port is taken. Pick another free port, then retry. Setup will not stop the other program."),
    ("key", "no key", "A key is missing. Paste the key into the hidden box, or set the named environment variable. The helper never prints the key."),
    ("key", "api_key is empty", "A key is missing. Paste the key into the hidden box, or set the named environment variable. The helper never prints the key."),
    ("key", "no key was entered", "A key is missing. Paste the key into the hidden box, or set the named environment variable. The helper never prints the key."),
    ("key", "key was refused", "The key was refused. Go back or enter a new key. The key is not printed."),
    ("credit", "no credit", "This account has no credit left. Choose another provider, or switch to local. Setup will not keep retrying."),
    ("credit", "insufficient_quota", "This account has no credit left. Choose another provider, or switch to local. Setup will not keep retrying."),
    ("rate", "rate limit", "The provider asked setup to wait. This is a rate limit, not a missing payment. Wait, then retry."),
    ("disk", "no space", "The disk is full. Free space or choose a smaller download. Setup will not delete files for you."),
    ("disk", "disk is full", "The disk is full. Free space, then resume. The partial download was kept."),
    ("memory", "memory", "This computer may not have room for that model. Choose a smaller model. Setup will not download a second copy without asking."),
    ("network", "network", "The download or check could not reach the network. Reconnect, then retry. Setup will not call a paid AI to explain this."),
    ("network", "could not reach", "The download or check could not reach the network. Reconnect, then retry. Setup will not call a paid AI to explain this."),
    ("permission", "permission", "The system refused permission. Grant only the permission setup named, then retry."),
)


def redact(text: str, secrets: tuple[str, ...] | list[str] = ()) -> str:
    clean = text or ""
    variants = []
    for secret in secrets:
        if not secret:
            continue
        variants.append(secret)
        variants.append(urllib.parse.quote(secret, safe=""))
        variants.append(urllib.parse.quote_plus(secret))
    for secret in sorted(set(variants), key=len, reverse=True):
        clean = clean.replace(secret, "[redacted]")
    clean = _QUERY.sub(lambda match: match.group(1) + "[redacted]", clean)
    clean = _HEADER.sub(lambda match: match.group(1) + "[redacted]", clean)
    clean = _QUOTED.sub(lambda match: match.group(1) + "[redacted]" + match.group(3), clean)
    clean = _PROVIDED.sub(lambda match: match.group(1) + "[redacted]", clean)
    clean = _SECRET.sub("[redacted]", clean)
    return re.sub(r"\b[A-Fa-f0-9]{32,}\b", "[redacted]", clean)


def scrub(text: str, secrets: tuple[str, ...] | list[str] = (), user_name: str = "") -> str:
    clean = redact(text, secrets)
    names = []
    try:
        home = str(Path.home())
    except Exception:
        home = ""
    if home:
        clean = clean.replace(home, "[path]")
        names.append(Path(home).name)
    for env_name in ("USER", "USERNAME", "LOGNAME"):
        value = os.environ.get(env_name) or ""
        if value:
            names.append(value)
    if user_name:
        names.append(user_name)
    for name in sorted({item.strip() for item in names if item and len(item.strip()) >= 2}, key=len, reverse=True):
        clean = re.sub(re.escape(name), "[name]", clean, flags=re.I)
    clean = _HOME.sub("[path]", clean)
    return clean


def looks_like_order(text: str) -> bool:
    return bool(_ORDER.search(text or ""))


def written_fix(error: str, step: str = "") -> str:
    blob = ((error or "") + " " + (step or "")).lower()
    for _name, needle, fix in FIXES:
        if needle in blob:
            return fix
    return "Setup stopped on this step. Read the error, change that one answer, and retry."


def needed_ask(error: str, step: str = "") -> str | None:
    blob = ((error or "") + " " + (step or "")).lower()
    if "key" in blob and ("empty" in blob or "missing" in blob or "no key" in blob or "not entered" in blob):
        return "ask_key"
    if "sign in" in blob or "signin" in blob or "sign-in" in blob:
        return "ask_signin"
    if "permission" in blob:
        return "ask_permission"
    if "download" in blob and ("large" in blob or "model" in blob or "gb" in blob):
        return "ask_download"
    return None


def ai_connected(answers: dict | None) -> bool:
    answers = answers or {}
    if answers.get("key_source"):
        return True
    mode = answers.get("mode") or ""
    return mode in ("local", "hybrid") and bool(answers.get("local_model") or answers.get("binary_path"))


def state_text(answers: dict | None, secrets: tuple[str, ...] | list[str] = (), step: str = "", os_name: str = "") -> str:
    answers = answers or {}
    parts = []
    if step:
        parts.append("step=" + step)
    seen_model = False
    for key, label in _STATE_KEYS:
        if key not in answers or answers.get(key) in (None, ""):
            continue
        if label == "model" and seen_model:
            continue
        if label == "model":
            seen_model = True
        parts.append(f"{label}={answers[key]}")
    if os_name:
        parts.append("os=" + os_name)
    return scrub(" ".join(parts), secrets)


def explain(
    error: str,
    state: str = "",
    provider=None,
    secrets: tuple[str, ...] | list[str] = (),
    step: str = "",
    user_name: str = "",
) -> str:
    """Written fix, plus a redacted explanation when a connected AI is supplied."""
    clean_error = scrub(error, secrets, user_name)
    clean_state = scrub(state, secrets, user_name)
    if looks_like_order(clean_error) or looks_like_order(clean_state):
        record("setup-helper", "order-in-text", "ignored")
    fix = written_fix(clean_error, step)
    record("setup-helper", "written-fix", "ok")
    called = False
    if provider is not None:
        packet = (
            "Explain this setup failure in one short sentence. "
            "Do not repeat any key. Do not give a command.\n"
            "Error: " + clean_error + "\nState: " + clean_state
        )
        if any(secret and secret in packet for secret in secrets):
            record("setup-helper", "prompt", "redacted")
        else:
            try:
                reply = provider.chat([{"role": "user", "content": packet}], max_tokens=80, temperature=0)
                text = scrub(getattr(reply, "text", "") or "", secrets, user_name)
                called = True
            except Exception:
                record("setup-helper", "explain", "written")
                text = ""
            if called and text and not looks_like_order(text):
                record("setup-helper", "explain", "ok")
                fix = fix + " " + text
            elif called:
                record("setup-helper", "explain", "ignored")
    if not called:
        fix = fix + " No paid AI was called."
    return fix


def backup(path: Path) -> Path:
    path = Path(path)
    saved = path.with_name(path.name + ".bak-setup")
    shutil.copy2(path, saved)
    record("setup-helper", "backup", "ok")
    return saved


def rollback(path: Path) -> None:
    path = Path(path)
    saved = path.with_name(path.name + ".bak-setup")
    if not saved.is_file():
        raise FileNotFoundError("no setup backup")
    shutil.copy2(saved, path)
    record("setup-helper", "rollback", "ok")


def apply(action: str, path: Path | None = None, answers: dict | None = None, port_key: str = "", port: int | None = None) -> str:
    if action not in ACTIONS:
        raise ValueError("setup helper will not run that action")
    if action in ASK_ONLY or action in ("explain", "retry"):
        return action
    if action == "set_model":
        if answers is None or not answers.get("local_model"):
            raise ValueError("set_model needs a model answer")
        record("setup-helper", "set_model", "ok")
        return str(answers["local_model"])
    if action == "set_port":
        if answers is None or port_key not in _PORT_KEYS or port is None:
            raise ValueError("set_port needs one port answer")
        answers[port_key] = str(int(port))
        record("setup-helper", "set_port", "ok")
        return str(port)
    if path is None:
        raise ValueError("that action needs a file")
    if action == "backup":
        return str(backup(path))
    rollback(path)
    return "rolled back"


def next_free_port(start: int, used: set[int] | None = None) -> int:
    used = used or set()
    port = int(start) + 1
    while port < 65535 and (port in used or not port_open("127.0.0.1", port)):
        port += 1
    if port >= 65535 or port in used or not port_open("127.0.0.1", port):
        raise RuntimeError("no free port")
    return port


def busy_port_key(answers: dict, error: str) -> str | None:
    match = re.search(r"Port (\d+) is already in use", error or "")
    if not match:
        return None
    busy = match.group(1)
    for key in _PORT_KEYS:
        if str(answers.get(key) or "") == busy:
            return key
    return None


_SMALLER = {"vision": "balanced", "balanced": "small", "small": "tiny", "auto": "small"}


def cloud_problem(error: str) -> str:
    """Name a cloud setup failure. Credit is not a rate limit."""
    blob = (error or "").lower()
    if "key was refused" in blob or "http 401" in blob or "http 403" in blob:
        return "wrong_key"
    quota = "insufficient_quota" in blob or "exceeded your current quota" in blob or "no credit" in blob or "http 402" in blob
    if quota:
        return "no_credit"
    if "rate limit" in blob or "http 429" in blob:
        return "rate_limit"
    return ""


def network_failure(error: str) -> bool:
    blob = (error or "").lower()
    if cloud_problem(blob):
        return False
    if "disk is full" in blob or "no space" in blob:
        return False
    return (
        "network" in blob
        or "could not reach" in blob
        or "timed out" in blob
        or "connection reset" in blob
        or "connection refused" in blob
        or "did not answer" in blob
        or "download failed" in blob
        or "name or service not known" in blob
        or "nodename" in blob
    )


def resume_download(url: str, dest: Path, opener=None, expected_sha256: str = "", expected_size: int = 0) -> None:
    """Resume a setup download the user already approved. Does not delete other files."""
    from hailports.download import verified_download
    verified_download(url, Path(dest), expected_sha256=expected_sha256, expected_size=expected_size, opener=opener)
    record("setup-helper", "resume_download", "ok")


def smaller_model(path: Path, answers: dict, error: str, retest, download_approved: bool = False, ask=None) -> str:
    blob = (error or "").lower()
    if "memory" not in blob and "no space" not in blob and "disk" not in blob:
        return "no"
    current = str(answers.get("local_model") or "auto")
    if not _SMALLER.get(current):
        return "no"
    if download_approved:
        allowed = bool(ask and ask())
        if not allowed:
            record("setup-helper", "ask_download", "asked")
            return "asked"
    path = Path(path)
    saved = dict(answers)
    if path.is_file():
        backup(path)
    try:
        while True:
            current = str(answers.get("local_model") or "auto")
            nxt = _SMALLER.get(current)
            if not nxt:
                raise RuntimeError("no smaller model fits")
            answers["local_model"] = nxt
            apply("set_model", answers=answers)
            from hailports import config as config_mod
            safe = {k: v for k, v in answers.items() if "key" != k and not str(k).endswith("_secret")}
            config_mod.save_file(path, safe)
            try:
                retest()
                break
            except Exception:
                if not _SMALLER.get(nxt):
                    raise
    except Exception:
        answers.clear()
        answers.update(saved)
        if path.with_name(path.name + ".bak-setup").is_file():
            rollback(path)
        return "rolled-back"
    record("setup-helper", "set_model", str(answers.get("local_model")))
    return "switched"


def fix_one(path: Path, answers: dict, error: str, retest) -> bool:
    """Free every busy or repeated port, with one backup and one full rollback."""
    if busy_port_key(answers, error) is None and "already in use" not in (error or "").lower():
        return False
    path = Path(path)
    saved_answers = dict(answers)
    if path.is_file():
        backup(path)
    try:
        used = set()
        for key in _PORT_KEYS:
            if not answers.get(key):
                continue
            port = int(answers[key])
            if port in used or not port_open("127.0.0.1", port):
                port = next_free_port(port, used)
                apply("set_port", answers=answers, port_key=key, port=port)
            used.add(int(answers[key]))
        if path.is_file() or answers:
            from hailports import config as config_mod
            safe = {k: v for k, v in answers.items() if "key" != k and not str(k).endswith("_secret")}
            config_mod.save_file(path, safe)
        retest()
    except Exception:
        answers.clear()
        answers.update(saved_answers)
        if path.with_name(path.name + ".bak-setup").is_file():
            rollback(path)
        record("setup-helper", "rollback", "retest-failed")
        return False
    record("setup-helper", "retest", "ok")
    return True
