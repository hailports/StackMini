"""Prove local setup with the pinned engine and tiny model.

GitHub runners use this. Do not run it on the Mini.
Mac runners pass --accel cpu, and setup then starts llama-server with -ngl 0.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESERVED = {8080, 18080, 18085}


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port in RESERVED:
        return free_port()
    return port


def mac_cpu_args() -> list[str]:
    if sys.platform == "darwin":
        return ["--target-os", "darwin", "--accel", "cpu"]
    return []


def setup_argv(state: Path, web: int, model: int, embed: int) -> list[str]:
    return [
        sys.executable, "-m", "hailports", "setup",
        "--yes", "--mode", "local", "--download", "--model", "tiny",
        "--state-dir", str(state),
        "--web-port", str(web),
        "--model-port", str(model),
        "--embed-port", str(embed),
        "--connect", "skip",
        *mac_cpu_args(),
    ]


def listening(port: int) -> bool:
    sock = socket.socket()
    sock.settimeout(0.4)
    try:
        return sock.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        sock.close()


def stop_port(port: int) -> None:
    from hailports.wizard import _listener_pid

    pid = _listener_pid(port)
    if pid <= 0:
        return
    try:
        os.kill(pid, 15)
    except OSError:
        pass
    import time
    for _ in range(40):
        if not listening(port):
            return
        time.sleep(0.05)
        try:
            os.kill(pid, 15)
        except OSError:
            break
    if listening(port):
        try:
            os.kill(pid, 9)
        except OSError:
            pass
        time.sleep(0.1)


def scrubbed_engine_log(state: Path) -> str:
    from hailports.setup_helper import scrub

    path = Path(state) / "engine.log"
    if not path.is_file():
        return ""
    return scrub(path.read_text(encoding="utf-8", errors="replace"))


def verify_downloads(state: Path, binary, model) -> None:
    from hailports.download import file_ok
    from hailports.wizard import _model_filename

    archive = Path(state) / "downloads" / binary.filename
    weights = Path(state) / "models" / _model_filename(model)
    if not file_ok(archive, binary.size, binary.sha256):
        raise RuntimeError("the pinned engine archive was not downloaded and verified")
    if not file_ok(weights, model.size, model.sha256):
        raise RuntimeError("the pinned tiny model was not downloaded and verified")


def state_ports(state: Path, web: int, model: int, embed: int) -> tuple[int, int, int]:
    path = Path(state) / "setup-progress.yaml"
    if not path.is_file():
        return int(web), int(model), int(embed)
    try:
        from hailports import config as config_mod
        data = config_mod.load_file(path)
        return (
            int(data.get("web_port") or web),
            int(data.get("model_port") or model),
            int(data.get("embed_port") or embed),
        )
    except Exception:
        return int(web), int(model), int(embed)


def engine_answered(state: Path, port: int) -> None:
    from hailports.llm import health

    progress = Path(state) / "setup-progress.yaml"
    text = progress.read_text(encoding="utf-8") if progress.is_file() else ""
    if "engine_started: yes" not in text and "engine_started: 'yes'" not in text:
        raise RuntimeError("setup did not record that the engine answered")
    if not health(f"http://127.0.0.1:{int(port)}/v1", timeout=3):
        raise RuntimeError("llama-server did not answer after setup")
    if not listening(port):
        raise RuntimeError("llama-server was not listening after the test question")


def run_setup(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True, check=False)


def prove(state: Path | None = None, runner=None, pins=None) -> int:
    from hailports_setup.detect import probe
    from hailports_setup.models import pick_binary, pick_model

    runner = runner or run_setup
    state = Path(state) if state else Path(tempfile.mkdtemp(prefix="hp-setup-real-"))
    state.mkdir(parents=True, exist_ok=True)
    web, model_port, embed = free_port(), free_port(), free_port()
    extra = mac_cpu_args()
    hw = probe(
        "darwin" if sys.platform == "darwin" else None,
        None,
        "cpu" if sys.platform == "darwin" else None,
        None,
        None,
    )
    binary, model = pins or (pick_binary(hw), pick_model(hw, "tiny"))

    def fail(message: str, output: str = "") -> int:
        print(message)
        if output:
            print(output)
        log = scrubbed_engine_log(state)
        if log:
            print(log)
        stop_port(model_port)
        return 1

    try:
        for attempt in (1, 2):
            argv = setup_argv(state, web, model_port, embed)
            done = runner(argv)
            output = ((done.stdout or "") + (done.stderr or "")).strip()
            if done.returncode != 0:
                return fail(f"setup run {attempt} exited {done.returncode}", output)
            if "The local model answered the test question." not in output:
                return fail(f"setup run {attempt} did not record the test question", output)
            web, live_port, embed = state_ports(state, web, model_port, embed)
            try:
                verify_downloads(state, binary, model)
                engine_answered(state, live_port)
            except Exception as exc:
                stop_port(live_port)
                return fail(str(exc), output)
            stop_port(live_port)
            if listening(live_port):
                return fail("llama-server was still running after setup", output)
            model_port = live_port
        print("setup-real-ok")
        if extra:
            print("mac cpu: --accel cpu and llama-server -ngl 0")
        return 0
    finally:
        stop_port(model_port)


def main() -> int:
    return prove()


if __name__ == "__main__":
    raise SystemExit(main())
