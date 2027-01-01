"""Voice file on and off, and a before/after of the same draft."""

import io
import json
from contextlib import redirect_stdout

import pytest

from hailports.clip import compose
from hailports.clip import run as clip_run
from hailports.clip.board import apply_board
from hailports.clip.voicefile import enabled, read, save_choice, with_switch
from hailports.config import load_file, save_file

VOICE = "keep it to one short line"
DOC = {
    "app": "Messages",
    "title": "Casey",
    "selection": "can you resend the PDF?",
    "field_text": "can you resend the PDF?",
}


def _user_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return str(content[0].get("text") or "")
    return str(content or "")


def _write_calls(calls: list[list[dict]]) -> list[list[dict]]:
    out = []
    for messages in calls:
        user = _user_text(messages[-1])
        if "Write the reply now" in user and "Return only JSON" not in user:
            out.append(messages)
    return out


def test_compare_drafts_twice_voice_off_then_on_with_the_same_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    voice = tmp_path / "writing.md"
    voice.write_text(VOICE)
    cfg = {"paiste": {"context_file": str(voice), "order": ["local", "other"], "me": ""}}
    calls = []

    def complete(messages):
        calls.append(messages)
        system = str(messages[0].get("content") or "")
        if "VOICE (tone and style only)" in system:
            return "I'll resend the PDF."
        return "Resending the PDF."

    result = compose.compare_voice(DOC, cfg, "rules", complete, extra_dirs=[], code_roots=[])
    assert result["name"] == "writing.md"
    assert result["off"] and result["on"]
    assert result["off"] != result["on"]
    assert "Best," not in result["off"] and "Best," not in result["on"]
    writes = _write_calls(calls)
    assert len(writes) == 2
    off_msgs, on_msgs = writes
    off_sys = str(off_msgs[0]["content"])
    on_sys = str(on_msgs[0]["content"])
    assert "VOICE (tone and style only)" not in off_sys
    assert VOICE not in off_sys
    assert "VOICE (tone and style only):\n" + VOICE in on_sys
    assert on_sys.replace("\n\nVOICE (tone and style only):\n" + VOICE, "", 1) == off_sys
    assert _user_text(off_msgs[-1]) == _user_text(on_msgs[-1])
    assert "can you resend the PDF?" in _user_text(off_msgs[-1])
    assert cfg["paiste"]["order"] == ["local", "other"]
    assert "use_voice" not in cfg["paiste"]
    assert with_switch(cfg, False)["paiste"]["order"] == ["local", "other"]
    assert with_switch(cfg, True)["paiste"]["context_file"] == str(voice)


def test_a_missing_switch_still_uses_the_voice_file_and_off_skips_it(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    voice = tmp_path / "writing.md"
    voice.write_text(VOICE + "\n")
    on = {"paiste": {"context_file": str(voice)}}
    off = {"paiste": {"context_file": str(voice), "use_voice": "off"}}
    assert enabled(on) is True and enabled(off) is False
    assert read(on, 1800) == VOICE + "\n"
    assert read(off, 1800) == ""
    assert clip_run._context_note(on) == VOICE
    assert clip_run._context_note(off) == ""
    kept = compose.gather(DOC, on, extra_dirs=[], code_roots=[])
    dropped = compose.gather(DOC, off, extra_dirs=[], code_roots=[])
    assert kept.voice == VOICE + "\n"
    assert dropped.voice == ""
    on_prompt = compose.messages(kept, "rules")[0]["content"]
    off_prompt = compose.messages(dropped, "rules")[0]["content"]
    assert VOICE in on_prompt and "VOICE (tone and style only)" in on_prompt
    assert VOICE not in off_prompt and "VOICE (tone and style only)" not in off_prompt


def test_the_voice_file_is_reread_when_it_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    voice = tmp_path / "writing.md"
    voice.write_text("first wording")
    cfg = {"paiste": {"context_file": str(voice)}}
    assert compose.gather(DOC, cfg, extra_dirs=[], code_roots=[]).voice == "first wording"
    voice.write_text("second wording")
    assert compose.gather(DOC, cfg, extra_dirs=[], code_roots=[]).voice == "second wording"


def test_saving_a_voice_file_keeps_engine_order_and_points_at_the_file(tmp_path):
    dest = tmp_path / "route.yaml"
    voice = tmp_path / "My notes.md"
    voice.write_text("be brief\n")
    other = tmp_path / "notes.txt"
    other.write_text("nope")
    save_file(dest, {"paiste": {
        "order": ["local", "claude"],
        "preferred": "local",
        "models": {
            "local": {"via": "http", "base_url": "http://127.0.0.1:18080/v1", "model": "local"},
            "claude": {"via": "claude", "model": "claude"},
        },
        "context_file": "",
    }, "lookups": "off"})
    before = load_file(dest)
    with pytest.raises(Exception, match="markdown"):
        save_choice(dest, file=str(other), on=True)
    assert load_file(dest)["paiste"]["order"] == before["paiste"]["order"]
    saved = save_choice(dest, file=str(voice), on=True)
    loaded = load_file(dest)
    assert loaded["paiste"]["order"] == ["local", "claude"]
    assert loaded["paiste"]["preferred"] == "local"
    assert loaded["paiste"]["models"]["claude"]["via"] == "claude"
    assert loaded["paiste"]["models"]["local"]["base_url"] == "http://127.0.0.1:18080/v1"
    assert loaded["lookups"] == "off"
    assert loaded["paiste"]["context_file"] == str(voice)
    assert loaded["paiste"]["use_voice"] == "on"
    assert saved["paiste"]["context_file"] == str(voice)
    assert voice.read_text(encoding="utf-8") == "be brief\n"
    voice.write_text("be warmer\n")
    assert read(loaded, 1800, strip=True) == "be warmer"
    save_choice(dest, on=False)
    assert read(load_file(dest), 1800, strip=True) == ""
    assert load_file(dest)["paiste"]["context_file"] == str(voice)
    assert load_file(dest)["paiste"]["order"] == ["local", "claude"]


def test_setup_keeps_the_voice_switch():
    kept = apply_board({
        "use_voice": "off",
        "context_file": "/tmp/writing.md",
        "order": ["local"],
        "models": {"local": {
            "via": "http", "base_url": "http://127.0.0.1:18080/v1", "model": "local",
            "ssh_host": "", "remote_url": "",
        }},
    }, {
        "link": "local",
        "local": "http://127.0.0.1:18080/v1",
        "local_model": "local",
        "mail": "off",
        "chat": "off",
        "notes": "off",
        "calendar": "off",
    })
    assert kept["use_voice"] == "off"
    assert kept["context_file"] == "/tmp/writing.md"
    assert kept["order"] == ["local"]


def test_compare_scene_calls_the_same_draft_path_twice(tmp_path, monkeypatch):
    voice = tmp_path / "writing.md"
    voice.write_text(VOICE)
    cfg = {"paiste": {
        "context_file": str(voice),
        "order": ["local", "claude"],
        "models": {
            "local": {"via": "http", "base_url": "http://127.0.0.1:18080/v1", "model": "m"},
            "claude": {"via": "claude", "model": "claude"},
        },
    }}
    seen = []

    def fake(doc, base_url, model, copy, cfg=None):
        paiste = (cfg or {}).get("paiste") or {}
        seen.append({
            "on": paiste.get("use_voice"),
            "order": list(paiste.get("order") or []),
            "copy": copy,
            "selection": doc.get("selection"),
            "file": paiste.get("context_file"),
            "base_url": base_url,
            "model": model,
        })
        print("draft " + str(paiste.get("use_voice")))
        return 0

    monkeypatch.setattr(clip_run, "_draft_scene", fake)
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = clip_run.compare_scene(dict(DOC), cfg)
    assert code == 0
    assert [row["on"] for row in seen] == ["off", "on"]
    assert seen[0]["order"] == seen[1]["order"] == ["local", "claude"]
    assert seen[0]["selection"] == seen[1]["selection"] == DOC["selection"]
    assert seen[0]["file"] == seen[1]["file"] == str(voice)
    assert seen[0]["copy"] is False and seen[1]["copy"] is False
    assert seen[0]["base_url"] == seen[1]["base_url"] == ""
    assert seen[0]["model"] == seen[1]["model"] == ""
    assert "use_voice" not in cfg["paiste"]
    assert cfg["paiste"]["order"] == ["local", "claude"]
    payload = json.loads(buf.getvalue())
    assert payload["name"] == "writing.md"
    assert payload["off"] == "draft off"
    assert payload["on"] == "draft on"
    assert payload["off_error"] == "" and payload["on_error"] == ""
