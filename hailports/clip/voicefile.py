"""The voice file is the context file Paiste already reads on each draft.

`paiste.context_file` points at a markdown file. Drafting reads that path again, so an
edit shows up on the next draft without a second copy. `use_voice: off` skips the file.
When the key is missing, the file is used, which is the behavior drafts already have.
"""

from __future__ import annotations

import copy
from pathlib import Path

_OFF = {"off", "false", "no", "0"}
_MD = {".md", ".markdown"}


class VoiceFileError(ValueError):
    """The voice file path cannot be saved."""


def enabled(cfg: dict | None) -> bool:
    """True unless the voice file was switched off. A missing key stays on."""
    paiste = (cfg or {}).get("paiste") or {}
    if "use_voice" not in paiste:
        return True
    value = paiste.get("use_voice")
    if value is False:
        return False
    if value is True or value is None:
        return True
    return str(value).strip().lower() not in _OFF


def file_path(cfg: dict | None) -> Path | None:
    raw = str(((cfg or {}).get("paiste") or {}).get("context_file") or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def filename(cfg: dict | None) -> str:
    path = file_path(cfg)
    return path.name if path else ""


def read(cfg: dict | None, limit: int = 1800, *, strip: bool = False) -> str:
    """The voice file text, or empty when it is off, unset, or missing."""
    if not enabled(cfg):
        return ""
    path = file_path(cfg)
    if path is None or not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    if strip:
        text = text.strip()
    if limit >= 0:
        text = text[:limit]
    return text


def with_switch(cfg: dict | None, on: bool) -> dict:
    """A copy of the route with only the voice switch flipped. Order and models stay."""
    out = copy.deepcopy(cfg or {})
    paiste = dict(out.get("paiste") or {})
    paiste["use_voice"] = "on" if on else "off"
    out["paiste"] = paiste
    return out


def status(cfg: dict | None) -> dict:
    path = file_path(cfg)
    raw = str(((cfg or {}).get("paiste") or {}).get("context_file") or "").strip()
    exists = bool(path and path.is_file())
    return {
        "file": str(path) if raw and path else "",
        "name": path.name if raw and path else "",
        "on": enabled(cfg),
        "exists": exists,
    }


def _markdown(path: Path) -> None:
    from hailports.clip.board import _path_ok
    if not _path_ok(str(path)) or not path.is_file() or path.suffix.lower() not in _MD:
        raise VoiceFileError("That file was not kept. Choose a markdown file (.md).")


def save_choice(dest: Path, *, file: str | None = None, on: bool | None = None) -> dict:
    """Point `context_file` at a markdown file, or flip `use_voice`. Nothing else changes.

    The path is stored, not copied, so a later edit of that file is what the next draft reads.
    Engine order and model rows are left as they are on disk.
    """
    from hailports.config import dumps, load_file
    route: dict = {}
    if dest.is_file():
        try:
            loaded = load_file(dest)
        except (OSError, ValueError, TypeError):
            loaded = {}
        if isinstance(loaded, dict):
            route = loaded
    paiste = dict(route.get("paiste") or {})
    if file:
        path = Path(file).expanduser()
        _markdown(path)
        paiste["context_file"] = str(path)
    if on is True:
        paiste["use_voice"] = "on"
    elif on is False:
        paiste["use_voice"] = "off"
    route["paiste"] = paiste
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    tmp.write_text(dumps(route), encoding="utf-8")
    try:
        from hailports.osapi import restrict_private
        restrict_private(tmp)
    except OSError:
        pass
    tmp.replace(dest)
    try:
        from hailports.osapi import restrict_private
        restrict_private(dest)
    except OSError:
        pass
    return route
