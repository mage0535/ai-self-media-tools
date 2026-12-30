"""Loopback and optional private-overlay Studio MCP service and authenticated operations console."""

from __future__ import annotations

import errno
import hmac
import logging
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from . import jobs
from .config import StudioConfig, assert_not_in_kmm_dir, load_studio_config
from .dashboard import Dashboard
from .dashboard_ui import page
from .ledger import StudioLedger
from .mcp_server import SERVER_INFO, TOOLS, call_tool, process_rpc_request
from .media import shutdown_browser_worker

MAX_BODY_BYTES = 2 * 1024 * 1024
_API = "/api/dashboard/"
_SESSION_NAME = "studio_session"
_SESSION_TTL = 8 * 60 * 60


def _load_expected_token(config: StudioConfig) -> str:
    env_tok = os.environ.get("STUDIO_AUTH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if config.auth_token_file and config.auth_token_file.is_file():
        return config.auth_token_file.read_text(encoding="utf-8").strip()
    return ""


def _is_authorized(headers: Any, expected: str) -> bool:
    auth = str(headers.get("Authorization") or "").strip()
    return bool(expected and auth.lower().startswith("bearer ") and
                hmac.compare_digest(auth[7:].strip().encode(), expected.encode()))


def _bind_host(host: str) -> str:
    address = ipaddress.ip_address(socket.gethostbyname(host) if host == "localhost" else host)
    if not address.is_loopback:
        raise ValueError("Studio requires a loopback bind address")
    return str(address)


def _extra_host(value: str) -> str:
    """Permit only loopback and the RFC 6598 shared address block."""
    if "%" in value:
        raise ValueError("scoped address not permitted")
    address = ipaddress.ip_address(value)
    if not (address.is_loopback or address in ipaddress.IPv4Network(((100 << 24) | (64 << 16), 10))):
        raise ValueError("additional Studio listener requires loopback or RFC 6598")
    return str(address)


class _Sessions:
    """Opaque session identifiers scoped to this server, never accepted on MCP routes."""

    def __init__(self) -> None:
        self.sessions: dict[str, float] = {}
        self.lock = threading.Lock()

    def create(self) -> str:
        now = time.monotonic()
        with self.lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            if len(self.sessions) >= 128:
                self.sessions.pop(next(iter(self.sessions)))
            key = secrets.token_urlsafe(32)
            self.sessions[key] = now + _SESSION_TTL
            return key

    def valid(self, key: str) -> bool:
        with self.lock:
            return self.sessions.get(key, 0) > time.monotonic()

    def discard(self, key: str) -> None:
        with self.lock:
            self.sessions.pop(key, None)


def make_studio_http_server(config: StudioConfig | None = None) -> ThreadingHTTPServer:
    cfg = config or load_studio_config()
    host = _bind_host(cfg.http_host)
    extra = _extra_host(cfg.extra_bind_host) if cfg.extra_bind_host else None
    expected_token = _load_expected_token(cfg)
    if extra and not expected_token:
        raise ValueError("additional listener requires authentication")
    req_sem = threading.Semaphore(cfg.max_concurrent)
    sessions = _Sessions()
    ledger = StudioLedger(assert_not_in_kmm_dir(cfg.db_path, cfg), persistent=True)
    dashboard = Dashboard(cfg, ledger)

    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, status: int, mime: str, raw: bytes, *, cookie: str = "", nonce: str = "") -> None:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            if nonce:
                self.send_header("Content-Security-Policy",
                                 f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                                 "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
                                 "base-uri 'none'; form-action 'none'")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            if status >= 400:
                self.close_connection = True
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
            if status >= 400 and self.command == "POST":
                # A rejected POST may still have a body in flight. Send the complete
                # response before closing, without parsing or waiting for that body.
                self.wfile.flush()
                try:
                    self.connection.shutdown(socket.SHUT_WR)
                    self.connection.settimeout(.1)
                    self.connection.recv(65536)
                except OSError:
                    pass

        def _json(self, status: int, payload: dict[str, Any], *, cookie: str = "") -> None:
            raw = json.dumps(payload, ensure_ascii=False, default=str, allow_nan=False).encode()
            self._send(status, "application/json; charset=utf-8", raw, cookie=cookie)

        def _error(self, code: int, message: str) -> None:
            self._json(code, {"ok": False, "error": message})

        def _read_json(self) -> dict[str, Any]:
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get("Transfer-Encoding") or len(lengths) > 1:
                raise ValueError("unexpected encoding")
            length = int(lengths[0]) if lengths else 0
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("invalid body size")
            raw = self.rfile.read(length) if length else b"{}"
            parsed = json.loads(raw.decode())
            if not isinstance(parsed, dict):
                raise TypeError("object expected")
            return parsed

        def _key(self) -> str:
            try:
                item = SimpleCookie(self.headers.get("Cookie", "")).get(_SESSION_NAME)
                return item.value if item else ""
            except CookieError:
                return ""

        def _allowed(self, dashboard_route: bool) -> bool:
            if "Authorization" in self.headers:
                return _is_authorized(self.headers, expected_token)
            return dashboard_route and sessions.valid(self._key())

        def _safe_write(self) -> bool:
            address, port = self.server.server_address[:2]
            host_header = self.headers.get("Host", "")
            valid = {f"[{address}]:{port}" if ":" in address else f"{address}:{port}"}
            if ipaddress.ip_address(address).is_loopback:
                valid.add(f"localhost:{port}")
            if len(self.headers.get_all("Host", [])) != 1 or host_header not in valid:
                return False
            origins = self.headers.get_all("Origin", [])
            if origins and origins != [f"http://{host_header}"]:
                return False
            if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                return False
            return "Authorization" in self.headers or self.headers.get("X-Studio-Request") == "dashboard"

        def _dashboard(self, path: str, post: bool) -> None:
            if not post and path.startswith("thumbnail/"):
                _, jid, platform = path.split("/")
                mime, data = dashboard.thumbnail(jid, platform)
                self._send(200, mime, data)
                return
            if post:
                data = self._read_json()
                if path in {"login", "logout"}:
                    sessions.discard(self._key())
                    login = path == "login"
                    key = sessions.create() if login else ""
                    cookie = (f"{_SESSION_NAME}={key}; Path=/; HttpOnly; SameSite=Strict; "
                              f"Max-Age={_SESSION_TTL if login else 0}")
                    self._json(200, {"ok": True}, cookie=cookie)
                    return
                result = dashboard.write(path, data)
            else:
                result = dashboard.read(path)
            self._json(202 if post and path == "jobs" else 200, jobs.public_result(result))

        def _dispatch(self, post: bool) -> None:
            path = urlsplit(self.path).path
            is_page = path.rstrip("/") == "/dashboard"
            is_api = path.startswith(_API)
            login = path == _API + "login"
            authorized = self._allowed((is_api and not login) or is_page)
            if is_page and not post:
                nonce = secrets.token_urlsafe(18)
                self._send(200 if authorized else 401, "text/html; charset=utf-8",
                           page(authorized, nonce).encode(), nonce=nonce)
                return
            if not authorized:
                self._error(401, "unauthorized")
                return
            if post and not self._safe_write():
                self._error(403, "same-origin request required")
                return
            if is_api:
                self._dashboard(path[len(_API):], post)
                return
            if not post and path in {"/", "/health"}:
                self._json(200, {"ok": True, "status": "ok", "service": SERVER_INFO["name"],
                                 "version": SERVER_INFO["version"], "transport": "http",
                                 "draft_only": cfg.draft_only, "xiaohongshu_mode": cfg.xiaohongshu_publish_mode,
                                 "tools": sorted(TOOLS)})
                return
            if post and path in {"/", "/mcp", "/rpc"}:
                body = self._read_json()
                resp = process_rpc_request(body, config=cfg, ledger=ledger)
                if resp and "result" in resp:
                    dashboard.note_client(self.headers.get("X-Studio-Client", ""))
                self._json(200, resp if resp is not None else {"jsonrpc": "2.0", "result": {}})
                return
            if post and path.startswith("/v1/tools/"):
                tool_name = path[len("/v1/tools/"):].strip("/")
                res = call_tool(tool_name, self._read_json(), config=cfg, ledger=ledger)
                dashboard.note_client(self.headers.get("X-Studio-Client", ""))
                self._json(200, {"ok": True, "tool": tool_name, "result": res})
                return
            self._error(404, "not found")

        def _handle(self, post: bool) -> None:
            if not req_sem.acquire(blocking=False):
                self._error(503, "server busy")
                return
            try:
                self._dispatch(post)
            except KeyError:
                self._error(404, "not found")
            except PermissionError:
                self._error(403, "forbidden")
            except FileExistsError:
                self._error(409, "version changed")
            except (ValueError, TypeError, OverflowError):
                self._error(400, "invalid request")
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception:  # noqa: BLE001 - never expose a traceback or credential in responses
                self._error(500, "operation failed")
            finally:
                req_sem.release()

        def do_GET(self) -> None:
            self._handle(False)

        def do_POST(self) -> None:
            self._handle(True)

    class _StudioHTTPServer(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        overlay = None

        def _listen_extra(self):
            # A VPN interface may appear after system startup. The local
            # transport stays usable during join, reconnect and bind retries.
            class Overlay(ThreadingHTTPServer):
                address_family = socket.AF_INET6 if ":" in extra else socket.AF_INET

            while not self.stopped.is_set():
                try:
                    with Overlay((extra, self.server_address[1]), StudioHandler) as listener:
                        listener.studio_ledger = ledger
                        listener.timeout = .25
                        self.overlay = listener
                        while not self.stopped.is_set():
                            listener.handle_request()
                except OSError as exc:
                    reason = "address not ready" if exc.errno == errno.EADDRNOTAVAIL else "bind failed"
                    logging.getLogger(__name__).warning("Studio secondary listener %s, retrying", reason)
                    self.stopped.wait(15)
                finally:
                    self.overlay = None

        def serve_forever(self, poll_interval=.5):
            worker = None
            if extra and extra != host:
                self.stopped = threading.Event()
                worker = threading.Thread(target=self._listen_extra, name="studio-overlay", daemon=True)
                worker.start()
            try:
                super().serve_forever(poll_interval)
            finally:
                if worker:
                    self.stopped.set()
                    worker.join()

        def server_close(self) -> None:
            try:
                super().server_close()
                jobs.drain()
            finally:
                ledger.close()

    server = _StudioHTTPServer((host, cfg.http_port), StudioHandler)
    server.studio_ledger = ledger  # type: ignore[attr-defined]
    return server


def main() -> int:
    cfg = load_studio_config()
    cfg.ensure_workspace()
    from pathlib import Path
    from .progress import watch_stops

    server = make_studio_http_server(cfg)
    meter = os.getenv("STUDIO_GPU_BILLING_PATH")
    done = threading.Event()
    if meter and cfg.gpu_mode == "auto":
        threading.Thread(target=watch_stops, args=(cfg.db_path, Path(meter), done, cfg.gpu_admission_lock),
                         daemon=True, name="studio-power-observer").start()
    print(json.dumps({"ok": True, "service": SERVER_INFO["name"], "version": SERVER_INFO["version"],
                      "port": server.server_address[1]}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        server.server_close()
        shutdown_browser_worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
