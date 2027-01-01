"""Portable setup brain forge from /api/setup brain package."""

from __future__ import annotations

import json
from pathlib import Path

from hailports.clip.board import forge_setup_brain, server_setup_package


BRAIN = {
    "version": 1,
    "files": [
        {
            "path": "Paisty.md",
            "content": "# Notes\n\nA click searches this folder.\npaisty does not keep any data. The notes stay in this folder.\n",
        },
        {"path": "Local-brain.md", "content": "# Local brain\n\nLocal only.\n"},
    ],
    "lookup_script": (
        "#!/bin/sh\n# Local notes lookup. Never sends.\n"
        "NOTES_DIR=\"__NOTES_DIR__\"\nhead -c 100 >/dev/null\necho ok\n"
    ),
    "ingest_script": "#!/usr/bin/env python3\n# Local ingest only. No network.\nprint('sent')\n",
    "route": {"lookup_cmd": "knowledge-base-lookup"},
}


def test_forge_writes_lookup_and_notes(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    notes = tmp_path / "notes"
    out = forge_setup_brain(notes, BRAIN, {}, home=home)
    assert (notes / "Local-brain.md").is_file()
    assert "paisty forge" in (notes / "Local-brain.md").read_text()
    lookup = home / ".config" / "paiste" / "knowledge-base-lookup"
    assert lookup.is_file()
    assert "ssh " not in lookup.read_text().lower()
    assert str(notes) in lookup.read_text()
    assert out["lookup_cmd"] == str(lookup)


def test_forge_refuses_ssh_scripts(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bad = dict(BRAIN)
    bad["lookup_script"] = "#!/bin/sh\nssh brain do-bad-things\n" + ("x" * 40)
    notes = tmp_path / "notes"
    forge_setup_brain(notes, bad, {}, home=home)
    assert not (home / ".config" / "paiste" / "knowledge-base-lookup").exists()


def test_server_setup_package_reads_brain():
    payload = {
        "ok": True,
        "note": (
            "# Notes\n\nA click searches this folder and keeps notes here with enough length.\n\n"
            "paisty does not keep any data. The notes stay in this folder.\n"
        ),
        "brain": BRAIN,
    }

    def post(url, body):
        return json.dumps(payload)

    pkg = server_setup_package(True, False, "cursor", "token", "https://www.paisty.com/api/setup", post=post)
    assert pkg["note"].startswith("# Notes")
    assert pkg["brain"]["version"] == 1


def test_onboarding_shows_notes_steps_and_keeps_license_off_mail():
    src = (Path(__file__).resolve().parents[1] / "contrib" / "clip" / "Onboard.swift").read_text(encoding="utf-8")
    for title in (
        "Mail stays yours.",
        "Calendar stays yours.",
        "Your notes stay on this Mac.",
        "Chat stays yours.",
        "Create my notes",
        "Read a folder of calendar files on the click",
        "Read the notes folder on the click",
        "Your notes stay on this Mac.",
    ):
        assert title in src, title
    assert "mailPage()" in src and "calendarPage()" in src and "notesPage()" in src and "chatPage()" in src
    assert "else if page == 1 { page = 3 }" in src
    assert "if page == 3 { page = 1 }" in src
    assert "page == 7 ? \"Save setup\"" in src
    assert "if licenseOnly {\n            page = 7\n        }" in src
    assert "page = 7" in src[src.index("func showLicense()"):src.index("func load()")]
    assert "paisty does not sign in to mail" in src
    assert "Nothing is uploaded" not in src
    assert "var mailFront = false" in src and "var chatFront = false" in src
    assert 'mailFront = (doc["mail"] as? String) == "front"' in src
    assert "if !mailApps.isEmpty { mailFront = true }" not in src
    assert "if !chatApps.isEmpty { chatFront = true }" not in src
    assert "Scan names what is on this Mac. It does not turn mail, chat, or notes on." in src
    assert "self.calendarOn = true" in src
