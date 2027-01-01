"""paisty local bridge: lets the paisty Chrome extension draft with the AI the Mac app already uses.

The extension has no way to run the claude, codex or cursor apps itself. This serves one
OpenAI-style route, POST /v1/chat/completions, on 127.0.0.1 only, and answers it with the same
engine order the Mac app uses (route.yaml). It drafts text. It never types, pastes or sends.

Who may call it:
- the paisty Chrome extension (Origin chrome-extension://<id>, pinned by STORE_ID or PAISTY_EXTENSION_IDS)
- a local program with no Origin header (it could run those apps itself anyway)
Web pages are refused: a browser always sends their http(s) Origin, and the Host check stops
DNS rebinding. Nothing listens on the network.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("PAISTY_BRIDGE_PORT") or 18764)
MAX_BODY = 200_000
_HOST_OK = re.compile(r"^(127\.0\.0\.1|localhost)(:\d+)?$", re.I)
# The published extension. Empty: no extension may call. PAISTY_EXTENSION_IDS replaces it for tests.
STORE_ID = "pcljelmknbphplgbnpiekglicoccghbd"
_EXT_ORIGIN = re.compile(r"^chrome-extension://([a-p]{32})$")


def allowed_ids() -> set[str]:
    raw = os.environ.get("PAISTY_EXTENSION_IDS", STORE_ID)
    return {part.strip() for part in raw.split(",") if part.strip()}


def origin_ok(origin: str | None, ids: set[str] | None = None) -> bool:
    if not origin:
        return True
    match = _EXT_ORIGIN.match(origin.strip())
    if not match:
        return False
    pinned = allowed_ids() if ids is None else ids
    return match.group(1) in pinned


def host_ok(host: str | None) -> bool:
    return bool(host) and bool(_HOST_OK.match(host.strip()))


def clean_messages(body: dict) -> list[dict]:
    out = []
    for item in body.get("messages") or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        content = item.get("content")
        if role in {"system", "user", "assistant"} and isinstance(content, str) and content.strip():
            out.append({"role": role, "content": content})
    return out


def load_route() -> dict:
    from hailports.config import load_file
    raw = os.environ.get("PAISTE_ROUTE") or str(Path.home() / ".config" / "paiste" / "route.yaml")
    try:
        route = load_file(Path(raw))
    except (OSError, ValueError, TypeError):
        return {}
    return route if isinstance(route, dict) else {}


def draft(messages: list[dict], route: dict | None = None, complete=None) -> tuple[str, str]:
    from hailports.clip.hops import complete as hops_complete, endpoints_from
    run = complete or hops_complete
    return run(endpoints_from(route if route is not None else load_route()), messages)


def answer(text: str, hop: str) -> dict:
    return {
        "object": "chat.completion",
        "model": "paisty-bridge:" + (hop or "?"),
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
    }


def permitted() -> bool:
    """The Mac app's own trial or key covers Chrome on the same Mac. No plan, no draft."""
    from hailports.clip.gate import allowed
    return bool(allowed(load_route()))


class Handler(BaseHTTPRequestHandler):
    server_version = "paisty-bridge"
    drafter = staticmethod(draft)
    permitted = staticmethod(permitted)

    def log_message(self, *_args) -> None:  # never log page text
        return

    def _send(self, code: int, doc: dict, origin: str | None = None) -> None:
        data = json.dumps(doc).encode()
        self.send_response(code)
        if origin and origin_ok(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _gate(self) -> str | None:
        origin = self.headers.get("Origin")
        if not host_ok(self.headers.get("Host")) or not origin_ok(origin):
            self._send(403, {"error": {"message": "paisty bridge: only the paisty extension on this computer may call it"}})
            return None
        return origin or ""

    def do_OPTIONS(self) -> None:
        origin = self._gate()
        if origin is None:
            return
        self._send(204 if origin else 200, {}, origin)

    def do_GET(self) -> None:
        origin = self._gate()
        if origin is None:
            return
        if self.path.rstrip("/") in {"/health", "/v1/models"}:
            self._send(200, {"ok": True, "object": "list", "data": [{"id": "paisty-bridge"}]}, origin)
            return
        self._send(404, {"error": {"message": "not found"}}, origin)

    def do_POST(self) -> None:
        origin = self._gate()
        if origin is None:
            return
        if self.path.rstrip("/") not in {"/v1/chat/completions", "/chat/completions"}:
            self._send(404, {"error": {"message": "not found"}}, origin)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._send(413, {"error": {"message": "request too large"}}, origin)
            return
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send(400, {"error": {"message": "bad json"}}, origin)
            return
        if not self.permitted():
            self._send(402, {"error": {"message": "Your paisty trial or plan is not active on this Mac. Open paisty to check it."}}, origin)
            return
        messages = clean_messages(body if isinstance(body, dict) else {})
        if not messages:
            self._send(400, {"error": {"message": "no messages"}}, origin)
            return
        try:
            text, hop = self.drafter(messages)
        except Exception as exc:  # ModelOffline and friends: tell the extension, keep running
            self._send(503, {"error": {"message": "paisty could not reach your AI: " + str(exc)[:200]}}, origin)
            return
        self._send(200, answer(text, hop), origin)


def app_running(pid: int) -> bool:
    from hailports.osapi import pid_alive
    return pid_alive(pid)


def stop_with_app(pid: int, every: float = 3.0) -> None:
    """The helper never outlives paisty, even when paisty crashed or quit before the pid file was written."""
    while app_running(pid):
        time.sleep(every)
    os._exit(0)


def serve(port: int = PORT) -> None:
    app = os.environ.get("PAISTY_APP_PID", "")
    if app.isdigit():
        threading.Thread(target=stop_with_app, args=(int(app),), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)  # fails here when a helper already runs
    pid = Path.home() / ".config" / "paiste" / "bridge.pid"     # the Mac app stops it by this
    pid.parent.mkdir(parents=True, exist_ok=True)
    pid.write_text(str(os.getpid()), encoding="utf-8")
    server.serve_forever()


if __name__ == "__main__":
    serve()
