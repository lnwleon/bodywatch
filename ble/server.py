"""Local HTTP server for the desktop app: static UI + JSON API.

Binds 127.0.0.1 only. The UI never talks BLE; it asks this process, which owns
the single watch connection.
"""

import asyncio
import json
import mimetypes
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import payload

HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "web"

# Seconds to wait after a failed cycle before trying the watch again.
RETRY_AFTER_FAILURE = 45


class State:
    def __init__(self, interval: int = 300) -> None:
        self.interval = interval
        self.cycle_lock = threading.Lock()
        self.lock = threading.Lock()
        self.syncing = False
        self.last_sync: str | None = None
        self.last_error: str | None = None
        self.cycles = 0
        self.started = datetime.now().isoformat(timespec="seconds")
        self.stop = threading.Event()

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "syncing": self.syncing,
                "last_sync": self.last_sync,
                "last_error": self.last_error,
                "cycles": self.cycles,
                "interval": self.interval,
                "started": self.started,
            }


def run_cycle(state: State, *, blocking: bool = False) -> bool:
    """Run one BLE collection cycle. Returns False if one is already running."""
    if not state.cycle_lock.acquire(blocking=blocking):
        return False
    try:
        with state.lock:
            state.syncing = True
            state.last_error = None
        import log_watch

        info = asyncio.run(log_watch.collect_once())
        with state.lock:
            state.last_sync = datetime.now().astimezone().isoformat(timespec="seconds")
            state.cycles += 1
            state.last_error = None
        print(f"cycle ok: run {info['run_id']} steps {info['steps']} battery {info['battery']}%")
        return True
    except Exception as exc:  # noqa: BLE001
        message = str(exc) or exc.__class__.__name__
        with state.lock:
            state.last_error = message
        print(f"cycle failed: {message}")
        if not isinstance(exc, RuntimeError):
            traceback.print_exc()
        return False
    finally:
        with state.lock:
            state.syncing = False
        state.cycle_lock.release()


def collector_loop(state: State, first: bool = True) -> None:
    if first:
        run_cycle(state, blocking=True)
    while not state.stop.is_set():
        # A missed scan usually means the watch was briefly busy (still connected to
        # the phone, or asleep). Retry soon instead of leaving the app empty for 5 min.
        failed = state.snapshot().get("last_error") is not None
        if state.stop.wait(RETRY_AFTER_FAILURE if failed else state.interval):
            return
        run_cycle(state, blocking=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "BodyWatch/1.0"

    def log_message(self, fmt: str, *args) -> None:  # quieter console
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        state: State = self.server.state  # type: ignore[attr-defined]

        if path == "/api/data":
            data = payload.build_payload()
            data["state"] = state.snapshot()
            self._json(data)
            return

        if path == "/api/health":
            self._json({"ok": True, "state": state.snapshot()})
            return

        if path == "/":
            path = "/app.html"

        target = (WEB / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB.resolve())) or not target.is_file():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send(200, target.read_bytes(), ctype)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        state: State = self.server.state  # type: ignore[attr-defined]

        if path == "/api/config":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                changes = json.loads(raw.decode("utf-8") or "{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._json({"ok": False, "error": "invalid JSON"}, 400)
                return
            if not isinstance(changes, dict):
                self._json({"ok": False, "error": "expected an object"}, 400)
                return
            import health

            self._json({"ok": True, "config": health.update_config(changes)})
            return

        if path != "/api/refresh":
            self._json({"ok": False, "error": "unknown endpoint"}, 404)
            return

        if not state.cycle_lock.acquire(blocking=False):
            self._json({"ok": False, "error": "already syncing"}, 409)
            return
        state.cycle_lock.release()

        def work() -> None:
            run_cycle(state, blocking=True)

        threading.Thread(target=work, daemon=True).start()
        self._json({"ok": True, "started": True}, 202)


def make_server(state: State, port: int = 0) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.state = state  # type: ignore[attr-defined]
    httpd.daemon_threads = True
    return httpd
