"""CI real-setup job: YAML shape, and the script against the fake publisher only."""

import hashlib
import importlib.util
from pathlib import Path

from hailports_setup.models import BinaryChoice, ModelChoice
from tests.test_setup_wizard_live import ENGINE, MODEL, FakePublish, _env, _patch_publish, _stop_port

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci_setup_real.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _load_script():
    spec = importlib.util.spec_from_file_location("ci_setup_real", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ci_yaml_has_a_short_real_setup_job():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "setup-real:" in text
    assert "timeout-minutes: 10" in text
    assert "ubuntu-latest, windows-latest, macos-latest" in text
    assert "python scripts/ci_setup_real.py" in text
    job = text.split("setup-real:", 1)[1]
    assert "--allow-missing-model" not in job
    assert "--accel cpu" in text
    assert "-ngl 0" in text


def test_real_setup_script_proves_two_runs_with_the_fake_publisher(tmp_path, monkeypatch):
    script = _load_script()
    publish = FakePublish()
    port_holder = {"port": 0}
    try:
        _env(tmp_path, monkeypatch)
        _patch_publish(monkeypatch, publish)
        engine = publish.engine
        model = publish.model
        pins = (
            BinaryChoice(
                "b12078", publish.base + "/engine.tar.gz", "engine.tar.gz", "cpu", [],
                size=len(engine), sha256=hashlib.sha256(engine).hexdigest(),
            ),
            ModelChoice(
                "fake", publish.base + "/model.gguf", "", "Q4", "test", 512, False,
                size=len(model), sha256=hashlib.sha256(model).hexdigest(),
            ),
        )

        def runner(argv):
            import contextlib
            import io
            from hailports.wizard import main as wizard_main

            args = argv[argv.index("setup") + 1:]
            port_holder["port"] = int(args[args.index("--model-port") + 1])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = wizard_main(args)
            return type("Done", (), {
                "returncode": code,
                "stdout": out.getvalue(),
                "stderr": "",
            })()

        state = tmp_path / "state"
        code = script.prove(state=state, runner=runner, pins=pins)
        assert code == 0
        assert (state / "downloads" / "engine.tar.gz").read_bytes() == engine
        assert (state / "models" / "fake.gguf").read_bytes() == MODEL
        assert not script.listening(port_holder["port"])
    finally:
        publish.close()
        _stop_port(port_holder["port"])


def test_real_setup_script_prints_the_scrubbed_engine_log_on_failure(tmp_path):
    script = _load_script()
    state = tmp_path / "state"
    state.mkdir()
    (state / "engine.log").write_text("api_key=sk-fakeengine-secret-value\n", encoding="utf-8")

    def runner(_argv):
        return type("Done", (), {"returncode": 2, "stdout": "", "stderr": "setup failed"})()

    code = script.prove(state=state, runner=runner, pins=(None, None))
    assert code == 1
    cleaned = script.scrubbed_engine_log(state)
    assert "sk-fakeengine-secret-value" not in cleaned
