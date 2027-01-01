from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MENU = (ROOT / "contrib/clip/PaisteMenu.swift").read_text(encoding="utf-8")
BUILD = (ROOT / "contrib/clip/build.sh").read_text(encoding="utf-8")
PACKAGE = (ROOT / "contrib/clip/package.sh").read_text(encoding="utf-8")
PASTE = (ROOT / "contrib/clip/PastePath.swift").read_text(encoding="utf-8")


def test_mac_app_starts_and_stops_the_chrome_bridge():
    assert "startChromeBridge()" in MENU
    assert "stopChromeBridge()" in MENU
    assert "paisty-bridge" in MENU
    assert "18764" in MENU
    assert "applicationWillTerminate" in MENU


def test_build_scripts_ship_the_bridge_helper():
    for src in (BUILD, PACKAGE):
        assert "paisty-bridge" in src
        assert "chrome_bridge.py" in src
        assert "hailports.clip.local_bridge" not in src


def test_mac_draft_gets_a_gap_before_existing_text():
    assert "spacedDraft" in PASTE
    assert "spacedDraft" in MENU
