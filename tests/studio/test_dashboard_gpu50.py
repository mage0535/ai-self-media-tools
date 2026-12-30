"""Receipt-backed compute summaries, with no connection to a real worker or publisher."""

import json
import os
import shutil
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from content_platform.studio.config import load_studio_config
from content_platform.studio.dashboard import Dashboard
from content_platform.studio.dashboard_ui import page
from content_platform.studio.delivery import remember
from content_platform.studio.gpu_worker import metrics
from content_platform.studio.ledger import StudioLedger


REASONS = {
    "motion_rejected": "动态镜头未通过审片",
    "motion_unavailable": "动态镜头生成未完成",
    "t2i_unavailable": "GPU 生图不可用",
    "comfy_cancel_unconfirmed": "尚未确认推理任务已取消",
}


class ComputePanelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cfg = load_studio_config(workspace_dir=Path(directory.name), env={})
        self.ledger = StudioLedger(cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.board = Dashboard(cfg, self.ledger)
        self.now = datetime.now(UTC)

    def add(self, job, platform="tiktok", **changes):
        record = dict(job_id=job, platform=platform, title=job, created_at=self.now.isoformat(),
                      status="draft_saved" if platform == "wechat" else "manual_pack_ready", archive_status="verified")
        remember(self.ledger, {**record, **changes})

    def sample(self):
        self.add("legacy")
        self.add("action", **metrics(900, shots=5, score=8.8, images=6))
        self.add("article", platform="wechat", **metrics(180, images=5))
        self.add("backup", platform="douyin_ai", **metrics(reason="avatar_busy_or_unknown"))

    def test_no_legacy_inference_and_scoped_time_and_fee(self):
        self.assertIsNone(self.board.read("overview")["gpu_24h"])
        self.add("legacy")
        self.assertIsNone(self.board.read("overview")["gpu_24h"])
        self.sample()
        self.add("other", **metrics(180, shots=3, score=9.1))
        for job, change in (("late", dict(created_at=(self.now-timedelta(days=2)).isoformat())),
                            ("future", dict(created_at=(self.now+timedelta(hours=1)).isoformat())),
                            ("old", dict(archive_status="retired")), ("unverified", dict(archive_status="pending")),
                            ("invalid", dict(created_at="unknown"))):
            self.add(job, **metrics(400, shots=5, score=8.5), **change)
        summary = self.board.read("overview")["gpu_24h"]
        self.assertEqual(summary["backend_counts"], dict(digital_24g_wan22=2, digital_24g_t2i=1, v42_fallback=1))
        self.assertEqual(summary["vlm_motion_score"], 8.8)
        self.assertEqual(summary["i2v_shots_count"], 8)
        self.assertEqual(summary["gpu_images_count"], 11)
        self.assertEqual(summary["gpu_elapsed_s"], 1260)
        self.assertEqual(summary["gpu_cost_cny"], round(1260 * 2.37 / 3600, 5))
        works = {x["job_id"]: x for x in self.board.read("deliveries")["items"]}
        self.assertNotIn("render_backend", works["legacy"])
        self.assertIsNone(works["article"]["vlm_motion_score"])
        self.assertEqual(works["backup"]["gpu_fallback_reason"], "avatar_busy_or_unknown")
        self.assertEqual(works["action"]["render_backend"], "digital_24g_wan22")

    def test_fallback_codes_survive_verified_delivery_readback(self):
        for reason in REASONS:
            self.add(reason, **metrics(reason=reason))
        works = self.board.read("deliveries")["items"]
        self.assertEqual({x["job_id"]: x["gpu_fallback_reason"] for x in works}, {r: r for r in REASONS})

    def test_unknown_cost_and_private_worker_diagnostics_are_not_exposed(self):
        self.add("bad", render_backend="v42_fallback", gpu_fallback_reason="unexpected private detail",
                 gpu_elapsed_s=False, i2v_shots_count=-1, gpu_cost_cny="unexpected private detail",
                 debug="unexpected private detail")
        self.add("valid", **metrics(300, images=1))
        self.add("unknown", render_backend="unexpected private detail")
        stats = self.board.read("overview")["gpu_24h"]
        self.assertIsNone(stats["gpu_cost_cny"])
        self.assertIsNone(stats["gpu_elapsed_s"])
        self.assertIsNone(stats["i2v_shots_count"])
        self.assertNotIn("unexpected private detail", json.dumps(self.board.read("deliveries")))

    def test_delivery_details_and_mobile_summary_in_chromium(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        self.sample()
        for reason in REASONS:
            self.add(reason, platform="douyin_ai", **metrics(reason=reason))
        data = {"/api/dashboard/"+key: self.board.read(key) for key in ("overview", "deliveries")}
        errors = []

        def route_call(route):
            path = route.request.url.removeprefix("https://studio.invalid")
            if route.request.method == "GET":
                if path == "/dashboard":
                    return route.fulfill(content_type="text/html", body=page(True, "test"))
                if path in data:
                    return route.fulfill(json=data[path])
            errors.append("unexpected request")
            route.abort()

        with sync_playwright() as engine:
            exe = os.environ.get("STUDIO_TEST_BROWSER") or shutil.which("chromium") or engine.chromium.executable_path
            if not Path(exe).is_file():
                self.skipTest("requires Chromium")
            browser = engine.chromium.launch(executable_path=exe, headless=True)
            tab = browser.new_page(offline=True)
            tab.set_default_timeout(5000)
            tab.on("pageerror", lambda error: errors.append(type(error).__name__))
            tab.route("**/*", route_call)
            tab.goto("https://studio.invalid/dashboard")
            for width in (1350, 390):
                tab.set_viewport_size({"width": width, "height": 900})
                tab.get_by_role("button", name="总览与健康").click()
                panel = tab.locator("#gpu-overview")
                self.assertIn("Wan 2.2 动态 · 1", panel.inner_text())
                self.assertIn("不含空闲关机等待", panel.inner_text())
                self.assertEqual(panel.locator("[data-gpu=gpu_cost_cny]").inner_text(), "¥0.711")
                self.assertTrue(tab.evaluate("document.documentElement.scrollWidth<=innerWidth"))
                tab.get_by_role("button", name="作品交付").click()
                cards = tab.locator("#delivery-list")
                cards.wait_for()
                self.assertEqual(cards.locator("[data-job-id=legacy] [data-backend]").count(), 0)
                for job, label in (("backup", "数字人正在使用或状态未知"), ("action", "8.8 / 10"),
                                   ("article", "GPU 生图"), *REASONS.items()):
                    work = cards.locator(f"[data-job-id={job}]")
                    work.get_by_text("渲染与算力", exact=True).click()
                    self.assertIn(label, work.inner_text())
                    self.assertIn("实际费用以云账单为准", work.inner_text())
                    if job != "action":
                        self.assertEqual(work.locator("[data-gpu=vlm_motion_score]").inner_text(), "—")
                tab.locator("button[data-platform=tiktok]").click()
                self.assertEqual(cards.locator("[data-backend]").count(), 1)
                self.assertTrue(tab.evaluate("document.documentElement.scrollWidth<=innerWidth"))
                tab.locator("button[data-platform=tiktok]").click()
            browser.close()
            self.assertFalse(errors)
