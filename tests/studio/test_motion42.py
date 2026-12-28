"""Studio v4.2 template isolation, official cross-promotion timing and encoded layer boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from content_platform.studio import cinema_render as render, cinema_script, video
from content_platform.studio.gates import WECHAT_ECOSYSTEM_CTA, WECHAT_ECOSYSTEM_TEXT
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from content_platform.studio.recipes import TEMPLATES, resolve_recipe


class AccountTemplates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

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
