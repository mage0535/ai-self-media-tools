"""Public inputs, partial outages and observed per-account evidence for Studio 4.1."""

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import dashboard_ui, recipes, sources, strategy, trends
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class PreAnalysisTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})
        self.ledger = StudioLedger(self.config.db_path)
        self.addCleanup(self.ledger.close)

    def test_public_boards_and_partial_failure(self):
        def read(url, **kwargs):
            self.assertEqual(set(kwargs) & {"headers", "allow_loopback"}, set())
            feed = next(k for k, v in sources._BOARDS.items() if v == url)
            if feed == "weibo":
                raise OSError(403, "ignored")
            if feed == "ithome":
                return b"<rss><channel><item><title>AI tools</title></item></channel></rss>"
            return json.dumps({
                "douyin": {"word_list": [{"word": "办公妙招"}]},
                "bilibili": {"data": {"list": [
                    {"title": "拍照整理清单", "bvid": "BVabcdefghij", "stat": {"view": 31000}, "duration": 33}]}},
                "toutiao": {"data": [{"Title": "学会核对会议纪要"}]},
                "zhihu": {"data": [{"target": {"title": "AI 八卦明星娱乐圈"}}]},
            }[feed]).encode()

        with patch.object(sources, "http_fetch", side_effect=read):
            data = sources.fetch_public_trends(sources=["hotboards"], use_cache=False)
        statuses = {item["source"]: item for item in data["source_status"]}
        self.assertEqual(len(statuses), 6)
        self.assertEqual(statuses["weibo"]["error"], "http_403")
        self.assertEqual(len(data["items"]), 5)
        self.assertEqual(len(trends._heat(data["items"], [])), 4)
        self.assertFalse(trends._matches("AI 总统选举", "opensource_automation"))

    def test_bilibili_rejection_limits_all_lanes_and_reuses_ranking(self):
        probes = []
        def probe(target, *, search):
            probes.append(target)
            raise trends._PublicVideoError("source_rejected")
        row = {"board": "bilibili", "feed": "bilibili", "source": "public:bilibili", "score": 88,
               "id": "BVabcdefghij", "title": "3 步学会拍照整理清单", "duration": 44, "view_count": 17000}
        data = {"items": [row, {**row, "title": "明星拍照八卦", "view_count": 100000}],
                "source_status": [{"source": "bilibili", "status": "ok", "count": 2}]}
        with (patch.object(sources, "fetch_public_trends", return_value=data),
              patch.object(trends, "_yt_dlp", side_effect=probe), patch.object(trends.time, "sleep")):
            plan = strategy.review_week(self.config, self.ledger, use_llm=False)
        report = plan["pre_analysis_report"]
        self.assertEqual(sum(p.startswith("bilisearch") for p in probes), 1)
        self.assertEqual(sum(p.startswith("ytsearch") for p in probes), 4)
        self.assertEqual(report["sources"][0]["matched"], 1)
        sample = report["patterns"]["bilibili/manufacturing_ai"]
        self.assertEqual(sample["origin"], "public_ranking")
        self.assertEqual(sample["fallback_reason"], "source_rejected")
        self.assertEqual(sample["status"], "no_caption")
        self.assertEqual(sample["formula"], "steps")
        self.assertEqual(sample["pacing"], "fast")
        self.assertEqual(sample["template_tag"], "kinetic_pop")
        self.assertEqual(sample["views"], 17000)
        self.assertTrue(sample["pain_point"] and sample["emotion"])
        self.assertNotIn(row["title"], json.dumps(report, ensure_ascii=False))

    def test_real_sqlite_observations_recipe_switch_and_persistence(self):
        record = self.ledger.record_metrics
        record(platform="kuaishou", title="拍照整理", views=120, likes=5, saves=0, completion_rate=30)
        record(platform="kuaishou", title="拍照整理", views=180, likes=9, completion_rate=20)
        record(platform="kuaishou", title="漏掉一道菜", views=70, completion_rate=40)
        record(platform="kuaishou", title="历史样本", views=500,
               recorded_at=(datetime.now(UTC) - timedelta(days=32)).isoformat())
        plan = strategy.review_week(self.config, self.ledger, offline_only=True)
        report = plan["pre_analysis_report"]
        own = report["performance"]["kuaishou"]
        self.assertEqual((own["posts"], own["views"], own["likes"], own["saves"]), (2, 250, 9, 0))
        self.assertEqual(own["completion_rate"], 30)
        self.assertEqual(own["likes_samples"], 1)
        self.assertIsNone(report["performance"]["bilibili"]["views"])
        self.assertEqual(report, json.loads((self.root / "weekly_strategy.json").read_bytes())["pre_analysis_report"])
        self.assertEqual(report, strategy.strategy_history(self.config, self.ledger)[0]["pre_analysis_report"])
        self.assertEqual(set(report["accounts"]), set(strategy.PLATFORMS))
        layouts = []
        for platform, account in report["accounts"].items():
            self.assertTrue(account["keywords"] and account["topic_reason"])
            if platform in ("tiktok", "youtube_shorts"):
                self.assertTrue(account["topic"].isascii())
            if not account["visual_recipe"]:
                continue
            recipe = recipes.resolve_recipe(self.config, platform, account["topic"])
            self.assertEqual(account["visual_recipe"], recipe)
            self.assertEqual(len(set(recipe["transitions"][:3])), 3)
            self.assertTrue(recipe["reason"] and recipe["camera_moves"] and recipe["bgm_mood"])
            layouts.append(recipe["template_id"])
        self.assertEqual((len(layouts), len(set(layouts))), (7, 5))
        self.assertNotEqual(recipes.resolve_recipe(None, "kuaishou")["template_id"],
                            report["accounts"]["kuaishou"]["visual_recipe"]["template_id"])
        page = dashboard_ui.page(True, "test")
        self.assertIn("前置数据分析与视觉选型报告", page)
        self.assertIn("analysisPanel(v.pre_analysis_report)", page)
