"""Start a Windows CLI without sending outside text through cmd.exe.

A .cmd or .bat file is run by cmd.exe, which parses quotes, &, |, ^ and
%NAME% again after Python has quoted the arguments. Message text, a lookup
query, or a helper payload must not ride on that command line.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

# CreateProcess fails near 32,767 characters. Stay under that and fail the hop.
WIN_CMD_LIMIT = 32000

_BATCH = {".cmd", ".bat"}
_SCRIPT = {".js", ".mjs", ".cjs"}
_FLAG = re.compile(r"^--?[A-Za-z0-9][A-Za-z0-9._=-]*$")
_TOKEN = re.compile(r'"([^"]*)"|(\S+)')


class LaunchRefused(ValueError):
    """The program cannot be started without putting outside text on a batch command line."""


def on_windows() -> bool:
    return os.name == "nt"


def is_batch(path: str) -> bool:
    return Path(str(path or "")).suffix.lower() in _BATCH


def cmdline_len(argv: list[str]) -> int:
    """Approximate the Windows command line CreateProcess receives."""
    parts = []
    for arg in argv:
        text = str(arg)
        if not text or any(ch in text for ch in ' \t"'):
            parts.append('"' + text.replace('"', '\\"') + '"')
        else:
            parts.append(text)
    return len(" ".join(parts))


def guard_start(argv: list[str], outside: bool = False) -> list[str]:
    """Refuse a batch program, and refuse a Windows command line that is too long.

    outside is true when any argument carries text from outside this program.
    A batch file with no outside argument is still refused for the CLIs that
    draft or look up, because those launches are rewritten before they start.
    """
    if not argv:
        raise LaunchRefused("empty launch")
    if is_batch(argv[0]) and (outside or on_windows()):
        raise LaunchRefused("batch wrapper")
    if on_windows() and cmdline_len(argv) >= WIN_CMD_LIMIT:
        raise LaunchRefused("command too long")
    return argv


def helper_command(path: str) -> list[str]:
    """A helper whose outside text is stdin. A Windows .cmd or .bat is still refused."""
    command = [str(path)]
    if on_windows() and is_batch(command[0]):
        raise LaunchRefused("batch helper")
    return guard_start(command, outside=False)


def _expand(raw: str, folder: Path) -> Path:
    text = (raw or "").strip().strip('"')
    prefix = str(folder) + os.sep
    text = text.replace("%~dp0", prefix).replace("%dp0%", prefix)
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        text = text.replace("%LOCALAPPDATA%", local)
    text = text.replace("\\", os.sep)
    path = Path(text)
    if not path.is_absolute():
        path = folder / path
    return path


def _tokens(line: str) -> list[str]:
    found = []
    for quoted, bare in _TOKEN.findall(line or ""):
        found.append(quoted if quoted or bare == "" else bare)
    return found


def resolve_cli(binary: str) -> list[str]:
    """Return an argv prefix that is not a .cmd or .bat.

    Prefer a sibling .exe. Otherwise start the node.exe or node named in the
    wrapper plus the script it names. Anything else is refused.
    """
    path = Path(binary)
    if not is_batch(binary):
        return [binary]
    sibling = path.with_suffix(".exe")
    if sibling.is_file():
        return [str(sibling)]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise LaunchRefused("batch wrapper") from exc
    folder = path.parent
    node = ""
    script = ""
    options: list[str] = []
    for line in text.splitlines():
        if "%*" not in line and ".js" not in line.lower() and "node" not in line.lower():
            continue
        tokens = _tokens(line)
        pending_opts: list[str] = []
        saw_node = False
        for token in tokens:
            if token in {"%*", "@echo", "off"} or token.lower() in {"if", "exist", "else", "(", ")"}:
                continue
            expanded = _expand(token, folder)
            name = expanded.name.lower()
            if name in {"node", "node.exe"} or name.endswith("node.exe"):
                if expanded.is_file():
                    node = str(expanded)
                elif name in {"node", "node.exe"}:
                    node = shutil.which("node") or shutil.which("node.exe") or ""
                saw_node = bool(node)
                pending_opts = []
                continue
            if saw_node and _FLAG.match(token):
                pending_opts.append(token)
                continue
            if expanded.suffix.lower() in _SCRIPT and expanded.is_file():
                script = str(expanded)
                options = pending_opts
                break
        if node and script:
            return [str(Path(node).resolve()), *options, str(Path(script).resolve())]
    raise LaunchRefused("batch wrapper")
