"""Unit tests for SQLite ledger, cookie <7d warnings, Health Digest, HTTP/MCP server, proxy, and CLI demo."""

from __future__ import annotations

import secrets
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from content_platform.studio.cli import run_demo
from content_platform.studio.config import load_studio_config
from content_platform.studio.http_service import make_studio_http_server
from content_platform.studio.ledger import StudioLedger, build_health_digest, parse_cookie_health
from content_platform.studio.mcp_server import process_rpc_request


class LedgerAndMCPTests(unittest.TestCase):
    def test_cookie_health_parser_and_magic_digest(self) -> None:
        raw = json.dumps({"zhihu": {"days_left": 120.5}, "juejin": {"days_left": 4.2}, "kuaishou": {"days_left": 6.9}})
        warns = parse_cookie_health(raw)
        self.assertEqual({w["platform"] for w in warns}, {"juejin", "kuaishou"})

        wrapped = json.dumps({"platforms": {"zhihu": {"auth_expiry_days": 177.1, "logged_in": True}, "kuaishou": {"auth_expiry_days": 6.1, "logged_in": True}}})
        self.assertEqual(parse_cookie_health(wrapped), [{"platform": "kuaishou", "days_left": 6.1}])

        text_raw = "zhihu: 177.1d ok\nkuaishou: 5.5d expiring\n"
        self.assertEqual(parse_cookie_health(text_raw), [{"platform": "kuaishou", "days_left": 5.5}])

        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_studio_config(workspace_dir=Path(tmp) / "ws")
            ledger = StudioLedger(cfg.db_path)
            jid = ledger.record_job(topic="测试主题", pillar="opensource_automation", status="composed")
            ledger.record_delivery(job_id=jid, platform="juejin", mode="draft-packet", status="draft_saved")
            ledger.record_delivery(job_id=jid, platform="xiaohongshu", mode="manual-handoff", status="manual_pack_ready")
            metric = ledger.record_metrics(platform="juejin", title="测试主题", job_id=jid, views=512, likes=24, saves=19)
            self.assertEqual(metric["views"], 512)
            self.assertEqual(len(ledger.list_metrics(platform="juejin")), 1)

            digest = build_health_digest(cfg, ledger=ledger, cookie_warnings_override=warns)
            self.assertEqual(digest["drafts_created"]["total"], 1)
            self.assertEqual(digest["xhs_packs_ready"]["count"], 1)
            self.assertEqual(len(digest["cookie_warnings_lt_7d"]), 2)
            self.assertIn("自媒体工坊运行简报", digest["markdown"])

    def test_mcp_rpc_and_http_service_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tok_file = root / "token"
            access = secrets.token_urlsafe(24)
            tok_file.write_text(access, encoding="utf-8")
            cfg = load_studio_config(
                workspace_dir=root / "ws",
                env={
                    "STUDIO_WORKSPACE": str(root / "ws"),
                    "STUDIO_HTTP_HOST": "localhost",
                    "STUDIO_HTTP_PORT": "0",
                    "STUDIO_AUTH_TOKEN_FILE": str(tok_file),
                },
            )

            init_resp = process_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, config=cfg)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "ai-self-media-studio")

            tools_resp = process_rpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, config=cfg)
            names = {t["name"] for t in tools_resp["result"]["tools"]}
            self.assertIn("studio_generate_bundle", names)
            self.assertIn("studio_health_digest", names)

            server = make_studio_http_server(cfg)
            port = server.server_address[1]
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                # Unauthorized request must fail 401
                with self.assertRaises(urllib.error.HTTPError) as unauth:
                    urllib.request.urlopen(f"http://localhost:{port}/health", timeout=5)
                self.assertEqual(unauth.exception.code, 401)
                unauth.exception.close()

                # Authenticated /health
                req = urllib.request.Request(
                    f"http://localhost:{port}/health",
                    headers={"Authorization": f"Bearer {access}"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertEqual(health["xiaohongshu_mode"], "manual-handoff")

                # Authenticated /mcp tool call via proxy subprocess!
                repo_root = Path(__file__).resolve().parents[2]
                proxy = repo_root / "scripts" / "media_studio_mcp_proxy.py"
                proc = subprocess.run(
                    [sys.executable, "-u", str(proxy)],
                    input=json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "studio_health_digest", "arguments": {}}}) + "\n",
                    capture_output=True,
                    text=True,
                    timeout=15,
                    env={
                        "STUDIO_SERVICE_URL": f"http://localhost:{port}",
                        "STUDIO_AUTH_TOKEN_FILE": str(tok_file),
                    },
                    check=True,
                )
                rpc_out = json.loads(proc.stdout.strip().splitlines()[-1])
                self.assertFalse(rpc_out["result"]["isError"])
                self.assertIn("drafts_created", rpc_out["result"]["structuredContent"])
            finally:
                server.shutdown()
                server.server_close()

    def test_offline_demo_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_demo(Path(tmp) / "demo_out", render_video=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["gate_passed"])
            self.assertEqual(res["deliveries"]["xiaohongshu"]["mode"], "manual-handoff")
            self.assertTrue(Path(res["video"]["captions_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
