"""Take hailports off this computer. Only files that setup itself made are touched."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

FOLDERS = ("engine", "downloads", "models", "services")
FILES = (
    "config.yaml", "setup-progress.yaml", "setup-progress.yaml.bak-setup", "setup-progress.previous.yaml",
    "setup.log", "engine.log", "engine.pid", "engine.port", "app.json", "app.lock", "app.log", "edge-install.sh",
    "autopilot.json", "autopilot.json.tmp", "autopilot.db", "autopilot.db-journal", "turned-off",
)


def installed_app() -> Path | None:
    """The folder the double-click start file made, if this Python runs from it."""
    home = Path(sys.prefix)
    if home.name.startswith("venv-") and (home / "ready").is_file() and (home.parent / "files").is_dir():
        return home.parent
    return None


def shortcuts() -> list[Path]:
    if sys.platform == "darwin":
        return [Path.home() / "Applications" / "hailports.command"]
    if sys.platform == "win32":
        return [Path(os.environ.get("APPDATA") or Path.home()) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "hailports.lnk"]
    return [Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications" / "hailports.desktop"]


def size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(child.stat().st_size for child in path.rglob("*") if child.is_file() and not child.is_symlink())


def planned(state: Path) -> list[Path]:
    return [path for path in [state / name for name in (*FOLDERS, *FILES)] if path.exists()]


def _delete(path: Path) -> str:
    """Delete one item. Returns its path when it is still there."""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        return str(path)
    return ""


def remove_state(state: Path) -> list[str]:
    return [left for left in map(_delete, planned(state)) if left]


def remove_app(waiting: list[str] | None = None) -> list[str]:
    """Remove the installed program. Call this last: it deletes the running Python.

    `waiting` is what could not be deleted yet. On Windows that includes the log this program writes to.
    """
    app = installed_app()
    waiting = list(waiting or [])
    if app is None:
        return waiting
    left = [item for item in map(_delete, shortcuts()) if item]
    if sys.platform == "win32":
        # Windows keeps a running program's files locked, so a helper waits for this one to end.
        env = {**os.environ, "HAILPORTS_OLD_APP": str(app), "HAILPORTS_OLD_FILES": "|".join(waiting)}
        script = ("Wait-Process -Id %d -Timeout 60 -ErrorAction SilentlyContinue; Start-Sleep 1; "
                  "$env:HAILPORTS_OLD_FILES -split '\\|' | Where-Object { $_ } | "
                  "ForEach-Object { Remove-Item -LiteralPath $_ -Recurse -Force }; "
                  "Remove-Item -LiteralPath $env:HAILPORTS_OLD_APP -Recurse -Force" % os.getpid())
        subprocess.Popen(["powershell.exe", "-NoProfile", "-Command", script], env=env, cwd=str(Path(app.anchor)),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        return left
    return waiting + left + [item for item in [_delete(app)] if item]
