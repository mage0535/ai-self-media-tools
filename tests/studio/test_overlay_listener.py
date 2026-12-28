import http.client
import ipaddress
import os
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from content_platform.studio.config import load_studio_config
from content_platform.studio.http_service import _extra_host, make_studio_http_server


class OverlayListenerTests(unittest.TestCase):
    def test_explicit_addresses_only(self):
        first = 100 << 24 | 64 << 16
        last = first + (1 << 22) - 1
        for address in [first, last, 127 << 24 | 1]:
            literal = str(ipaddress.ip_address(address))
            self.assertEqual(_extra_host(literal), literal)
        self.assertEqual(_extra_host("::1"), "::1")
        for address in [first - 1, last + 1, 0, 8 << 24 | 8, 10 << 24 | 1, 0xffffffff]:
            with self.assertRaises(ValueError):
                _extra_host(str(ipaddress.ip_address(address)))
        for text in ["::", "localhost", "::1%any", "invalid", "::ffff:6440:1"]:
            with self.assertRaises(ValueError):
                _extra_host(text)

    def test_auth_origin_session_and_shared_ledger(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"STUDIO_AUTH_TOKEN": ""}):
            root = Path(tmp)
            extra = str(ipaddress.ip_address((127 << 24) + 2))
            cfg = load_studio_config(workspace_dir=root / "work", kmm_notes_dir=root / "kb",
                env={"STUDIO_HTTP_PORT": "0", "STUDIO_EXTRA_BIND_HOST": extra,
                     "STUDIO_AUTH_TOKEN_FILE": str(root / "access")})
            with self.assertRaises(ValueError):
                make_studio_http_server(cfg)
            access = secrets.token_urlsafe()
            (root / "access").write_text(access)
            app = make_studio_http_server(cfg)
            worker = threading.Thread(target=app.serve_forever, args=(.02,), daemon=True)
            worker.start()
            port = app.server_port

            def request(host, path, status, headers=None, post=False):
                conn = http.client.HTTPConnection(host, port, timeout=5)
                try:
                    conn.request("POST" if post else "GET", path, b"{}" if post else None, headers or {})
                    r = conn.getresponse()
                    r.read()
                    self.assertEqual(r.status, status, path)
                    return r.getheader("Set-Cookie", "").split(";")[0]
                finally:
                    conn.close()

            try:
                for _ in range(60):
                    if app.overlay:
                        break
                    time.sleep(.02)
                self.assertIsNotNone(app.overlay)
                self.assertIs(app.studio_ledger, app.overlay.studio_ledger)
                local = app.server_address[0]
                auth = {"Authorization": "Bearer " + access}
                for addr in (local, extra):
                    for path in ("/health", "/mcp", "/dashboard", "/api/dashboard/overview"):
                        request(addr, path, 401, post=path == "/mcp")
                    request(addr, "/health", 200, auth)
                for host in (local, extra):
                    conn = http.client.HTTPConnection(host, port, timeout=5)
                    try:
                        conn.putrequest("POST", "/mcp")
                        conn.putheader("Content-Length", "32768")
                        conn.endheaders()
                        conn.send(b" " * 32768)
                        denied = conn.getresponse()
                        self.assertEqual(denied.status, 401)
                        self.assertEqual(denied.getheader("Connection"), "close")
                        self.assertIn(b"unauthorized", denied.read())
                    finally:
                        conn.close()
                login = "/api/dashboard/login"
                origin = f"http://{extra}:{port}"
                request(extra, login, 403, {**auth, "Host": "other.invalid", "Origin": "http://other.invalid"}, True)
                request(extra, login, 403, {**auth, "Origin": f"http://{local}:{port}"}, True)
                cookie = request(extra, login, 200, {**auth, "Origin": origin}, True)
                self.assertTrue(bool(cookie))
                session = {"Cookie": cookie, "X-Studio-Request": "dashboard"}
                request(local, "/dashboard", 200, session)
                request(local, "/mcp", 401, session, True)
                request(extra, "/api/dashboard/logout", 200, {**session, "Origin": origin}, True)
                request(local, "/dashboard", 401, session)
            finally:
                app.shutdown()
                worker.join(3)
                app.server_close()
            self.assertIsNone(app.overlay)
