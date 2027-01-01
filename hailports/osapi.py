"""OS process and service helpers. Core code calls this, not launchctl or bash."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ServiceSpec:
    label: str
    command: list[str]
    workdir: str
    kind: str  # model, webchat, notes, sentinel


def current_os() -> str:
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform == "win32":
        return "windows"
    return "linux"


def user_home() -> Path:
    """Home folder. Tests set HOME; Windows otherwise uses the profile folder."""
    raw = (os.environ.get("HOME") or "").strip()
    if raw:
        return Path(raw)
    return Path.home()


def absolute_local_path(path: str) -> bool:
    """True for an absolute path on this computer, with no parent jumps.

    Unix paths start with /. Windows paths may start with a drive or a UNC share.
    A Unix-style absolute path is still accepted on Windows so saved Mac paths
    and test fixtures are not dropped before the file check.
    """
    text = (path or "").strip()
    if not text or "\n" in text or len(text) > 240:
        return False
    if ".." in Path(text).parts or ".." in text.replace("\\", "/").split("/"):
        return False
    if text.startswith("/") or text.startswith("\\\\"):
        return True
    return len(text) >= 3 and text[0].isalpha() and text[1] == ":" and text[2] in "\\/"


def restrict_private(path) -> None:
    """Keep a key, draft, or route file readable only by this account."""
    target = Path(path)
    if os.name != "nt":
        os.chmod(target, 0o600)
        return
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if not user:
        raise OSError("Windows account name is missing, so the file was left unrestricted")
    done = subprocess.run(
        ["icacls", str(target), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        raise OSError("Windows could not restrict " + target.name)
    # A file can also start with its own entries for groups, which the line above leaves in place.
    # The numbers are the same in every Windows language: system, administrators, users, everyone, signed-in users.
    subprocess.run(
        ["icacls", str(target), "/remove", "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545", "*S-1-1-0", "*S-1-5-11"],
        capture_output=True,
        check=False,
    )
    if not private_file_ok(target):
        raise OSError("Windows could not restrict " + target.name)


def open_private_log(path):
    """An empty log for a program we start. It is closed to other accounts before the first line is written."""
    handle = Path(path).open("wb")
    try:
        restrict_private(path)
    except OSError:
        pass  # A disk without access rights must not stop the AI from starting.
    return handle


def icacls_private_ok(blob: str, user: str, path: str = "", extra: tuple[str, ...] = ()) -> bool:
    """True when every access entry is the current user. The file path is ignored."""
    account = (user or "").strip()
    if not account or not (blob or "").strip():
        return False
    allowed = {account.lower(), account.split("\\")[-1].lower()}
    for item in extra:
        text = (item or "").strip().lower()
        if text:
            allowed.add(text)
            allowed.add(text.split("\\")[-1])
    saw_user = False
    for name in _icacls_accounts(blob, path):
        short = name.split("\\")[-1].lower()
        full = name.lower()
        if full.startswith("mandatory label\\") or short.startswith("mandatory label"):
            continue
        if short in allowed or full in allowed:
            saw_user = True
            continue
        return False
    return saw_user


def _icacls_accounts(blob: str, path: str = "") -> list[str]:
    names = []
    prefix = (path or "").strip().replace("/", "\\")
    for raw in (blob or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        if lowered.startswith("successfully processed") or lowered.startswith("failed processing"):
            continue
        shown = line.replace("/", "\\")
        if prefix and shown.lower().startswith(prefix.lower()):
            line = shown[len(prefix):].strip()
        elif prefix and prefix.lower() in shown.lower() and ":(" in shown:
            line = shown[shown.lower().find(prefix.lower()) + len(prefix):].strip()
        if ":(" not in line:
            continue
        name = line.split(":(", 1)[0].strip()
        if name:
            names.append(name)
    return names


def private_file_ok(path) -> bool:
    """Unix checks owner-only mode bits. Windows checks the access list."""
    target = Path(path)
    if os.name != "nt":
        import stat
        return stat.S_IMODE(target.stat().st_mode) == 0o600
    done = subprocess.run(["icacls", str(target)], capture_output=True, check=False)
    blob = _icacls_text(done.stdout) + _icacls_text(done.stderr)
    if done.returncode != 0:
        return False
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    sid = _windows_user_sid()
    extra = (sid,) if sid else ()
    return icacls_private_ok(blob, user, str(target), extra)


def _windows_user_sid() -> str:
    try:
        done = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, check=False)
    except OSError:
        return ""
    text = _icacls_text(done.stdout).strip().strip('"')
    for part in text.replace('","', ",").split(","):
        item = part.strip().strip('"')
        if item.upper().startswith("S-1-"):
            return item
    return ""


def _icacls_text(raw) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    data = bytes(raw)
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff") or (len(data) > 3 and data[1] == 0):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _win_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _win_pid_alive(pid: int) -> bool:
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return int(code.value) == 259
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def process_rss_mb(pid: int) -> float | None:
    """Resident memory for one process id, in megabytes. None when it cannot be read."""
    if pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        status = Path(f"/proc/{pid}/status")
        try:
            for line in status.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
        except (OSError, ValueError, IndexError):
            return None
        return None
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True, timeout=5).strip()
            return int(out) / 1024.0
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
    return None


def read_pid(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
        return int(text)
    except (OSError, ValueError):
        return None


def write_pid(path: Path, pid: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(int(pid)) + "\n", encoding="utf-8")


class ServiceManager:
    """Build service-manager commands. Restart goes through the manager, never pkill."""

    def __init__(self, os_name: str, apply: bool = False) -> None:
        self.os_name = os_name
        self.apply = apply
        self.calls: list[list[str]] = []

    def unit_path(self, label: str, state_dir: Path) -> Path:
        safe = label.replace(" ", "-")
        if self.os_name == "darwin":
            return state_dir / "launchd" / f"{safe}.plist"
        if self.os_name == "windows":
            return state_dir / "windows" / f"{safe}.xml"
        return state_dir / "systemd" / f"{safe}.service"

    def restart_command(self, label: str) -> list[str]:
        if self.os_name == "darwin":
            uid = str(os.getuid()) if hasattr(os, "getuid") else "0"
            return ["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"]
        if self.os_name == "windows":
            return ["schtasks", "/Run", "/TN", label]
        return ["systemctl", "--user", "restart", label]

    def start_command(self, label: str) -> list[str]:
        if self.os_name == "darwin":
            uid = str(os.getuid()) if hasattr(os, "getuid") else "0"
            return ["launchctl", "kickstart", f"gui/{uid}/{label}"]
        if self.os_name == "windows":
            return ["schtasks", "/Run", "/TN", label]
        return ["systemctl", "--user", "start", label]

    def stop_command(self, label: str) -> list[str]:
        if self.os_name == "darwin":
            uid = str(os.getuid()) if hasattr(os, "getuid") else "0"
            return ["launchctl", "bootout", f"gui/{uid}/{label}"]
        if self.os_name == "windows":
            return ["schtasks", "/End", "/TN", label]
        return ["systemctl", "--user", "stop", label]

    def run(self, argv: list[str]) -> str:
        self.calls.append(list(argv))
        if not self.apply:
            return "planned"
        if shutil.which(argv[0]) is None and argv[0] not in ("schtasks",):
            return "manager-missing"
        try:
            subprocess.run(argv, check=False, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return "manager-error"
        return "ran"


def restart_exact(mgr: ServiceManager, label: str, recorded_pid: int | None, current_pid: int | None, healthy: bool) -> str:
    """Heal only when the recorded PID is the service PID, or the service is already gone.

    A different live PID is left alone. The restart itself is a service-manager command.
    """
    if healthy:
        return "ok"
    if recorded_pid and current_pid and recorded_pid != current_pid:
        return "refused-pid-mismatch"
    if recorded_pid and current_pid and recorded_pid == current_pid:
        mgr.run(mgr.restart_command(label))
        return "restarted"
    if current_pid and not recorded_pid:
        return "refused-no-record"
    mgr.run(mgr.start_command(label))
    return "started"


def memory_bytes() -> int | None:
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return kb * 1024
        except (OSError, ValueError, IndexError):
            return None
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=5).strip()
            return int(out)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
    if sys.platform == "win32":
        try:
            import ctypes
            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = M()
            stat.dwLength = ctypes.sizeof(M)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys)
        except Exception:
            return None
    return None


def cpu_count() -> int:
    return os.cpu_count() or 1
