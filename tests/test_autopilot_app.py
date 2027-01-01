"""Full auto through the page, the way a person turns it on, uses it and turns it off."""

import json
import os
import plistlib
import sys
import time

import pytest

from hailports import autopilot, autostart, websetup
from hailports.secrets_store import MemorySecrets
from tests.fake_mail import OWN, PASSWORD, MailService
from tests.test_websetup import paid, world  # noqa: F401

FORM = {"do": "connect", "address": OWN, "password": PASSWORD, "name": "Sam Roe", "about": "Open from 9 to 17.",
        "imap_host": "imap.example.org", "smtp_host": "smtp.example.org", "files": True, "first": "send"}


@pytest.fixture
def desk(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("HAILPORTS_NO_SHORTCUT", "1")
    monkeypatch.setenv("HAILPORTS_FOLDER", str(tmp_path / "my folder"))
    monkeypatch.setattr(autopilot, "POLL_SECONDS", 0.2)
    monkeypatch.setattr(autopilot, "UNDO_SECONDS", 0)
    mail = MailService()
    monkeypatch.setattr(websetup.App, "_mailbox", lambda self, settings, password: mail.box(settings, password))
    world.mail, world.store, world.folder = mail, MemorySecrets({}, {}), tmp_path / "my folder"

    def talk(provider, messages, **_):
        system = messages[0]["content"]
        text = "YES" if system.startswith("You check") else "REPLY\nHi Ana, we are open from 9 to 17." if system.startswith("You answer") else "A short note about the garden."
        return type("Reply", (), {"text": text})()

    def ready():
        page = world.start(world.store)
        if not (world.state / "config.yaml").exists():
            paid(page)
        page.until(lambda s: s["phase"] == "chat")
        cloud = type(websetup.build_router(page.app.cfg, page.app.secrets).cloud)
        monkeypatch.setattr(cloud, "chat", talk)
        return page

    world.ready = ready
    yield world
    mail.close()


def auto(page, **body):
    status, text = page.call("/api/auto", body)
    return status, json.loads(text)


def wait(test, seconds=20):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def test_turn_on_once_then_mail_and_files_are_handled(desk):
    page = desk.ready()
    assert auto(page, do="view")[1]["on"] is False
    desk.mail.put("Old mail from before.")
    status, row = auto(page, **FORM)
    assert status == 200 and row["on"] and row["folder"] == str(desk.folder), row
    time.sleep(0.6)
    desk.mail.put("When are you open?", subject="Hours")
    (desk.folder / "in" / "garden.txt").write_text("Plant the beans in May.")
    wait(lambda: len(desk.mail.delivered) == 1)
    wait(lambda: sum(item["state"] == "done" for item in auto(page, do="view")[1]["items"]) == 2)
    assert desk.mail.delivered[0][0] == ["ana@example.net"]
    assert page.state()["auto"] == {"paused": False, "trouble": "", "asking": 0}
    assert PASSWORD not in page.raw
    for path in [*desk.state.rglob("*"), *desk.folder.rglob("*")]:
        if path.is_file():
            assert PASSWORD.encode() not in path.read_bytes(), path

    page.app.close()
    desk.mail.put("Are you open today?", subject="Today")
    again = desk.ready()
    wait(lambda: len(desk.mail.delivered) == 2)
    assert again.app.auto and auto(again, do="view")[1]["address"] == OWN


@pytest.mark.parametrize("change,words", [
    ({"password": "bad-pass-word-1"}, "app password"),
    ({"password": ""}, "Paste the app password"),
    ({"password": "pässword"}, "app password"),
    ({"address": "not an address"}, "does not look right"),
    ({"address": "a@hotmail.com"}, "cannot do yet"),
    ({"name": ""}, "sign replies"),
    ({"imap_host": ""}, "server names"),
    ({"imap_host": "imap.example.org/evil"}, "looks like"),
    ({"address": "", "files": False}, "Connect mail"),
])
def test_what_is_wrong_is_said_and_nothing_is_turned_on(desk, change, words):
    page = desk.ready()
    status, row = auto(page, **{**FORM, **change})
    assert status == 400 and words in row["error"], row
    assert page.app.auto is None and not (desk.state / autopilot.SETTINGS).exists()
    assert not change.get("password") or change["password"] not in page.raw


def test_ask_first_pause_and_disconnect(desk):
    page = desk.ready()
    assert auto(page, **{**FORM, "first": "ask"})[0] == 200
    time.sleep(0.6)
    desk.mail.put("When are you open?")
    wait(lambda: page.state()["auto"]["asking"] == 1)
    item = next(item for item in auto(page, do="view")[1]["items"] if item["state"] == "asking")
    assert "9 to 17" in item["text"] and not desk.mail.delivered
    assert auto(page, do="pause")[1]["paused"]
    assert page.state()["auto"]["paused"]
    time.sleep(0.5)
    assert not desk.mail.delivered
    assert not auto(page, do="resume")[1]["paused"]
    assert auto(page, do="item", key=item["key"], op="send")[0] == 200
    wait(lambda: len(desk.mail.delivered) == 1)
    wait(lambda: auto(page, do="view")[1]["items"][0]["state"] == "done")
    assert auto(page, do="item", key=item["key"], op="send")[0] == 409
    assert auto(page, do="disconnect")[1]["on"] is False
    assert page.app.auto is None and "auto" not in page.state()
    assert not page.app.secrets.get(page.app._mail_slot(OWN))
    desk.mail.put("Hello again?")
    time.sleep(0.6)
    assert len(desk.mail.delivered) == 1


def test_saving_again_keeps_the_password_and_a_new_address_drops_the_old_one(desk):
    page = desk.ready()
    assert auto(page, **FORM)[0] == 200
    assert auto(page, **{**FORM, "password": "", "about": "Open from 10 to 18."})[1]["about"] == "Open from 10 to 18."
    assert auto(page, **{**FORM, "address": "", "password": ""})[1]["address"] == ""
    assert not page.app.secrets.get(page.app._mail_slot(OWN))


def test_remove_forgets_the_mail_account(desk):
    page = desk.ready()
    assert auto(page, **FORM)[0] == 200
    (desk.folder / "mine.txt").write_text("mine")
    assert page.call("/api/remove", {})[0] == 200
    assert page.app.done.wait(30)
    assert not page.app.secrets.get(page.app._mail_slot(OWN))
    assert not desk.state.exists() or not list(desk.state.iterdir())
    assert (desk.folder / "mine.txt").read_text() == "mine"


def test_turned_off_by_a_person_stays_off_until_opened(desk, monkeypatch):
    page = desk.ready()
    assert auto(page, **FORM)[0] == 200
    assert page.call("/api/off", {"by": "person"})[0] == 200
    assert page.app.done.wait(30)
    assert (desk.state / "turned-off").exists()

    def no(*_, **__):
        raise AssertionError("it must not start")
    monkeypatch.setattr(websetup.subprocess, "Popen", no)
    args = type("Args", (), {"state_dir": str(desk.state), "auto": True, "serve": False})()
    assert websetup.open_app(args) == 0


def _login_home(monkeypatch, tmp_path, system):
    calls = []
    monkeypatch.delenv("HAILPORTS_NO_SHORTCUT", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(autostart.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(autostart.sys, "platform", system)
    monkeypatch.setattr(autostart, "_launchctl", lambda *words: calls.append(words[0]))
    return calls


@pytest.mark.skipif(os.name == "nt", reason="Windows uses the registry")
def test_start_at_login_on_mac_and_linux(monkeypatch, tmp_path):
    state = tmp_path / "my state"
    calls = _login_home(monkeypatch, tmp_path, "darwin")
    assert autostart.turn_on(state) and autostart.turn_on(state)
    path = tmp_path / "Library/LaunchAgents/com.hailports.app.plist"
    doc = plistlib.loads(path.read_bytes())
    assert doc["ProgramArguments"][-1] == str(state) and "--auto" in doc["ProgramArguments"]
    assert calls == ["bootout", "bootstrap"]
    autostart.turn_off()
    assert not path.exists()

    _login_home(monkeypatch, tmp_path, "linux")
    assert autostart.turn_on(state)
    path = tmp_path / ".config/autostart/hailports.desktop"
    assert f"'{state}'" in path.read_text()
    autostart.turn_off()
    assert not path.exists()


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CI"), reason="writes to the Windows registry, so throwaway machines only")
def test_start_at_login_on_windows(monkeypatch, tmp_path):
    import winreg
    monkeypatch.delenv("HAILPORTS_NO_SHORTCUT", raising=False)
    run = r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert autostart.turn_on(tmp_path)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run) as key:
        assert "--auto" in winreg.QueryValueEx(key, "hailports")[0]
    autostart.turn_off()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run) as key, pytest.raises(FileNotFoundError):
        winreg.QueryValueEx(key, "hailports")


def test_nothing_is_installed_when_shortcuts_are_off(monkeypatch, tmp_path):
    calls = _login_home(monkeypatch, tmp_path, "darwin")
    monkeypatch.setenv("HAILPORTS_NO_SHORTCUT", "1")
    assert not autostart.turn_on(tmp_path)
    autostart.turn_off()
    assert not calls and not (tmp_path / "Library").exists()
