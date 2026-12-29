"""Offline Chromium checks for the delivery panel with a synthetic, cross-year ledger."""
import os
import shutil
import unittest
from pathlib import Path

from content_platform.studio.dashboard_ui import page


def _work(job, day, platform="zhihu", *, published=False, archive="verified", **metrics):
    return {
        "job_id": job, "platform": platform, "title": "作品 " + job, "status": "draft_saved",
        "created_day": day, "created_at": day + "T00:00:00+08:00" if day else "",
        "has_cover": job == "today", "archive_status": archive, "published": published,
        "is_current": archive == "verified", "history_reason": "" if archive == "verified" else "历史记录",
        "metrics": {k: metrics.get(k) for k in ("views", "likes", "saves", "completion_rate", "score")},
    }


class DeliveryPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("requires Playwright")
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        binary = os.environ.get("STUDIO_TEST_BROWSER") or shutil.which("chromium") or engine.chromium.executable_path
        if not Path(binary).is_file():
            raise unittest.SkipTest("requires Chromium")
        cls.browser = engine.chromium.launch(executable_path=binary, headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        # Browser date and time zone must not determine which Beijing day is "today".
        self.items = [
            _work("today", "2026-01-02", published=True, views=0, likes=0, completion_rate=0, score=0),
            _work("yesterday", "2026-01-01", views=1505, likes=7, saves=3, completion_rate=60, score=82.5),
            _work("day7", "2025-12-27"),
            _work("day8", "2025-12-26", "juejin", views=999),
            _work("day30", "2025-12-04", "shipinhao"),
            _work("day31", "2025-12-03", "wechat"),
            _work("retired", "2026-01-02", archive="retired"),
            _work("legacy", "", "wechat", archive="unverified"),
        ]
        self.items[0]["created_at"] = "2026-01-01T16:00:00Z"
        # An archive can have passed verification before it was moved off disk.
        self.items[-1]["archive_status"] = "verified"
        self.errors = []
        tab = self.tab = self.browser.new_page(timezone_id="America/Los_Angeles", offline=True)
        self.addCleanup(tab.close)
        tab.set_default_timeout(5000)
        tab.on("pageerror", lambda exc: self.errors.append(type(exc).__name__))
        tab.route("**/*", self._route)
        tab.goto("https://studio.invalid/dashboard")
        tab.get_by_role("button", name="作品交付").click()
        tab.locator("#delivery-list").wait_for()

    def _route(self, route):
        request = route.request
        path = request.url.removeprefix("https://studio.invalid")
        if request.method == "GET":
            if path == "/dashboard":
                return route.fulfill(content_type="text/html", body=page(True, "test"))
            if path == "/api/dashboard/overview":
                return route.fulfill(json={"wechat": {}, "clients": [], "cookie_check": {"items": []}, "finops": []})
            if path == "/api/dashboard/deliveries":
                return route.fulfill(json={"items": self.items, "today": "2026-01-02"})
            if path == "/api/dashboard/thumbnail/today/zhihu":
                body = '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"/>'
                return route.fulfill(content_type="image/svg+xml", body=body)
            if path == "/api/dashboard/thumbnail/replaced/zhihu":
                return route.fulfill(content_type="image/svg+xml", body="invalid")
        self.errors.append("unexpected request: " + path)
        route.abort()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def assert_cards(self, *jobs):
        cards = self.tab.locator("#delivery-list [data-job-id]")
        self.assertCountEqual(cards.evaluate_all("els => els.map(x => x.dataset.jobId)"), jobs)

    def select_range(self, value):
        button = self.tab.locator(f'button[data-range="{value}"]')
        button.click()
        self.assertEqual(button.get_attribute("aria-pressed"), "true")

    def test_audit_reports_same_job_retries_and_topic_fallback_without_raw_values(self):
        from content_platform.studio.dashboard import _dashboard_job
        cases = [
            ("comfy", "read_retry", "comfy_history_timeout", "原任务进度查询超时"),
            ("comfy", "read_retry", "comfy_history_transport", "原任务进度查询中断"),
            ("comfy", "read_retry", "comfy_view_timeout", "原文件下载超时"),
            ("comfy", "read_retry", "comfy_view_transport", "原文件下载中断"),
            ("gpu", "blocked", "unknown_gpu_owner", "无法确认显卡占用方"),
            ("gpu", "blocked", "comfy_render_failed", "推理任务执行失败"),
            ("gpu", "blocked", "unsupported_comfy_version", "推理服务版本不兼容"),
            ("gpu", "blocked", "comfy_prompt_rejected", "推理请求被拒绝"),
            ("topic_fallback", "planned", "duplicate_delivery", "该主题已交付"),
            ("topic_fallback", "planned", "duplicate_draft", "已有相似草稿"),
            ("topic_fallback", "planned", "zhihu_evidence_required", "知乎缺少可信来源"),
            ("topic_fallback", "retry", "content_gate_failed", "内容审核未通过"),
            ("topic_fallback", "retry", "storyboard_rejected", "分镜未通过"),
        ]
        events = [dict(stage=stage, state=state, seq=i, attempt=2, error=error,
                       topic="未公开原题", prompt_id="private_ref", message="private_diagnostic")
                  for i, (stage, state, error, _) in enumerate(cases, 1)]
        job = _dashboard_job(dict(job_id="a"*32, action="all", status="running", progress=dict(events=events)))
        self.assertEqual(job["progress"]["events"], [
            {k: e[k] for k in ("stage", "state", "seq", "attempt", "error")} for e in events])
        tab = self.tab
        tab.route("**/api/dashboard/jobs", lambda r: r.fulfill(json={"items": [job]}))
        tab.route("**/api/dashboard/audit", lambda r: r.fulfill(json={"items": []}))
        tab.get_by_role("button", name="任务与审计").click()
        rows = tab.locator("#workflow-jobs tbody tr")
        rows.first.wait_for()
        text = tab.locator("#workflow-jobs").inner_text()
        self.assertEqual(rows.count(), len(cases))
        self.assertIn("已安排换题", text)
        self.assertIn("重读原结果", text)
        for _, _, error, caption in cases:
            self.assertIn(caption, text)
            self.assertNotIn(error, text)

    def test_audit_refresh_is_read_only_keeps_expansion_and_stops_on_exit(self):
        tab = self.tab
        tab.clock.install()
        tab.clock.pause_at(int(tab.evaluate("Date.now()")) + 1000)
        events = [
            dict(stage="topic_fallback", platform="zhihu", state="retry", attempt=2, seq=1),
            dict(stage="gpu", state="wake_requested", at="2026-01-01T17:02:03Z", seq=2),
            dict(stage="keyframe", state="passed", platform="douyin_pet", shot=1, scene=3,
                 completed=2, total=6, keyframe_redraws_used=2, redraws_used=0, seq=3),
        ]
        running = dict(job_id="a"*32, action="all", status="running", progress=dict(events=events))
        items = [dict(job_id="b"*32, action="today", status="succeeded"), running]
        calls = []
        def jobs_route(route):
            calls.append(route.request.method)
            if len(calls) == 2:
                return route.fulfill(status=503)
            return route.fulfill(json={"items": items})
        tab.route("**/api/dashboard/jobs", jobs_route)
        tab.route("**/api/dashboard/audit", lambda r: r.fulfill(json={"items": []}))
        tab.get_by_role("button", name="任务与审计").click()
        current = tab.locator("#workflow-jobs details").first
        current.locator("tbody").wait_for()
        self.assertIn("首帧通过 2/6", current.inner_text())
        self.assertIn("本镜重绘 2", current.inner_text())
        self.assertNotIn("动态池", current.inner_text())
        self.assertIn("选题替换", current.inner_text())
        self.assertIn("已请求唤醒", current.inner_text())
        self.assertIn("01:02:03", current.inner_text())
        self.assertEqual(tab.locator("#workflow-jobs details[open]").count(), 1)
        tab.clock.fast_forward(4999)
        self.assertEqual(calls, ["GET"])
        tab.clock.fast_forward(1)
        tab.get_by_text("暂未更新", exact=False).wait_for()
        current.locator("summary").click()
        running["status"] = "cancelling"
        events.append(dict(stage="motion", state="passed", completed=1, total=6, shot=1, redraws_used=0,
                           anatomy=9.2, action=8.8, continuity=9, gpu_inference_s=117, seq=4))
        tab.clock.fast_forward(5000)
        current.get_by_text("取消中").wait_for()
        self.assertFalse(current.evaluate("node=>node.open"))
        current.locator("summary").click()
        current.locator("tbody").wait_for()
        self.assertIn("动态镜头通过 1/6", current.inner_text())
        self.assertIn("动态池已用 0", current.inner_text())
        self.assertIn("9.2/8.8/9", current.inner_text())
        self.assertEqual(current.locator("tbody tr").first.locator("td").first.inner_text(), "#4")
        tab.get_by_role("button", name="作品交付").click()
        tab.clock.fast_forward(10000)
        self.assertEqual(calls, ["GET"] * 3)

    def test_dates_include_both_ends_and_reject_reversed_range(self):
        self.assert_cards("today", "yesterday", "day7", "day8", "day30", "day31")
        self.select_range("today")
        self.assert_cards("today")
        self.select_range("7")
        self.assert_cards("today", "yesterday", "day7")
        self.select_range("30")
        self.assert_cards("today", "yesterday", "day7", "day8", "day30")
        self.select_range("all")
        start, end = self.tab.locator("#delivery-start"), self.tab.locator("#delivery-end")
        start.fill("2025-12-26")
        self.assert_cards("today", "yesterday", "day7", "day8")
        end.fill("2025-12-27")
        self.assert_cards("day7", "day8")
        start.fill("2026-01-01")
        self.assertTrue(self.tab.locator("#delivery-error").is_visible())
        self.assert_cards()
        self.select_range("all")
        self.assertEqual((start.input_value(), end.input_value()), ("", ""))
        self.assertFalse(self.tab.locator("#delivery-error").is_visible())
        self.assert_cards("today", "yesterday", "day7", "day8", "day30", "day31")

    def test_delivery_music_detail(self):
        self.items[0].update(bgm=dict(id="Demo", semantic_pool="lifestyle_bright"),
                             bgm_match_reason="给做饭步骤留出节拍", template_id="street_bold_sticker")
        self.tab.locator("#refresh").click()
        self.tab.get_by_text("画面与选曲理由", exact=True).click()
        self.assertTrue(self.tab.get_by_text("给做饭步骤留出节拍", exact=True).is_visible())
        self.assertTrue(self.tab.get_by_text("生活大字贴纸", exact=True).is_visible())

    def test_all_platforms_filter_and_highlight_exclusively(self):
        tab = self.tab
        platforms = ("juejin", "zhihu", "wechat", "xiaohongshu", "douyin_ai", "douyin_pet", "shipinhao",
                     "kuaishou", "bilibili", "youtube_shorts", "tiktok")
        self.assertEqual(tab.locator("button[data-platform]").count(), len(platforms) + 1)
        for platform in platforms:
            with self.subTest(platform=platform):
                chip = tab.locator(f'button[data-platform="{platform}"]')
                chip.click()
                active = tab.locator('button[data-platform][aria-pressed="true"]')
                self.assertEqual(active.get_attribute("data-platform"), platform)
                self.assert_cards(*(item["job_id"] for item in self.items
                                    if item["is_current"] and item["platform"] == platform))

    def test_platform_selection_recomputes_filtered_totals_and_means(self):
        tab = self.tab
        zhihu = tab.locator('button[data-platform="zhihu"]')
        summary = tab.locator("#delivery-summary")
        self.assertFalse(summary.is_visible())
        chip_background = "el => getComputedStyle(el).backgroundColor"
        unselected = zhihu.evaluate(chip_background)
        zhihu.click()
        self.assertNotEqual(zhihu.evaluate(chip_background), unselected)
        self.assertEqual(zhihu.get_attribute("aria-pressed"), "true")
        self.assert_cards("today", "yesterday", "day7")
        self.assertTrue(summary.is_visible())

        def metric(key):
            return summary.locator(f'[data-metric="{key}"]').inner_text().replace(",", "")

        self.assertEqual([metric(k) for k in ("total", "verified", "published", "views", "likes", "saves",
                                              "completion_rate", "score")],
                         ["3", "3", "1", "1505", "7", "3", "30%", "41.25"])
        self.select_range("today")
        self.assert_cards("today")
        self.assertRegex(zhihu.inner_text(), r"知乎\s*·\s*1")
        self.assertEqual([metric(k) for k in ("views", "saves", "completion_rate", "score")],
                         ["0", "—", "0%", "0"])
        tab.locator("#delivery-history").check()
        self.assert_cards("today", "retired")
        self.assertEqual([metric(k) for k in ("total", "verified", "published")], ["2", "1", "1"])
        tab.locator("#refresh").click()
        zhihu.wait_for()
        self.assertEqual(zhihu.get_attribute("aria-pressed"), "true")
        self.assert_cards("today", "retired")
        zhihu.click()
        self.assertEqual(zhihu.get_attribute("aria-pressed"), "false")
        self.assertFalse(summary.is_visible())
        tab.locator('button[data-platform="tiktok"]').click()
        self.assert_cards()
        self.assertEqual(metric("total"), "0")
        tab.locator('button[data-platform="all"]').click()
        self.assert_cards("today", "retired")

    def test_cover_grid_limits_parallel_requests_and_reuses_loaded_images(self):
        tab = self.tab
        pending = []
        seen = []
        self.items = [dict(_work(f"grid{i}", "2026-01-02"), has_cover=True) for i in range(6)]
        tab.set_viewport_size({"width": 1560, "height": 1800})

        def hold_pair(route):
            seen.append(route.request.url)
            pending.append(route)
            if len(pending) == 2:
                # Fulfilling a route can dispatch the next callback before
                # returning. Detach both routes before yielding to the browser.
                pair = pending[:]
                pending.clear()
                for held in pair:
                    held.fulfill(content_type="image/svg+xml",
                                 body='<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>')

        tab.route("**/thumbnail/grid*/zhihu", hold_pair)
        tab.evaluate("""() => {
          window.peak = 0;
          const proto = HTMLImageElement.prototype, src = Object.getOwnPropertyDescriptor(proto, 'src');
          Object.defineProperty(proto, 'src', {...src, set(url) {
            src.set.call(this, url);
            window.peak = Math.max(window.peak, document.querySelectorAll('img[src]:not(.loaded)').length);
          }});
        }""")
        tab.locator("#refresh").click()
        tab.wait_for_function("document.querySelectorAll('#delivery-list img.loaded').length===6")
        self.assertEqual(tab.evaluate("window.peak"), 2)
        self.assertFalse(pending)
        self.assertEqual(len(set(seen)), 6)
        tab.locator('button[data-platform="zhihu"]').click()
        tab.locator('button[data-platform="all"]').click()
        self.assertEqual(tab.locator("#delivery-list img.loaded").count(), 6)
        self.assertEqual(len(seen), 6)

    def test_mobile_missing_covers_do_not_request_thumbnails(self):
        tab = self.tab
        tab.set_viewport_size({"width": 390, "height": 844})
        tab.locator("#delivery-history").check()
        self.assert_cards(*(item["job_id"] for item in self.items))
        for item in self.items[1:]:
            card = tab.locator(f'[data-job-id="{item["job_id"]}"]')
            self.assertTrue(card.locator(".cover-placeholder").is_visible())
            self.assertEqual(card.locator("img").count(), 0)
            if not item["is_current"]:
                self.assertEqual(card.get_by_role("button", name="标记已发布").count(), 0)
        tab.locator('button[data-platform="zhihu"]').click()
        self.assertTrue(tab.locator("#delivery-summary").is_visible())
        self.assertTrue(tab.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        tab.locator('button[data-platform="all"]').click()
        cover = tab.locator('[data-job-id="today"] img')
        cover.scroll_into_view_if_needed()
        tab.wait_for_function("document.querySelector('[data-job-id=today] img')?.naturalWidth > 0")
        self.assertEqual(cover.evaluate("el => getComputedStyle(el).opacity"), "1")
        # A file may disappear after the listing. The fallback must remove the broken image.
        self.items[0]["job_id"] = "replaced"
        tab.locator("#refresh").click()
        replaced = tab.locator('[data-job-id="replaced"]')
        replaced.scroll_into_view_if_needed()
        replaced.locator(".cover-placeholder").wait_for()
        self.assertEqual(replaced.locator("img").count(), 0)
        self.select_range("today")
        self.assert_cards("replaced", "retired")
        tab.locator("#delivery-history").uncheck()
        self.assert_cards("replaced")
