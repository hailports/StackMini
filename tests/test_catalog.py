"""Default models, prices, and the request shape each one accepts. No live network."""

import json

import pytest

from hailports import catalog
from hailports.providers.factory import build_cloud, build_router
from hailports.secrets_store import MemorySecrets
from hailports.wizard import Wizard, add_setup_args

KEY = "sk-catalog-secret-1234"
MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake(url, payload, headers, timeout, secret=None, method=None):
        calls.append((url, payload, headers))
        if "generateContent" in url:
            return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 1}}
        if url.endswith("/messages"):
            return {"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 2, "output_tokens": 1}}
        return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 2, "completion_tokens": 1}}

    for name in ("anthropic", "google", "openai_compat"):
        monkeypatch.setattr(f"hailports.providers.{name}.request_json", fake)
    return calls


def _payload(sent, provider, model=""):
    build_cloud({"cloud": {"provider": provider, "model": model}}, KEY).chat(MESSAGES, max_tokens=50)
    return sent[-1][1]


def test_models_that_refuse_temperature_never_get_it(sent):
    body = _payload(sent, "openai")
    assert body["model"] == "gpt-6-luna" and body["reasoning_effort"] == "none"
    assert "temperature" not in body and body["max_completion_tokens"] == 50
    body = _payload(sent, "anthropic")
    assert "temperature" not in body and body["output_config"] == {"effort": "low"}
    body = _payload(sent, "anthropic", "claude-haiku-4-5")
    assert "temperature" not in body and "output_config" not in body
    assert "temperature" not in _payload(sent, "openrouter")
    assert _payload(sent, "openai", "gpt-4o-mini")["temperature"] == 0.2
    assert _payload(sent, "google")["generationConfig"]["temperature"] == 0.2


def test_a_refusal_is_not_an_empty_answer(monkeypatch):
    monkeypatch.setattr("hailports.providers.anthropic.request_json", lambda *a, **k: {
        "content": [], "stop_reason": "refusal", "usage": {"input_tokens": 2, "output_tokens": 1}})
    assert "declined" in build_cloud({"cloud": {"provider": "anthropic"}}, KEY).chat(MESSAGES).text


def _wizard(tmp_path, answers):
    import argparse
    parser = argparse.ArgumentParser()
    add_setup_args(parser)
    args = parser.parse_args(["--yes", "--state-dir", str(tmp_path)])
    from hailports.promptui import YesIO
    wizard = Wizard(args, YesIO(), secrets=MemorySecrets(env={"HAILPORTS_API_KEY": KEY}))
    wizard.answers = dict(answers)
    return wizard


@pytest.mark.parametrize("provider", sorted(set(catalog.DEFAULTS) - {"compatible"}))
def test_setup_with_a_limit_lets_the_default_model_answer(provider, tmp_path, monkeypatch, sent):
    monkeypatch.setenv("HAILPORTS_DATA_DIR", str(tmp_path / "data"))
    wizard = _wizard(tmp_path, {"mode": "api", "provider": provider, "spend_limit": "5"})
    cfg = wizard._cfg()
    assert cfg["cloud"]["model"] == catalog.default_model(provider)
    assert set(cfg["spend"]["prices"]) == {provider}
    reply = build_router(cfg, wizard.secrets).complete(MESSAGES)
    assert reply.text == "ok"
    spent = json.loads((tmp_path / "data" / "spend.json").read_text(encoding="utf-8"))
    assert spent["providers"][provider] > 0 and not spent["unknown"]
    assert KEY not in json.dumps(spent)


def test_an_unknown_model_or_address_has_no_guessed_price(tmp_path):
    assert catalog.price_row("openai", "some-other-model") == {}
    assert catalog.price_row("openai", "gpt-6-luna", "https://proxy.example/v1") == {}
    wizard = _wizard(tmp_path, {"mode": "api", "provider": "openai", "cloud_model": "some-other-model", "spend_limit": "5"})
    assert "prices" not in wizard._cfg()["spend"]
    wizard._remember_price("openai", "some-other-model", "1", "2")
    assert wizard._cfg()["spend"]["prices"]["openai"] == {"input_per_million": 1.0, "output_per_million": 2.0}


def test_a_local_model_on_a_slow_computer_gets_time_to_answer():
    router = build_router({"mode": "local"})
    assert router.local.timeout >= 300
