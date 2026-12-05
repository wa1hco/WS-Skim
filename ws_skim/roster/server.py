# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.


"""Local stdlib HTTP + SSE server for the roster page."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from ws_skim.roster.model import RosterSession
import logging

log = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent / "static"
DEFAULT_PORTS = (8788, 8791, 8792, 8793, 8794, 8795, 8796, 8797, 8798, 8799)
_CLIENT_GONE = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError)

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


class RosterServer:
    """Serve the roster on 127.0.0.1 and push live state over ``/events``."""

    def __init__(self, session: RosterSession, *, host: str = "127.0.0.1",
                 port: int | None = None, choose_log=None, work=None, work_state=None,
                 live_modes=None):
        self.session = session
        self.host = host
        self.choose_log = choose_log  # callable, may be a Qt signal emit
        self.work = work              # click-to-work: callable(body) -> {"ok", "message"}
        self.work_state = work_state  # callable() -> dict shown above the roster
        self.live_modes = live_modes  # callable() -> modes ticked in the Mode menu
        self._httpd: _QuietHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._clients = 0
        self._clients_lock = threading.Lock()
        self.port = self._bind(port)

    @property
    def client_count(self) -> int:
        """Roster pages connected to ``/events`` right now.

        A roster window left open from before an upgrade or restart reconnects
        on its own, so WS Skim checks this before opening another window.
        """
        with self._clients_lock:
            return self._clients

    def _client_delta(self, d: int) -> None:
        with self._clients_lock:
            self._clients = max(0, self._clients + d)

    def _bind(self, port: int | None) -> int:
        tried = []
        if port == 0:
            tried = [0]
        else:
            if port:
                tried.append(int(port))
            tried.extend(p for p in DEFAULT_PORTS if p not in tried)
        for p in tried:
            try:
                httpd = _QuietHTTPServer((self.host, p), self._handler())
                httpd.roster_server = self
                self._httpd = httpd
                return int(httpd.server_port)
            except OSError:
                continue
        # Last resort: ephemeral port.
        httpd = _QuietHTTPServer((self.host, 0), self._handler())
        httpd.roster_server = self
        self._httpd = httpd
        return int(httpd.server_port)

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    def start(self) -> str:
        if self._thread is not None and self._thread.is_alive():
            return self.url
        if self._httpd is None:
            raise RuntimeError("roster server has no socket")
        t = threading.Thread(target=self._httpd.serve_forever, name="ws-skim-roster", daemon=True)
        t.start()
        self._thread = t
        return self.url

    def stop(self) -> None:
        httpd = self._httpd
        thread = self._thread
        if httpd is not None:
            # shutdown() waits for serve_forever() to finish, so it would block
            # forever if the server was bound but never started.
            if thread is not None and thread.is_alive():
                try:
                    httpd.shutdown()
                except Exception:
                    log.debug('%s: ignored error', 'stop', exc_info=True)
            try:
                httpd.server_close()
            except Exception:
                log.debug('%s: ignored error', 'stop', exc_info=True)
        self._httpd = None
        self._thread = None

    def snapshot(self) -> dict:
        with self._lock:
            snap = self.session.snapshot()
        if self.work_state is not None:
            try:
                snap["work"] = self.work_state()
            except Exception as exc:
                snap["work"] = {"text": "", "warning": "", "error": str(exc)}
        if self.live_modes is not None:
            try:
                snap["live_modes"] = list(self.live_modes() or ())
            except Exception:
                pass
        return snap

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):  # noqa: A003
                return

            def _send(self, code: int, body: bytes, content_type: str,
                      extra: list[tuple[str, str]] | None = None) -> None:
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    for k, v in extra or []:
                        self.send_header(k, v)
                    self.end_headers()
                    if body:
                        self.wfile.write(body)
                except _CLIENT_GONE:
                    return

            def _json(self, obj, code: int = 200) -> None:
                body = json.dumps(obj, default=_json_default).encode("utf-8")
                self._send(code, body, "application/json; charset=utf-8")

            def _read_json(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                if not raw:
                    return {}
                try:
                    data = json.loads(raw.decode("utf-8"))
                except ValueError:
                    return {}
                return data if isinstance(data, dict) else {}

            def do_GET(self):  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path or "/"
                if path == "/events":
                    self._events()
                    return
                if path == "/api/state":
                    self._json(server.snapshot())
                    return
                if path in {"/", "/roster", "/index.html"}:
                    path = "/roster.html"
                rel = path.lstrip("/")
                dest = (STATIC / rel).resolve()
                try:
                    dest.relative_to(STATIC.resolve())
                except ValueError:
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                if not dest.is_file():
                    self._send(404, b"not found", "text/plain; charset=utf-8")
                    return
                data = dest.read_bytes()
                ctype = _MIME.get(dest.suffix.lower(), "application/octet-stream")
                self._send(200, data, ctype)

            def do_POST(self):  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path or "/"
                body = self._read_json()
                if path == "/api/log":
                    action = str(body.get("action") or "").strip().lower()
                    if action == "choose":
                        cb = server.choose_log
                        if cb is None:
                            self._json({"ok": False, "error": "no file dialog"}, 400)
                            return
                        try:
                            cb()
                        except Exception as exc:
                            self._json({"ok": False, "error": str(exc)}, 500)
                            return
                        self._json({"ok": True, "log": server.session.log.public()})
                        return
                    raw = body.get("path") or body.get("log")
                    if not raw:
                        self._json({"ok": False, "error": "path required"}, 400)
                        return
                    ok = server.session.set_log(str(raw), title=body.get("title"))
                    self._json({"ok": ok, "log": server.session.log.public()})
                    return
                if path == "/api/work":
                    call = str(body.get("call") or "").strip().upper() or "?"
                    if server.work is None:
                        log.warning("Roster POST /api/work %s: click-to-work is not available", call)
                        self._json({"ok": False, "message": "Click-to-work is not available."}, 400)
                        return
                    try:
                        res = server.work(body)
                    except Exception:
                        log.exception("Roster POST /api/work %s failed", call)
                        self._json({"ok": False,
                                    "message": "WS Skim hit an unexpected problem with that "
                                               "double-click. The details are in WS Skim's log."}, 500)
                        return
                    if not isinstance(res, dict):
                        res = {"ok": bool(res)}
                    log.info("Roster POST /api/work %s -> %s: %s", call,
                             "ok" if res.get("ok") else "refused", res.get("message") or "")
                    self._json(res)
                    return
                if path == "/api/checklist":
                    items = body.get("items") or body
                    try:
                        server.session.set_checklist(items)
                    except Exception as exc:
                        self._json({"ok": False, "error": str(exc)}, 400)
                        return
                    self._json({"ok": True, "checklist": server.session.rules.public()})
                    return
                self._send(404, b"not found", "text/plain; charset=utf-8")

            def _events(self) -> None:
                server._client_delta(+1)
                # This connection is never reused after the stream ends, so the
                # client sees it close and reconnects (a keep-alive connection
                # that merely stopped sending left the page waiting for ever).
                self.close_connection = True
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    bad = 0
                    while True:
                        try:
                            payload = json.dumps(server.snapshot(), default=_json_default)
                            bad = 0
                        except Exception:
                            # One bad frame (for example the table changing while
                            # it is read) is skipped; a stream that keeps failing
                            # is closed so the page reconnects.
                            bad += 1
                            log.exception("Roster /events could not build a frame (%d in a row)", bad)
                            if bad >= 5:
                                raise
                            time.sleep(1.0)
                            continue
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(1.0)
                except _CLIENT_GONE:
                    return
                except Exception:
                    log.exception("Roster /events stream broke; closing it so the page reconnects")
                    return
                finally:
                    server._client_delta(-1)

        return Handler


class _QuietHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 16

    def handle_error(self, request, client_address):
        # Client gone mid-request is normal (refresh, close).
        return


def _json_default(obj):
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, set):
        return list(obj)
    raise TypeError(f"not json serializable: {type(obj)!r}")
