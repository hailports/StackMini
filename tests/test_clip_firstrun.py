"""First launch explains permissions and does not scan until the person chooses.

Documents is only read when Notes is one of the chosen sources. An existing engine
order is not rewritten when that source was not checked.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from hailports.clip import board
from hailports.clip import run as clip_run


def test_discover_skips_documents_until_notes_are_chosen(tmp_path, monkeypatch):
    vault = tmp_path / "Documents" / "Vault"
    (vault / ".obsidian").mkdir(parents=True)
    other = tmp_path / "notes" / "Team"
    (other / ".obsidian").mkdir(parents=True)
    monkeypatch.setattr(board, "_model_up", lambda url: False)
    skipped = board.discover(tmp_path, documents=False)
    assert skipped["obsidian"] == str(other)
    assert "Documents" not in skipped["obsidian"]
    found = board.discover(tmp_path, documents=True)
    assert found["obsidian"] == str(vault)


def test_scan_sources_do_not_read_documents_or_invent_an_ai(tmp_path, monkeypatch):
    vault = tmp_path / "Documents" / "Vault"
    (vault / ".obsidian").mkdir(parents=True)
    monkeypatch.setattr(board, "_model_up", lambda url: False)

    def boom(*_a, **_k):
        raise AssertionError("model scan should not run when AI was not checked")

    doc = board.scan_setup(
        home=tmp_path, read_local=boom, hosts=[], read_ssh=boom,
        status=lambda name: "signed-in", find_bin=lambda name: "/usr/bin/true",
        env={"OPENAI_API_KEY": "sk-secret"}, apple_notes=True, sources=["mail"],
    )
    assert doc["vaults"] == []
    assert doc["notes_path"] == ""
    assert doc["apps"] == []
    assert doc["keys"] == []
    assert doc["models"] == []
    assert doc["suggest"]["ai"]["kind"] == "none"
    assert doc["suggest"]["notes"]["kind"] == "off"
    assert "sk-secret" not in json.dumps(doc)
    assert "Documents" not in json.dumps(doc)


def test_limited_auto_keeps_engine_order_and_does_not_make_notes(tmp_path, monkeypatch):
    current = {
        "order": ["cursor", "brain"],
        "preferred": "cursor",
        "models": {
            "cursor": {"via": "cursor", "model": "cursor", "bin": "/usr/bin/true"},
            "brain": {"via": "ssh", "ssh_host": "desk", "remote_url": "http://127.0.0.1:18080/v1", "model": "local"},
        },
        "mail": "off",
    }

    def boom(*_a, **_k):
        raise AssertionError("notes folder should not be created")

    monkeypatch.setattr(board, "make_notes", boom)
    scan = {
        "suggest": {"ai": {"kind": "app", "name": "cursor"}, "notes": {"kind": "folder", "path": "", "reason": ""}},
        "apps": [{"name": "cursor", "drives": True, "status": "signed-in"}],
        "mail_apps": ["Mail"],
        "chat_apps": ["Slack"],
        "models": [],
    }
    out, summary = board.auto_setup(
        current, scan, tmp_path, tmp_path / "Documents" / "paisty-notes", sources=["mail"],
    )
    assert out["order"] == ["cursor", "brain"]
    assert out["preferred"] == "cursor"
    assert out["models"]["brain"]["remote_url"] == "http://127.0.0.1:18080/v1"
    assert out.get("notes_dir", "") == ""
    assert "Documents" not in json.dumps(out)
    assert summary["notes"] == ""
    assert summary["mail"] == ["Mail"]
    assert summary["chat"] == []


def test_empty_source_list_does_not_scan_or_write_the_route(tmp_path, capsys):
    route = tmp_path / "route.yaml"
    args = SimpleNamespace(route_out=str(route), sources="")
    assert clip_run._onboard_auto(args, {"paiste": {"order": ["cursor"], "models": {"cursor": {"via": "cursor"}}}}, scan={"suggest": {}}) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["needs"] == ["pick an AI or a source"]
    assert not route.exists()


def test_parse_sources_none_means_everything_and_empty_means_nothing():
    assert board.parse_sources(None) is None
    assert board.parse_sources("") == []
    assert board.parse_sources("notes, mail, notes, nope") == ["notes", "mail"]


def test_first_run_copy_explains_permissions_and_the_shortcut():
    root = __import__("pathlib").Path(__file__).resolve().parents[1] / "contrib" / "clip"
    onboard = (root / "Onboard.swift").read_text(encoding="utf-8")
    menu = (root / "PaisteMenu.swift").read_text(encoding="utf-8")
    gate = (root / "SetupGate.swift").read_text(encoding="utf-8")
    assert "There is no keyboard shortcut" not in onboard
    assert "Control-Option-P" in onboard
    assert "Look for what I checked" in onboard
    assert "Set up by hand" in onboard
    assert "Before paisty looks at this Mac" in onboard
    assert "does not send mail or messages" in onboard
    for name in ("Documents", "Screen Recording", "Accessibility"):
        assert name in gate
    assert "RegisterEventHotKey" in menu
    assert "draftFromHotkey" in menu
    assert "draftFromMenu" in menu
    assert 'keyEquivalent: "p"' in menu
    # Fresh installs return before the Screen Recording preflight.
    step = menu.split("func setupStep()", 1)[1].split("func promptsWaitForExplanation", 1)[0]
    assert step.index("return .full") < step.index("CGPreflightScreenCaptureAccess()")
    assert "promptsWaitForExplanation" in menu
    assert "explain-first" in menu
