"""Pure-stdlib authenticated localhost HTTP/MCP service for Studio v3.0."""

from __future__ import annotations

import hmac
import json
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from .config import StudioConfig, load_studio_config
from .ledger import StudioLedger
from .mcp_server import SERVER_INFO, TOOLS, call_tool, process_rpc_request
from .media import shutdown_browser_worker

MAX_BODY_BYTES = 2 * 1024 * 1024


def _load_expected_token(config: StudioConfig) -> str:
    env_tok = os.environ.get("STUDIO_AUTH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if config.auth_token_file and config.auth_token_file.is_file():
        return config.auth_token_file.read_text(encoding="utf-8").strip()
    return ""


def _is_authorized(headers: Any, expected: str) -> bool:
    if not expected:
        return True
    auth = str(headers.get("Authorization") or "").strip()
    if not auth.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(auth[7:].strip().encode("utf-8"), expected.encode("utf-8"))


def make_studio_http_server(config: StudioConfig | None = None) -> ThreadingHTTPServer:
    """Create the localhost HTTP + /mcp server reusing one persistent SQLite ledger."""
    cfg = config or load_studio_config()
    expected_token = _load_expected_token(cfg)
    req_sem = threading.Semaphore(cfg.max_concurrent)
    ledger = StudioLedger(cfg.db_path, persistent=True)

    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _write_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("request body length invalid or too large")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON object expected")
            return parsed

        def _require_auth(self) -> bool:
            if _is_authorized(self.headers, expected_token):
                return True
            self._write_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "unauthorized"})
            return False

        def do_GET(self) -> None:
            if not self._require_auth():
                return
            if urlparse(self.path).path in ("/", "/health"):
                self._write_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "status": "ok",
                        "service": SERVER_INFO["name"],
                        "version": SERVER_INFO["version"],
                        "transport": "http",
                        "draft_only": cfg.draft_only,
                        "xiaohongshu_mode": cfg.xiaohongshu_publish_mode,
                        "tools": sorted(TOOLS),
                    },
                )
                return
            self._write_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._require_auth():
                return
            if not req_sem.acquire(blocking=False):
                self._write_json(HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "error": "server busy"})
                return
            try:
                path = urlparse(self.path).path
                try:
                    body = self._read_json()
                except Exception as exc:
                    self._write_json(HTTPStatus.BAD_REQUEST, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
                    return

                if path in ("/", "/mcp", "/rpc"):
                    resp = process_rpc_request(body, config=cfg, ledger=ledger)
                    self._write_json(HTTPStatus.OK, resp if resp is not None else {"jsonrpc": "2.0", "result": {}})
                    return

                if path.startswith("/v1/tools/"):
                    tool_name = path[len("/v1/tools/") :].strip("/")
                    try:
                        res = call_tool(tool_name, body, config=cfg, ledger=ledger)
                        self._write_json(HTTPStatus.OK, {"ok": True, "tool": tool_name, "result": res})
                    except KeyError as exc:
                        self._write_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
                    except PermissionError as exc:
                        self._write_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": str(exc)})
                    except Exception as exc:
                        self._write_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return

                self._write_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
            finally:
                req_sem.release()

    class _StudioHTTPServer(ThreadingHTTPServer):
        def server_close(self) -> None:
            try:
                super().server_close()
            finally:
                ledger.close()

    server = _StudioHTTPServer((cfg.http_host, cfg.http_port), StudioHandler)
    server.studio_ledger = ledger  # type: ignore[attr-defined]
    return server


def main() -> int:
    cfg = load_studio_config()
    cfg.ensure_workspace()
    server = make_studio_http_server(cfg)
    print(json.dumps({"ok": True, "service": SERVER_INFO["name"], "version": SERVER_INFO["version"], "host": server.server_address[0], "port": server.server_address[1]}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        getattr(server, "studio_ledger", None) and server.studio_ledger.close()  # type: ignore[attr-defined]
        shutdown_browser_worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
