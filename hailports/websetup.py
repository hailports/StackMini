"""Setup and chat in one page, served to this computer only.

`hailports open` starts one small background server on 127.0.0.1 and opens the
page. Setup runs the same wizard the terminal uses. When setup is finished, the
same page is a chat that goes through the normal router and spending limit.

The address holds a random code after the # sign. Browsers do not send that part,
so the page reads it and adds it to each request. Requests without it get nothing.
"""

from __future__ import annotations

import argparse
import functools
import hmac
import json
import os
import secrets as pysecrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hailports import autopilot, autostart, catalog
from hailports import config as config_mod
from hailports import wizard as wiz
from hailports.httpjson import ProviderError
from hailports.osapi import open_private_log, pid_alive, read_pid, write_pid
from hailports.paths import config_dir
from hailports.promptui import PlainIO
from hailports.providers.factory import build_cloud, build_router
from hailports import removal
from hailports.mailbox import NOT_YET, Mailbox, MailTrouble, WrongPassword, service_for, valid_address
from hailports.secrets_store import EnvAndKeychain, account_name, service_name
from hailports.setup_helper import scrub
from hailports.spend import SpendBook, gate_from_config, overall_limit
from hailports.webpage import PAGE

IDLE_SECONDS = 30 * 60
ANSWER_TOKENS = 2048
NAMES = {
    "openai": "OpenAI", "anthropic": "Anthropic (Claude)", "google": "Google (Gemini)", "xai": "xAI (Grok)",
    "openrouter": "OpenRouter", "groq": "Groq", "together": "Together", "compatible": "Another service",
}
KEY_PAGES = {
    "openai": "https://platform.openai.com/api-keys",
    "anthropic": "https://platform.claude.com/settings/keys",
    "google": "https://aistudio.google.com/apikey",
    "xai": "https://console.x.ai",
    "openrouter": "https://openrouter.ai/settings/keys",
    "groq": "https://console.groq.com/keys",
    "together": "https://api.together.ai/settings/api-keys",
}
# Questions a person should not have to answer. The terminal setup still asks them.
AUTO = {
    "resume": True, "hardware_ok": True, "binary": "prebuilt", "connect": "skip", "more_providers": "no",
    "start_model": True, "start_at_login": False, "write_ok": True,
}
ASKING_STEPS = ("mode", "provider", "base_url", "cloud_model", "spend", "key", "local_model", "binary")
STEP_KEYS = {
    "mode": ("mode",), "provider": ("provider",), "base_url": ("base_url",), "cloud_model": ("cloud_model",),
    "spend": ("spend_limit",), "key": ("key_source",), "local_model": ("local_model",), "binary": ("binary", "download_ok"),
}
LABELS = {
    "hardware": "Checking this computer", "binary": "Downloading", "engine": "Starting the AI on this computer",
    "validate": "Checking that it answers", "write": "Saving your choices", "summary": "Last check",
}


class Stopped(BaseException):
    """The person pressed Stop. Not an Exception, so no step can swallow it."""


class SessionSecrets:
    """The OS password store, plus a copy in memory for computers that have none."""

    def __init__(self, inner=None) -> None:
        self.inner = inner or EnvAndKeychain()
        self.memory: dict = {}

    def get(self, cfg: dict) -> str | None:
        return self.memory.get((service_name(cfg), account_name(cfg))) or self.inner.get(cfg)

    def set(self, cfg: dict, value: str) -> str:
        self.memory[(service_name(cfg), account_name(cfg))] = value
        return self.inner.set(cfg, value)

    def delete(self, cfg: dict) -> None:
        self.memory.pop((service_name(cfg), account_name(cfg)), None)
        self.inner.delete(cfg)


def size_text(nbytes: int) -> str:
    if nbytes >= 1e9:
        return f"{nbytes / 1e9:.1f} GB"
    return f"{max(1, round(nbytes / 1e6))} MB"


def cloud_trouble(text: str) -> str:
    low = (text or "").lower()
    if any(mark in low for mark in ("insufficient_quota", "current quota", "credit balance", "no credit", "http 402")):
        return "no_credit"
    if any(mark in low for mark in ("http 401", "http 403", "api key not valid", "api_key_invalid", "incorrect api key")):
        return "wrong_key"
    if "http 429" in low or "rate limit" in low:
        return "rate_limit"
    if "http 404" in low or "model_not_found" in low:
        return "no_model"
    if any(mark in low for mark in ("did not answer", "timed out", "could not reach", "connection re", "nodename", "name or service")):
        return "offline"
    return ""


def plain_trouble(text: str) -> str:
    return {
        "no_credit": "Your account with that service has no credit left. Add credit there, or use the AI on this computer.",
        "wrong_key": "The service refused the key.",
        "rate_limit": "The service asked us to slow down. Wait a minute, then try again.",
        "no_model": "The service does not know that model name.",
        "offline": "No answer. Check the internet connection, then try again.",
    }.get(cloud_trouble(text), text)


class WebIO(PlainIO):
    """Turns each wizard question into a page state and waits for the answer."""

    def __init__(self) -> None:
        super().__init__()
        self.cv = threading.Condition()
        self.question: dict | None = None
        self.answer = None
        self.serial = 0
        self.stopped = False
        self.back_wanted = False
        self.trouble = ("", "")
        self.label = ""
        self.frac = -1.0
        self.lines: list[str] = []

    def _check(self) -> None:
        if self.stopped:
            raise Stopped()

    def stop(self) -> None:
        with self.cv:
            self.stopped = True
            self.cv.notify_all()

    def put(self, **question):
        with self.cv:
            self._check()
            self.serial += 1
            question["id"] = self.serial
            self.question, self.answer = question, None
            while self.answer is None and not self.stopped:
                self.cv.wait(1.0)
            self.question = None
            self._check()
            value, self.answer = self.answer, None
            return value["value"]

    def reply(self, serial: int, value: str) -> bool:
        with self.cv:
            if self.question is None or self.question["id"] != serial or self.answer is not None:
                return False
            # Gone at once, so the page can never show an answered question again.
            self.question, self.answer = None, {"value": value}
            self.cv.notify_all()
            return True

    def say(self, text: str) -> None:
        self._check()
        self.lines = (self.lines + [str(text)])[-40:]

    def fail(self, what: str, how: str) -> None:
        self._check()
        if cloud_trouble(what) and cloud_trouble(what) != "offline":
            what, how = plain_trouble(what), ""
        elif "download failed" in what.lower():
            what, how = "The download stopped: " + what.split("failed.", 1)[-1].strip(), "What already arrived is kept. Check the internet connection, then try again."
        self.trouble = (what, how)

    def progress(self, label: str, frac: float) -> None:
        self._check()
        self.frac = max(0.0, min(1.0, float(frac)))

    def choose(self, key, title, explain, choices, default):
        if key in AUTO:
            return AUTO[key]
        rows = [{"value": value, "title": blurb, "text": ""} if isinstance(blurb, str) else {"value": value, "title": blurb[0], "text": blurb[1]} for value, blurb in choices]
        picked = self.put(kind="choice", key=key, title=title, explain=explain, choices=rows, default=default, back=key not in ("mode", "key_retry"))
        allowed = [row["value"] for row in rows] + ["back"]
        return picked if picked in allowed else default

    def ask(self, key, title, explain, default="", note="", back=True):
        if key == "modules":
            return default
        picked = str(self.put(kind="text", key=key, title=title, explain=explain, default=default, note=note, back=back)).strip()
        return picked

    def confirm(self, key, title, explain, default=True):
        if key in AUTO:
            return bool(AUTO[key])
        if key == "retry":
            what, how = self.trouble
            picked = self.put(kind="failed", key=key, title=what, explain=how, back=True)
            self.back_wanted = picked == "back"
            return True
        return self.put(kind="choice", key=key, title=title, explain=explain, default="yes" if default else "no", back=False,
                        choices=[{"value": "yes", "title": "Yes", "text": ""}, {"value": "no", "title": "No", "text": ""}]) == "yes"

    def secret(self, title, explain="", link="", note=""):
        return str(self.put(kind="secret", key="secret", title=title, explain=explain, link=link, note=note, back=True))


class WebWizard(wiz.Wizard):
    """The same steps in plain words, with the safe answers already filled in."""

    def __init__(self, args, io: WebIO, secrets: SessionSecrets) -> None:
        super().__init__(args, io, secrets)
        self._going_back = False
        self._pending_key = ""
        self._refused = False
        self.current = ""
        for name in ("mode", "provider", "base_url", "cloud_model", "spend", "key", "more_providers", "hardware",
                     "local_model", "binary", "ports", "modules", "connect", "prereqs", "engine", "validate", "write", "summary"):
            setattr(self, "_step_" + name, functools.partial(self._one, name, getattr(self, "_step_" + name)))

    def _one(self, name, step):
        """Run one step. Going back skips every step that has nothing to ask."""
        if self.io.back_wanted:
            self.io.back_wanted = False
            self._going_back = True
            return "back"
        if self._going_back:
            if name not in ASKING_STEPS or (name == "base_url" and self.answers.get("provider") != "compatible"):
                return "back"
            self._going_back = False
            for key in STEP_KEYS[name]:
                self.saved_keys.discard(key)
                self.answers.pop(key, None)
        self.current = name
        self.io.label = LABELS.get(name, "")
        self.io.frac = -1.0
        result = step()
        if result == "back":
            self._going_back = True
        return result

    def _order(self) -> list[str]:
        mode = self.answers.get("mode") or "local"
        steps = ["mode"]
        if mode in ("api", "hybrid"):
            steps += ["provider", "base_url", "cloud_model", "spend", "key", "more_providers"]
        steps += ["hardware"]
        if mode in ("local", "hybrid"):
            steps += ["local_model", "binary"]
        steps += ["ports", "modules", "connect", "prereqs"]
        if mode in ("local", "hybrid"):
            steps += ["engine"]
        return steps + ["validate", "write", "summary"]

    def _save(self) -> None:
        # A later run replays the saved answers from the top, in the page or the terminal.
        index = self.answers.pop("_i", None)
        super()._save()
        if index is not None:
            self.answers["_i"] = index

    def _step_mode(self):
        if self.answers.get("mode"):
            self.saved_keys.discard("mode")
            return "ok"
        picked = self.io.choose("mode", "Where should your AI run?", "You can change this later.", [
            ("local", ("On this computer", "Free and private. Works without internet after one download.")),
            ("hybrid", ("Both (this computer first)", "This computer does most of the work. A paid AI helps with hard questions, up to a limit you set.")),
            ("api", ("Online only", "No big download. Every question goes to a paid AI, up to a limit you set.")),
        ], self.args.mode or "local")
        return self._remember("mode", picked)

    def _step_provider(self):
        if self._already("provider"):
            return "ok"
        rows = [(name, NAMES[name]) for name, _blurb in wiz.PROVIDERS]
        picked = self.io.choose("provider", "Which paid AI do you want to connect?", "You need an account and a key from that service. The next steps show where to get one.", rows, self.args.provider or "openai")
        if picked == "back":
            return picked
        for key in ("base_url", "cloud_model", "key_source"):
            self.answers.pop(key, None)
            self.saved_keys.discard(key)
        self._remember("provider", picked)
        return "ok"

    def _step_base_url(self):
        if self._already("base_url") is not None:
            return "ok"
        if self.answers.get("provider") != "compatible":
            self._remember("base_url", catalog.DEFAULTS[self.answers["provider"]][0])
            return "ok"
        note = ""
        while True:
            picked = self.io.ask("base_url", "What is the service's address?", "It starts with https:// and usually ends with /v1.", self.args.base_url, note=note)
            if picked == "back":
                return "back"
            if safe_address(picked):
                self._remember("base_url", picked)
                return "ok"
            note = "The address must start with https://. Plain http:// only works for this computer or your home network."

    def _step_cloud_model(self):
        if self._already("cloud_model") is not None:
            return "ok"
        provider = str(self.answers["provider"])
        model = catalog.default_model(provider)
        price = catalog.price_row(provider, model)
        if price:
            picked = self.io.choose("cloud_choice", "Which model?", f"Prices from the service's own page, read {catalog.CHECKED}.", [
                ("recommended", (model + " (recommended)", "$%.2f per million words in and $%.2f per million words out, roughly. A normal question costs well under a cent." % (price["input_per_million"] * 1.33, price["output_per_million"] * 1.33))),
                ("other", ("Another model", "You need its exact name and price.")),
            ], "recommended")
            if picked == "back":
                return "back"
            if picked == "recommended":
                self._remember("cloud_model", model)
                return "ok"
        note = ""
        while True:
            picked = self.io.ask("cloud_model", "What is the model's exact name?", "Copy it from the service's model page.", self.args.cloud_model, note=note)
            if picked == "back":
                return "back"
            if picked:
                break
            note = "Type the model name."
        self._remember("cloud_model", picked)
        return "ok"

    def _money(self, key, title, explain, default, above_zero):
        note = ""
        while True:
            raw = self.io.ask(key, title, explain, default, note=note).lstrip("$").strip()
            if raw == "back":
                return raw
            if wiz._is_money(raw) and (float(raw) > 0 or not above_zero):
                return raw
            note = "Type an amount above 0, such as 5." if above_zero else "Type an amount, such as 0.50. Use 0 if it is free."

    def _step_spend(self):
        if self._already("spend_limit") is not None:
            return "ok"
        block = self._cfg()["providers"][0]
        if not self._prices([block]):
            values = []
            for key, side in (("price_in", "input"), ("price_out", "output")):
                value = self._money(key, f"What does {block['model']} cost per million {side} tokens?", "In dollars, from the service's price page. Your monthly limit is counted with this.", "", False)
                if value == "back":
                    return "back"
                values.append(value)
            self._remember_price(str(block["id"]), str(block["model"]), *values)
        picked = self._money("spend", "What is the most you want to spend per month?", "In dollars. Paid questions stop at this amount. You pay the service directly, not hailports.", "5", True)
        if picked == "back":
            return "back"
        self._remember("spend_limit", picked)
        return "ok"

    def _step_key(self):
        cfg = self._cfg()
        name = NAMES.get(str(cfg["cloud"]["provider"]), "the service")
        cached = self._already("key_source")
        saved = "" if self._refused else (self.secrets.get(cfg) or "")
        key = self._pending_key or (saved if cached else "")
        note = ""
        while True:
            if not key and saved:
                picked = self.io.choose("use_saved_key", "Use the key already saved on this computer?", "It was saved for hailports before.", [
                    ("yes", ("Use the saved key", "")), ("new", ("Enter a different key", ""))], "yes")
                if picked == "back":
                    return "back"
                key, saved = (saved, "") if picked == "yes" else ("", "")
            if not key:
                typed = self.io.secret("Paste the key for your service" if cfg["cloud"]["provider"] == "compatible" else f"Paste your {name} key", "It is stored in this computer's password store, never in a file or on the page. hailports sends one tiny test question, which costs a fraction of a cent.", KEY_PAGES.get(str(cfg["cloud"]["provider"]), ""), note).strip()
                if typed == "back":
                    return "back"
                if not typed and cfg["cloud"]["provider"] != "compatible":
                    note = "Paste the key first."
                    continue
                key = typed or "none"
            self._entered_secrets = list(getattr(self, "_entered_secrets", []) or []) + [key]
            self.io.label = "Testing the key"
            try:
                gate_from_config(build_cloud(cfg, key), cfg, str(cfg["providers"][0]["id"])).chat(
                    [{"role": "user", "content": "Reply with the word ready."}], max_tokens=200)
                break
            except ProviderError as exc:
                self.io.label = ""
                trouble = cloud_trouble(exc.what)
                if trouble == "wrong_key":
                    note, key, saved, self._pending_key = "The service refused that key. Check it and paste it again.", "", "", ""
                    self._refused = True
                    continue
                if trouble == "no_credit":
                    self._pending_key = ""
                    picked = self.io.choose("no_credit", f"Your {name} account has no credit left.", "Add credit on the service's website, then check again. Or go back and use the AI on this computer, which is free.", [
                        ("again", ("I added credit, check again", "")), ("new", ("Use a different key", ""))], "again")
                    if picked == "back":
                        return "back"
                    if picked == "new":
                        key, note = "", ""
                    continue
                self._pending_key = key
                if trouble == "offline":
                    raise wiz.StepFailed("Could not reach " + name + ".", "Check the internet connection, then try again. You do not need to paste the key again.") from exc
                raise wiz.StepFailed(plain_trouble(exc.what), "") from exc
        self._pending_key = ""
        self._refused = False
        try:
            self.secrets.set(cfg, key)
            self.answers.pop("key_session_only", None)
        except Exception:
            self.answers["key_session_only"] = "yes"
        self._remember("key_source", "keychain")
        self._log("key tested and stored")
        return "ok"

    def _step_more_providers(self):
        return "ok"

    def _step_local_model(self):
        if self.answers.get("model_choice_locked") or self._already("local_model"):
            self._check_model_fit()
            return "ok"
        first = self.args.model or "auto"
        best, small = wiz.pick_model(self.hw, first), wiz.pick_model(self.hw, "small")
        rows = [(first, (f"{best.name} (recommended)", f"{size_text(best.size + best.mmproj_size)} download. Picked for this computer's memory."))]
        if small.url != best.url and first != "small":
            rows.append(("small", (small.name, f"{size_text(small.size)} download. Smaller and faster, but makes more mistakes.")))
        picked = self.io.choose("local_model", "Which AI should run on this computer?", "", rows, first)
        if picked == "back":
            return "back"
        self._remember("local_model", picked)
        self._check_model_fit()
        return "ok"

    def _step_binary(self):
        binary = wiz.pick_binary(self.hw, self.args.llama_tag)
        model = wiz.pick_model(self.hw, str(self.answers.get("local_model") or "auto"))
        total = binary.size + getattr(binary, "runtime_size", 0) + model.size + model.mmproj_size
        if self._already("download_ok") != "yes" and self.answers.get("download_ok") != "yes":
            free = shutil.disk_usage(self.state).free
            picked = self.io.choose("download_ok", f"Download {size_text(total)}?", f"This computer has {size_text(free)} free. You can keep using it while this runs, and a stopped download continues where it left off.", [
                ("yes", ("Download and start", "")), ("back", ("Not now", ""))], "yes")
            if picked == "back":
                return "back"
            self._remember("download_ok", "yes")
        self.args.download = True
        return super()._step_binary()

    def _step_ports(self):
        keys = ["web_port"] if self.answers.get("mode") == "api" else ["web_port", "model_port", "embed_port"]
        for key in keys:
            wanted = int(self.answers.get(key) or getattr(self.args, key))
            owned = key == "model_port" and self._owns_local_model()
            self.answers[key] = str(wanted if owned else usable_port(wanted))
        return "ok"

    def _step_engine(self):
        result = super()._step_engine()
        owned = getattr(self, "_owned_model", None) or {}
        if owned:
            note_engine(self.state, owned["pid"], owned["port"])
        self.answers["setup_accel"] = self.hw.accel
        return result


def safe_address(url: str) -> bool:
    """https, or plain http to a machine nearby. A key must not cross the internet unprotected."""
    import ipaddress
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    if not host or parts.username or parts.password:
        return False
    if parts.scheme == "https":
        return True
    if parts.scheme != "http":
        return False
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return host == "localhost" or host.endswith(".local")


def usable_port(wanted: int) -> int:
    from hailports.doctor import port_open
    if wanted > 0 and port_open("127.0.0.1", wanted):
        return wanted
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def note_engine(state: Path, pid: int, port: int) -> None:
    write_pid(state / "engine.pid", pid)
    (state / "engine.port").write_text(f"{port}\n", encoding="utf-8")


def private_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


class App:
    """One setup or chat session for one state folder."""

    def __init__(self, args, secrets=None) -> None:
        self.args = args
        self.state = Path(args.state_dir) if args.state_dir else config_dir()
        self.state.mkdir(parents=True, exist_ok=True)
        self.secrets = SessionSecrets(secrets)
        self.token = pysecrets.token_urlsafe(24)
        self.lock = threading.RLock()
        self.phase = "starting"
        self.error = ("", "")
        self.io: WebIO | None = None
        self.wizard: WebWizard | None = None
        self.engine: subprocess.Popen | None = None
        self.engine_pid = 0
        self.cfg: dict = {}
        self.limits = (ANSWER_TOKENS, catalog.LONG_PROMPT_BYTES)
        self.messages: list[dict] = []
        self.thinking = False
        self.chat_error = ""
        self.last_seen = time.monotonic()
        self.closed = threading.Event()
        self.done = threading.Event()
        self.removing = False
        self.auto: autopilot.Autopilot | None = None
        self.engine_lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None

    # Setup and start

    def begin(self) -> None:
        if (self.state / "config.yaml").is_file() and self._answers().get("mode"):
            self._work(self._start_chat)
        else:
            self._work(self._setup)

    def _work(self, job) -> None:
        def run():
            try:
                job()
            except Stopped:
                self.phase = "stopped"
            except wiz.StepFailed as exc:
                self._fail(exc.what, exc.how)
            except Exception as exc:
                self._fail("Something went wrong: " + str(exc), "")
        threading.Thread(target=run, daemon=True).start()

    def _fail(self, what: str, how: str) -> None:
        known = self.wizard._known_secrets() if self.wizard else ()
        name = self.wizard._user_name() if self.wizard else ""
        self.error = (scrub(what, known, name), scrub(how, known, name))
        self.phase = "failed"

    def _answers(self) -> dict:
        path = self.state / "setup-progress.yaml"
        return dict(config_mod.load_file(path)) if path.is_file() else {}

    def _setup(self) -> None:
        self._stop_auto()
        self.stop_engine()
        args = argparse.Namespace(**vars(self.args))
        args.yes = args.non_interactive = False
        args.resume = (self.state / "setup-progress.yaml").is_file()
        self.io = WebIO()
        self.wizard = WebWizard(args, self.io, self.secrets)
        self.phase = "setup"
        code = self.wizard.run()
        if code not in (0, 1) or not (self.state / "config.yaml").is_file():
            what, how = self.io.trouble
            self._fail(what or "Setup did not finish.", how)
            return
        proc = getattr(self.wizard, "_owned_proc", None)
        if proc is not None and proc.poll() is None:
            self.engine, self.engine_pid = proc, proc.pid
        self._start_chat()

    def _start_chat(self) -> None:
        cfg = config_mod.load_file(self.state / "config.yaml")
        answers = self._answers()
        mode = str(cfg.get("mode") or "local")
        if mode in ("api", "hybrid") and not self.secrets.get(cfg):
            # The computer has no password store, or the key was removed.
            answers.pop("key_source", None)
            config_mod.save_file(self.state / "setup-progress.yaml", answers)
            return self._setup()
        self.limits = (ANSWER_TOKENS, catalog.LONG_PROMPT_BYTES)
        if mode in ("local", "hybrid"):
            self.phase = "starting"
            choice = self._start_engine(cfg, answers)
            tokens = min(ANSWER_TOKENS, max(64, choice.ctx // 4))
            self.limits = (tokens, min(catalog.LONG_PROMPT_BYTES, max(200, (choice.ctx - tokens - 100) * 3)))
        self.cfg = cfg
        self.phase = "chat"
        if autopilot.load_settings(self.state).get("on"):
            self._start_auto()

    # Full auto

    def _start_auto(self) -> None:
        if self.auto is None:
            self.auto = autopilot.Autopilot(self.state, self._auto_ask, self._mail_password, mailbox=self._mailbox,
                                            keys=self._auto_keys, room=lambda: self.limits[1])
        self.auto.start()
        autostart.turn_on(self.state)

    def _stop_auto(self, wait: float = 40) -> None:
        if self.auto is not None:
            self.auto.stop(wait)
            self.auto = None

    def _mailbox(self, settings: dict, password: str) -> Mailbox:
        return Mailbox(settings, password)

    def _mail_slot(self, address: str) -> dict:
        return {"cloud": {"key_env": "HAILPORTS_MAIL_PASSWORD", "keychain_account": "mail:" + address}}

    def _mail_password(self) -> str:
        address = str((autopilot.load_settings(self.state).get("mail") or {}).get("address") or "")
        return (self.secrets.get(self._mail_slot(address)) or "") if address else ""

    def _auto_keys(self) -> tuple:
        return tuple(filter(None, (self.secrets.get(self.cfg), self._mail_password())))

    def _auto_ask(self, system: str, text: str, tokens: int, paid: bool) -> str:
        """One AI answer for full auto. It gets the two texts and nothing else: no tools, no keys, no other mail."""
        import re
        if self.phase != "chat":
            raise autopilot.Off("The AI is not ready.")
        mode = str(self.cfg.get("mode") or "local")
        if paid and mode != "hybrid":
            return ""
        router = build_router(self.cfg, self.secrets)
        try:
            if mode == "api" or paid:
                provider = router.cloud
            else:
                self._wake_engine()
                provider = build_router(self.cfg, self.secrets).local
            if provider is None:
                raise ProviderError("No AI is connected.", "")
            reply = provider.chat([{"role": "system", "content": system}, {"role": "user", "content": text}], max_tokens=min(tokens, self.limits[0]))
        except (ProviderError, wiz.StepFailed) as exc:
            if paid:
                return ""
            raise autopilot.Off("The AI did not answer: " + plain_trouble(exc.what)) from exc
        return re.sub(r"(?s)^.*</think>", "", reply.text or "").strip()

    def _wake_engine(self) -> None:
        """Start the local AI again if it died."""
        from hailports.llm import health
        with self.engine_lock:
            if not self.closed.is_set() and not health(str(self.cfg["llm"]["base_url"]), timeout=5):
                proc = self.engine
                if proc is not None and proc.poll() is None:
                    return  # Busy, not dead.
                self.engine, self.engine_pid = None, 0
                self._start_engine(self.cfg, self._answers())

    def _auto_act(self, body: dict) -> tuple[int, dict]:
        do = str(body.get("do") or "view")
        settings = autopilot.load_settings(self.state)
        if do == "connect":
            return self._auto_connect(body, settings)
        if do in ("pause", "resume") and settings.get("on"):
            settings["permissions"]["paused"] = do == "pause"
            autopilot.save_settings(self.state, settings)
            if self.auto:
                self.auto.wake.set()
        if do == "item" and self.auto:
            if not self.auto.item(str(body.get("key") or ""), str(body.get("op") or "")):
                return 409, {"error": "That one has already moved on."}
        if do == "disconnect":
            self._disconnect(settings)
        row = (self.auto or autopilot.Autopilot(self.state, self._auto_ask, self._mail_password)).view()
        return 200, {**row, "folder": row["folder"] or str(autopilot_folder())}

    def _auto_connect(self, body: dict, old: dict) -> tuple[int, dict]:
        with self.lock:
            if self.phase != "chat":
                return 409, {"error": "Finish setup first."}
        text = {key: str(body.get(key) or "").strip() for key in ("address", "password", "name", "about", "imap_host", "smtp_host")}
        address, accounts = text["address"].lower(), {}
        doc: dict = {"on": True, "name": text["name"][:80], "about": text["about"][:4000], "first": "ask" if body.get("first") == "ask" else "send"}
        if address:
            if not valid_address(address):
                return 400, {"error": "That mail address does not look right."}
            if address.rsplit("@", 1)[1] in NOT_YET:
                return 400, {"error": "Outlook.com and Hotmail only allow Microsoft's own sign-in, which hailports cannot do yet."}
            if not text["name"]:
                return 400, {"error": "Type the name to sign replies with."}
            known = service_for(address)
            hosts = known[:2] if known else (text["imap_host"], text["smtp_host"])
            if not all(hosts):
                return 400, {"error": "hailports does not know this mail service. Fill in its two server names. Your mail service's help page lists them.", "need": "hosts"}
            if any(not host.replace("-", "").replace(".", "").isalnum() for host in hosts):
                return 400, {"error": "A server name looks like imap.example.com."}
            # iCloud only sends on port 587.
            doc["mail"] = {"address": address, "imap_host": hosts[0], "smtp_host": hosts[1], "imap_port": 993, "smtp_port": 587 if "mail.me.com" in hosts[1] else 465}
            slot = self._mail_slot(address)
            password = text["password"].replace(" ", "") if known and "gmail" in known[0] else text["password"]
            password = password or self.secrets.get(slot) or ""
            if not password:
                return 400, {"error": "Paste the app password."}
            box = self._mailbox(doc["mail"], password)
            try:
                try:
                    box.check()
                except MailTrouble as exc:
                    if known or isinstance(exc, WrongPassword):
                        raise
                    doc["mail"]["smtp_port"] = 587  # Some services only send on this port.
                    box = self._mailbox(doc["mail"], password)
                    box.check()
            except MailTrouble as exc:
                return 400, {"error": str(exc) + (" Use an app password, not your normal one." if isinstance(exc, WrongPassword) else "")}
            try:
                self.secrets.set(slot, password)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # No password store here. It is kept in memory, and asked again after a restart.
            accounts["mail"] = ["send"]
        if body.get("files"):
            folder = autopilot_folder()
            (folder / "in").mkdir(parents=True, exist_ok=True)
            doc["folder"] = str(folder)
            accounts["files"] = ["update"]
        if not accounts:
            return 400, {"error": "Connect mail or turn on the folder first."}
        doc["permissions"] = {"paused": False, "accounts": accounts}
        before = str((old.get("mail") or {}).get("address") or "")
        if before and before != address:
            self.secrets.delete(self._mail_slot(before))
        self._stop_auto()
        autopilot.save_settings(self.state, doc)
        self._start_auto()
        return self._auto_act({"do": "view"})

    def _disconnect(self, settings: dict) -> None:
        self._stop_auto()
        address = str((settings.get("mail") or {}).get("address") or "")
        if address:
            self.secrets.delete(self._mail_slot(address))
        (self.state / autopilot.SETTINGS).unlink(missing_ok=True)
        autostart.turn_off()

    def _start_engine(self, cfg: dict, answers: dict):
        from hailports.llm import health
        from hailports_setup.detect import probe
        from hailports_setup.models import server_args

        hw = probe(accel=str(answers.get("setup_accel") or "") or None)
        choice = wiz.pick_model(hw, str(answers.get("local_model") or "auto"))
        port = int(answers.get("model_port") or 0)
        pid = self.engine_pid or read_pid(self.state / "engine.pid") or 0
        if pid and pid_alive(pid) and wiz._listener_pid(port) == pid and health(f"http://127.0.0.1:{port}/v1", timeout=2):
            self.engine_pid = pid
            return choice
        model = Path(str(answers.get("model_path") or ""))
        found = list((self.state / "engine").rglob("llama-server")) + list((self.state / "engine").rglob("llama-server.exe"))
        if not model.is_file() or not found:
            raise wiz.StepFailed("The AI's files are missing from this computer.", "Choose Set up again to download them.")
        new_port = usable_port(port)
        if new_port != port:
            port = new_port
            cfg["llm"]["base_url"] = f"http://127.0.0.1:{port}/v1"
            cfg["llm"]["upstream_url"] = f"http://127.0.0.1:{port}"
            config_mod.save_file(self.state / "config.yaml", cfg)
            answers["model_port"] = str(port)
            config_mod.save_file(self.state / "setup-progress.yaml", answers)
        command = [str(found[0]), *server_args(str(model), choice, port=port, mmproj_path=str(answers.get("mmproj_path") or "") if choice.vision else "")]
        if hw.accel == "cpu":
            command += ["-ngl", "0"]
        with open_private_log(self.state / "engine.log") as log:
            self.engine = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        self.engine_pid = self.engine.pid
        note_engine(self.state, self.engine_pid, port)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if self.closed.is_set():
                raise Stopped()
            if self.engine.poll() is not None:
                break
            if health(f"http://127.0.0.1:{port}/v1", timeout=1):
                return choice
            time.sleep(0.3)
        self.stop_engine()
        raise wiz.StepFailed("The AI on this computer did not start.", "Close other big programs, then try again.")

    def stop_engine(self) -> None:
        import signal
        proc, pid = self.engine, self.engine_pid
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        elif proc is None and pid and pid_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        if pid:
            for name in ("engine.pid", "engine.port"):
                (self.state / name).unlink(missing_ok=True)
        self.engine, self.engine_pid = None, 0

    # Page requests

    def view(self) -> dict:
        out: dict = {"phase": self.phase}
        io, wizard = self.io, self.wizard
        if self.phase == "setup" and io and wizard:
            order = wizard._order()
            out.update(question=io.question, label=io.label, frac=io.frac, log=io.lines[-1:] if io.label else [],
                       step=order.index(wizard.current) + 1 if wizard.current in order else 1, steps=len(order))
        if self.phase == "failed":
            out["error"] = list(self.error)
            out["configured"] = (self.state / "config.yaml").is_file()
        if self.phase == "chat":
            if self.auto:
                out["auto"] = self.auto.brief()
            out.update(messages=self.messages, thinking=self.thinking, error=self.chat_error, mode=self.cfg.get("mode"))
            if self.cfg.get("mode") != "local":
                out["limit"] = overall_limit(self.cfg)
                out["session_key"] = self._session_key()
                try:
                    out["spent"] = round(SpendBook(self.cfg).spent(), 4)
                except ProviderError as exc:
                    out["error"] = exc.what + " " + exc.how
        return out

    def _session_key(self) -> bool:
        return bool(self.wizard and self.wizard.answers.get("key_session_only"))

    def act(self, name: str, body: dict) -> tuple[int, dict]:
        if name == "answer":
            ok = bool(self.io) and self.io.reply(int(body.get("id") or 0), str(body.get("value") or ""))
            return (200, {"ok": True}) if ok else (409, {"error": "That question was already answered."})
        if name == "chat":
            return self._chat(str(body.get("text") or "").strip())
        if name == "clear":
            with self.lock:
                if not self.thinking:
                    self.messages, self.chat_error = [], ""
            return 200, {"ok": True}
        if name in ("retry", "again"):
            with self.lock:
                if self.phase not in ("failed", "stopped", "chat") or self.thinking:
                    return 409, {"error": "Wait for the current step."}
                from_chat = self.phase == "chat"
                self.phase = "starting"
            if name == "again":
                progress = self.state / "setup-progress.yaml"
                if progress.is_file():
                    os.replace(progress, self.state / "setup-progress.previous.yaml")
                if from_chat:
                    self.messages = []
                self._work(self._setup)
            else:
                self.begin()
            return 200, {"ok": True}
        if name == "size":
            total = sum(map(removal.size, removal.planned(self.state)))
            app = removal.installed_app()
            return 200, {"size": size_text(total + (removal.size(app) if app else 0))}
        if name == "remove":
            threading.Thread(target=self.remove, daemon=True).start()
            return 200, {"ok": True}
        if name == "auto":
            return self._auto_act(body)
        if name == "off":
            if body.get("by") == "person" and self.auto:
                (self.state / "turned-off").touch()
            threading.Thread(target=self.close, daemon=True).start()
            return 200, {"ok": True}
        return 404, {"error": "Unknown action."}

    def _chat(self, text: str) -> tuple[int, dict]:
        tokens, room = self.limits
        if not text:
            return 400, {"error": "Type a message first."}
        if len(text.encode("utf-8")) > room:
            return 400, {"error": "That message is too long for this AI. Send a shorter piece."}
        with self.lock:
            if self.phase != "chat" or self.thinking:
                return 409, {"error": "Wait for the current answer."}
            self.thinking, self.chat_error = True, ""
            self.messages.append({"role": "user", "content": text})
        threading.Thread(target=self._answer, args=(tokens, room), daemon=True).start()
        return 200, {"ok": True}

    def _answer(self, tokens: int, room: int) -> None:
        history = [{"role": row["role"], "content": row["content"]} for row in self.messages]
        while len(history) > 1 and sum(len(row["content"].encode("utf-8")) for row in history) > room:
            history = history[2:]
        try:
            reply = build_router(self.cfg, self.secrets).complete(history, max_tokens=tokens)
            text = (reply.text or "").strip()
            if not text:
                raise ProviderError("The AI sent an empty answer.", "Ask again, or ask in a shorter way.")
            where = "on this computer, free" if reply.provider == "local" else "by " + NAMES.get(reply.provider, reply.provider)
            self.messages.append({"role": "assistant", "content": text, "where": where, "warning": str((reply.raw or {}).get("spend_warning") or "")})
        except Exception as exc:
            row = self.messages.pop()
            what = getattr(exc, "what", "") or str(exc)
            how = getattr(exc, "how", "")
            keys = tuple(filter(None, (self.secrets.get(self.cfg),)))
            plain = plain_trouble(what)
            self.chat_error = scrub(plain if plain != what else (what + " " + how).strip(), keys, "")
            self.chat_error += "\nYour message was: " + row["content"] if len(row["content"]) < 400 else ""
        finally:
            self.thinking = False

    # Server

    def busy(self) -> bool:
        waiting = self.phase == "setup" and self.io is not None and self.io.question is not None
        return self.thinking or self.phase == "starting" or (self.phase == "setup" and not waiting)

    def serve(self) -> str:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.port = int(self.server.server_address[1])
        url = f"http://127.0.0.1:{self.port}/#{self.token}"
        private_write(self.state / "app.json", json.dumps({"pid": os.getpid(), "port": self.port, "token": self.token, "home": sys.prefix}))
        return url

    def remove(self) -> None:
        """Turn off, then delete the key, the settings, the downloads, and the program."""
        for block in [self.cfg.get("cloud") or {}, *(self.cfg.get("providers") or [])]:
            if block:
                self.secrets.delete({"cloud": block})
        self._disconnect(autopilot.load_settings(self.state))
        self.removing = True
        self.close()
        left = removal.remove_app(removal.remove_state(self.state))
        if left:
            print("Could not delete: " + ", ".join(left))
        self.done.set()

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        if self.io:
            self.io.stop()
        for _ in range(100):
            if self.phase != "setup":
                break
            time.sleep(0.05)
        if self.auto:
            self.auto.stopping.set()
        if self.wizard:
            self.wizard._stop_owned_model()
        self.stop_engine()
        self._stop_auto()
        try:
            if json.loads((self.state / "app.json").read_text(encoding="utf-8")).get("token") == self.token:
                (self.state / "app.json").unlink()
        except (OSError, ValueError):
            pass
        time.sleep(0.3)
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if not self.removing:
            self.done.set()

    def wait(self) -> None:
        while not self.closed.wait(5):
            if self.busy() or self.auto:
                self.last_seen = time.monotonic()
            elif time.monotonic() - self.last_seen > IDLE_SECONDS:
                self.close()
        self.done.wait(120)


def autopilot_folder() -> Path:
    return Path(os.environ.get("HAILPORTS_FOLDER") or Path.home() / "hailports")


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, fmt, *args) -> None:
            return

        def _send(self, code: int, body: bytes, kind: str, extra: dict | None = None) -> None:
            self.send_response(code)
            headers = {
                "Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                **(extra or {}),
            }
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, doc: dict) -> None:
            self._send(code, json.dumps(doc).encode("utf-8"), "application/json")

        def _host_ok(self) -> bool:
            # Stops another website from reaching this server through a made-up name.
            own = (f"127.0.0.1:{app.port}", f"localhost:{app.port}")
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in own and (not origin or origin in tuple("http://" + name for name in own))

        def _allowed(self) -> bool:
            sent = self.headers.get("X-Hailports") or ""
            return self._host_ok() and hmac.compare_digest(sent.encode("utf-8"), app.token.encode("utf-8"))

        def do_GET(self) -> None:
            if not self._host_ok():
                return self._json(403, {"error": "Not allowed."})
            if self.path == "/":
                nonce = pysecrets.token_urlsafe(16)
                policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
                          "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                return self._send(200, PAGE.replace("NONCE", nonce).encode("utf-8"), "text/html; charset=utf-8", {"Content-Security-Policy": policy})
            if self.path != "/api/state":
                return self._json(404, {"error": "Not found."})
            if not self._allowed():
                return self._json(403, {"error": "Not allowed."})
            app.last_seen = time.monotonic()
            self._json(200, app.view())

        def do_POST(self) -> None:
            if not self._allowed():
                return self._json(403, {"error": "Not allowed."})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 400_000:
                    return self._json(413, {"error": "That is too long."})
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "Bad request."})
            app.last_seen = time.monotonic()
            self._json(*app.act(self.path.removeprefix("/api/"), body))

    return Handler


def running_url(state: Path) -> str:
    """The address of a live app for this folder, or an empty string."""
    try:
        row = json.loads((state / "app.json").read_text(encoding="utf-8"))
        request = urllib.request.Request(f"http://127.0.0.1:{int(row['port'])}/api/state", headers={"X-Hailports": str(row["token"])})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=3) as resp:
            if resp.status == 200:
                return f"http://127.0.0.1:{int(row['port'])}/#{row['token']}"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ""


def turn_off(state: Path, older_only: bool = False) -> None:
    """Turn off the app for this folder. older_only skips one this install started."""
    try:
        row = json.loads((state / "app.json").read_text(encoding="utf-8"))
        if (older_only and row.get("home", sys.prefix) == sys.prefix) or not running_url(state):
            return
        request = urllib.request.Request(f"http://127.0.0.1:{int(row['port'])}/api/off", data=b"{}", headers={"X-Hailports": str(row["token"])})
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3).close()
    except (OSError, ValueError, KeyError, TypeError):
        return
    deadline = time.monotonic() + 15
    while (state / "app.json").exists() and time.monotonic() < deadline:
        time.sleep(0.1)


def serve_command(args) -> list[str]:
    command = [sys.executable, "-m", "hailports", "open", "--serve"]
    for flag in ("state_dir", "model", "accel", "llama_tag", "web_port", "model_port", "embed_port"):
        value = getattr(args, flag, None)
        if value:
            command += ["--" + flag.replace("_", "-"), str(value)]
    return command


def open_app(args) -> int:
    """Open the running app, or start it in the background first."""
    from hailports.spend import _FileLock
    state = Path(args.state_dir).resolve() if args.state_dir else config_dir()
    state.mkdir(parents=True, exist_ok=True)
    if args.state_dir:
        args.state_dir = str(state)
    if getattr(args, "auto", False) and ((state / "turned-off").exists() or not autopilot.load_settings(state).get("on")):
        return 0
    if getattr(args, "serve", False):
        app = App(args)
        app.serve()
        app.begin()
        app.wait()
        return 0
    with _FileLock(state / "app.lock"):
        turn_off(state, older_only=True)
        (state / "turned-off").unlink(missing_ok=True)
        url = running_url(state)
        if not url:
            options: dict = {"start_new_session": True}
            if sys.platform == "win32":
                options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            (state / "app.log").unlink(missing_ok=True)
            fd = os.open(state / "app.log", os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "wb") as log:
                proc = subprocess.Popen(serve_command(args), stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
            deadline = time.monotonic() + 60
            while not url and time.monotonic() < deadline and proc.poll() is None:
                time.sleep(0.2)
                url = running_url(state)
    if not url:
        print("hailports did not start. Details: " + str(state / "app.log"))
        return 1
    if not getattr(args, "no_browser", False):
        webbrowser.open(url)
    print("hailports is open in your browser. You can close this window.")
    print("If nothing opened, copy this address into your browser:")
    print(url)
    return 0


def add_open_args(parser: argparse.ArgumentParser) -> None:
    wiz.add_setup_args(parser)
    parser.add_argument("--no-browser", action="store_true", help="Print the address and do not open a browser.")
    parser.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
