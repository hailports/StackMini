"""Build one zip per system that a person can unzip and double-click.

Each zip holds a start file, the hailports wheel, and a list of exact packages
with their fingerprints. Usage: python scripts/build_easy.py OUTPUT_FOLDER
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EASY = ROOT / "packaging" / "easy"


def add(zf: zipfile.ZipFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = (0o100000 | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(info, data)


def build(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "-w", tmp, str(ROOT)], check=True)
        wheel = next(Path(tmp).glob("hailports_appliance-*.whl"))
        shared = {"files/" + wheel.name: wheel.read_bytes(), "files/requirements.txt": (EASY / "requirements.txt").read_bytes()}
    shell = (EASY / "start.sh").read_bytes().replace(b"\r\n", b"\n")
    windows = {name: (EASY / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") for name in ("start.bat", "start.ps1")}
    made = []
    for system, files in {
        "mac": {"Start hailports.command": (shell, 0o755)},
        "linux": {"start-hailports.sh": (shell, 0o755)},
        "windows": {"Start hailports.bat": (windows["start.bat"], 0o644), "files/start.ps1": (windows["start.ps1"], 0o644)},
    }.items():
        path = out / f"hailports-{system}.zip"
        with zipfile.ZipFile(path, "w") as zf:
            for name, (data, mode) in files.items():
                add(zf, "hailports/" + name, data, mode)
            for name, data in shared.items():
                add(zf, "hailports/" + name, data)
        made.append(path)
    return made


if __name__ == "__main__":
    for item in build(Path(sys.argv[1])):
        print(item.name, item.stat().st_size)
