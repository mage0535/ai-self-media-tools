"""Offline image-route and score-policy tests plus a real browser composition check."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from content_platform.studio import poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.gates import AIComplianceGate


class PosterTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.output = self.root/"cover.png"
        self.art = self.root/"source.png"
        self.brief = dict(scene="Ceramic mug by a window", headline="一扇窗", deck="拍清杯子轮廓")

    def _photo_fixture(self):
        # Contrast test pattern. No network images, no real account data.
        from tests.studio.test_pixels504 import _png
        self.art.write_bytes(_png(1, 1280, 720))

    @staticmethod
    def _scores(numbers=(9, 8, 9, 8)):
        return dict(image_observed=True, relevant=True, title_readable=True,
                    dimensions=dict(zip(poster._DIM, numbers)), advice="Move the mug right.")

    def test_image_process_uses_clean_host_local_egress(self):
        from scripts.hermes_codex_image import _image_egress
        with mock.patch.dict(os.environ, {"no_proxy": "localhost,[::1]"}, clear=True):
            (self.root / ".env").write_text("HTTPS_PROXY=socks5h://localhost:5555\n")
            _image_egress(self.root)
            self.assertEqual(os.environ["https_proxy"], "socks5h://localhost:5555")
            self.assertEqual(os.environ["NO_PROXY"], os.environ["no_proxy"])
            self.assertNotIn("[", os.environ["no_proxy"])

    def test_route_priority_and_no_flat_image(self):
        calls = []
        def source(name, flat=False):
            def write(prompt, output, **kwargs):
                calls.append(name)
                self.assertIn("zero text", prompt)
                if flat:
                    Image.new("RGB", (1280, 720), "grey").save(output)
                else:
                    self._photo_fixture()
                    shutil.copyfile(self.art, output)
                return {"provider": name}
            return write
        with mock.patch.multiple(poster.image_provider, _stock_image=source("stock", flat=True),
                                 _cloudflare_image=source("cloudflare", flat=True),
                                 _codex_image=source("openai-codex")):
            report = poster.background(self.cfg, "douyin_pet", "橘猫", "orange tabby at home", self.output)
            self.assertEqual(calls, ["stock", "cloudflare", "openai-codex"])
            self.assertEqual(report["route"], "openai-codex")
            self.assertTrue(AIComplianceGate.verify_media_metadata_preserved(self.output)["ok"])
            for platform in ("zhihu", "juejin"):
                calls.clear()
                poster.background(self.cfg, platform, "窗口光", "window light", self.output)
                self.assertEqual(calls, ["cloudflare", "openai-codex"])
            with mock.patch.object(poster.image_provider, "_codex_image", source("openai-codex", flat=True)):
                failed = self.root/"rejected.png"
                with self.assertRaisesRegex(RuntimeError, "no_qualified_background"):
                    poster.background(self.cfg, "wechat", "拍杯子", "side-lit mug", failed)
                self.assertFalse(failed.exists())

    def test_four_dimension_boundary_and_malformed_answers(self):
        with mock.patch.object(poster, "_visual", return_value=self._scores()) as visual:
            def check():
                return poster._director(self.cfg, self.art, "window light")
            report = check()
            self.assertEqual(report["score"], 8.5)
            self.assertTrue(report["passed"])
            self.assertEqual(set(report["dimensions"]), {"composition", "lighting", "typography", "integrity"})
            visual.return_value = self._scores((9, 8, 9, 7.9))
            self.assertFalse(check()["passed"])
            for key in ("relevant", "title_readable"):
                visual.return_value = dict(self._scores((10,)*4), **{key: False})
                self.assertFalse(check()["passed"])
            for invalid in ((10, 9, 9), (True, 9, 9, 9), (11, 9, 9, 9), ("9", 9, 9, 9), (float("nan"), 9, 9, 9)):
                visual.return_value = self._scores(invalid)
                with self.assertRaises(ValueError):
                    check()

    def test_same_digest_cannot_be_scored_twice_even_after_restart(self):
        self._photo_fixture()
        def compose(platform, art, title, subtitle, output, attempt):
            shutil.copyfile(self.art, output)
            return dict(passed=True, failures=[])
        with (mock.patch.object(poster, "_brief", return_value=self.brief),
              mock.patch.object(poster, "background", return_value={"source": "fixture"}),
              mock.patch.object(poster, "_compose", side_effect=compose),
              mock.patch.object(poster, "_visual", side_effect=[self._scores((7,)*4), self._scores()]) as visual):
            for out in (self.output, self.output.with_name("retry.png")):
                with self.assertRaisesRegex(ValueError, "poster_review_rejected"):
                    poster.create_poster(self.cfg, "wechat", "窗边摄影", "杯子", "拍产品", out)
            self.assertEqual(visual.call_count, 1)
            self.assertTrue(visual.call_args.kwargs["single_submission"])
            proof = self.output.with_suffix(".review.json")
            data = json.loads(proof.read_bytes())
            data["attempts"].append(dict(data["attempts"][0], score=9))
            data.update(passed=True, score=9)
            proof.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "duplicate_cover_review"):
                poster.create_poster(self.cfg, "wechat", "窗边摄影", "杯子", "拍产品", out, previous=self.output)

    def test_retry_uses_director_feedback_and_stops_after_two_redraws(self):
        self._photo_fixture()
        def compose(platform, art, title, subtitle, output, attempt):
            Image.new("RGB", (32, 32), (attempt, compositor.call_count, 100)).save(output)
            return dict(passed=True, failures=[])
        with mock.patch.object(poster, "_brief", return_value=self.brief), \
                mock.patch.object(poster, "background", return_value={"path": str(self.art), "source": "fixture"}) as bg, \
                mock.patch.object(poster, "_compose", side_effect=compose) as compositor, \
                mock.patch.object(poster, "_visual") as visual:
            def create():
                return poster.create_poster(self.cfg, "wechat", "窗边摄影", "杯子", "拍产品", self.output)
            low = self._scores((7, 8, 7, 8))
            visual.side_effect = [low, low, self._scores()]
            report = create()
            self.assertTrue(report["passed"])
            self.assertEqual([a["score"] for a in report["attempts"]], [7.5, 7.5, 8.5])
            self.assertEqual([c.kwargs["skip_stock"] for c in bg.call_args_list], [False, True, True])
            self.assertIn(low["advice"], bg.call_args.args[3])
            visual.side_effect = None
            visual.return_value = low
            bg.reset_mock()
            with self.assertRaisesRegex(ValueError, "poster_review_rejected"):
                create()
            self.assertEqual(bg.call_count, 3)
            report = json.loads(self.output.with_suffix(".review.json").read_text(encoding="utf-8"))
            self.assertFalse(report["passed"])
            visual.return_value = self._scores((10,)*4)
            compositor.side_effect = None
            compositor.return_value = dict(passed=False, failures=["pixel_gate"])
            with self.assertRaisesRegex(ValueError, "poster_review_rejected"):
                create()

    def test_xhs_low_integrity_replans_subject_and_rechecks_every_candidate(self):
        self._photo_fixture()
        first = dict(scene="Ceramic mug", headline="拍好杯子", deck="看清杯沿细节")
        second = dict(scene="Matte teacup", headline="茶杯取景", deck="侧光看清轮廓")
        low = self._scores((8.5, 9, 8.5, 7))

        def compose(platform, art, title, subtitle, output, attempt):
            Image.new("RGB", (32, 32), (attempt, compositor.call_count, 100)).save(output)
            self.assertEqual((title, subtitle), (first["headline"], (second if attempt else first)["deck"]))
            return dict(passed=attempt != 1, failures=["pixel_gate"] if attempt == 1 else [])

        with mock.patch.object(poster, "StudioLLMClient") as client, \
                mock.patch.object(poster, "background", return_value={"path": str(self.art), "source": "fixture"}) as bg, \
                mock.patch.object(poster, "_compose", side_effect=compose) as compositor, \
                mock.patch.object(poster, "_visual", side_effect=[low, self._scores(), self._scores()]) as visual:
            client.return_value.complete.side_effect = [mock.Mock(text=json.dumps(x)) for x in (first, second)]
            result = poster.create_poster(self.cfg, "xiaohongshu", "茶杯", "光线", "窗边摄影", self.output)
            self.assertTrue(result["passed"])
            self.assertEqual([row["score"] for row in result["attempts"]], [8.25, 8.5, 8.5])
            self.assertEqual(result["attempts"][1]["failures"], ["pixel_gate"])
            self.assertEqual((bg.call_count, compositor.call_count, visual.call_count), (3, 3, 3))
            self.assertIn(first["scene"], client.return_value.complete.call_args.kwargs["user_prompt"])
            self.assertIn("original spelling", client.return_value.complete.call_args.kwargs["system_prompt"])
            prompts = [call.args[3] for call in bg.call_args_list]
            self.assertEqual(len(set(prompts)), 3)
            self.assertTrue(all("46 to 78 percent" in p for p in prompts))
            self.assertIn(first["scene"], prompts[0])
            self.assertIn(second["scene"], prompts[1])
            self.assertNotIn(low["advice"], prompts[1])

    def test_real_chromium_composition_and_implicit_label(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        self._photo_fixture()
        with sync_playwright() as playwright:
            binary = os.environ.get("STUDIO_TEST_BROWSER") or shutil.which("chromium") or playwright.chromium.executable_path
            if not Path(binary).is_file():
                self.skipTest("requires Chromium")
            browser = playwright.chromium.launch(headless=True, executable_path=binary)
            try:
                with mock.patch.object(poster, "run_in_browser", side_effect=lambda fn: fn(browser)):
                    page = browser.new_page(viewport={"width": 1080, "height": 1440})
                    try:
                        for attempt in range(3):
                            page.set_content(poster._html("xiaohongshu", self.art, "拍清杯子边", "窗边侧光让杯子轮廓更清晰", attempt))
                            page.evaluate("document.fonts.ready")
                            box = page.locator("main").bounding_box()
                            self.assertGreaterEqual(box["y"], 1440 * .05)
                            self.assertLess(box["y"] + box["height"], 1440 * .4)
                            self.assertTrue(page.locator("main > *").evaluate_all(
                                "els => els.every(el => el.scrollWidth <= el.clientWidth)"))
                    finally:
                        page.close()
                    for account, size in (("bilibili", (1920,1080)), ("wechat", (900,383)),
                                          ("xiaohongshu", (1080,1440))):
                        result = poster._compose(account, {"path":str(self.art)}, "窗边摄影", "杯沿细节", self.output, 0)
                        with Image.open(self.output) as im:
                            self.assertEqual(im.size, size)
                            self.assertEqual(im.format, "PNG")
                        self.assertTrue(AIComplianceGate.verify_media_metadata_preserved(self.output)["ok"])
                        self.assertIn("failures", result)
                        # Missing OCR must never be accepted as a successful visual audit.
                        if not shutil.which("tesseract"):
                            self.assertFalse(result["passed"])
            finally:
                browser.close()
