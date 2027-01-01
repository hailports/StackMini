"""Try Paiste models in a fixed order. A hop is local HTTP or ssh.

Nothing is sent. A secret in the scene stops the route before any hop.
A hop that is down is skipped. The first non-empty reply wins.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from hailports.chat_badge import secret_hold
from hailports.llm import ModelOffline, chat

_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _url_ok(url: str) -> bool:
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return False
    if any(ch in raw for ch in " \t\r\n\"'`"):
        return False
    parsed = urlparse(raw)
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return False
    return bool(parsed.hostname)


# Paid services that always need a key. A slot for one of these with no key can only fail.
# A custom https gateway (a tunnel to someone's own server) may need no key and is kept.
KEYED_HOSTS = frozenset({
    "api.openai.com", "api.anthropic.com", "api.x.ai", "generativelanguage.googleapis.com",
    "openrouter.ai", "api.groq.com", "api.mistral.ai", "api.deepseek.com",
})


# paisty's starter AI: a capped server draft for people with no model of their own. Opt-in only:
# it is in the order only when the user picked "Start now" in setup. The window text for the click
# goes to paisty.com/api/draft (Cloudflare Workers AI), which does not store it.
STARTER_URL = "https://www.paisty.com/api/draft"
_STARTER_HOSTS = frozenset({"www.paisty.com", "paisty.com"})
_STARTER_CFG: list = []


class StarterCapped(ModelOffline):
    """Today's starter drafts are used up."""


class StarterEnded(ModelOffline):
    """No running trial or key, so no starter drafts."""


def starter_url_ok(url: str) -> bool:
    """https on paisty.com, or a loopback address (tests and local dev)."""
    if not _url_ok(url):
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host in _STARTER_HOSTS:
        return True
    return host in {"127.0.0.1", "localhost", "::1"}


def needs_key(url: str) -> bool:
    return (urlparse(url or "").hostname or "").lower() in KEYED_HOSTS


def endpoints_from(cfg: dict) -> list[dict]:
    """Ordered hops. An empty or invalid order falls back to llm.base_url."""
    paiste = cfg.get("paiste") or {}
    models = paiste.get("models") or {}
    order = paiste.get("order") or []
    hops = []
    if isinstance(models, dict):
        for name in order:
            spec = models.get(name)
            if not isinstance(spec, dict):
                continue
            via = str(spec.get("via") or "http").strip().lower()
            model = str(spec.get("model") or "local")
            if via == "ssh":
                host = str(spec.get("ssh_host") or "").strip()
                remote = str(spec.get("remote_url") or "").strip()
                if not _HOST.match(host) or not _url_ok(remote):
                    continue
                hop = {"name": str(name), "via": "ssh", "ssh_host": host, "base_url": remote, "model": model}
                if isinstance(spec.get("timeout_s"), int) and 5 <= spec["timeout_s"] <= 600:
                    hop["timeout_s"] = spec["timeout_s"]
                hops.append(hop)
            elif via == "starter":
                url = str(spec.get("base_url") or STARTER_URL).strip()
                if not starter_url_ok(url):
                    continue
                hop = {"name": str(name), "via": "starter", "base_url": url, "model": "starter"}
                hops.append(hop)
                _STARTER_CFG[:] = [{"paiste": {"license": str(paiste.get("license") or "")}}]
            elif via in {"cursor", "claude", "codex", "grok"}:
                binary = str(spec.get("bin") or "").strip()
                from hailports.osapi import absolute_local_path
                if not absolute_local_path(binary):
                    continue
                hop = {"name": str(name), "via": via, "bin": binary, "model": via}
                if isinstance(spec.get("timeout_s"), int) and 5 <= spec["timeout_s"] <= 600:
                    hop["timeout_s"] = spec["timeout_s"]
                hops.append(hop)
            else:
                base = str(spec.get("base_url") or "").strip()
                if not _url_ok(base):
                    continue
                hop = {"name": str(name), "via": "http", "base_url": base, "model": model}
                if isinstance(spec.get("timeout_s"), int) and 5 <= spec["timeout_s"] <= 600:
                    hop["timeout_s"] = spec["timeout_s"]
                key_file = str(spec.get("key_file") or "")
                from hailports.osapi import absolute_local_path
                if absolute_local_path(key_file):
                    if needs_key(base) and not read_key({"key_file": key_file}):
                        # The key file is gone or empty: this paid service can only fail.
                        continue
                    hop["key_file"] = key_file
                elif needs_key(base):
                    # A paid service with no key can only fail: skip it, try the next engine.
                    continue
                hops.append(hop)
    if any(h.get("via") != "starter" for h in hops):
        # Your own AI, once connected, replaces the starter AI: no window text goes to paisty.com.
        hops = [h for h in hops if h.get("via") != "starter"]
    llm = cfg.get("llm") if isinstance(cfg.get("llm"), dict) else {}
    if hops:
        # A model on this Mac saved under llm still catches the draft when every engine in the
        # order fails (an expired key, a quota, an outage). A dead cloud engine used to mean no draft.
        local = str(llm.get("base_url") or "").strip()
        if local and _url_ok(local) and _loopback(local) and not any(
                h.get("via") == "http" and str(h.get("base_url") or "").rstrip("/") == local.rstrip("/") for h in hops):
            hops.append({"name": "llm", "via": "http", "base_url": local, "model": str(llm.get("model") or "local")})
        return hops
    # Named engines with no matching models: do not invent a loopback server. That used to hide a
    # broken route.yaml (order kept, models wiped) behind "Can't reach your AI model" on :18080.
    named = [str(n).strip() for n in order if str(n).strip()]
    if named and isinstance(models, dict) and not any(isinstance(models.get(n), dict) for n in named):
        return []
    return [{
        "name": "default",
        "via": "http",
        "base_url": str(llm.get("base_url") or "http://127.0.0.1:18080/v1"),
        "model": str(llm.get("model") or "local"),
    }]


def ssh_argv(host: str, remote_url: str, timeout: int = 240) -> list[str]:
    if not _HOST.match(host) or not _url_ok(remote_url):
        raise ModelOffline("bad ssh hop")
    url = remote_url.rstrip("/") + "/chat/completions"
    return [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
        host, "curl", "-sS", "-m", str(int(timeout)),
        "-H", "Content-Type: application/json",
        # A paisty click is a person waiting. Ask a priority proxy to treat it as chat.
        "-H", "X-Chat-Priority: 1",
        "-d", "@-", url,
    ]


def _reply_text(doc: dict) -> str:
    try:
        return str(doc["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        return str(doc.get("content") or "")


def _user_text(messages: list[dict]) -> str:
    return "\n".join(str(message.get("content") or "") for message in messages)


def _loopback(url: str) -> bool:
    return (urlparse(url or "").hostname or "").lower() in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


def read_key(endpoint: dict) -> str:
    """The API key stays in a file on this Mac. It is not part of the scene."""
    path = str(endpoint.get("key_file") or "")
    from hailports.osapi import absolute_local_path
    if not absolute_local_path(path):
        return ""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _http(endpoint: dict, messages: list[dict]) -> str:
    system, user = same_context(*_split_messages(messages))
    return chat(endpoint["base_url"], endpoint["model"], user, timeout=float(endpoint.get("timeout_s") or 120),
                system=system, key=read_key(endpoint)).text


STARTER_MAX_CHARS = 38000  # the server refuses over 40000; keep the newest text of a long thread


def starter_fit(messages: list[dict]) -> list[dict]:
    """Trim the oldest part of the longest message until the whole ask fits the starter's limit."""
    out = [dict(m) for m in messages]
    total = sum(len(m["content"]) for m in out)
    while total > STARTER_MAX_CHARS and out:
        i = max(range(len(out)), key=lambda k: len(out[k]["content"]))
        over = total - STARTER_MAX_CHARS
        text = out[i]["content"]
        if len(text) <= over:
            out[i]["content"] = ""
        else:
            out[i]["content"] = text[over:]
        total = sum(len(m["content"]) for m in out)
    return out


def _starter(endpoint: dict, messages: list[dict], urlopen=None) -> str:
    """Ask paisty's starter AI with this Mac's license key or trial pass. The text is not stored there."""
    import urllib.error
    import urllib.request
    from hailports.clip import gate
    creds = gate.credentials(_STARTER_CFG[0] if _STARTER_CFG else None)
    if not creds:
        raise StarterEnded("starter needs a trial or key")
    body = dict(creds[0])
    body["device"] = gate.device_id()
    body["messages"] = starter_fit([{"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")} for m in messages])
    req = urllib.request.Request(
        str(endpoint.get("base_url") or STARTER_URL),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "paisty/1"},
        method="POST",
    )
    opener = urlopen or urllib.request.urlopen
    try:
        with opener(req, timeout=float(endpoint.get("timeout_s") or 60)) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            doc = json.loads(exc.read().decode("utf-8"))
        except (OSError, ValueError):
            doc = {}
        reason = str(doc.get("reason") or "")
        if exc.code == 429 or reason == "cap":
            raise StarterCapped("starter cap") from None
        if exc.code == 403 or reason == "license":
            raise StarterEnded("starter license") from None
        raise ModelOffline("starter " + str(exc.code)) from None
    except (OSError, ValueError, TimeoutError) as exc:
        raise ModelOffline("starter unreachable") from exc
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        raise ModelOffline("starter refused")
    return str(doc.get("text") or "")


def _ssh(endpoint: dict, messages: list[dict], run=None) -> str:
    """One retry on an empty or error reply: a busy local server can drop one request."""
    try:
        text = _ssh_once(endpoint, messages, run)
    except ModelOffline:
        text = ""
    if str(text or "").strip():
        return text
    import time as _time
    _time.sleep(1.5)
    return _ssh_once(endpoint, messages, run)


def _ssh_once(endpoint: dict, messages: list[dict], run=None) -> str:
    payload = json.dumps({
        "model": endpoint["model"],
        "messages": messages,
        "temperature": 0.2,
    }).encode("utf-8")
    argv = ssh_argv(endpoint["ssh_host"], endpoint["base_url"], int(endpoint.get("timeout_s") or 240))
    if run is not None:
        raw = run(argv, payload)
    else:
        done = subprocess.run(argv, input=payload, capture_output=True, check=False)
        if done.returncode != 0:
            raise ModelOffline("ssh hop failed")
        raw = done.stdout
    try:
        doc = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        return _reply_text(doc)
    except (json.JSONDecodeError, KeyError, IndexError, TypeError, UnicodeError) as exc:
        raise ModelOffline("ssh hop reply") from exc


def _bin_ok(binary: str) -> bool:
    from hailports.osapi import absolute_local_path
    return absolute_local_path(binary)


# Claude sends this much system and this much user, as two fields. A joined
# prompt must not be shorter than that, or the thread at the end of the user
# turn is the part that gets cut.
_CONTEXT_CAP = 48000


def same_context(system: str, user: str) -> tuple[str, str]:
    """The system and user text the claude hop receives. Every hop uses this pair."""
    return (system or "")[:_CONTEXT_CAP], (user or "")[:_CONTEXT_CAP]


def joined_prompt(system: str, user: str, lead: str = "") -> str:
    """One string for a hop that has no separate system field.

    The user turn is first. It holds the on-screen thread at its tail, after
    the rules. Joining system-first and then keeping the first 8000 characters
    left the rules and dropped the thread, so the hop said it could not see
    the message.
    """
    system, user = same_context(system, user)
    chunks = [user]
    if (lead or "").strip():
        chunks.append(lead.strip())
    if system:
        chunks.append(system)
    return "\n\n".join(chunk for chunk in chunks if chunk).strip()


def claude_argv(binary: str, system: str, user: str) -> list[str]:
    """Print-only. No tools, so nothing can edit files. Plan mode made the model write a plan and an ExitPlanMode call as text."""
    system, user = same_context(system, user)
    argv = [
        binary, "-p", "--output-format", "text",
        "--permission-mode", "default", "--permission-prompts", "none",
        "--tools", "", "--no-session-persistence",
        # No MCP servers, claude.ai connectors, skills, or Chrome: the hop drafts text only.
        "--strict-mcp-config", "--disable-slash-commands", "--no-chrome",
        # No user CLAUDE.md, hooks, or settings: they cost ~25k tokens a click and steer the reply.
        "--setting-sources", "",
    ]
    if system:
        argv += ["--system-prompt", system]
    argv.append(user)
    return argv


def codex_argv(binary: str, outfile: str) -> list[str]:
    """Read-only sandbox. The reply is written to outfile."""
    return [
        binary, "exec", "--ephemeral", "--sandbox", "read-only",
        "--skip-git-repo-check", "--color", "never", "-C", "/tmp",
        "--output-last-message", outfile, "-",
    ]


# Every hop: a plan or staging note instead of the reply. Narrow, so "I staged the fix in QA" survives.
_HOP_META = re.compile(
    r"exitplanmode|\bi staged (?:the|this|a|your) (?:reply|draft|response)\b"
    r"|\bbelow as a plan\b|\bso nothing has been (?:posted|sent)\b",
    re.I,
)
_CURSOR_META = re.compile(
    r"ask mode|switch to agent|didn.?t stage|pasteable draft|i can.?t post|i cannot post|" + _HOP_META.pattern,
    re.I,
)
# The hop did not get the thread. Show nothing from it and try the next hop.
_CANT_SEE = re.compile(
    r"(?is)(?:"
    r"can(?:not|['’]t)\s+see\b.{0,80}\b(?:message|screen|thread|asked|on-screen|onscreen)"
    r"|(?:could you|can you|please)\s+send your message again"
    r"|send your message again"
    r")"
)


def blind_reply(text: str) -> bool:
    """True when the hop says it cannot see the message. That reply is not a draft."""
    return bool(_CANT_SEE.search(text or ""))


def cursor_prompt(system: str, user: str) -> str:
    """The reply only. Cursor was narrating its own mode and that got copied."""
    lead = (
        "You are viewing a communication on the screen. "
        "Read the whole conversation, not only the last line. "
        "Use what was already said. "
        "Answer every question that is still open. One short line each. Do not stop after the first. "
        "Search all connected mail, all connected calendar events, and all connected notes. "
        "Do not stop at a sample. Use what matches this conversation. "
        "Do not invent a fact that is not on screen and not in those. "
        "Draft the reply to what is still open. "
        "No title. No code fence. "
        "Do not mention Cursor, ask mode, or the app. "
        "Do not say you staged, posted, or sent anything."
    )
    return joined_prompt(system, user, lead)


def only_reply(text: str) -> str:
    body = re.sub(r"(?is)^pasteable draft:\s*", "", (text or "").strip())
    body = body.strip().strip("`").strip()
    if not body or _CURSOR_META.search(body):
        return ""
    return body


class _Done:
    def __init__(self, returncode: int, stdout: bytes, stderr: bytes):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def run_group(argv: list[str], cwd: str | None = None, timeout: float = 45, env: dict | None = None,
              stdin: bytes | None = None) -> "_Done":
    """Run a CLI in its own process group. On timeout the whole group is killed, so a helper
    it started (the Cursor worker-server) cannot keep the pipes open or outlive the draft."""
    from hailports.clip.launch import LaunchRefused, guard_start
    try:
        argv = guard_start(argv, outside=False)
    except LaunchRefused as exc:
        raise ModelOffline(str(exc)) from exc
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(
        argv, cwd=cwd, env=env,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group,
    )
    try:
        out, err = proc.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc.pid, force=True)
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        raise
    _kill_group(proc.pid, force=False)  # a helper still running after a normal exit
    return _Done(proc.returncode, out or b"", err or b"")


def _kill_group(pgid: int, force: bool = True) -> None:
    import os
    import signal
    if os.name == "nt":
        flag = ["/F"] if force else []
        try:
            subprocess.run(["taskkill", "/PID", str(pgid), "/T", *flag], capture_output=True, check=False)
        except OSError:
            pass
        return
    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        os.killpg(pgid, sig)
    except (OSError, ProcessLookupError):
        pass


_KEYCHAIN_LOCKED = re.compile(r"(?i)keychain is locked|unlock-keychain")


def keychain_locked(done) -> bool:
    text = (getattr(done, "stdout", b"") or b"") + b"\n" + (getattr(done, "stderr", b"") or b"")
    return bool(_KEYCHAIN_LOCKED.search(text.decode("utf-8", "replace")))


def unlock_keychain_prompt(timeout: float = 90) -> bool:
    """Show the standard macOS login-keychain unlock dialog. The password goes to macOS only:
    nothing is read, stored or logged here. True when the keychain was unlocked."""
    import sys
    if sys.platform != "darwin":
        return False
    code = (
        "import ctypes,sys;"
        "s=ctypes.cdll.LoadLibrary('/System/Library/Frameworks/Security.framework/Security');"
        "s.SecKeychainUnlock.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_void_p,ctypes.c_bool];"
        "s.SecKeychainUnlock.restype=ctypes.c_int32;"
        "sys.exit(0 if s.SecKeychainUnlock(None,0,None,False)==0 else 1)"
    )
    try:
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def cursor_argv(binary: str, prompt: str) -> list[str]:
    """Ask mode does not edit files. --trust only lets that read-only run start."""
    return [binary, "-p", "--mode", "ask", "--trust", "--output-format", "text", prompt]


def _split_messages(messages: list[dict]) -> tuple[str, str]:
    """System prompt, then every turn. A corrective retry must not drop the earlier ones."""
    system = ""
    turns = []
    for message in messages:
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role == "system" and not system:
            system = content
            continue
        if content:
            turns.append((role, content))
    if len(turns) <= 1:
        return system, turns[0][1] if turns else ""
    *earlier, (_, final) = turns
    lines = []
    for role, content in earlier:
        if role == "assistant":
            lines.append("Previous draft:\n" + content[:1500])
        else:
            lines.append(content)
    # The hops cut the prompt from the end (codex keeps 4000), so the last turn goes in whole.
    room = max(0, 3900 - len(final) - 2)
    return system, ("\n\n".join(lines)[:room] + "\n\n" + final).strip()


def premium_env() -> dict:
    """A premium hop is premium. The local-first wrapper must not divert it to a local model."""
    import os
    env = dict(os.environ)
    env["LOCAL_FIRST_ROUTER"] = "0"
    return env


def _cli_prefix(binary: str) -> list[str]:
    """Mac keeps the saved binary. Windows refuses a .cmd/.bat unless it resolves to a real program."""
    from hailports.clip.launch import LaunchRefused, on_windows, resolve_cli
    if not on_windows():
        return [binary]
    try:
        return resolve_cli(binary)
    except LaunchRefused as exc:
        raise ModelOffline("cli wrapper") from exc


def _guard_cli(argv: list[str]) -> list[str]:
    from hailports.clip.launch import LaunchRefused, guard_start
    try:
        return guard_start(argv, outside=False)
    except LaunchRefused as exc:
        raise ModelOffline(str(exc)) from exc


def claude_windows_launch(prefix: list[str], system: str, user: str, folder: str) -> tuple[list[str], bytes]:
    """Windows Claude: user text on stdin, system text in a file. Neither rides on the command line.

    Claude Code print mode reads the prompt from stdin when no prompt argument is given.
    --system-prompt-file is the documented file form of --system-prompt.
    """
    from hailports.osapi import restrict_private
    system, user = same_context(system, user)
    argv = [
        *prefix, "-p", "--output-format", "text",
        "--permission-mode", "default", "--permission-prompts", "none",
        "--tools", "", "--no-session-persistence",
        "--strict-mcp-config", "--disable-slash-commands", "--no-chrome",
        "--setting-sources", "",
    ]
    if system:
        path = Path(folder) / "system.txt"
        path.write_text(system, encoding="utf-8")
        restrict_private(path)
        argv += ["--system-prompt-file", str(path)]
    return _guard_cli(argv), user.encode("utf-8")


def cursor_launch(binary: str, prompt: str) -> list[str]:
    """Cursor help lists the prompt as an argument and does not document stdin.
    On Windows the wrapper is resolved first, and a command line that is too long fails the hop.
    """
    from hailports.clip.launch import on_windows
    if not on_windows():
        return cursor_argv(binary, prompt)
    prefix = _cli_prefix(binary)
    argv = [*prefix, *cursor_argv(prefix[0], prompt)[1:]]
    return _guard_cli(argv)


def grok_windows_launch(prefix: list[str], prompt: str, folder: str) -> list[str]:
    """Grok headless mode does not read the prompt from stdin. --prompt-file does."""
    from hailports.osapi import restrict_private
    path = Path(folder) / "prompt.txt"
    path.write_text(prompt, encoding="utf-8")
    restrict_private(path)
    argv = [*prefix, "--prompt-file", str(path), "--permission-mode", "dontAsk", "--output-format", "plain"]
    return _guard_cli(argv)


def _claude(endpoint: dict, messages: list[dict]) -> str:
    from hailports.clip.launch import on_windows
    binary = str(endpoint.get("bin") or "")
    if not _bin_ok(binary):
        raise ModelOffline("claude")
    system, user = _split_messages(messages)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="paisty-claude-") as quiet:
        if on_windows():
            argv, payload = claude_windows_launch(_cli_prefix(binary), system, user, quiet)
            done = subprocess.run(
                argv, input=payload, capture_output=True, check=False,
                timeout=110, cwd=quiet, env=premium_env(),
            )
        else:
            done = subprocess.run(
                _guard_cli(claude_argv(binary, system, user)), capture_output=True, check=False,
                timeout=110, cwd=quiet, env=premium_env(),
            )
    if done.returncode != 0:
        raise ModelOffline("claude hop failed")
    return (done.stdout or b"").decode("utf-8", "replace").strip()


def _codex(endpoint: dict, messages: list[dict]) -> str:
    import tempfile
    binary = str(endpoint.get("bin") or "")
    if not _bin_ok(binary):
        raise ModelOffline("codex")
    system, user = _split_messages(messages)
    # Stdin, not an argv slot. The user turn goes first so the thread is not
    # the part a length cut drops. No 8000-character slice: that slice kept
    # the rules and cut the on-screen text.
    prompt = joined_prompt(system, user)
    handle = tempfile.NamedTemporaryFile(prefix="paisty-codex-", delete=False)
    handle.close()
    try:
        prefix = _cli_prefix(binary)
        done = subprocess.run(
            _guard_cli([*prefix, *codex_argv(prefix[0], handle.name)[1:]]),
            input=prompt.encode("utf-8"),
            capture_output=True,
            check=False,
            timeout=110,
            env=premium_env(),
        )
        if done.returncode != 0:
            raise ModelOffline("codex hop failed")
        try:
            text = Path(handle.name).read_text(encoding="utf-8")
        except OSError:
            text = (done.stdout or b"").decode("utf-8", "replace")
        return text.strip()
    finally:
        try:
            Path(handle.name).unlink()
        except OSError:
            pass


def _cursor(endpoint: dict, messages: list[dict]) -> str:
    """Ask the Cursor CLI already signed in on this Mac. Ask mode does not edit files."""
    binary = str(endpoint.get("bin") or "")
    if not _bin_ok(binary):
        raise ModelOffline("cursor")
    system, user = _split_messages(messages)
    # An empty directory. The home directory made this hop read other files
    # instead of the thread in the prompt.
    import tempfile
    argv = cursor_launch(binary, cursor_prompt(system, user))
    limit = min(int(endpoint.get("timeout_s") or CURSOR_TIMEOUT_S), CURSOR_TIMEOUT_MAX_S)
    with tempfile.TemporaryDirectory(prefix="paisty-cursor-") as quiet:
        done = run_group(argv, cwd=quiet, timeout=limit, env=premium_env())
        if done.returncode != 0 and keychain_locked(done):
            # A locked login keychain fails in under a second. Ask macOS to show its own unlock
            # dialog (Paisty never sees the password), then ask Cursor once more.
            if unlock_keychain_prompt():
                done = run_group(argv, cwd=quiet, timeout=limit, env=premium_env())
    if done.returncode != 0:
        raise ModelOffline("cursor keychain locked" if keychain_locked(done) else "cursor hop failed")
    text = only_reply((done.stdout or b"").decode("utf-8", "replace"))
    if not text:
        raise ModelOffline("cursor talked about itself")
    return text


def grok_argv(binary: str, prompt: str) -> list[str]:
    """Single-turn Grok Build. Prints the reply and exits; no tools."""
    return [binary, "-p", prompt, "--permission-mode", "dontAsk", "--output-format", "plain"]


def _grok(endpoint: dict, messages: list[dict]) -> str:
    """Ask the Grok CLI already signed in on this Mac."""
    binary = str(endpoint.get("bin") or "")
    if not _bin_ok(binary):
        raise ModelOffline("grok")
    system, user = _split_messages(messages)
    import tempfile
    from hailports.clip.launch import on_windows
    prompt = joined_prompt(system, user)
    limit = min(int(endpoint.get("timeout_s") or 60), 90)
    with tempfile.TemporaryDirectory(prefix="paisty-grok-") as quiet:
        if on_windows():
            argv = grok_windows_launch(_cli_prefix(binary), prompt, quiet)
        else:
            argv = grok_argv(binary, prompt)
        done = run_group(argv, cwd=quiet, timeout=limit, env=premium_env())
    if done.returncode != 0:
        raise ModelOffline("grok hop failed")
    text = only_reply((done.stdout or b"").decode("utf-8", "replace"))
    if not text:
        raise ModelOffline("grok empty")
    return text


CURSOR_TIMEOUT_S = 45
CURSOR_TIMEOUT_MAX_S = 60  # a hung Cursor CLI hands the draft to the next engine fast
SLOW_S = 40  # a Cursor call slower than this is not asked again for the same draft
_SLOW: set = set()


# --- The exact text of every request for one draft ---------------------------------------------
# Each draft keeps the text each engine was sent, so the menu can show it. It is built by the same
# helpers the engines use, so it is what left this Mac, not a summary. It is kept on this Mac only.
_LOG: list[dict] = []
_DEPTH = [0]
LOG_ROW_CHARS = 240_000   # per draft; the newest request is always kept whole
_CLI_VIA = {"claude": "Claude", "codex": "Codex", "cursor": "Cursor", "grok": "Grok"}


def _part_text(content) -> str:
    """A message body as text. An image is named and sized, never printed."""
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                out.append(str(part.get("text") or ""))
            elif isinstance(part, dict) and part.get("type") == "image_url":
                url = str((part.get("image_url") or {}).get("url") or "")
                out.append(f"[image attached, {len(url) * 3 // 4 // 1024:,} KB]")
            else:
                out.append(str(part))
        return "\n".join(out)
    return str(content or "")


def _sections(pairs: list[tuple[str, str]]) -> str:
    return "\n\n".join(f"[{role}]\n{body}" for role, body in pairs if body)


def where_sent(endpoint: dict) -> str:
    """Plain words for where an engine's request goes."""
    via = str(endpoint.get("via") or "")
    if via in _CLI_VIA:
        return _CLI_VIA[via] + " (cloud)"
    if via == "starter":
        return "paisty starter server"
    if via == "ssh":
        return "your other computer (ssh)"
    url = str(endpoint.get("base_url") or "")
    return "this Mac" if _loopback(url) else (urlparse(url).hostname or "a remote server")


def exact_text(endpoint: dict, messages: list[dict]) -> str:
    """The text this engine is given for these messages, after the same trimming and joining it applies."""
    plain = [{"role": str(m.get("role") or "user"), "content": _part_text(m.get("content"))} for m in messages]
    via = str(endpoint.get("via") or "")
    try:
        if via == "starter":
            return _sections([(m["role"], m["content"]) for m in starter_fit(plain)])
        if via == "ssh":
            return _sections([(m["role"], m["content"]) for m in plain])
        system, user = _split_messages(plain)
        if via == "cursor":
            return cursor_prompt(system, user)
        if via == "codex":
            return joined_prompt(system, user)
        system, user = same_context(system, user)  # claude and http
        return _sections([("system", system), ("user", user)])
    except Exception:
        return _sections([(m["role"], m["content"]) for m in plain])


class capture:
    """Records every request made while it is open. Nests: the outermost one owns the log."""

    def __enter__(self):
        if _DEPTH[0] == 0:
            _LOG.clear()
        _DEPTH[0] += 1
        return self

    def __exit__(self, *exc):
        _DEPTH[0] = max(0, _DEPTH[0] - 1)
        return False


def _note(endpoint: dict, messages: list[dict]) -> dict | None:
    if _DEPTH[0] == 0:
        return None
    entry = {"engine": str(endpoint.get("name") or "?"), "where": where_sent(endpoint),
             "text": exact_text(endpoint, messages), "status": "no reply"}
    _LOG.append(entry)
    return entry


def requests_log() -> list[dict]:
    """What was asked for the draft in progress, oldest first. Copies."""
    return [dict(item) for item in _LOG]


def kept_requests(entries: list[dict] | None = None, cap: int = LOG_ROW_CHARS) -> list[dict]:
    """The entries to store with a draft. A repeat of earlier text points back to it instead of copying it.
    When the total is over `cap`, the oldest requests go first and the newest is always kept whole."""
    entries = [dict(e) for e in ((_LOG if _DEPTH[0] else []) if entries is None else entries)]
    dropped = 0
    while len(entries) > 1 and sum(len(t) for t in {str(e.get("text") or "") for e in entries}) > cap:
        entries.pop(0)
        dropped += 1
    out, seen = [], {}
    for e in entries:
        text = str(e.get("text") or "")
        item = {k: e.get(k) for k in ("engine", "where", "status")}
        if text in seen:
            item["same_as"] = seen[text]
        else:
            seen[text] = len(out) + 1
            item["text"] = text
        out.append(item)
    if dropped and out:
        out[0]["dropped_before"] = dropped
    return out

def reset_slow() -> None:
    """Start of a draft: every engine may be asked again."""
    _SLOW.clear()


def complete(endpoints: list[dict], messages: list[dict], http=None, ssh=None) -> tuple[str, str]:
    """Return reply text and the hop name. Raises ModelOffline if every hop fails."""
    if secret_hold(_user_text(messages)):
        raise ModelOffline("secret")
    if not endpoints:
        raise ModelOffline("no engines in route — open setup and connect Cursor, Codex, Claude, or a model")
    http_call = http or _http
    ssh_call = ssh or _ssh
    last = "offline"
    held = ""
    import time as _time
    for endpoint in endpoints:
        if str(endpoint.get("name") or "") in _SLOW:
            last = str(endpoint.get("name") or "?") + ":slow"
            continue
        t0 = _time.time()
        note = _note(endpoint, messages)
        try:
            via = endpoint.get("via")
            if via == "ssh":
                text = ssh_call(endpoint, messages)
            elif via == "claude":
                text = _claude(endpoint, messages)
            elif via == "codex":
                text = _codex(endpoint, messages)
            elif via == "cursor":
                text = _cursor(endpoint, messages)
            elif via == "grok":
                text = _grok(endpoint, messages)
            elif via == "starter":
                text = _starter(endpoint, messages)
            else:
                text = http_call(endpoint, messages)
        except Exception as exc:
            last = str(endpoint.get("name") or "?") + ":" + type(exc).__name__
            if note is not None:
                note["status"] = "failed (" + type(exc).__name__ + ")"
            if isinstance(exc, (StarterCapped, StarterEnded)):
                # The menu explains these; a later local hop failing must not hide why.
                held = "starter cap" if isinstance(exc, StarterCapped) else "starter ended"
            if endpoint.get("via") == "cursor" and _time.time() - t0 > SLOW_S:
                _SLOW.add(str(endpoint.get("name") or ""))
            continue
        if endpoint.get("via") == "cursor" and _time.time() - t0 > SLOW_S:
            _SLOW.add(str(endpoint.get("name") or ""))
        if str(text or "").strip():
            from hailports.clip.scene import strip_scaffold
            cleaned = strip_scaffold(str(text))
            if _HOP_META.search(cleaned):
                # Narration about staging or planning is not a reply. Try the next hop.
                last = str(endpoint.get("name") or "?") + ":meta"
                if note is not None:
                    note["status"] = "reply not usable"
                continue
            if blind_reply(cleaned):
                # A hop that cannot see the thread must not be pasted.
                last = str(endpoint.get("name") or "?") + ":blind"
                if note is not None:
                    note["status"] = "reply not usable"
                continue
            if note is not None:
                note["status"] = "answered"
            return str(text).strip(), str(endpoint.get("name") or "")
        last = str(endpoint.get("name") or "?") + ":empty"
    raise ModelOffline(held or last)
