"""Studio 4.2 public trend filters and delivery detail projection."""
import tempfile
import unittest
from pathlib import Path

from content_platform.studio import music, trends
from content_platform.studio.config import load_studio_config
from content_platform.studio.dashboard import Dashboard
from content_platform.studio.delivery import remember
from content_platform.studio.ledger import StudioLedger


class Studio42Tests(unittest.TestCase):
    def test_practical_topics_and_public_exclusions(self):
        for lane, title in (
            ("opensource_automation", "科学实验解释冷知识"),
            ("opensource_automation", "豆包和智能助手有何区别"),
            ("enterprise_admin_ai", "晒出你写的年终总结"),
            ("enterprise_admin_ai", "Office shortcuts for a busy morning"),
            ("manufacturing_ai", "通勤穿搭怎么选"),
            ("manufacturing_ai", "手机相册清理内存"),
            ("manufacturing_ai", "高铁旅行攻略"),
            ("douyin_pet", "新手观察仓鼠的日常"),
        ):
            with self.subTest(title=title):
                self.assertTrue(trends._matches(title, lane))
        for title in ("明星手机绯闻", "猫眼票房", "热狗", "AI 军事袭击", "Celebrity pet gossip",
                      "总统旅行照片", "综艺里的年终总结", "食物中毒", "Chair karaoke"):
            with self.subTest(title=title):
                self.assertFalse(any(trends._matches(title, k) for k in trends._QUERIES))

    def test_specific_recipes_do_not_fall_back_to_dark_account_music(self):
        dark = dict(category="tech_pulse", mood_tags=["dark_electronic"], avoid_topics=[], energy="medium")
        for sample in ("十分钟做番茄炒蛋", "煮面条", "在家煎牛排", "AI picks a pasta sauce",
                       "用手机拍照辨别水果", "AI 帮你挑西瓜", "用 AI 选餐厅"):
            context = music._context("tech_pulse", sample, "")
            self.assertEqual(context[0], "food")
            self.assertIsNone(music._rank(dark, context))
        for topic in ("随手演示", "AI 帮我挑一挑"):
            self.assertIsNone(music._rank(dark, music._context("tech_pulse", topic, "")))

    def test_private_inputs_optional_and_delivery_only_exposes_public_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            blank = load_studio_config(workspace_dir=ws, env={})
            self.assertIsNone(blank.wechat_mp_qr_file)
            self.assertIsNone(blank.shipinhao_qr_file)
            cfg = load_studio_config(workspace_dir=ws, env={
                "STUDIO_WECHAT_MP_QR_FILE": str(ws / "one.jpg"),
                "STUDIO_SHIPINHAO_QR_FILE": str(ws / "two.jpg"),
            })
            self.assertEqual(cfg.wechat_mp_qr_file, ws / "one.jpg")
            self.assertEqual(cfg.shipinhao_qr_file, ws / "two.jpg")
            ledger = StudioLedger(cfg.db_path)
            self.addCleanup(ledger.close)
            remember(ledger, dict(job_id="demo", platform="shipinhao", title="通勤", status="manual_pack_ready",
                                  archive_status="verified", bgm={"id": "Demo", "path": "private",
                                  "semantic_pool": "lifestyle_bright", "sha256": "digest"},
                                  visual_recipe={"template_id": "light_magazine_split"},
                                  bgm_match_reason="生活小技巧适合明亮配乐", outro_qr_embedded=True))
            item = Dashboard(cfg, ledger).read("deliveries")["items"][0]
            self.assertEqual(item["bgm"], dict(id="Demo", semantic_pool="lifestyle_bright"))
            self.assertEqual(item["template_id"], "light_magazine_split")
            self.assertEqual(item["bgm_match_reason"], "生活小技巧适合明亮配乐")
            self.assertTrue(item["outro_qr_embedded"])
