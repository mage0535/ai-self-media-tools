"""Studio v4.2 template isolation, official cross-promotion timing and encoded layer boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from content_platform.studio import cinema_render as render, cinema_script, poster, video
from content_platform.studio.gates import WECHAT_ECOSYSTEM_CTA, WECHAT_ECOSYSTEM_TEXT
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from content_platform.studio.recipes import TEMPLATES, resolve_recipe


class AccountTemplates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_short_cover_copy_is_rewritten_not_truncated(self):
        config = SimpleNamespace(pii_blocklist_file=None)
        def reply(headline, deck):
            return SimpleNamespace(text=json.dumps(dict(scene="single backpack", headline=headline, deck=deck)))
        with patch.object(poster, "StudioLLMClient") as client:
            complete = client.return_value.complete
            complete.side_effect = [reply("Desk to List", "From a photo"),
                                    reply("Packing List", "Start with a photo")]
            obj = poster._brief(config, "youtube_shorts", "Packing", *ACCOUNT_SEEDS["youtube_shorts"])
            self.assertEqual((obj["headline"], obj["deck"]), ("Packing List", "Start with a photo"))
            self.assertIn("at most 2 words", complete.call_args.kwargs["system_prompt"])
            complete.side_effect = [reply("Aisle List", "Sort groceries by aisle with AI")] * 2
            with self.assertRaisesRegex(ValueError, "poster_copy_too_long"):
                poster._brief(config, "tiktok", "Groceries", *ACCOUNT_SEEDS["tiktok"])

    def test_readable_chinese_cover_rewrites_mixed_headlines_before_render(self):
        config = SimpleNamespace(pii_blocklist_file=None)

        def reply(headline, deck):
            return SimpleNamespace(text=json.dumps(dict(scene="single clock", headline=headline, deck=deck)))

        with patch.object(poster, "StudioLLMClient") as client:
            complete = client.return_value.complete
            complete.side_effect = [reply("AI改时间", "找到最后的决定"), reply("核对时间", "找最后一句确认")]
            result = poster._brief(config, "shipinhao", "群聊变更", "几点见", "核对群消息")
            self.assertEqual(result["headline"], "核对时间")
            self.assertEqual(complete.call_count, 2)
            complete.side_effect = [reply("明天几点集合呢", "找最后一句确认")] * 2
            with self.assertRaisesRegex(ValueError, "poster_copy_too_long"):
                poster._brief(config, "wechat", "集合", "几点见", "检查安排")

    def test_chinese_video_cover_fixes_only_invalid_line(self):
        cfg = SimpleNamespace(pii_blocklist_file=None)
        def draft(headline, deck):
            return SimpleNamespace(text=json.dumps(dict(scene="a red pencil", headline=headline, deck=deck)))
        with patch.object(poster, "StudioLLMClient") as client:
            call = client.return_value.complete
            call.side_effect = [draft("红笔圈出改期会议", "逐行核对两版日程表"),
                                draft("核对日程", "用 AI 逐行比对两版 PDF 日程表")]
            result = poster._brief(cfg, "douyin_ai", "核对日程", "会议时间变化", "改期")
            self.assertEqual((result["headline"], result["deck"]), ("核对日程", "逐行核对两版日程表"))
            self.assertEqual(call.call_count, 2)
            self.assertEqual(json.loads(call.call_args.kwargs["user_prompt"])[-1],
                             {"fixed_copy": {"deck": result["deck"]}})

    def test_cjk_retypeset_replaces_all_quality_results(self):
        initial = {"passed": False, "failures": ["thumbnail_title_unreadable"]}
        retry = {"passed": False, "failures": ["competing_focal_points"]}
        args = ({}, "核对时间", "找最后一句确认", self.root / "cover.png", 1)
        with patch.object(poster, "_layout", side_effect=[initial, retry]) as layout:
            self.assertIs(poster._compose("shipinhao", *args), retry)
            self.assertEqual(layout.call_count, 2)
            self.assertTrue(layout.call_args.kwargs["spaced"])
        with patch.object(poster, "_layout", return_value=initial) as layout:
            self.assertIs(poster._compose("tiktok", *args), initial)
            layout.assert_called_once()

    def test_distinct_short_covers_omit_redundant_labels(self):
        bg = self.root / "background.png"
        Image.new("RGB", (1080, 1920), "navy").save(bg)
        for platform, alignment in (("tiktok", "left"), ("youtube_shorts", "center")):
            rendered = poster._html(platform, bg, "Packing List", "Start with a photo", 0, "LABEL")
            self.assertNotIn("<header>", rendered)
            self.assertNotIn("LABEL", rendered)
            self.assertIn("text-align:" + alignment, rendered)
            self.assertIn("white-space:nowrap", rendered)
            self.assertIn("<h1>Packing List</h1><p>Start with a photo</p>", rendered)
        self.assertIn("<header>", poster._html("douyin_ai", bg, "清单", "照片", 0))

    def test_distinct_account_routes_and_no_cross_platform_swap(self):
        self.assertEqual(TEMPLATES, {
            "douyin_ai": "ai_chat_demo", "douyin_pet": "warm_journal", "shipinhao": "light_magazine_split",
            "kuaishou": "street_bold_sticker", "bilibili": "bili_explainer",
            "youtube_shorts": "yt_clean_tech", "tiktok": "tiktok_kinetic_pop",
        })
        self.assertEqual(set(TEMPLATES), set(video.VIDEO_PLATFORMS))
        for platform, layout in TEMPLATES.items():
            recipe = resolve_recipe(None, platform)
            self.assertEqual(recipe["template_id"], layout)
            for other in TEMPLATES.values():
                if other != layout:
                    with self.assertRaises(ValueError):
                        render.validate_recipe(dict(recipe, template_id=other), get_playbook(platform))

    def test_shipinhao_reserves_end_card_without_overlapping_speech(self):
        platform = "shipinhao"
        spec = get_playbook(platform)
        shots = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], spec, False, {})["scenes"]
        self.assertTrue(all(s["mistake"] and s["correction"] for s in shots))
        cues = render.timeline(spec, shots, [{"duration_s": 14.4} for _ in shots], platform)
        text = render._outro(platform, shots, self.root / "missing.jpg")
        self.assertEqual(text["text"], WECHAT_ECOSYSTEM_TEXT[platform])
        self.assertEqual(text["side"], 0)
        self.assertLessEqual(cues[-1]["end"], text["start"])
        self.assertLessEqual(shots[-1]["end_s"], spec["max_seconds"])
        self.assertAlmostEqual(shots[-1]["end_s"] - text["start"], 2.75)
        for account in set(TEMPLATES) - {platform}:
            self.assertIsNone(render._outro(account, shots, self.root / "other.png"))
        shots[-1]["speech_end"] = text["start"] + .01
        with self.assertRaisesRegex(ValueError, "outro_timing"):
            render._outro(platform, shots, None)

    def test_composite_stays_opaque_and_repeats_every_frame(self):
        # Use coloured calibration bars to verify placement. No QR fixture or private asset is committed.
        source = self.root / "bars.png"
        bars = Image.new("RGB", (320, 320), "red")
        bars.paste("white", (160, 0, 320, 320))
        bars.save(source)
        shots = [dict(end_s=2.75, speech_end=0, outro_duration_s=2.75)]
        info = render._outro("shipinhao", shots, source)
        self.assertEqual(info["text"], WECHAT_ECOSYSTEM_CTA["shipinhao"])
        self.assertEqual(info["side"], 640)
        self.assertNotIn(str(source), str(info))
        for i in range(33):
            (self.root / f"frame_{i:02d}.png").touch()
        Image.new("RGB", (1080, 1920), "ivory").save(self.root / "frame_32.png")
        render._seal_outro(self.root / "frame_*.png", info, source)
        self.assertEqual(len({p.read_bytes() for p in self.root.glob("frame_*.png")}), 1)
        with Image.open(self.root / "frame_00.png") as master:
            self.assertEqual(master.mode, "RGBA")
            self.assertEqual(master.getextrema()[3], (255, 255))
            self.assertEqual(master.getpixel((220, 640)), (255, 0, 0, 255))
            self.assertEqual(master.getpixel((859, 1279)), (255, 255, 255, 255))
            self.assertEqual(master.getpixel((860, 1279)), (255, 255, 240, 255))
        with patch.object(render.PlatformComplianceGate, "audit") as gate:
            gate.return_value.passed = False
            with self.assertRaisesRegex(ValueError, "outro_copy_not_allowed"):
                render._outro("shipinhao", shots, source)

    def test_reject_linked_or_damaged_assets(self):
        source = self.root / "broken.png"
        Image.new("RGB", (320, 320), "white").save(source)
        link = self.root / "linked.png"
        link.symlink_to(source)
        with self.assertRaisesRegex(ValueError, "invalid_qr_file"):
            render.official_qr(link)
        with self.assertRaisesRegex(ValueError, "invalid_qr_contrast"):
            render.official_qr(source)
        Image.new("RGB", (319, 319), "white").save(source)
        with self.assertRaisesRegex(ValueError, "invalid_qr_dimensions"):
            render.official_qr(source)
