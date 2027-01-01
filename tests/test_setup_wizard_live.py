"""Wizard setup against a local fake download server and a fake engine. No real model."""

import argparse
import hashlib
import io
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hailports.osapi import private_file_ok
from hailports.promptui import YesIO
from hailports.secrets_store import MemorySecrets
from hailports.wizard import Wizard, add_setup_args, main as wizard_main
from hailports_setup.models import BinaryChoice, ModelChoice

ENGINE = Path(__file__).with_name("fake_engine.py").read_bytes()
MODEL = b"fake-model-bytes-for-setup"
_WINDOWS_ENGINE = None


def _vs_cl() -> str | None:
    roots = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe",
    ]
    vswhere = next((path for path in roots if path.is_file()), None)
    if vswhere is None:
        return None
    try:
        install = subprocess.check_output(
            [str(vswhere), "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
            text=True,
            timeout=30,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not install:
        return None
    vcvars = Path(install) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    return str(vcvars) if vcvars.is_file() else None


def _windows_engine_exe() -> bytes:
    """Compile the test engine to a real Windows executable. Setup starts that .exe."""
    global _WINDOWS_ENGINE
    if _WINDOWS_ENGINE is not None:
        return _WINDOWS_ENGINE
    source = Path(__file__).with_name("fake_engine_win.c")
    out_dir = Path(tempfile.mkdtemp(prefix="hp-fake-engine-"))
    exe = out_dir / "llama-server.exe"
    built_ok = False
    gcc = shutil.which("gcc") or shutil.which("clang")
    if gcc:
        cmd = [gcc, "-O2", "-o", str(exe), str(source), "-lws2_32"]
        built_ok = subprocess.run(cmd, capture_output=True, text=True, timeout=60).returncode == 0 and exe.is_file()
    if not built_ok:
        vcvars = _vs_cl()
        if not vcvars:
            raise RuntimeError("Windows tests need a C compiler to build the fake engine .exe")
        script = out_dir / "build.cmd"
        script.write_text(
            "@echo off\r\n"
            f'call "{vcvars}" >nul\r\n'
            f'cl /nologo /O2 /Fe:"{exe}" "{source}" /link ws2_32.lib\r\n',
            encoding="utf-8",
        )
        subprocess.run(["cmd", "/c", str(script)], check=True, capture_output=True, text=True, timeout=120)
    if not exe.is_file() or exe.read_bytes()[:2] != b"MZ":
        raise RuntimeError("The fake engine did not build as a Windows executable")
    _WINDOWS_ENGINE = exe.read_bytes()
    return _WINDOWS_ENGINE


def _engine_member() -> tuple[str, bytes]:
    if sys.platform == "win32":
        return "llama-server.exe", _windows_engine_exe()
    return "llama-server", ENGINE


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert port not in (8080, 18080, 18085)
    return port


def _engine_archive() -> bytes:
    name, payload = _engine_member()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


PROJ = b"fake-vision-projector"


class FakePublish:
    def __init__(self, mode="ok", model=MODEL, proj=PROJ, cut_path="", cut_limit=1):
        self.mode = mode
        self.engine = _engine_archive()
        self.model = model
        self.proj = proj
        self.cut_path = cut_path
        self.cut_limit = cut_limit
        self.hits = []
        self.cuts = 0
        self.range_ignored = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                range_header = self.headers.get("Range") or ""
                outer.hits.append((self.path, range_header))
                if self.path.endswith(".tar.gz"):
                    body = outer.engine
                elif self.path.endswith("mmproj.gguf"):
                    body = outer.proj
                else:
                    body = outer.model
                sha = hashlib.sha256(body).hexdigest()
                if outer.mode == "checksum":
                    body = body[:-1] + bytes([body[-1] ^ 0xFF])
                    sha = hashlib.sha256(body).hexdigest()
                wire = body[:-1] if outer.mode == "size" else body
                start = 0
                honor_range = outer.mode not in ("no-resume", "cut-no-resume")
                if outer.mode == "cut-no-resume" and outer.cuts:
                    honor_range = False
                if range_header.startswith("bytes=") and honor_range:
                    start = int(range_header.split("=", 1)[1].split("-", 1)[0] or 0)
                elif range_header.startswith("bytes=") and not honor_range:
                    outer.range_ignored += 1
                    start = 0
                cut_now = outer.mode in ("cut", "cut-no-resume") and outer.cuts < outer.cut_limit and (not outer.cut_path or self.path.endswith(outer.cut_path))
                if cut_now:
                    outer.cuts += 1
                    piece = wire[: max(1, len(wire) // 2)]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(wire)))
                    self.send_header("X-Sha256", sha)
                    self.end_headers()
                    self.wfile.write(piece)
                    return
                payload = wire[start:]
                if start:
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(wire) - 1}/{len(wire)}")
                else:
                    self.send_response(200)
                self.send_header("Content-Length", str(len(wire) if outer.mode == "size" else len(payload)))
                self.send_header("X-Sha256", sha)
                self.end_headers()
                self.wfile.write(payload if outer.mode != "size" else wire)

            def log_message(self, fmt, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()


def _patch_publish(monkeypatch, publish: FakePublish):
    def binary(hw, tag="b12078"):
        blob = publish.engine
        return BinaryChoice(
            tag, publish.base + "/engine.tar.gz", "engine.tar.gz", "cpu", [],
            size=len(blob), sha256=hashlib.sha256(blob).hexdigest(),
        )

    def model_choice(hw, preference="auto"):
        blob = publish.model
        size = len(blob)
        if preference == "balanced":
            size = 4 * 1024 ** 3
        vision = preference == "vision"
        proj = publish.proj
        return ModelChoice(
            "fake", publish.base + "/model.gguf",
            publish.base + "/mmproj.gguf" if vision else "",
            "Q4", "test", 512, vision,
            size=size, sha256=hashlib.sha256(blob).hexdigest(),
            mmproj_size=len(proj) if vision else 0,
            mmproj_sha256=hashlib.sha256(proj).hexdigest() if vision else "",
        )

    monkeypatch.setattr("hailports.wizard.pick_binary", binary)
    monkeypatch.setattr("hailports.wizard.pick_model", model_choice)
    monkeypatch.setattr("hailports_setup.models.pick_model", model_choice)


def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HAILPORTS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HAILPORTS_PROMPT", "plain")
    monkeypatch.setenv("HAILPORTS_NO_KEYCHAIN", "1")
    (tmp_path / "home").mkdir(exist_ok=True)


def _args(tmp_path, extra=None):
    web, model, embed = _free_port(), _free_port(), _free_port()
    args = [
        "--yes", "--mode", "local", "--download", "--model", "tiny",
        "--state-dir", str(tmp_path / "state"),
        "--web-port", str(web), "--model-port", str(model), "--embed-port", str(embed),
        "--ram-gb", "16", "--target-os", "linux", "--accel", "cpu",
    ]
    if extra:
        args.extend(extra)
    return args, model


def _run(tmp_path, monkeypatch, publish, extra=None):
    _env(tmp_path, monkeypatch)
    _patch_publish(monkeypatch, publish)
    args, model = _args(tmp_path, extra)
    return wizard_main(args), model


def _stop_port(port):
    import subprocess
    import time
    if not port:
        return
    if os.name == "nt":
        from hailports.cli import _listener_pid
        for _ in range(40):
            pid = _listener_pid(port)
            if not pid and not _listening(port):
                return
            if pid:
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
            time.sleep(0.1)
        return
    for _ in range(20):
        pids = []
        try:
            out = subprocess.check_output(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], text=True)
            pids = [int(line) for line in out.splitlines() if line.strip()]
        except Exception:
            pids = []
        if not pids and not _listening(port):
            return
        for pid in pids:
            try:
                os.kill(pid, 15)
            except OSError:
                pass
        time.sleep(0.05)
    if _listening(port):
        try:
            out = subprocess.check_output(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], text=True)
        except Exception:
            return
        for line in out.splitlines():
            try:
                os.kill(int(line), 9)
            except OSError:
                pass


def _listening(port) -> bool:
    sock = socket.socket()
    sock.settimeout(0.3)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    finally:
        sock.close()


def test_wizard_downloads_starts_fake_engine_and_asks_one_question(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        assert (tmp_path / "state" / "downloads" / "engine.tar.gz").read_bytes() == publish.engine
        assert (tmp_path / "state" / "models" / "fake.gguf").read_bytes() == MODEL
        progress = (tmp_path / "state" / "setup-progress.yaml").read_text(encoding="utf-8")
        assert "engine_started: yes" in progress or "engine_started: 'yes'" in progress
        assert "start_at_login: no" in progress or "start_at_login: 'no'" in progress
        assert _listening(port)
    finally:
        publish.close()
        _stop_port(port)
        assert not _listening(port)


def test_connection_cut_halfway_resumes_and_finishes(tmp_path, monkeypatch):
    publish = FakePublish("cut")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        assert publish.cuts >= 1
        assert any(rng.startswith("bytes=") for _path, rng in publish.hits)
        assert (tmp_path / "state" / "downloads" / "engine.tar.gz").read_bytes() == publish.engine
        assert (tmp_path / "state" / "models" / "fake.gguf").read_bytes() == MODEL
        assert not (tmp_path / "state" / "downloads" / "engine.tar.gz.part").exists()
    finally:
        publish.close()
        _stop_port(port)


def test_wrong_size_is_rejected(tmp_path, monkeypatch):
    publish = FakePublish("size")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 2
        assert not (tmp_path / "state" / "downloads" / "engine.tar.gz").exists()
        assert not (tmp_path / "state" / "models" / "fake.gguf").exists()
    finally:
        publish.close()
        _stop_port(port)


def test_wrong_checksum_is_rejected(tmp_path, monkeypatch):
    publish = FakePublish("checksum")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 2
        assert not (tmp_path / "state" / "downloads" / "engine.tar.gz").exists()
        assert not (tmp_path / "state" / "models" / "fake.gguf").exists()
    finally:
        publish.close()
        _stop_port(port)


def test_server_without_resume_restarts_the_part_file(tmp_path, monkeypatch):
    publish = FakePublish("cut-no-resume")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        assert publish.cuts >= 1
        assert publish.range_ignored >= 1
        engine = (tmp_path / "state" / "downloads" / "engine.tar.gz").read_bytes()
        model = (tmp_path / "state" / "models" / "fake.gguf").read_bytes()
        assert engine == publish.engine
        assert model == MODEL
        assert engine != publish.engine[: len(publish.engine) // 2] + publish.engine
        assert model != MODEL[: len(MODEL) // 2] + MODEL
    finally:
        publish.close()
        _stop_port(port)


def test_junk_finished_file_is_not_accepted(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)
        args, port = _args(tmp_path)
        parser = argparse.ArgumentParser()
        add_setup_args(parser)
        wiz = Wizard(parser.parse_args(args), YesIO(), secrets=MemorySecrets())
        wiz.answers.update({"mode": "local", "binary": "prebuilt", "local_model": "tiny"})
        wiz.hw = None
        junk = tmp_path / "state" / "downloads" / "engine.tar.gz"
        junk.parent.mkdir(parents=True, exist_ok=True)
        junk.write_bytes(b"<html>junk")
        wiz.answers["binary_path"] = str(junk)
        wiz.answers["engine_download"] = str(junk)
        assert wiz._resume_approved_download() is False
        assert junk.read_bytes() == b"<html>junk"
    finally:
        publish.close()
        _stop_port(port)


def test_engine_crash_on_start_fails_setup(tmp_path, monkeypatch):
    publish = FakePublish(model=b"CRASH-model")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 2
        assert not _listening(port)
        progress = tmp_path / "state" / "setup-progress.yaml"
        if progress.exists():
            text = progress.read_text(encoding="utf-8")
            assert "engine_started: yes" not in text and "engine_started: 'yes'" not in text
    finally:
        publish.close()
        _stop_port(port)


def test_setup_closed_halfway_stops_the_fake_engine(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)
        args, port = _args(tmp_path)
        parser = argparse.ArgumentParser()
        add_setup_args(parser)
        wiz = Wizard(parser.parse_args(args), YesIO(), secrets=MemorySecrets())
        original = wiz._step_write

        def boom():
            assert _listening(port)
            raise RuntimeError("setup closed")

        wiz._step_write = boom
        raised = False
        try:
            wiz.run()
        except RuntimeError:
            raised = True
        assert raised
        assert wiz._owned_proc is None
        assert not _listening(port)
        original  # keep the real write step referenced
    finally:
        publish.close()
        _stop_port(port)


def test_small_ram_switches_model_after_a_real_fit_check(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish, extra=["--model", "balanced", "--ram-gb", "3"])
        assert code == 0
        progress = (tmp_path / "state" / "setup-progress.yaml").read_text(encoding="utf-8")
        assert "local_model: tiny" in progress or "local_model: 'tiny'" in progress or "local_model: small" in progress or "local_model: 'small'" in progress
        assert "model_choice_locked" in progress
    finally:
        publish.close()
        _stop_port(port)


def test_download_regressions_for_shared_name_and_complete_part(tmp_path):
    from hailports.download import file_ok, verified_download

    bodies = {"/big": b"B" * 50000, "/small": b"s" * 30000}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = bodies[self.path]
            header = self.headers.get("Range") or ""
            start = int(header.split("=", 1)[1].split("-", 1)[0]) if header.startswith("bytes=") else 0
            if start >= len(body):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(body)}")
                self.end_headers()
                return
            self.send_response(206 if header else 200)
            if header:
                self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            self.wfile.write(body[start:])

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        shared = tmp_path / "model.gguf"
        shared.with_name("model.gguf.part").write_bytes(bodies["/big"][:20000])
        verified_download(base + "/small", shared)
        data = shared.read_bytes()
        assert data == bodies["/small"]
        assert data.count(b"B") == 0
        assert file_ok(shared)

        finished = tmp_path / "done.gguf"
        verified_download(base + "/big", finished)
        verified_download(base + "/small", finished)
        assert finished.read_bytes() == bodies["/small"]

        stuck = tmp_path / "engine.tgz"
        stuck.with_name("engine.tgz.part").write_bytes(bodies["/small"])
        stuck.with_name("engine.tgz.part.meta").write_text(
            '{"url": "%s/small", "size": 0, "sha256": ""}\n' % base,
            encoding="utf-8",
        )
        verified_download(base + "/small", stuck)
        assert stuck.read_bytes() == bodies["/small"]
        verified_download(base + "/small", stuck)
        assert stuck.read_bytes() == bodies["/small"]
    finally:
        server.shutdown()


def test_redirect_without_checksum_header_still_checks_the_pinned_hash(tmp_path):
    from hailports.download import verified_download

    body = b"redirect-body"
    sha = hashlib.sha256(body).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/file")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        dest = tmp_path / "file.bin"
        verified_download(f"http://127.0.0.1:{server.server_address[1]}/start", dest, sha, len(body))
        assert dest.read_bytes() == body
        bad = tmp_path / "bad.bin"
        try:
            verified_download(f"http://127.0.0.1:{server.server_address[1]}/start", bad, "0" * 64, len(body))
            raised = False
        except RuntimeError:
            raised = True
        assert raised
        assert not bad.exists()
    finally:
        server.shutdown()


def test_eight_gb_need_does_not_pass_on_eight_gb(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    args, _port = _args(tmp_path, extra=["--ram-gb", "8"])
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    wiz = Wizard(parser.parse_args(args), YesIO(), secrets=MemorySecrets())
    wiz.state.mkdir(parents=True, exist_ok=True)
    wiz.answers["local_model"] = "small"

    def choice(hw, preference="auto"):
        need = 8 * 1024 ** 3
        return ModelChoice("fake", "http://127.0.0.1/model.gguf", "", "Q4", "test", 0, False, size=need - 2 * 1024 ** 3, sha256="a" * 64)

    monkeypatch.setattr("hailports.wizard.pick_model", choice)
    try:
        wiz._check_model_fit()
        raised = False
    except Exception as exc:
        raised = "memory" in str(exc).lower() or "enough memory" in str(exc)
    assert raised


def test_24gb_auto_checks_the_vision_model(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    args = parser.parse_args([
        "--yes", "--mode", "local", "--model", "auto",
        "--state-dir", str(tmp_path / "state"),
        "--ram-gb", "24", "--target-os", "darwin", "--accel", "metal", "--arch", "arm64",
    ])
    wiz = Wizard(args, YesIO(), secrets=MemorySecrets())
    wiz.state.mkdir(parents=True, exist_ok=True)
    wiz.answers["local_model"] = "auto"
    monkeypatch.setattr("hailports.wizard.shutil.disk_usage", lambda _path: type("U", (), {"free": 80 * 1024 ** 3})())
    wiz._check_model_fit()
    assert wiz.answers["checked_model"] == "MiniCPM-V-4.7-35B-A3B"


def test_malicious_archive_is_rejected(tmp_path):
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    args = parser.parse_args(["--yes", "--state-dir", str(tmp_path / "state")])
    wiz = Wizard(args, YesIO(), secrets=MemorySecrets())
    wiz.state.mkdir(parents=True, exist_ok=True)
    archive = tmp_path / "engine.tar.gz"
    outside = tmp_path / "outside.txt"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("../outside.txt")
        payload = b"escaped"
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    wiz.answers["binary_path"] = str(archive)
    try:
        wiz._engine_binary()
        raised = False
    except Exception:
        raised = True
    assert raised
    assert not outside.exists()


def test_slow_engine_start_waits_past_two_seconds(tmp_path, monkeypatch):
    publish = FakePublish(model=b"DELAY-model")
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 0
        assert _listening(port)
    finally:
        publish.close()
        _stop_port(port)


def _signal_during_start(tmp_path, monkeypatch, signum):
    import signal
    import subprocess
    import sys
    import time

    publish = FakePublish(model=b"DELAY-model")
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)
        args, port = _args(tmp_path)
        engine_path = tmp_path / "engine.tar.gz"
        model_path = tmp_path / "model.bin"
        engine_path.write_bytes(publish.engine)
        model_path.write_bytes(publish.model)
        script = tmp_path / "run_setup.py"
        script.write_text(
            "import hashlib, os, sys\n"
            "from pathlib import Path\n"
            "import hailports.wizard as wizard\n"
            "from hailports_setup.models import BinaryChoice, ModelChoice\n"
            "base = os.environ['FAKE_BASE']\n"
            "engine = Path(os.environ['FAKE_ENGINE']).read_bytes()\n"
            "model = Path(os.environ['FAKE_MODEL']).read_bytes()\n"
            "wizard.pick_binary = lambda hw, tag='b12078': BinaryChoice(tag, base + '/engine.tar.gz', 'engine.tar.gz', 'cpu', [], len(engine), hashlib.sha256(engine).hexdigest())\n"
            "wizard.pick_model = lambda hw, preference='auto': ModelChoice('fake', base + '/model.gguf', '', 'Q4', 'test', 512, False, len(model), hashlib.sha256(model).hexdigest())\n"
            "sys.exit(wizard.main(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["FAKE_BASE"] = publish.base
        env["FAKE_ENGINE"] = str(engine_path)
        env["FAKE_MODEL"] = str(model_path)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        pid_file = tmp_path / "engine.pid"
        env["FAKE_ENGINE_PID"] = str(pid_file)
        popen_kw = {}
        if sys.platform == "win32":
            popen_kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen([sys.executable, str(script), *args], cwd=str(Path(__file__).resolve().parents[1]), env=env, **popen_kw)
        deadline = time.time() + 20
        while not pid_file.is_file() and time.time() < deadline:
            time.sleep(0.05)
        assert pid_file.is_file()
        engine_pid = int(pid_file.read_text(encoding="utf-8"))
        if sys.platform == "win32":
            # SIGTERM on Windows is TerminateProcess and skips setup cleanup.
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            proc.send_signal(signum)
        proc.wait(timeout=20)
        time.sleep(0.3)
        from hailports.osapi import pid_alive
        assert not pid_alive(engine_pid)
        assert not _listening(port)
    finally:
        publish.close()
        _stop_port(port)
        if proc.poll() is None:
            proc.kill()


def test_sigint_during_start_stops_the_engine(tmp_path, monkeypatch):
    import signal
    _signal_during_start(tmp_path, monkeypatch, signal.SIGINT)


def test_sigterm_during_start_stops_the_engine(tmp_path, monkeypatch):
    import signal
    _signal_during_start(tmp_path, monkeypatch, signal.SIGTERM)


def _wizard(tmp_path):
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    args, _port = _args(tmp_path)
    wiz = Wizard(parser.parse_args(args), YesIO(), secrets=MemorySecrets())
    wiz.state.mkdir(parents=True, exist_ok=True)
    return wiz


def test_safe_symlink_chain_is_extracted(tmp_path):
    wiz = _wizard(tmp_path)
    archive = tmp_path / "engine.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        real = tarfile.TarInfo("libx.0.1.dylib")
        payload = b"real-lib"
        real.size = len(payload)
        tar.addfile(real, io.BytesIO(payload))
        mid = tarfile.TarInfo("libx.0.dylib")
        mid.type = tarfile.SYMTYPE
        mid.linkname = "libx.0.1.dylib"
        tar.addfile(mid)
        top = tarfile.TarInfo("libx.dylib")
        top.type = tarfile.SYMTYPE
        top.linkname = "libx.0.dylib"
        tar.addfile(top)
        engine = tarfile.TarInfo("llama-server")
        engine.size = len(ENGINE)
        engine.mode = 0o755
        tar.addfile(engine, io.BytesIO(ENGINE))
    wiz.answers["binary_path"] = str(archive)
    found = wiz._engine_binary()
    root = wiz.state / "engine"
    assert found.name == "llama-server"
    assert (root / "libx.dylib").is_symlink()
    assert (root / "libx.dylib").read_bytes() == b"real-lib"
    wiz._engine_binary()
    assert (root / "libx.0.dylib").read_bytes() == b"real-lib"


def test_escaping_symlink_is_rejected(tmp_path):
    wiz = _wizard(tmp_path)
    archive = tmp_path / "engine.tar.gz"
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    with tarfile.open(archive, "w:gz") as tar:
        link = tarfile.TarInfo("llama-server")
        link.type = tarfile.SYMTYPE
        link.linkname = "../outside.txt"
        tar.addfile(link)
    wiz.answers["binary_path"] = str(archive)
    raised = False
    try:
        wiz._engine_binary()
    except Exception:
        raised = True
    assert raised
    assert outside.read_text(encoding="utf-8") == "secret"


def test_archive_cannot_write_through_a_symlink(tmp_path):
    wiz = _wizard(tmp_path)
    archive = tmp_path / "engine.tar.gz"
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "payload").write_text("keep-dir", encoding="utf-8")
    with tarfile.open(archive, "w:gz") as tar:
        overwrite = tarfile.TarInfo("llama-server")
        overwrite.size = len(b"overwrite")
        tar.addfile(overwrite, io.BytesIO(b"overwrite"))
        below = tarfile.TarInfo("nest/payload")
        below.size = len(b"through")
        tar.addfile(below, io.BytesIO(b"through"))
    root = wiz.state / "engine"
    root.mkdir(parents=True, exist_ok=True)
    (root / "llama-server").symlink_to(outside)
    (root / "nest").symlink_to(outside_dir)
    raised = False
    try:
        wiz._extract_engine(archive, root, fresh=False)
    except Exception:
        raised = True
    assert raised
    assert outside.read_text(encoding="utf-8") == "keep"
    assert (outside_dir / "payload").read_text(encoding="utf-8") == "keep-dir"


def test_reextract_replaces_an_extracted_folder(tmp_path):
    wiz = _wizard(tmp_path)
    archive = tmp_path / "engine.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        real = tarfile.TarInfo("libx.0.1.dylib")
        payload = b"real-lib"
        real.size = len(payload)
        tar.addfile(real, io.BytesIO(payload))
        mid = tarfile.TarInfo("libx.0.dylib")
        mid.type = tarfile.SYMTYPE
        mid.linkname = "libx.0.1.dylib"
        tar.addfile(mid)
        top = tarfile.TarInfo("libx.dylib")
        top.type = tarfile.SYMTYPE
        top.linkname = "libx.0.dylib"
        tar.addfile(top)
        engine = tarfile.TarInfo("llama-server")
        engine.size = len(ENGINE)
        engine.mode = 0o755
        tar.addfile(engine, io.BytesIO(ENGINE))
    wiz.answers["binary_path"] = str(archive)
    first = wiz._engine_binary()
    (wiz.state / "engine" / "stale.txt").write_text("old", encoding="utf-8")
    second = wiz._engine_binary()
    assert first.name == "llama-server"
    assert second.name == "llama-server"
    assert (wiz.state / "engine" / "libx.dylib").read_bytes() == b"real-lib"
    assert not (wiz.state / "engine" / "stale.txt").exists()


def test_vision_resume_after_a_cut_in_the_main_model(tmp_path, monkeypatch):
    publish = FakePublish("cut", cut_path="model.gguf", cut_limit=3)
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish, extra=["--model", "vision", "--ram-gb", "24", "--accel", "metal", "--target-os", "darwin"])
        assert code == 0
        log = (tmp_path / "state" / "setup.log").read_text(encoding="utf-8")
        assert "resumed an approved download" in log or "retried a network step" in log
        assert any(rng.startswith("bytes=") for _path, rng in publish.hits)
        assert (tmp_path / "state" / "models" / "fake.gguf").read_bytes() == MODEL
        assert (tmp_path / "state" / "models" / "mmproj.gguf").read_bytes() == PROJ
    finally:
        publish.close()
        _stop_port(port)


def test_vision_resume_after_a_cut_in_the_projector(tmp_path, monkeypatch):
    publish = FakePublish("cut", cut_path="mmproj.gguf", cut_limit=3)
    port = 0
    try:
        code, port = _run(tmp_path, monkeypatch, publish, extra=["--model", "vision", "--ram-gb", "24", "--accel", "metal", "--target-os", "darwin"])
        assert code == 0
        log = (tmp_path / "state" / "setup.log").read_text(encoding="utf-8")
        assert "resumed an approved download" in log or "retried a network step" in log
        assert any(rng.startswith("bytes=") for _path, rng in publish.hits)
        assert (tmp_path / "state" / "models" / "mmproj.gguf").read_bytes() == PROJ
    finally:
        publish.close()
        _stop_port(port)


def test_resume_fetches_a_missing_vision_projector(tmp_path, monkeypatch):
    publish = FakePublish()
    port = 0
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)
        args, port = _args(tmp_path, extra=["--model", "vision", "--ram-gb", "24", "--accel", "metal", "--target-os", "darwin"])
        parser = argparse.ArgumentParser()
        add_setup_args(parser)
        wiz = Wizard(parser.parse_args(args), YesIO(), secrets=MemorySecrets())
        wiz.state.mkdir(parents=True, exist_ok=True)
        wiz.answers["local_model"] = "vision"
        engine = wiz.state / "downloads" / "engine.tar.gz"
        model = wiz.state / "models" / "fake.gguf"
        engine.parent.mkdir(parents=True, exist_ok=True)
        model.parent.mkdir(parents=True, exist_ok=True)
        engine.write_bytes(publish.engine)
        model.write_bytes(publish.model)
        wiz.answers["engine_download"] = str(engine)
        wiz.answers["model_download"] = str(model)
        assert wiz._resume_approved_download() is True
        assert (wiz.state / "models" / "mmproj.gguf").read_bytes() == PROJ
        assert Path(wiz.answers["mmproj_path"]).read_bytes() == PROJ
    finally:
        publish.close()
        _stop_port(port)


def test_engine_log_is_owner_only_and_scrubbed_after_stop(tmp_path, monkeypatch):
    publish = FakePublish(model=b"CRASH-model")
    port = 0
    try:
        stale = tmp_path / "state" / "engine.log"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text("old-run api_key=sk-old-secret-value\n", encoding="utf-8")
        code, port = _run(tmp_path, monkeypatch, publish)
        assert code == 2
        log = tmp_path / "state" / "engine.log"
        assert log.is_file()
        assert private_file_ok(log)
        text = log.read_text(encoding="utf-8")
        assert "old-run" not in text
        assert "sk-fakeengine-secret-value" not in text
        assert "sk-old-secret-value" not in text
    finally:
        publish.close()
        _stop_port(port)
