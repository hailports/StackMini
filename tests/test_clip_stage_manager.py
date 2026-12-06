"""Stage Manager must not drop paisty's paste target or leave Cmd-V on a staged-away window."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _src(name: str) -> str:
    return (ROOT / "contrib/clip" / name).read_text(encoding="utf-8")


def test_paste_path_restores_stage_manager_windows():
    src = _src("PastePath.swift")
    assert "activateAllWindows" in src
    assert "kAXFrontmostAttribute" in src
    assert "kAXMinimizedAttribute" in src
    assert "Stage Manager" in src


def test_menu_keeps_remembered_field_across_long_drafts():
    src = _src("PaisteMenu.swift")
    assert "rememberedField(for:" in src
    assert "captureFrontTarget()" in src
    assert "timeIntervalSince(pasteAt) < 8) ? pasteTarget" not in src
    assert "activateAllWindows" in src
    assert "kAXWindowsAttribute" in src
