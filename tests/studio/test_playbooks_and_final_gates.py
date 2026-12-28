"""Offline final-gate fixtures exercise the actual validators without AI or platform access."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageOps

from content_platform.studio import gates, playbooks, poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.cards import ribbon_layout
from tests.studio.test_articles_v4 import _article, _judgment, _spec
from tests.studio.test_pixels504 import _encoded, _flow_png, _png


class FinalGatesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})

    def test_eleven_account_contracts(self):
        articles = {"juejin": (1280, 720, 2800), "zhihu": (1280, 720, 2800), "wechat": (900, 383, 2600)}
        videos = {"bilibili": (60, 120, "tech_pulse"), "douyin_ai": (35, 60, "tech_pulse"),
                  "douyin_pet": (30, 50, "pet_warm"), "shipinhao": (45, 75, "office_lofi"),
                  "kuaishou": (30, 55, "tech_pulse"), "youtube_shorts": (30, 55, "global_upbeat"),
                  "tiktok": (25, 45, "global_upbeat")}
        self.assertEqual(set(playbooks.PLAYBOOKS), set(articles) | set(videos) | {"xiaohongshu"})
        for account, (w, h, maximum) in articles.items():
            book = playbooks.get_playbook(account)
            self.assertEqual((book["width"], book["height"], book["max_chars"]), (w, h, maximum))
            self.assertEqual((book["min_images"], book["min_chars"]), (3, 1800))
        xhs = playbooks.get_playbook("xiaohongshu")
        self.assertEqual((xhs["width"], xhs["height"], xhs["min_images"], xhs["max_images"]), (1080, 1440, 5, 7))
        for account, limits in videos.items():
            book = playbooks.get_playbook(account)
            self.assertEqual((book["min_seconds"], book["max_seconds"], book["bgm"]), limits)
            self.assertEqual((book["width"], book["height"]), (1920, 1080) if account == "bilibili" else (1080, 1920))
            self.assertEqual(book["language"], "en" if account in ("youtube_shorts", "tiktok") else "zh")
            self.assertTrue(book["voice"].startswith(book["language"] + "-"))
        with self.assertRaises(ValueError):
            playbooks.get_playbook("unknown")

    def test_pet_and_language_isolation(self):
        for topic in ("会议纪要", "猫咪办公自动化", "给猫做 Excel 表"):
            with self.assertRaises(ValueError):
                playbooks.check_lane("douyin_pet", topic)
        self.assertTrue(playbooks.check_lane("douyin_pet", "观察猫咪喝水")["passed"])
        for account in ("youtube_shorts", "tiktok"):
            with self.assertRaisesRegex(ValueError, "english_script_required"):
                playbooks.validate_script(account, "Examples", ["Look here.", "Check this.", "Conclusion 中文", "Replay."])

    def cover(self, platform, size=None, score=9):
        book = playbooks.get_playbook(platform)
        name = "01_封面.png" if platform == "xiaohongshu" else "cover.png"
        path = self.root / name
        path.write_bytes(_png(0, *(size or (book["width"], book["height"]))))
        review = {
            "platform": platform, "model": "gpt-6.2-sol", "passed": True,
            "score": score, "width": book["width"], "height": book["height"],
            "dimensions": dict.fromkeys(("composition", "lighting", "typography", "integrity"), score),
            "quality": {"passed": True, "failures": []}, "image_observed": True, "attempts": [{"score": score}],
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        path.with_suffix(".review.json").write_text(json.dumps(review))
        return path

    def article(self, platform):
        text = _article("复核") + "\n" + gates.PLATFORM_DISCLOSURES[platform]
        files, reviews = [], []
        for i, kind in enumerate(("architecture", "section", "comparison"), 1):
            if kind == "architecture":
                path = self.root / "diagram.png"
                path.write_bytes(_flow_png())
                evidence = {"source": "diagram"}
            else:
                path = self.root / f"img{i}.png"
                path.write_bytes(_png(i, 1600, 900))
                source = path.with_suffix(".art.png")
                source.write_bytes(_png(i))
                evidence = dict(source="cache", background_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            heading = f"对照第{i}组输出"
            text = text.replace(f"## {heading}", f"## {heading}\n\n![要点](./{platform}/{path.name})")
            files.append(path)
            reviews.append({**_judgment(), **evidence, "section": heading, "kind": kind, "path": str(path),
                            "model": "gpt-6.2-sol", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        return {"platform": platform, "body": text, "title": "核对重复订单", "cover": self.cover(platform),
                "images": files, "bundle": {"assets": {platform: {"illustrations": reviews}}}, "offline_only": True}

    def test_three_articles_need_full_depth_and_matched_images(self):
        for account in playbooks.ARTICLES:
            with self.subTest(platform=account):
                options = self.article(account)
                report = gates.audit_article_delivery(self.config, **options)
                self.assertTrue(report.passed, report.gates)
                self.assertGreaterEqual(report.gates["depth"]["chars"], 1800)
                options["images"].pop()
                report = gates.audit_article_delivery(self.config, **options)
                self.assertFalse(report.gates["art_and_cover"]["passed"])
                self.assertFalse(report.passed)

    def test_changed_or_flat_panel_art_blocked_even_when_final_image_scores_pass(self):
        options = self.article("juejin")
        source = options["images"][1].with_suffix(".art.png")
        source.write_bytes(_png(42))
        self.assertFalse(gates.audit_article_delivery(self.config, **options).passed)
        source.write_bytes(_encoded(Image.new("RGB", (960, 540), "navy")))
        row = options["bundle"]["assets"]["juejin"]["illustrations"][1]
        row["background_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertFalse(gates.audit_article_delivery(self.config, **options).passed)

    def test_depth_duplicate_image_semantics_wrong_ratio_and_low_score_veto(self):
        opts = self.article("juejin")
        report = gates.audit_article_delivery(self.config, **{**opts, "body": "太短"})
        self.assertFalse(report.gates["depth"]["passed"])
        rows = opts["bundle"]["assets"]["juejin"]["illustrations"]
        rows[1]["score"] = 0.71
        self.assertFalse(gates.audit_article_delivery(self.config, **opts).passed)
        rows[1]["score"] = 0.9
        opts["images"][2].write_bytes(opts["images"][1].read_bytes())
        rows[2]["sha256"] = rows[1]["sha256"]
        self.assertFalse(gates.audit_article_delivery(self.config, **opts).passed)
        for cover in ({"size": (1080, 1440)}, {"score": 8.49}):
            opts = self.article("juejin")
            opts["cover"] = self.cover("juejin", **cover)
            self.assertFalse(gates.audit_article_delivery(self.config, **opts).passed)

    def test_xhs_rejects_flat_low_entropy_or_identical_pages_and_unverified_poster(self):
        spec = _spec()
        spec["body"] += "\n" + gates.PLATFORM_DISCLOSURES["xiaohongshu"]
        pages = [self.cover("xiaohongshu")]
        flow = self.root / "xiaohongshu" / "diagram.png"
        flow.parent.mkdir()
        flow.write_bytes(_flow_png())
        proof = dict(kind="architecture", source="diagram", sha256=hashlib.sha256(flow.read_bytes()).hexdigest())
        bundle = dict(bundle_dir=str(self.root), assets={"xiaohongshu": {"illustrations": [proof]}})
        with Image.open(pages[0]) as im:
            scaled = im.resize((952, 1269))
        for i, item in enumerate(spec["cards"][1:]):
            path = self.root / f"page{i}.png"
            gradient = Image.linear_gradient("L").resize((1080, 1440))
            page = ImageOps.colorize(gradient, (5 + i * 15, 45, 55), (255, 255 - i * 16, 245))
            height, percent = ribbon_layout(item["kind"])
            top = round((scaled.height - height) * percent / 100)
            page.paste(scaled.crop((0, top, 952, top + height)), (64, 300))
            if item["kind"] == "diagram":
                with Image.open(flow) as drawing:
                    page.paste(drawing.resize((904, 206)), (88, 580))
            path.write_bytes(_encoded(page))
            pages.append(path)

        def audit(cards):
            return gates.audit_xhs_delivery(self.config, bundle=bundle, spec=spec, cards=cards, offline_only=True)

        passed = audit(pages)
        self.assertTrue(passed.passed, passed.gates)
        self.assertFalse(audit(pages[:-1]).passed)
        self.assertFalse(audit([*pages[:4], pages[2]]).passed)
        backup = pages[3].read_bytes()
        pages[3].write_bytes(_encoded(gradient.convert("RGB")))
        self.assertFalse(audit(pages).passed)
        pages[3].write_bytes(_encoded(Image.new("RGB", (1080, 1440), "ivory")))
        findings = audit(pages).gates["art_and_cover"]["findings"]
        self.assertIn("empty_card", [item["kind"] for item in findings])
        pages[3].write_bytes(backup)
        pages[0].with_suffix(".review.json").unlink()
        self.assertFalse(audit(pages).passed)


    def test_shareable_review_has_no_workspace_path(self):
        output = self.root / "cover.png"

        def compose(platform, art, headline, deck, path, attempt):
            path.write_bytes(_png(0, 1080, 1440))
            return {"passed": True, "failures": []}

        scores = {"passed": True, "model": "gpt-6.2-sol", "image_observed": True, "score": 9, "advice": "",
                  "score_passed": True, "relevant": True, "title_readable": True, "invalid_fields": [],
                  "dimensions": dict.fromkeys(("composition", "lighting", "typography", "integrity"), 9)}
        brief = {"scene": "A desk by a window", "headline": "观察光线", "deck": "窗边对照"}
        with (patch.object(poster, "_brief", return_value=brief),
              patch.object(poster, "_director", return_value=scores),
              patch.object(poster, "_compose", side_effect=compose),
              patch.object(poster, "background", return_value={"source": "fixture", "path": str(output)})):
            response = poster.create_poster(self.config, "xiaohongshu", "观察光线", "窗边对照", "窗边摄影", output)
        self.assertEqual(response["path"], str(output))
        exported = output.with_suffix(".review.json").read_text(encoding="utf-8")
        self.assertNotIn("path", json.loads(exported))
        self.assertNotIn(str(self.root), exported)
        self.assertEqual(json.loads(exported)["sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
