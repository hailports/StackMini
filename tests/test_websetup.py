"""The browser page, driven over HTTP the way the page drives it. No real model or provider."""

import argparse
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from hailports import catalog, websetup
from hailports.secrets_store import MemorySecrets
from hailports_setup.models import ModelChoice
from tests.test_setup_done_means import _patch_closed
from tests.test_setup_wizard_live import FakePublish, _env, _free_port, _listening, _patch_publish

KEY = "sk-unit-test-page-key-1234"
ROOT = Path(__file__).resolve().parents[1]


class Service:
    """An OpenAI-style paid service with a switchable fault."""

    def __init__(self):
        self.fault = ""
        self.good = KEY
        self.bodies = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                code, doc = 200, {"choices": [{"message": {"content": "paid answer"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}}
                if self.headers.get("Authorization") != "Bearer " + outer.good:
                    code, doc = 401, {"error": {"message": "Incorrect API key provided: " + str(self.headers.get("Authorization"))}}
                elif outer.fault == "credit":
                    code, doc = 429, {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}}
                self._reply(code, doc)

            def do_GET(self):
                self._reply(200, {"data": []})

            def _reply(self, code, doc):
                raw = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, fmt, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Page:
    def __init__(self, app):
        self.app = app
        self.url = app.serve()
        app.begin()
        self.seen = []
        self.raw = ""

    def call(self, path, body=None, **headers):
        head = {"X-Hailports": self.app.token, **headers}
        conn = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        conn.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, head)
        resp = conn.getresponse()
        text = resp.read().decode()
        conn.close()
        self.raw += text
        return resp.status, text

    def state(self):
        status, text = self.call("/api/state")
        assert status == 200
        return json.loads(text)

    def until(self, test, seconds=40):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            state = self.state()
            if test(state):
                return state
            time.sleep(0.03)
        raise AssertionError(f"timed out in {state}")

    def question(self, key):
        state = self.until(lambda s: s.get("question") or s["phase"] in ("failed", "chat"))
        assert state.get("question"), state
        assert state["question"]["key"] == key, state["question"]
        self.seen.append(key)
        return state["question"]

    def answer(self, key, value):
        row = self.question(key)
        status, _ = self.call("/api/answer", {"id": row["id"], "value": value})
        assert status == 200
        return row

    def ask(self, text):
        assert self.call("/api/chat", {"text": text})[0] == 200
        return self.until(lambda s: not s["thinking"])


@pytest.fixture
def world(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    publish, service, apps = FakePublish(), Service(), []
    _patch_publish(monkeypatch, publish)
    monkeypatch.setitem(catalog.DEFAULTS, "openai", (service.base, catalog.DEFAULTS["openai"][1]))
    monkeypatch.setattr(catalog, "price_row", lambda provider, model, base_url="": {"input_per_million": 1, "output_per_million": 2} if provider == "openai" and model == catalog.default_model("openai") else {})

    def start(secrets=None):
        from hailports.wizard import add_setup_args
        parser = argparse.ArgumentParser()
        add_setup_args(parser)
        args = parser.parse_args(["--state-dir", str(tmp_path / "state"), "--accel", "cpu", "--target-os", "linux",
                                  "--web-port", str(_free_port()), "--model-port", str(_free_port()), "--embed-port", str(_free_port())])
        app = websetup.App(args, secrets if secrets is not None else MemorySecrets({}, {}))
        apps.append(app)
        return Page(app)

    world = argparse.Namespace(start=start, publish=publish, service=service, state=tmp_path / "state")
    yield world
    for app in apps:
        app.close()
    publish.close()
    service.close()


def paid(page, mode="api", key=KEY):
    page.answer("mode", mode)
    page.answer("provider", "openai")
    page.answer("cloud_choice", "recommended")
    page.answer("spend", "5")
    page.answer("secret", key)


def test_local_setup_to_first_answer_in_three_questions(world):
    page = world.start()
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")
    state = page.until(lambda s: s["phase"] in ("chat", "failed"))
    assert state["phase"] == "chat", state
    assert page.seen == ["mode", "local_model", "download_ok"]
    state = page.ask("hello")
    assert state["messages"][-1]["content"] == "ready"
    assert "on this computer" in state["messages"][-1]["where"]
    port = int((world.state / "engine.port").read_text())
    assert _listening(port)
    page.app.close()
    assert not _listening(port)
    assert not (world.state / "engine.pid").exists()
    assert not (world.state / "app.json").exists()

    again = world.start()
    state = again.until(lambda s: s["phase"] in ("chat", "failed", "setup"))
    assert state["phase"] == "chat", state
    assert again.ask("hello")["messages"][-1]["content"] == "ready"


def test_paid_setup_to_first_answer_counts_the_money_and_hides_the_key(world):
    page = world.start()
    paid(page)
    state = page.until(lambda s: s["phase"] in ("chat", "failed"))
    assert state["phase"] == "chat", state
    state = page.ask("hello")
    assert state["messages"][-1]["content"] == "paid answer"
    assert state["spent"] > 0 and state["limit"] == 5
    assert KEY not in page.raw
    for path in world.state.rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path


def test_both_mode_sets_up_and_answers(world):
    page = world.start()
    paid(page, "hybrid")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")
    state = page.until(lambda s: s["phase"] in ("chat", "failed"))
    assert state["phase"] == "chat", state
    assert page.ask("hello")["messages"][-1]["content"] in ("ready", "paid answer")


def test_wrong_key_is_asked_again_and_never_shown(world):
    page = world.start()
    paid(page, key="sk-unit-test-wrong-key")
    row = page.answer("secret", KEY)
    assert "refused" in row["note"]
    assert page.until(lambda s: s["phase"] in ("chat", "failed"))["phase"] == "chat"
    assert "sk-unit-test-wrong-key" not in page.raw


def test_no_credit_says_so_and_continues_after_credit_is_added(world):
    world.service.fault = "credit"
    page = world.start()
    paid(page)
    row = page.question("no_credit")
    assert "no credit" in row["title"]
    world.service.fault = ""
    page.answer("no_credit", "again")
    assert page.until(lambda s: s["phase"] in ("chat", "failed", ) or s.get("question"))["phase"] == "chat"


def test_credit_running_out_in_chat_is_plain_words(world):
    page = world.start()
    paid(page)
    page.until(lambda s: s["phase"] == "chat")
    world.service.fault = "credit"
    state = page.ask("keep my words")
    assert "no credit" in state["error"] and "keep my words" in state["error"]
    assert state["messages"] == []
    world.service.fault = ""
    assert page.ask("hello")["messages"][-1]["content"] == "paid answer"


def test_back_returns_to_the_previous_question(world):
    page = world.start()
    page.answer("mode", "api")
    page.answer("provider", "openai")
    page.answer("cloud_choice", "back")
    page.answer("provider", "back")
    page.answer("mode", "local")
    page.answer("local_model", "back")
    page.answer("mode", "api")
    page.question("provider")


def test_custom_model_asks_its_price_and_rejects_nonsense(world):
    page = world.start()
    page.answer("mode", "api")
    page.answer("provider", "openai")
    page.answer("cloud_choice", "other")
    page.answer("cloud_model", "my-model")
    page.answer("price_in", "cheap")
    assert page.answer("price_in", "1")["note"]
    page.answer("price_out", "2")
    page.answer("spend", "0")
    assert page.answer("spend", "5")["note"]
    page.answer("secret", KEY)
    assert page.until(lambda s: s["phase"] in ("chat", "failed") or s.get("question"))["phase"] == "chat"
    assert world.service.bodies[-1]["model"] == "my-model"


def test_lost_download_offers_try_again_and_keeps_answers(world):
    world.publish.mode = "checksum"
    page = world.start()
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")
    page.question("retry")
    world.publish.mode = "ok"
    page.answer("retry", "retry")
    state = page.until(lambda s: s["phase"] in ("chat", "failed") or s.get("question"), 60)
    assert state["phase"] == "chat", state


def local(page):
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")


def settled(page):
    return page.until(lambda s: s["phase"] in ("chat", "failed") or s.get("question"), 60)


def test_full_disk_downloads_nothing_and_continues_once_there_is_space(world, monkeypatch):
    real = shutil.disk_usage
    monkeypatch.setattr("hailports.wizard.shutil.disk_usage", lambda path: argparse.Namespace(total=1, used=1, free=0))
    page = world.start()
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    row = page.question("retry")
    assert "disk" in json.dumps(row).lower() and "Traceback" not in json.dumps(row)
    assert world.publish.hits == []
    monkeypatch.setattr("hailports.wizard.shutil.disk_usage", real)
    page.answer("retry", "retry")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")
    assert settled(page)["phase"] == "chat"


def test_no_internet_at_the_start_says_so_and_continues_when_it_is_back(world, monkeypatch):
    with monkeypatch.context() as offline:
        _patch_closed(offline, _free_port())
        page = world.start()
        local(page)
        row = page.question("retry")
        assert "internet" in json.dumps(row).lower() and "Traceback" not in json.dumps(row)
    page.answer("retry", "retry")
    assert settled(page)["phase"] == "chat"


def test_busy_ports_are_stepped_around_and_left_alone(world):
    page = world.start()
    args = page.app.args
    with socket.socket() as web, socket.socket() as model:
        for sock, port in ((web, args.web_port), (model, args.model_port)):
            sock.bind(("127.0.0.1", port))
            sock.listen()
        local(page)
        assert settled(page)["phase"] == "chat"
        assert int((world.state / "engine.port").read_text()) != args.model_port
        assert page.ask("hello")["messages"][-1]["content"] == "ready"
        assert _listening(args.model_port)


def test_too_little_memory_never_starts_a_download(world, monkeypatch):
    def huge(hw, preference="auto"):
        return ModelChoice("huge", world.publish.base + "/model.gguf", "", "Q4", "test", 0, False, size=900 * 1024 ** 3, sha256="a" * 64)

    monkeypatch.setattr("hailports.wizard.pick_model", huge)
    page = world.start()
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    row = page.question("retry")
    assert "memory" in json.dumps(row).lower() and "Traceback" not in json.dumps(row)
    assert world.publish.hits == []
    page.answer("retry", "back")
    page.until(lambda s: s.get("question") and s["question"]["key"] in ("mode", "local_model"))


def test_closing_halfway_keeps_answers_for_next_time(world):
    page = world.start()
    page.answer("mode", "api")
    page.answer("provider", "openai")
    page.answer("cloud_choice", "recommended")
    page.question("spend")
    page.app.close()
    again = world.start()
    again.question("spend")


def test_no_password_store_keeps_the_key_for_this_session_and_asks_next_time(world):
    class Broken:
        def get(self, cfg):
            return None

        def set(self, cfg, value):
            raise OSError("no store")

    page = world.start(Broken())
    paid(page)
    state = page.until(lambda s: s["phase"] in ("chat", "failed"))
    assert state["phase"] == "chat", state
    assert state["session_key"] is True
    page.app.close()
    again = world.start(Broken())
    again.answer("secret", KEY)
    assert again.until(lambda s: s["phase"] in ("chat", "failed") or s.get("question"))["phase"] == "chat"


def test_other_sites_and_programs_are_refused(world):
    page = world.start()
    page.question("mode")
    own = f"127.0.0.1:{page.app.port}"
    assert page.call("/api/state", **{"X-Hailports": "wrong"})[0] == 403
    assert page.call("/api/state", **{"X-Hailports": ""})[0] == 403
    assert page.call("/api/state", Host="evil.example")[0] == 403
    assert page.call("/", Host="evil.example")[0] == 403
    assert page.call("/api/off", {}, Origin="https://evil.example")[0] == 403
    assert page.call("/api/state", Origin="http://" + own)[0] == 200
    status, text = page.call("/")
    assert status == 200 and page.app.token not in text
    if os.name != "nt":
        assert (world.state / "app.json").stat().st_mode & 0o77 == 0


def test_an_answer_counts_once(world):
    page = world.start()
    row = page.answer("mode", "api")
    assert page.call("/api/answer", {"id": row["id"], "value": "local"})[0] == 409
    page.question("provider")


def test_open_starts_one_background_app_and_reuses_it(tmp_path):
    state = tmp_path / "state"
    env = {**os.environ, "PYTHONPATH": str(ROOT), "HAILPORTS_NO_KEYCHAIN": "1"}
    command = [sys.executable, "-m", "hailports", "open", "--no-browser", "--state-dir", str(state)]
    first = subprocess.run(command, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=90)
    assert first.returncode == 0, first.stdout + first.stderr
    row = json.loads((state / "app.json").read_text())
    try:
        second = subprocess.run(command, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=90)
        assert second.stdout.splitlines()[-1] == first.stdout.splitlines()[-1]
    finally:
        conn = http.client.HTTPConnection("127.0.0.1", row["port"], timeout=10)
        conn.request("POST", "/api/off", "{}", {"X-Hailports": row["token"]})
        assert conn.getresponse().status == 200
    end = time.monotonic() + 15
    while (state / "app.json").exists() and time.monotonic() < end:
        time.sleep(0.1)
    assert not (state / "app.json").exists()


def test_a_key_is_never_sent_over_plain_http_to_the_internet():
    good = ("https://api.example.com/v1", "http://127.0.0.1:9/v1", "http://localhost:9/v1", "http://192.168.1.4:9/v1")
    bad = ("http://api.example.com/v1", "ftp://x", "https://", "https://me:pw@example.com", "nonsense", "http://8.8.8.8/v1")
    assert all(websetup.safe_address(url) for url in good)
    assert not any(websetup.safe_address(url) for url in bad)


def test_remove_deletes_what_setup_made_and_nothing_else(world):
    store = MemorySecrets({}, {})
    page = world.start(store)
    page.answer("mode", "local")
    page.answer("local_model", "auto")
    page.answer("download_ok", "yes")
    page.until(lambda s: s["phase"] == "chat")
    port = int((world.state / "engine.port").read_text())
    (world.state / "my-notes.txt").write_text("mine")
    assert page.call("/api/size", {})[0] == 200
    assert page.call("/api/remove", {})[0] == 200
    assert page.app.done.wait(20)
    assert not _listening(port)
    assert [path.name for path in world.state.iterdir()] == ["my-notes.txt"]


def test_a_saved_answer_with_quotes_reads_back_the_same():
    from hailports import config
    doc = {"typed_prices": json.dumps({"compatible|m": {"input_per_million": 1.0}}), "path": "C:\\new\\", "plain": "it's"}
    assert config.loads(config.dumps(doc)) == doc


def test_an_answered_question_is_gone_before_the_next_one_comes():
    io = websetup.WebIO()
    io.question = {"id": 1, "key": "mode"}
    assert io.reply(1, "api")
    assert io.question is None and not io.reply(1, "api")
