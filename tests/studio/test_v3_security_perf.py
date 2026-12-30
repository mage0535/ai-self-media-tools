"""Unit tests for Studio v4.0 security guards, concurrency, caching, UPSERT dedup, and single-pass QC."""

from __future__ import annotations

from socket import INADDR_LOOPBACK
from ipaddress import IPv4Address
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from content_platform.studio import __version__
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.garden import export_garden_article
from content_platform.studio.ledger import StudioLedger, collect_cookie_warnings
from content_platform.studio.mcp_server import SERVER_INFO
from content_platform.studio.podcast import build_podcast_overview
from content_platform.studio.publishers import push_platform_draft
from content_platform.studio.runtime import assert_in_workspace, assert_public_http_url
from content_platform.studio.sources import clear_trend_cache, fetch_public_trends
from content_platform.studio.sync import sync_to_onedrive
from content_platform.studio.templates import smart_xhs_title
from content_platform.video_qc_prescreen import prescreen_video


class StudioV3SecurityAndPerfTests(unittest.TestCase):
    def test_version_and_ssrf_and_workspace_guards(self) -> None:
        self.assertEqual(__version__, "5.3.1")
        self.assertEqual(SERVER_INFO["version"], "5.3.1")

        for bad in (
            f"http://{IPv4Address(INADDR_LOOPBACK)}:8080/admin",
            f"http://{IPv4Address(bytes([169, 254, 169, 254]))}/latest/meta-data/",
            f"http://{IPv4Address(bytes([10, 1, 2, 3]))}/secret",
            *(f"http://worker.{tld}/status" for tld in ("local", "internal", "arpa", "localhost")),
            "file:///etc/passwd",
        ):
            with self.assertRaises((PolicyViolationError, ValueError)):
                assert_public_http_url(bad)

        self.assertTrue(assert_public_http_url("http://localhost:18862/health", allow_loopback=True).startswith("http://localhost"))
        self.assertTrue(assert_public_http_url("https://modelcontextprotocol.io/docs").startswith("https://"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws", kmm_notes_dir=root / "kmm")
            outside = root / "outside_bundle"
            outside.mkdir()
            (outside / "bundle.json").write_text('{"topic":"escape"}', encoding="utf-8")
            with self.assertRaises(PolicyViolationError):
                assert_in_workspace(outside, cfg)
            with self.assertRaises(PolicyViolationError):
                push_platform_draft("juejin", outside, cfg, dry_run=True)
            with self.assertRaises(PolicyViolationError):
                export_garden_article(cfg, outside)
            with self.assertRaises(PolicyViolationError):
                build_podcast_overview(cfg, outside, use_edge_tts=False)

    def test_cookie_health_blocks_shell_exec_and_reads_status_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status_file = root / "status.json"
            status_file.write_text('{"juejin": {"days_left": 2.5}, "zhihu": {"days_left": 18}}', encoding="utf-8")

            bad_cfg = load_studio_config(workspace_dir=root / "ws1", env={"STUDIO_COOKIE_HEALTH_CMD": "python3 -c 'import os'"})
            res_bad = collect_cookie_warnings(bad_cfg)
            self.assertFalse(res_bad["checked"])
            self.assertIn("disabled", res_bad["note"])

            cfg_file = load_studio_config(workspace_dir=root / "ws2", env={"STUDIO_COOKIE_STATUS_FILE": str(status_file)})
            with mock.patch("subprocess.run", side_effect=AssertionError("subprocess should not run")):
                res_ok = collect_cookie_warnings(cfg_file)
            self.assertTrue(res_ok["checked"])
            self.assertEqual(len(res_ok["warnings"]), 1)
            self.assertEqual(res_ok["warnings"][0]["platform"], "juejin")

            cfg_cat = load_studio_config(workspace_dir=root / "ws3", env={"STUDIO_COOKIE_HEALTH_CMD": f"cat {status_file}"})
            with mock.patch("subprocess.run", side_effect=AssertionError("cat should read without subprocess")):
                res_cat = collect_cookie_warnings(cfg_cat)
            self.assertTrue(res_cat["checked"])
            self.assertEqual(len(res_cat["warnings"]), 1)

    def test_ledger_upsert_dedup_and_concurrent_persistent_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = StudioLedger(Path(tmp) / "studio.db", persistent=True)
            try:
                ledger.record_metrics(platform="juejin", title="MCP Gateway", views=10, likes=1, saves=2)
                ledger.record_metrics(platform="juejin", title="MCP Gateway", views=42, likes=5, saves=9)
                rows = ledger.list_metrics(platform="juejin", limit=10)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["views"], 42)
                self.assertEqual(rows[0]["saves"], 9)

                def _write(i: int) -> None:
                    ledger.record_metrics(platform="zhihu", title=f"Topic {i % 4}", views=i + 1, likes=1, saves=1)

                with ThreadPoolExecutor(max_workers=8) as ex:
                    list(ex.map(_write, range(16)))
                self.assertEqual(len(ledger.list_metrics(platform="zhihu", limit=20)), 4)
            finally:
                ledger.close()

    def test_sync_onedrive_verifies_complete_file_subset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws", env={"STUDIO_RCLONE_REMOTE": "onedrive:Obsidian/自媒体工坊"})
            pack = cfg.xhs_handoff_dir / "pack1"
            pack.mkdir(parents=True)
            (pack / "a.png").write_bytes(b"a")
            (pack / "b.png").write_bytes(b"b")

            def _fake_partial(cmd, **_kw):
                if "lsjson" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout='[{"Path": "a.png", "Size": 1}]', stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch("shutil.which", return_value="/usr/bin/rclone"), mock.patch("subprocess.run", side_effect=_fake_partial):
                res = sync_to_onedrive(pack, "03-小红书手工包/pack1", cfg)
            self.assertFalse(res["synced"])
            self.assertEqual(res["missing_files"], ["b.png"])

            def _fake_complete(cmd, **_kw):
                if "lsjson" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout='[{"Path": "a.png", "Size": 1}, {"Path": "b.png", "Size": 1}]', stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch("shutil.which", return_value="/usr/bin/rclone"), mock.patch("subprocess.run", side_effect=_fake_complete):
                res2 = sync_to_onedrive(pack, "03-小红书手工包/pack1", cfg)
            self.assertTrue(res2["synced"])
            self.assertEqual(res2["missing_files"], [])

    def test_smart_xhs_title_strict_budget_and_trend_ttl_cache(self) -> None:
        t = smart_xhs_title("Claude Code Desktop Enterprise Security Governance", suffix="｜避坑指南💡", max_len=20)
        self.assertLessEqual(len(t), 20)
        self.assertTrue(t.endswith("｜避坑指南💡"))

        clear_trend_cache()
        fake_xml = b"<rss><channel><item><title>AI Agent Tooling</title><link>https://example.com/a</link></item></channel></rss>"
        with mock.patch("content_platform.studio.sources.http_fetch", return_value=fake_xml) as m_fetch:
            r1 = fetch_public_trends(sources=(), rss_urls=("https://example.com/feed.xml",))
            r2 = fetch_public_trends(sources=(), rss_urls=("https://example.com/feed.xml",))
        self.assertFalse(r1["cache_hit"])
        self.assertTrue(r2["cache_hit"])
        self.assertEqual(m_fetch.call_count, 1)

    def test_single_pass_qc_and_proxy_timeout(self) -> None:
        proxy_text = (Path(__file__).resolve().parents[2] / "scripts" / "media_studio_mcp_proxy.py").read_text(encoding="utf-8")
        self.assertIn('"300"', proxy_text)

        class _FakeFrame:
            def __init__(self, base: float) -> None:
                self._base = base

            def mean(self) -> float:
                return self._base

            def std(self) -> float:
                return 20.0

        seq = [_FakeFrame(30.0), _FakeFrame(35.0), _FakeFrame(95.0), _FakeFrame(100.0)]
        idx_holder = {"i": 0}

        class _FakeCap:
            def isOpened(self) -> bool:
                return True

            def get(self, _prop: int) -> float:
                return 2.0 if _prop == 5 else 4.0

            def grab(self) -> bool:
                return idx_holder["i"] < len(seq)

            def retrieve(self):
                val = seq[idx_holder["i"]]
                idx_holder["i"] += 1
                return True, val

            def release(self) -> None:
                pass

        fake_cv2 = SimpleNamespace(
            CAP_PROP_FPS=5,
            CAP_PROP_FRAME_COUNT=7,
            INTER_AREA=3,
            COLOR_BGR2GRAY=6,
            VideoCapture=lambda _p: _FakeCap(),
            resize=lambda f, _sz, interpolation=None: f,
            cvtColor=lambda f, _c: f,
            absdiff=lambda a, b: _FakeFrame(abs(a.mean() - b.mean())),
        )
        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / "clip.mp4"
            vid.write_bytes(b"fake")
            with mock.patch.dict("sys.modules", {"cv2": fake_cv2, "rapidocr_onnxruntime": None}):
                qc = prescreen_video(vid, max_ocr_frames=0, sample_fps=2.0)
        self.assertTrue(qc["available"])
        self.assertEqual(qc["engine"], "opencv-singlepass+rapidocr")
        self.assertEqual(qc["shots_adaptive"], 2)
        self.assertEqual(qc["frozen_ratio"], 0.0)


if __name__ == "__main__":
    unittest.main()
