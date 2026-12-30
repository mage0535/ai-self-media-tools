"""The shared-card monthly meter uses closed windows, never per-delivery work estimates."""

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
from content_platform.studio.delivery import CST, remember
from content_platform.studio.gpu_billing import gpu_month
from content_platform.studio.gpu_worker import metrics
from content_platform.studio.ledger import StudioLedger


class MonthlyComputeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "meter.jsonl"
        cfg = load_studio_config(workspace_dir=root, env={"STUDIO_GPU_BILLING_PATH": str(self.path)})
        self.ledger = StudioLedger(cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.board = Dashboard(cfg, self.ledger)
        self.month = datetime(2026, 1, 1, tzinfo=CST)
        self.now = self.month + timedelta(days=2)

    def log(self, key, start, end):
        event = {"window_id": key, "started_at": start, "stopped_at": end}
        with self.path.open("a") as out:
            out.write(json.dumps(event) + "\n")

    def work(self, job, when, count, state="verified", reason=""):
        remember(self.ledger, dict(job_id=job, platform="tiktok", status="manual_pack_ready",
                                  archive_status=state, title=job, created_at=when.isoformat(),
                                  **metrics(500, shots=count, reason=reason)))

    def month_data(self):
        with self.ledger._tx() as db:
            return gpu_month(db, self.path, now=self.now)

    def test_union_across_beijing_new_year_and_retired_shots(self):
        t = self.month.timestamp()
        self.log("prior", t-7200, t-3600)
        self.log("crossing", t-300, None)
        self.log("crossing", t-300, t+900)
        self.log("crossing", t-300, t+900)
        self.log("crossing", t-300, None)
        self.log("shared", t+600, t+1800)
        self.log("independent", t+2700, t+4500)
        self.work("past", self.month-timedelta(seconds=1), 7)
        self.work("new", self.month.astimezone(UTC), 3)
        self.work("new", self.month.astimezone(UTC), 3)
        self.work("retired", self.now, 4, "retired")
        self.work("unverified", self.now, 5, "pending")
        self.work("future", self.now+timedelta(seconds=1), 3)
        self.work("fallback", self.now, 0)
        self.assertEqual(self.month_data(), {
            "month": "2026-01", "billing_status": "ok", "uptime_s": 3600,
            "gpu_cost_cny": 2.37, "i2v_shots_count": 7,
        })

    def test_missing_pending_or_invalid_never_uses_per_item_cost(self):
        self.work("clip", self.now, 5)
        self.assertEqual(self.month_data()["billing_status"], "unavailable")
        self.assertIsNone(self.month_data()["gpu_cost_cny"])
        t = self.month.timestamp()
        self.log("first", t, None)
        self.assertEqual(self.month_data()["billing_status"], "pending")
        self.assertIsNone(self.month_data()["uptime_s"])
        self.log("other", t+120, t+240)
        self.assertEqual(self.month_data()["uptime_s"], 120)
        self.assertEqual(self.month_data()["billing_status"], "pending")
        self.log("first", t, t+60)
        self.assertEqual(self.month_data()["uptime_s"], 180)
        self.log("first", t, t+70)
        self.assertEqual(self.month_data()["billing_status"], "invalid")
        self.assertIsNone(self.month_data()["gpu_cost_cny"])
        for value in ("not a record", "[]", '{"window_id":"x","started_at":true,"stopped_at":5}'):
            self.path.write_text(value)
            self.assertEqual(self.month_data()["billing_status"], "invalid")
            self.assertIsNone(self.month_data()["uptime_s"])
            self.assertEqual(self.month_data()["i2v_shots_count"], 5)

    def test_live_projection_redacts_diagnostics_and_keeps_fixed_reasons(self):
        self.assertEqual(self.board.read("overview")["gpu_month"]["billing_status"], "unavailable")
        self.path.write_text("private-reference")
        reasons = ("disk_low", "gpu_batch_timeout_capped", "admission_busy", "admission_lost",
                   "gpu_cleanup_failed", "control_release")
        for reason in reasons:
            self.work(reason, self.now, 0, reason=reason)
        data = self.board.read("overview")["gpu_month"]
        self.assertEqual(data["billing_status"], "invalid")
        self.assertNotIn("private-reference", json.dumps(data))
        self.assertNotIn(str(self.path), json.dumps(data))
        rows = self.board.read("deliveries")["items"]
        self.assertEqual({item["gpu_fallback_reason"] for item in rows}, set(reasons))

    def test_month_card_in_offline_desktop_and_mobile_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        self.work("monthly", self.month, 4)
        t = self.month.timestamp()
        self.log("closed", t, t+3600)
        self.log("active", t+7200, None)
        for name, reason in (("timeout", "gpu_batch_timeout_capped"), ("unknown", "private diagnostic")):
            remember(self.ledger, dict(job_id=name, platform="tiktok", status="blocked", archive_status="blocked",
                                       title=name, created_at=self.month.isoformat(), render_backend=None,
                                       gpu_fallback_reason=reason, i2v_shots_count=9, vlm_motion_score=9,
                                       gpu_elapsed_s=800, gpu_cost_cny=.46))
        deliveries = self.board.read("deliveries")
        self.assertNotIn("private diagnostic", json.dumps(deliveries))
        refused = next(row for row in deliveries["items"] if row["job_id"] == "timeout")
        self.assertIsNone(refused["render_backend"])
        self.assertIsNone(refused["vlm_motion_score"])
        self.assertEqual(refused["i2v_shots_count"], 0)
        self.assertFalse(refused["is_current"])
        data = self.board.read("overview")
        data["gpu_month"] = self.month_data()
        errors = []

        def respond(route):
            if route.request.url == "https://studio.invalid/dashboard":
                return route.fulfill(content_type="text/html", body=page(True, "test"))
            if route.request.url == "https://studio.invalid/api/dashboard/overview":
                return route.fulfill(json=data)
            if route.request.url == "https://studio.invalid/api/dashboard/deliveries":
                return route.fulfill(json=deliveries)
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
            tab.route("**/*", respond)
            tab.goto("https://studio.invalid/dashboard")
            panel = tab.locator("#gpu-month")
            for width in (1350, 390):
                tab.set_viewport_size({"width": width, "height": 900})
                self.assertIn("本月 GPU 算力", panel.inner_text())
                self.assertIn("尚未确认关机", panel.inner_text())
                self.assertEqual(panel.locator("dd").all_text_contents(), ["01:00:00", "4 个", "¥2.37"])
                self.assertTrue(tab.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            self.path.write_text("private-reference")
            data["gpu_month"] = self.month_data()
            tab.reload()
            self.assertIn("费用待核对", panel.inner_text())
            self.assertNotIn("private-reference", panel.inner_text())
            self.assertEqual(panel.locator("dd").all_text_contents(), ["—", "4 个", "—"])
            tab.get_by_role("button", name="作品交付").click()
            tab.locator("#delivery-history").check()
            refusal = tab.locator("[data-job-id=timeout]")
            self.assertIn("动态视频已拦截 · 达到单批算力时长上限", refusal.inner_text())
            self.assertEqual(refusal.locator("[data-backend]").count(), 0)
            refusal.get_by_text("渲染与算力", exact=True).click()
            self.assertEqual(refusal.locator("[data-gpu=vlm_motion_score]").inner_text(), "—")
            self.assertEqual(refusal.locator("[data-gpu=gpu_elapsed_s]").inner_text(), "800 秒")
            self.assertTrue(tab.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            browser.close()
            self.assertFalse(errors)
