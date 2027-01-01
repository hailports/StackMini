import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from hailports.clip import local_bridge as lb

EXT = "chrome-extension://" + "a" * 32


def test_origin_rules():
    assert lb.origin_ok(None)
    assert not lb.origin_ok(EXT, ids=set())
    assert lb.origin_ok(EXT, ids={"a" * 32})
    assert not lb.origin_ok(EXT, ids={"b" * 32})
    assert not lb.origin_ok("https://evil.example", ids=set())
    assert not lb.origin_ok("http://127.0.0.1:8000", ids=set())
    assert not lb.origin_ok("null", ids=set())


def test_host_rules():
    assert lb.host_ok("127.0.0.1:18764")
    assert lb.host_ok("localhost:18764")
    assert not lb.host_ok("evil.example:18764")
    assert not lb.host_ok(None)


def test_clean_messages_drops_junk():
    msgs = lb.clean_messages({"messages": [{"role": "system", "content": "s"}, {"role": "tool", "content": "x"}, "bad", {"role": "user", "content": 3}]})
    assert msgs == [{"role": "system", "content": "s"}]


@pytest.fixture()
def server(monkeypatch):
    monkeypatch.setenv("PAISTY_EXTENSION_IDS", "a" * 32)
    calls = []

    def fake(messages):
        calls.append(messages)
        return "Tuesday works.", "claude"

    monkeypatch.setattr(lb.Handler, "drafter", staticmethod(fake))
    monkeypatch.setattr(lb.Handler, "permitted", staticmethod(lambda: True))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), lb.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], calls
    srv.shutdown()


def _post(port, headers, body=None):
    data = json.dumps(body or {"messages": [{"role": "user", "content": "hi"}]}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=data, headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read()), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}"), dict(err.headers)


def test_extension_gets_a_draft(server):
    port, calls = server
    code, doc, headers = _post(port, {"Origin": EXT})
    assert code == 200
    assert doc["choices"][0]["message"]["content"] == "Tuesday works."
    assert headers.get("Access-Control-Allow-Origin") == EXT
    assert calls


def test_local_program_without_origin_is_allowed(server):
    port, _ = server
    assert _post(port, {})[0] == 200


def test_web_page_is_refused(server):
    port, calls = server
    code, _doc, headers = _post(port, {"Origin": "https://evil.example"})
    assert code == 403
    assert "Access-Control-Allow-Origin" not in headers
    assert not calls


def test_rebinding_host_is_refused(server):
    port, calls = server
    assert _post(port, {"Origin": EXT, "Host": "evil.example"})[0] == 403
    assert not calls


def test_offline_engine_is_a_503(monkeypatch, server):
    port, _ = server

    def boom(_messages):
        raise RuntimeError("no engines")

    monkeypatch.setattr(lb.Handler, "drafter", staticmethod(boom))
    code, doc, _ = _post(port, {"Origin": EXT})
    assert code == 503 and "no engines" in doc["error"]["message"]


def test_no_plan_means_no_draft(monkeypatch, server):
    port, calls = server
    monkeypatch.setattr(lb.Handler, "permitted", staticmethod(lambda: False))
    code, doc, _ = _post(port, {"Origin": EXT})
    assert code == 402 and "trial or plan" in doc["error"]["message"]
    assert not calls


def test_plan_check_asks_the_app_gate(monkeypatch):
    from hailports.clip import gate
    seen = []
    monkeypatch.setattr(gate, "allowed", lambda *a, **k: seen.append(a) or False)
    assert lb.permitted() is False
    assert seen


def test_binds_loopback_only():
    import inspect
    assert '("127.0.0.1", port)' in inspect.getsource(lb.serve)


def test_only_the_store_extension_once_its_id_is_known(monkeypatch):
    monkeypatch.delenv("PAISTY_EXTENSION_IDS", raising=False)
    monkeypatch.setattr(lb, "STORE_ID", "")
    assert not lb.origin_ok("chrome-extension://" + "a" * 32)
    monkeypatch.setattr(lb, "STORE_ID", "a" * 32)
    assert lb.origin_ok("chrome-extension://" + "a" * 32)
    assert not lb.origin_ok("chrome-extension://" + "b" * 32)


def test_the_running_helper_saves_its_own_process_number(tmp_path, monkeypatch):
    import os

    class Server:
        def __init__(self, *_): pass
        def serve_forever(self): pass

    monkeypatch.setattr(lb, "ThreadingHTTPServer", Server)
    monkeypatch.setattr(lb.Path, "home", lambda: tmp_path)
    lb.serve(1)
    assert (tmp_path / ".config/paiste/bridge.pid").read_text() == str(os.getpid())


def test_the_helper_notices_that_paisty_is_gone():
    import os
    import subprocess
    import sys
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert lb.app_running(os.getpid())
    assert not lb.app_running(done.pid)
