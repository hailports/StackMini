"""Start hailports again after the person logs in, so full auto keeps working. Needs no administrator rights."""

from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

LABEL = "com.hailports.app"


def command(state: Path) -> list[str]:
    python = Path(sys.executable)
    if sys.platform == "win32" and python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")  # No black window at login.
    return [str(python), "-m", "hailports", "open", "--no-browser", "--auto", "--state-dir", str(state)]


def place() -> Path | None:
    """The file that starts it. Windows uses a registry value instead."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
    if sys.platform == "win32":
        return None
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "hailports.desktop"


def _allowed() -> bool:
    return not os.environ.get("HAILPORTS_NO_SHORTCUT")


def turn_on(state: Path) -> bool:
    if not _allowed():
        return False
    words = command(state)
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                winreg.SetValueEx(key, "hailports", 0, winreg.REG_SZ, subprocess.list2cmdline(words))
            return True
        path = place()
        path.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "darwin":
            # Also looks every 5 minutes, which brings it back after a crash.
            body = plistlib.dumps({"Label": LABEL, "ProgramArguments": words, "RunAtLoad": True, "StartInterval": 300,
                                   "AbandonProcessGroup": True, "ProcessType": "Background"})
            if path.is_file() and path.read_bytes() == body:
                return True
            _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
            path.write_bytes(body)
            _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
        else:
            line = shlex.join(words).replace("%", "%%")
            path.write_text(f"[Desktop Entry]\nType=Application\nName=hailports\nExec={line}\nTerminal=false\n", encoding="utf-8")
        return True
    except OSError:
        return False


def turn_off() -> None:
    if not _allowed():
        return
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "hailports")
            return
        path = place()
        if path.exists():
            path.unlink()
            if sys.platform == "darwin":
                _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    except OSError:
        pass


def _launchctl(*words: str) -> None:
    try:
        subprocess.run(["launchctl", *words], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass
