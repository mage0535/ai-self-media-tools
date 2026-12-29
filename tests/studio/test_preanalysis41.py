"""Public inputs, partial outages and observed per-account evidence for Studio 4.1."""

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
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
            if url.startswith("https://uapis.cn/"):
                raise OSError(429, "ignored")
            if "/data/weibo/" in url:
                raise OSError(403, "ignored")
            if "/data/zhihu/" in url:
                yesterday = datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
                self.assertTrue(url.endswith(yesterday.strftime("%Y-%m.csv")))
                return f"date,topic,best_rank\n{yesterday},AI 八卦明星娱乐圈,1\n".encode()
            feed = next(k for k, v in sources._BOARDS.items() if v == url)
            if feed == "ithome":
                return b"<rss><channel><item><title>AI tools</title></item></channel></rss>"
            return json.dumps({
                "douyin": {"word_list": [{"word": "办公妙招"}]},
                "bilibili": {"data": {"list": [
                    {"title": "拍照整理清单", "bvid": "BVabcdefghij", "stat": {"view": 31000}, "duration": 33}]}},
                "toutiao": {"data": [{"Title": "学会核对会议纪要"}]},
            }[feed]).encode()

        with patch.object(sources, "http_fetch", side_effect=read):
            data = sources.fetch_public_trends(sources=["hotboards"], use_cache=False)
        statuses = {item["source"]: item for item in data["source_status"]}
        self.assertEqual(len(statuses), 6)
        self.assertEqual(statuses["weibo"]["error"], "http_403")
        self.assertEqual(statuses["zhihu"]["provider"], "dataxapi")
        self.assertIn("hot-search-archive", statuses["zhihu"]["attribution"])
        self.assertEqual(len(data["items"]), 5)
        self.assertEqual(len(trends._heat(data["items"], [])), 4)
        self.assertFalse(trends._matches("AI 总统选举", "opensource_automation"))

    def test_offline_with_rss_never_resolves_or_requests(self):
        with (patch.object(sources, "http_fetch") as fetch,
              patch.object(sources, "assert_public_http_url") as resolve):
            data = sources.fetch_public_trends(sources=("offline",), rss_urls=("https://example.org/rss",))
            self.assertEqual(data["source_status"][0]["source"], "offline")
            fetch.assert_not_called()
            resolve.assert_not_called()

    def test_archive_is_yesterdays_beijing_day_and_dailyhot_is_preferred(self):
        with (patch.object(sources, "datetime") as clock, patch.object(sources, "http_fetch") as fetch):
            clock.now.return_value = datetime(2026, 3, 1, 0, 1, tzinfo=timezone(timedelta(hours=8)))
            fetch.return_value = b"date,topic,best_rank\n2026-02-27,AI,1\n"
            self.assertFalse(sources._board("weibo", 3, ""))
            self.assertTrue(fetch.call_args.args[0].endswith("/weibo/2026-02.csv"))
            fetch.return_value = b'{"data":[{"title":"AI"},{"title":"Office"}]}'
            self.assertEqual(sources._board("zhihu", 3, "https://example.org")[0]["source"], "dailyhot:zhihu")
            fetch.side_effect = [OSError(403, "unavailable"), TimeoutError(),
                                 b"date,topic,best_rank\n2026-02-28,AI,3\n2026-02-28,Office,1\n"]
            rows = sources._board("weibo", 3, "https://example.org")
            self.assertEqual([r["title"] for r in rows], ["Office", "AI"])
            self.assertEqual(rows[0]["fallback_reason"], "dailyhot_unavailable, uapi_unavailable")
            self.assertEqual(rows[0]["as_of"], "2026-02-28")

    def test_previous_day_archive_cache_expires_at_beijing_midnight(self):
        sources.clear_trend_cache()
        self.addCleanup(sources.clear_trend_cache)
        with (patch.object(sources, "datetime") as clock, patch.object(sources, "_BOARDS", {"zhihu": "https://example.org/{month}.csv"}),
              patch.object(sources, "http_fetch") as fetch):
            fetch.return_value = b"date,topic,best_rank\n2026-02-27,AI,1\n2026-02-28,Office,2\n"
            clock.now.return_value = datetime(2026, 2, 28, 23, 59, tzinfo=timezone(timedelta(hours=8)))
            first = sources.fetch_public_trends(sources=["hotboards"])
            self.assertEqual(first["items"][0]["as_of"], "2026-02-27")
            self.assertTrue(sources.fetch_public_trends(sources=["hotboards"])["cache_hit"])
            clock.now.return_value += timedelta(minutes=1)
            second = sources.fetch_public_trends(sources=["hotboards"])
            self.assertFalse(second["cache_hit"])
            self.assertEqual(second["items"][0]["as_of"], "2026-02-28")
            self.assertEqual(fetch.call_count, 4)

    def test_fresh_uapi_only_for_two_boards_after_configured_aggregate(self):
        now = datetime.now(UTC)
        stamp = (now - timedelta(minutes=22)).isoformat().replace("+00:00", "Z")
        body = {"type": "zhihu", "update_time": stamp, "list": [{"title": "AI 处理照片"}]}
        with patch.object(sources, "http_fetch", side_effect=[TimeoutError(), json.dumps(body).encode()]) as fetch:
            rows = sources._board("zhihu", 5, "https://example.org")
            self.assertEqual(rows[0]["source"], "uapi:zhihu")
            self.assertEqual(rows[0]["fallback_reason"], "dailyhot_unavailable")
            fetch.assert_called_with("https://uapis.cn/api/v1/misc/hotboard?type=zhihu", timeout=5)
            with self.assertRaises(ValueError):
                sources._uapi_or_archive("bilibili", 5)
            self.assertEqual(fetch.call_count, 2)

    def test_invalid_uapi_uses_archive_without_contaminating_other_platform(self):
        now = datetime.now(UTC)
        valid = dict(type="zhihu", list=[{"title": "AI 辅助办公"}], update_time=now.isoformat())
        for changes in (dict(type="weibo"), dict(list=[{}]), dict(update_time="wrong"),
                        dict(update_time=now.replace(tzinfo=None).isoformat()),
                        dict(update_time=(now + timedelta(minutes=2)).isoformat()),
                        dict(update_time=(now - timedelta(hours=2, minutes=1)).isoformat())):
            with (self.subTest(fields=changes), patch.object(sources, "_archived_board", return_value=[]) as archived,
                  patch.object(sources, "http_fetch", return_value=json.dumps({**valid, **changes}).encode())):
                self.assertFalse(sources._board("zhihu", 5, ""))
                archived.assert_called_once()
                self.assertEqual(archived.call_args.args[0], "zhihu")

        def read(url, **kwargs):
            if url.endswith("type=zhihu"):
                return json.dumps(valid).encode()
            raise TimeoutError()

        selected = {k: sources._BOARDS[k] for k in ("zhihu", "weibo")}
        with patch.object(sources, "_BOARDS", selected), patch.object(sources, "http_fetch", side_effect=read):
            data = sources.fetch_public_trends(sources=["hotboards"], use_cache=False)
        with (patch.object(sources, "fetch_public_trends", return_value=data), patch.object(trends, "_video",
              return_value={"status": "unavailable"}), patch.object(trends.time, "sleep")):
            radar = trends.collect(self.config)
        statuses = {x["source"]: x for x in radar["sources"]}
        self.assertEqual(statuses["weibo"]["status"], "degraded")
        self.assertEqual(statuses["zhihu"]["freshness"], "within_two_hours")
        self.assertEqual(statuses["zhihu"]["as_of"], valid["update_time"])
        self.assertIn("UAPI", statuses["zhihu"]["provider"])
        self.assertIn("uapis.cn", statuses["zhihu"]["attribution"])
        self.assertEqual(statuses["zhihu"]["matched"], 1)

    def test_uapi_cache_rechecks_two_hour_boundary(self):
        sources.clear_trend_cache()
        self.addCleanup(sources.clear_trend_cache)
        now = datetime.now(UTC)
        body = {"type": "weibo", "update_time": (now - timedelta(hours=2)).isoformat(),
                "list": [{"title": "学习 AI"}]}
        with (patch.object(sources, "datetime", wraps=datetime) as clock, patch.object(sources, "_BOARDS", {"weibo": ""}),
              patch.object(sources, "http_fetch", return_value=json.dumps(body).encode()) as fetch,
              patch.object(sources, "_archived_board", return_value=[]) as archived):
            clock.now.return_value = now
            self.assertEqual(sources.fetch_public_trends(sources=["hotboards"])["items"][0]["source"], "uapi:weibo")
            self.assertTrue(sources.fetch_public_trends(sources=["hotboards"])["cache_hit"])
            clock.now.return_value += timedelta(seconds=1)
            self.assertFalse(sources.fetch_public_trends(sources=["hotboards"])["items"])
            archived.assert_called_once()
            self.assertEqual(fetch.call_count, 2)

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
              patch("content_platform.studio.vertical_feeds.collect", return_value={"items": [], "sources": []}),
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

    def test_real_sqlite_observations_recipe_adaptation_and_persistence(self):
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
        self.assertEqual((len(layouts), len(set(layouts))), (7, 7))
        base = recipes.resolve_recipe(None, "kuaishou")
        adapted = report["accounts"]["kuaishou"]["visual_recipe"]
        self.assertEqual(base["template_id"], adapted["template_id"])
        self.assertNotEqual(base["camera_moves"], adapted["camera_moves"])
        page = dashboard_ui.page(True, "test")
        self.assertIn("前置数据分析与视觉选型报告", page)
        self.assertIn("analysisPanel(v.pre_analysis_report)", page)
