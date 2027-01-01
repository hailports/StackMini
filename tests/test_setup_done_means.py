"""Done-means setup failures. Fake engine, mock provider, no real keys or models."""

from __future__ import annotations

import argparse
import errno
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hailports import config as config_mod
from hailports import download as download_mod
from hailports.cli import main as cli_main
from hailports.osapi import pid_alive
from hailports.promptui import PlainIO
from hailports.setup_helper import cloud_problem, written_fix
from hailports.wizard import Wizard, add_setup_args, main as wizard_main
from hailports_setup.models import BinaryChoice, ModelChoice
from tests.test_setup_wizard_live import (
    MODEL,
    FakePublish,
    _env,
    _free_port,
    _listening,
    _patch_publish,
    _run,
    _stop_port,
)

WRONG = "wrong-key-TESTVALUE-91"
GOOD = "good-key-TESTVALUE-91"


class MockCloud:
    def __init__(self, mode="ok", expect=GOOD, port=0):
        self.mode = mode
        self.expect = expect
        self.hits = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(("GET", self.path, self.headers.get("Authorization") or ""))
                auth = self.headers.get("Authorization") or ""
                if outer.mode == "401" or GOOD not in auth and outer.expect not in auth:
                    if outer.mode in ("401", "ok", "402", "quota", "rate") and outer.expect not in auth:
                        self._send(401, {"error": "bad key " + WRONG})
                        return
                if outer.mode == "402":
                    self._send(402, {"error": "payment required"})
                    return
                if outer.mode == "quota":
                    self._send(429, {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}})
                    return
                if outer.mode == "rate":
                    self._send(429, {"error": {"code": "rate_limit_exceeded", "message": "Rate limit reached"}})
                    return
                self._send(200, {"data": [{"id": "mock"}]})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                outer.hits.append(("POST", self.path, self.headers.get("Authorization") or ""))
                auth = self.headers.get("Authorization") or ""
                if outer.expect not in auth:
                    self._send(401, {"error": "bad key"})
                    return
                if "embeddings" in self.path:
                    self._send(200, {"data": [{"embedding": [0.2, 0.8]}]})
                    return
                self._send(200, {
                    "choices": [{"message": {"content": "mock-answer"}}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                })

            def _send(self, code, doc):
                raw = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, fmt, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", int(port or 0)), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self):
        self.server.shutdown()


def _closed_base() -> str:
    return f"http://127.0.0.1:{_free_port()}/v1"


def _api_args(tmp_path, base, extra=None):
    web = _free_port()
    args = [
        "--yes", "--mode", "api",
        "--provider", "openai",
        "--base-url", base,
        "--cloud-model", "mock",
        "--state-dir", str(tmp_path / "state"),
        "--web-port", str(web),
        "--ram-gb", "16", "--target-os", "linux",
    ]
    if extra:
        args.extend(extra)
    return args


def _texts(tmp_path, capsys) -> str:
    out = capsys.readouterr()
    blobs = [out.out, out.err]
    state = tmp_path / "state"
    for path in (
        state / "setup.log",
        state / "config.yaml",
        state / "setup-progress.yaml",
        tmp_path / "data" / "activity.jsonl",
    ):
        if path.is_file():
            blobs.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(blobs)


def _no_secret(secret: str, text: str) -> None:
    assert secret not in text


def test_uninstall_preview_changes_nothing_then_apply_stops_the_fake_engine(tmp_path, monkeypatch, capsys):
    publish = FakePublish()
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        assert _listening(port)
        state = tmp_path / "state"
        cfg = state / "config.yaml"
        assert cfg.is_file()
        services = list((state / "services").glob("*"))
        assert services
        preview = cli_main(["--config", str(cfg), "uninstall"])
        printed = capsys.readouterr().out
        assert preview == 0
        assert "Preview" in printed
        assert cfg.is_file()
        assert all(path.is_file() for path in services)
        assert _listening(port)
        assert (state / "models" / "fake.gguf").is_file()
        applied = cli_main(["--config", str(cfg), "uninstall", "--apply"])
        printed = capsys.readouterr().out
        assert applied == 0
        assert not _listening(port)
        assert not cfg.exists()
        assert not any((state / "services").glob("*"))
        pid_path = state / "engine.pid"
        assert not pid_path.exists() or not pid_alive(int(pid_path.read_text(encoding="utf-8").strip() or 0))
        assert (state / "downloads" / "engine.tar.gz").is_file()
        assert (state / "models" / "fake.gguf").is_file()
        assert "Left on disk" in printed
        assert "models" in printed
    finally:
        publish.close()
        _stop_port(port)


def test_uninstall_removes_downloads_only_with_the_separate_flag(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        state = tmp_path / "state"
        cfg_text = (state / "config.yaml").read_text(encoding="utf-8")
        assert cli_main(["--config", str(state / "config.yaml"), "uninstall", "--apply"]) == 0
        assert (state / "models" / "fake.gguf").is_file()
        (state / "config.yaml").write_text(cfg_text, encoding="utf-8")
        assert cli_main(["--config", str(state / "config.yaml"), "uninstall", "--apply", "--remove-downloads"]) == 0
        assert not (state / "models").exists()
        assert not (state / "downloads").exists()
        assert not (state / "engine").exists()
    finally:
        publish.close()
        _stop_port(port)


def test_uninstall_leaves_a_process_setup_did_not_start(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    state = tmp_path / "state"
    state.mkdir()
    (state / "config.yaml").write_text("mode: local\nos: linux\nlabel: com.hailports.linux\n", encoding="utf-8")
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (state / "engine.pid").write_text(str(sleeper.pid) + "\n", encoding="utf-8")
        (state / "engine.port").write_text(str(_free_port()) + "\n", encoding="utf-8")
        code = cli_main(["--config", str(state / "config.yaml"), "uninstall", "--apply"])
        assert code == 2
        assert sleeper.poll() is None
        assert (state / "config.yaml").is_file()
    finally:
        sleeper.kill()
        sleeper.wait(timeout=5)


def test_wrong_key_is_plain_and_a_new_key_resumes(tmp_path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    monkeypatch.setenv("HAILPORTS_API_KEY", WRONG)
    cloud = MockCloud(mode="401", expect=GOOD)
    try:
        code = wizard_main(_api_args(tmp_path, cloud.base))
        text = _texts(tmp_path, capsys)
        assert code == 2
        assert "The key was refused." in text
        _no_secret(WRONG, text)
        assert not (tmp_path / "state" / "config.yaml").exists()
        monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
        code = wizard_main(_api_args(tmp_path, cloud.base, ["--resume"]))
        text = _texts(tmp_path, capsys)
        assert code == 0
        assert "Cloud endpoint answered." in text
        _no_secret(WRONG, text)
        _no_secret(GOOD, text)
        cfg = (tmp_path / "state" / "config.yaml").read_text(encoding="utf-8")
        _no_secret(GOOD, cfg)
    finally:
        cloud.close()


class _KeyIO(PlainIO):
    def __init__(self, on_retry):
        super().__init__()
        self.on_retry = on_retry
        self.key_asks = 0
        self.retry_asks = 0

    def choose(self, key, title, explain, choices, default):
        if key == "key":
            self.key_asks += 1
            if self.key_asks == 1:
                return "env"
            return self.on_retry(self, "key")
        if key == "key_retry":
            self.retry_asks += 1
            return self.on_retry(self, "key_retry")
        if key == "mode":
            return "api"
        return default

    def ask(self, key, title, explain, default=""):
        return default

    def confirm(self, key, title, explain, default=True):
        return default

    def secret(self, title):
        return ""


def _wizard_args(tmp_path, base):
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    return parser.parse_args(_api_args(tmp_path, base)[1:])


def test_wrong_key_back_and_retry_with_a_new_key(tmp_path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    monkeypatch.setenv("HAILPORTS_API_KEY", WRONG)
    cloud = MockCloud(mode="401", expect=GOOD)
    try:
        def back_then_stop(io, key):
            if key == "key_retry" and io.retry_asks == 1:
                return "back"
            if key == "key":
                return "env"
            return "stop"

        io = _KeyIO(back_then_stop)
        args = _wizard_args(tmp_path, cloud.base)
        args.yes = False
        args.non_interactive = False
        code = Wizard(args, io).run()
        text = _texts(tmp_path, capsys)
        assert code == 2
        assert io.key_asks >= 2
        assert "The key was refused." in text
        _no_secret(WRONG, text)

        def retry_new(io, key):
            if key == "key_retry":
                monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
                return "retry"
            return "env"

        io = _KeyIO(retry_new)
        args = _wizard_args(tmp_path, cloud.base)
        args.yes = False
        args.resume = True
        code = Wizard(args, io).run()
        text = _texts(tmp_path, capsys)
        assert code == 0
        _no_secret(WRONG, text)
        _no_secret(GOOD, text)
    finally:
        cloud.close()


def test_no_credit_402_and_quota_are_not_a_rate_limit(tmp_path, monkeypatch, capsys):
    for mode, needle in (("402", "no credit"), ("quota", "no credit"), ("rate", "rate limit")):
        _env(tmp_path, monkeypatch)
        monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
        cloud = MockCloud(mode=mode, expect=GOOD)
        try:
            started = time.monotonic()
            code = wizard_main(_api_args(tmp_path / mode, cloud.base))
            text = _texts(tmp_path / mode, capsys)
            assert code == 2
            assert needle in text.lower()
            if mode != "rate":
                assert "another provider" in text.lower() or "switch to local" in text.lower()
                assert "rate limit" not in text.lower()
                assert len(cloud.hits) <= 2
            else:
                assert "no credit" not in text.lower()
            assert time.monotonic() - started < 8
            _no_secret(GOOD, text)
        finally:
            cloud.close()
    assert "no credit" in written_fix("This account has no credit left.").lower() or "another provider" in written_fix("insufficient_quota").lower()
    assert cloud_problem("HTTP 429 insufficient_quota") == "no_credit"
    assert cloud_problem("HTTP 429 rate_limit_exceeded") == "rate_limit"


def test_full_disk_stops_before_download(tmp_path, monkeypatch, capsys):
    publish = FakePublish()
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)

        class Usage:
            free = 0
            total = 1
            used = 1

        monkeypatch.setattr("hailports.wizard.shutil.disk_usage", lambda path: Usage())
        from tests.test_setup_wizard_live import _args
        args, port = _args(tmp_path)
        code = wizard_main(args)
        text = capsys.readouterr().out
        assert code == 2
        assert "no space" in text.lower() or "disk" in text.lower()
        assert publish.hits == []
    finally:
        publish.close()
        _stop_port(port)


def test_enospc_keeps_the_part_file_and_resume_finishes(tmp_path, monkeypatch, capsys):
    publish = FakePublish()
    port = 0
    real = download_mod._write_chunk
    state = {"boom": True}

    def flaky(handle, chunk):
        if state["boom"]:
            handle.write(chunk[: max(1, len(chunk) // 2)])
            err = OSError(errno.ENOSPC, "No space left on device")
            err.errno = errno.ENOSPC
            raise err
        return real(handle, chunk)

    try:
        monkeypatch.setattr(download_mod, "_write_chunk", flaky)
        code, port = _run(tmp_path, monkeypatch, publish)
        text = capsys.readouterr().out + capsys.readouterr().err
        log = tmp_path / "state" / "setup.log"
        if log.is_file():
            text += log.read_text(encoding="utf-8")
        assert code == 2
        assert "disk is full" in text.lower()
        parts = list((tmp_path / "state").rglob("*.part"))
        assert parts
        assert "download failed" not in text.lower() or "disk is full" in text.lower()
        state["boom"] = False
        monkeypatch.setattr(download_mod, "_write_chunk", real)
        from tests.test_setup_wizard_live import _args
        args, port = _args(tmp_path, ["--resume"])
        code = wizard_main(args)
        assert code == 0
        assert (tmp_path / "state" / "models" / "fake.gguf").read_bytes() == MODEL
        assert not list((tmp_path / "state").rglob("*.part"))
    finally:
        publish.close()
        _stop_port(port)


def _patch_closed(monkeypatch, port):
    base = f"http://127.0.0.1:{port}"

    def binary(hw, tag="b12078"):
        blob = b"closed"
        return BinaryChoice(tag, base + "/engine.tar.gz", "engine.tar.gz", "cpu", [], size=len(blob), sha256="00" * 32)

    def model_choice(hw, preference="auto"):
        blob = b"closed-model"
        return ModelChoice("fake", base + "/model.gguf", "", "Q4", "test", 512, False, size=len(blob), sha256="11" * 32)

    monkeypatch.setattr("hailports.wizard.pick_binary", binary)
    monkeypatch.setattr("hailports.wizard.pick_model", model_choice)
    monkeypatch.setattr("hailports_setup.models.pick_model", model_choice)


def test_offline_setup_stops_after_three_retries_and_resumes(tmp_path, monkeypatch, capsys):
    closed = _free_port()
    publish = FakePublish()
    cloud = MockCloud()
    port = 0
    try:
        # local
        local_dir = tmp_path / "local"
        local_dir.mkdir()
        _env(local_dir, monkeypatch)
        _patch_closed(monkeypatch, closed)
        from tests.test_setup_wizard_live import _args
        args, port = _args(local_dir)
        code = wizard_main(args)
        text = capsys.readouterr().out
        assert code == 2
        assert "Stopped after 3 retries." in text
        _patch_publish(monkeypatch, publish)
        args, port = _args(local_dir, ["--resume"])
        code = wizard_main(args)
        assert code == 0
        _stop_port(port)

        # api
        api_dir = tmp_path / "api"
        api_dir.mkdir()
        _env(api_dir, monkeypatch)
        monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
        api_port = _free_port()
        api_base = f"http://127.0.0.1:{api_port}/v1"
        code = wizard_main(_api_args(api_dir, api_base))
        text = capsys.readouterr().out
        assert code == 2
        assert "Stopped after 3 retries." in text
        api_cloud = MockCloud(port=api_port)
        try:
            code = wizard_main(_api_args(api_dir, api_base, ["--resume"]))
            assert code == 0
        finally:
            api_cloud.close()

        # hybrid
        hybrid_dir = tmp_path / "hybrid"
        hybrid_dir.mkdir()
        _env(hybrid_dir, monkeypatch)
        monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
        _patch_closed(monkeypatch, closed)
        web, model, embed = _free_port(), _free_port(), _free_port()
        hybrid_port = _free_port()
        hybrid_base = f"http://127.0.0.1:{hybrid_port}/v1"
        hybrid = [
            "--yes", "--mode", "hybrid", "--download", "--model", "tiny",
            "--provider", "openai", "--base-url", hybrid_base, "--cloud-model", "mock",
            "--state-dir", str(hybrid_dir / "state"),
            "--web-port", str(web), "--model-port", str(model), "--embed-port", str(embed),
            "--ram-gb", "16", "--target-os", "linux", "--accel", "cpu",
            "--allow-missing-model",
        ]
        code = wizard_main(hybrid)
        text = capsys.readouterr().out
        assert code == 2
        assert "Stopped after 3 retries." in text
        _patch_publish(monkeypatch, publish)
        hybrid_cloud = MockCloud(port=hybrid_port)
        hybrid = [
            "--yes", "--mode", "hybrid", "--download", "--model", "tiny", "--resume",
            "--provider", "openai", "--base-url", hybrid_base, "--cloud-model", "mock",
            "--state-dir", str(hybrid_dir / "state"),
            "--web-port", str(web), "--model-port", str(model), "--embed-port", str(embed),
            "--ram-gb", "16", "--target-os", "linux", "--accel", "cpu",
        ]
        try:
            code = wizard_main(hybrid)
            port = model
            assert code == 0
        finally:
            hybrid_cloud.close()
    finally:
        publish.close()
        cloud.close()
        _stop_port(port)


def _enable_spend(cfg_path: Path) -> None:
    cfg = config_mod.load_file(cfg_path)
    cfg["spend"] = {
        "monthly_usd": 20,
        "prices": {"openai": {"input_per_million": 1, "output_per_million": 1}},
    }
    config_mod.save_file(cfg_path, cfg)


def test_mock_provider_api_reaches_a_first_answer(tmp_path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
    cloud = MockCloud()
    try:
        code = wizard_main(_api_args(tmp_path, cloud.base))
        text = capsys.readouterr().out
        assert code == 0
        assert "Cloud endpoint answered." in text
        cfg = tmp_path / "state" / "config.yaml"
        _enable_spend(cfg)
        chat = cli_main(["--config", str(cfg), "chat", "Say hello"])
        answer = capsys.readouterr().out
        assert chat == 0
        assert "mock-answer" in answer
        _no_secret(GOOD, text + answer + cfg.read_text(encoding="utf-8"))
    finally:
        cloud.close()


def test_mock_provider_hybrid_reaches_a_first_answer(tmp_path, monkeypatch, capsys):
    publish = FakePublish()
    cloud = MockCloud()
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        monkeypatch.setenv("HAILPORTS_API_KEY", GOOD)
        _patch_publish(monkeypatch, publish)
        web, model, embed = _free_port(), _free_port(), _free_port()
        args = [
            "--yes", "--mode", "hybrid", "--download", "--model", "tiny",
            "--provider", "openai", "--base-url", cloud.base, "--cloud-model", "mock",
            "--state-dir", str(tmp_path / "state"),
            "--web-port", str(web), "--model-port", str(model), "--embed-port", str(embed),
            "--ram-gb", "16", "--target-os", "linux", "--accel", "cpu",
        ]
        code = wizard_main(args)
        port = model
        text = capsys.readouterr().out
        assert code == 0
        assert "Cloud endpoint answered." in text
        assert "The local model answered the test question." in text
        cfg = tmp_path / "state" / "config.yaml"
        chat = cli_main(["--config", str(cfg), "chat", "Say hello"])
        answer = capsys.readouterr().out
        assert chat == 0
        assert answer.strip()
        _no_secret(GOOD, text + answer)
    finally:
        publish.close()
        cloud.close()
        _stop_port(port)


def test_windows_finds_the_listener_in_any_language():
    from hailports.wizard import _netstat_listener
    text = (
        "  TCP    127.0.0.1:18080        0.0.0.0:0              ABH\u00d6REN       41\n"
        "  TCP    127.0.0.1:50111        127.0.0.1:1808         HERGESTELLT     42\n"
        "  TCP    127.0.0.1:1808         0.0.0.0:0              ABH\u00d6REN       43\n"
    )
    assert _netstat_listener(text, 1808) == 43
    assert _netstat_listener(text, 18080) == 41
    assert _netstat_listener(text, 50111) == 0
