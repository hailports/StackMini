#!/usr/bin/env python3
"""Small fake engine for setup tests. Not a real model server."""
import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

pid_file = os.environ.get("FAKE_ENGINE_PID") or ""
if pid_file:
    Path(pid_file).write_text(str(os.getpid()), encoding="utf-8")

parser = argparse.ArgumentParser()
parser.add_argument("-m", required=True)
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, required=True)
args, _unknown = parser.parse_known_args()
model = Path(args.m).read_bytes()
print("api_key=sk-fakeengine-secret-value", file=sys.stderr, flush=True)
if b"CRASH" in model:
    raise SystemExit(2)
if b"DELAY" in model:
    time.sleep(11)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        body = json.dumps({
            "choices": [{"message": {"content": "ready"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return


ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
