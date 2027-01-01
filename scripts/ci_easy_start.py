"""Use the double-click package the way a person does, on a throwaway computer.

Unzips the package, runs its start file, clicks through setup in a real browser,
gets an answer from a real local engine, survives a crash, switches to a paid
service (a stand-in on this machine), and turns everything off. Saves pictures.

Run by CI only. Never run it on a computer that already uses hailports.
Usage: ci_easy_start.py PACKAGE_FOLDER PICTURE_FOLDER
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

KEY = "sk-stand-in-service-key-0001"


def stand_in_words(body: dict) -> str:
    """What the stand-in AI says: full auto sends a fixed set of rules first, chat does not."""
    rules = str(((body.get("messages") or [{}])[0]).get("content") or "")
    if rules.startswith("You answer email"):
        return "REPLY\nHi Ana, we are open from 9 to 17."
    if rules.startswith("You check"):
        return "YES"
    return "A short plan for the garden." if rules.startswith("Summarize the file") else "Hello from the paid service."


class StandIn(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        good = self.headers.get("Authorization") == "Bearer " + KEY
        doc = {"choices": [{"message": {"content": stand_in_words(body)}}], "usage": {"prompt_tokens": 20, "completion_tokens": 8}}
        self.reply(200 if good else 401, doc if good else {"error": {"message": "Incorrect API key provided"}})

    def do_GET(self):
        self.reply(200, {"data": []})

    def reply(self, code, doc):
        raw = json.dumps(doc).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        return


def listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_gone(path: Path) -> None:
    end = time.monotonic() + 60
    while path.exists() and time.monotonic() < end:
        time.sleep(0.2)
    assert not path.exists(), f"{path.name} is still there"


def full_auto(page, shot, folder: Path) -> None:
    """Turn it on once, then a file and (where a mail server runs) a mail are handled with no question."""
    mail = bool(os.environ.get("HAILPORTS_TEST_MAIL"))
    title = page.locator("#title")
    page.set_viewport_size({"width": 1100, "height": 1100})
    page.locator("#auto").click()
    expect(title).to_have_text("Full auto")
    shot("full-auto")
    if mail:
        page.locator("#a-address").fill("sam@example.org")
        page.locator("#a-password").fill("wrong-word")
        page.locator("#a-name").fill("Sam Roe")
        page.locator("#a-about").fill("The shop is open from 9 to 17.")
        page.locator("#a-go").click()
        page.locator("#a-imap").fill("localhost")
        page.locator("#a-smtp").fill("localhost")
        page.locator("#a-go").click()
        expect(page.locator("#body .note")).to_contain_text("Use an app password", timeout=90_000)
        shot("full-auto-wrong-password")
        page.locator("#a-password").fill("app-pass-word-77")
    page.locator("#a-go").click()
    expect(title).to_have_text("Full auto is on", timeout=90_000)
    shot("full-auto-on")
    time.sleep(5)
    (folder / "in" / "garden.txt").write_text("Plant the beans in May. Water them twice a week.", encoding="utf-8")
    if mail:
        import smtplib
        with smtplib.SMTP("127.0.0.1", 3025) as smtp:
            smtp.sendmail("ana@example.net", ["sam@example.org"], "From: Ana Lee <ana@example.net>\r\nTo: sam@example.org\r\nSubject: Hours\r\nMessage-ID: <one@example.net>\r\n\r\nWhen are you open?\r\n")
        expect(page.locator('.item[data-state="waiting"]')).to_be_visible(timeout=150_000)
        shot("full-auto-about-to-send")
        page.get_by_role("button", name="Send now").click()
    expect(page.locator('.item[data-state="done"]')).to_have_count(2 if mail else 1, timeout=150_000)
    shot("full-auto-done")
    made = [path for path in folder.rglob("*") if path.is_file() and path.name != "garden.txt"]
    assert len(made) == 1 and "garden" in made[0].read_text(encoding="utf-8"), made
    if mail:
        import imaplib
        import ssl
        box = imaplib.IMAP4_SSL("localhost", 993, ssl_context=ssl.create_default_context())
        box.login("ana@example.net", "ana-word")
        box.select("INBOX", readonly=True)
        found = box.search(None, "ALL")[1][0].split()
        text = box.fetch(found[0], "(RFC822)")[1][0][1].decode()
        box.logout()
        assert len(found) == 1 and "9 to 17" in text and "In-Reply-To: <one@example.net>" in text, (len(found), text)
    page.set_viewport_size({"width": 390, "height": 900})
    shot("full-auto-narrow")
    page.get_by_role("button", name="Pause everything").click()
    expect(title).to_have_text("Full auto is paused")
    page.get_by_role("button", name="Disconnect").click()
    expect(title).to_have_text("Full auto")
    shot("full-auto-form-narrow")
    page.get_by_role("button", name="Back to chat").click()
    expect(page.locator("#chat")).to_be_visible()


def main(packages: Path, pictures: Path) -> None:
    pictures.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="easy start "))
    state = work / "settings"
    env = {**os.environ, "HAILPORTS_APP_DIR": str(work / "my app"), "HAILPORTS_CONFIG_DIR": str(state),
           "HAILPORTS_NO_KEYCHAIN": "1", "HAILPORTS_NO_SHORTCUT": "1", "HAILPORTS_NO_PAUSE": "1",
           "HAILPORTS_FOLDER": str(work / "my folder")}
    system = {"darwin": "mac", "win32": "windows"}.get(sys.platform, "linux")
    package = packages / f"hailports-{system}.zip"
    if system == "windows":
        # A plain Windows desktop has no PowerShell 7 modules. The start file below still sees them, on purpose.
        plain = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
        unzip = f"$ErrorActionPreference='Stop'; Expand-Archive -LiteralPath '{package}' -DestinationPath '{work}'"
        subprocess.run(["powershell", "-NoProfile", "-Command", unzip], env=plain, check=True)
        # The same command Windows uses for a double-click, run from the unzipped folder.
        start = ["cmd.exe", "/c", "Start hailports.bat"]
    else:
        subprocess.run(["unzip", "-q", str(package), "-d", str(work)], check=True)
        start = [str(next((work / "hailports").glob("[Ss]tart*")))]

    print("unzipped:", sorted(path.name for path in (work / "hailports").iterdir()), flush=True)

    def launch() -> str:
        began = time.monotonic()
        done = subprocess.run([*start, "--no-browser", "--model", "tiny", "--accel", "cpu"], env=env, cwd=work / "hailports", stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        # The address holds a private code, so the log shows everything except that line.
        print("\n".join(line for line in (done.stdout + done.stderr).splitlines() if "/#" not in line), flush=True)
        print(f"start file took {time.monotonic() - began:.1f} s, exit {done.returncode}", flush=True)
        if done.returncode:
            log = state / "app.log"
            raise SystemExit(log.read_text(errors="replace")[-4000:] if log.is_file() else "the start file failed")
        return next(line for line in done.stdout.splitlines() if "/#" in line).strip()

    service = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    old = work / "my app" / "venv-000000000000"
    old.mkdir(parents=True)
    url = launch()
    assert not old.exists(), "the old version is still there"
    venv = [path for path in (work / "my app").glob("venv-*")]
    assert len(venv) == 1 and list(venv[0].rglob("hailports/download.py")), "the start file removed the version in use"
    assert list((work / "my app" / "files").glob("*.whl")), "no copy was kept for the shortcut"
    with sync_playwright() as play:
        browser = play.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1100, "height": 800})
        problems: list[str] = []
        page.on("pageerror", lambda exc: problems.append(str(exc)))
        page.on("console", lambda msg: problems.append(msg.text) if msg.type == "error" and "status of 400" not in msg.text else None)
        page.on("dialog", lambda dialog: dialog.accept())
        shots = iter(range(1, 99))

        def shot(name):
            page.screenshot(path=str(pictures / f"{system}-{next(shots):02d}-{name}.png"))

        def pick(value, name):
            box = page.locator(f'button[data-value="{value}"]')
            expect(box).to_be_visible(timeout=60_000)
            shot(name)
            box.click()

        def fill(title, value, name):
            expect(page.locator("#title")).to_contain_text(title, timeout=60_000)
            shot(name)
            page.locator("#box").fill(value)
            page.get_by_role("button", name="Continue").click()

        def ask(text, where, name):
            # Stops right away when the page says what went wrong.
            over = page.locator("#chat:visible, #setup:visible .row button:text-is('Try again')").first
            expect(over).to_be_visible(timeout=300_000)
            expect(page.locator("#chat")).to_be_visible(timeout=1_000)
            before = page.locator(".msg.assistant").count()
            page.locator("#text").fill(text)
            page.locator("#text").press("Enter")
            expect(page.locator(".msg.assistant")).to_have_count(before + 1, timeout=180_000)
            expect(page.locator(".msg.assistant small").last).to_contain_text(where)
            shot(name)

        try:
            page.goto(url)
            pick("local", "where")
            pick("tiny", "model")
            pick("yes", "download")
            ask("Once upon a time", "on this computer", "local-answer")
            port = int((state / "engine.port").read_text())
            assert listening(port)

            app = json.loads((state / "app.json").read_text())["pid"]
            os.kill(app, signal.SIGTERM if system == "windows" else signal.SIGKILL)
            time.sleep(2)
            url = launch()
            page.goto("about:blank")
            # The page kept asking while the app was down. Those lines are expected here and nowhere else.
            problems[:] = [line for line in problems if "ERR_CONNECTION_REFUSED" not in line]
            page.goto(url)
            ask("The little dog", "on this computer", "after-a-crash")

            page.locator("#settings").click()
            pick("again", "settings")
            pick("api", "change-where")
            pick("compatible", "service")
            fill("address", f"http://127.0.0.1:{service.server_address[1]}/v1", "address")
            fill("exact name", "stand-in", "model-name")
            fill("input tokens", "1", "price-in")
            fill("output tokens", "2", "price-out")
            fill("most you want to spend", "5", "limit")
            fill("key", "sk-wrong", "key")
            expect(page.locator("#body .note")).to_contain_text("refused", timeout=60_000)
            fill("key", KEY, "wrong-key")
            ask("Say hello", "Another service", "paid-answer")
            assert not listening(port), "the local engine kept running after switching to online only"
            page.set_viewport_size({"width": 390, "height": 800})
            shot("narrow")
            page.locator("#off").click()
            expect(page.locator("#title")).to_contain_text("is off")
            shot("off")
            wait_gone(state / "app.json")
            for path in state.rglob("*"):
                if path.is_file():
                    assert KEY.encode() not in path.read_bytes(), f"the key is in {path.name}"

            # The stand-in computer has no password store, so the key is asked again.
            url = launch()
            page.goto("about:blank")
            page.goto(url)
            fill("key", KEY, "key-again")
            ask("Hello again", "Another service", "opened-again")
            full_auto(page, shot, work / "my folder")
            page.locator("#settings").click()
            pick("remove", "settings-again")
            expect(page.locator("#title")).to_contain_text("Remove hailports?")
            shot("remove")
            page.get_by_role("button", name="Remove it").click()
            expect(page.locator("#title")).to_contain_text("is removed")
            shot("removed")
            wait_gone(work / "my app")
            left = [path.name for path in state.iterdir()] if state.exists() else []
            assert not left, left
        except BaseException:
            shot("failed")
            log = state / "app.log"
            print(log.read_text(errors="replace")[-4000:] if log.is_file() else "no app log")
            raise
        finally:
            browser.close()
        assert not problems, problems
    print("easy start: passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
