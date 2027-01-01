"""Site-wide hot lists are never requested, by any entry point, and old ones stop counting."""
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cli, mcp_server, recipes, recommendations, sources, trends, vertical_feeds
from content_platform.studio.config import load_studio_config

BROAD = (
    "https://uapis.cn/api/v1/misc/hotboard?type=weibo", "https://www.v2ex.com/api/topics/hot.json",
    "https://hacker-news.firebaseio.com/v0/topstories.json", "https://hnrss.org/frontpage", "https://hnrss.org/newest",
    "https://hn.algolia.com/api/v1/search?tags=front_page", "https://hn.algolia.com/api/v1/search?tags=%66ront_page",
    "https://raw.githubusercontent.com/data-x-api/hot-search-archive/main/data/weibo/2026-12.csv",
    "https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all", "https://api.bilibili.com/x/web-interface/popular",
    "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/", "https://s.weibo.com/top/summary",
    "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc", "https://www.zhihu.com/hot",
    "https://top.baidu.com//board?tab=realtime", "https://dailyhot.example.org/weibo",
    "https://rsshub.app/juejin/trending/all/weekly", "https://rsshub.app/weibo/search/hot",
)
LANE = (
    "https://github.com/trending?since=weekly", "https://api.bilibili.com/x/web-interface/ranking/v2?rid=217&type=all",
    "https://sspai.com/feed", "https://www.ithome.com/rss/", "https://hnrss.org/newest?q=ocr", sources.HN_SEARCH,
)
FEED = ("<rss><channel><item><title>{}</title><link>https://sspai.com/post/1</link></item>"
        "<item><title>{}</title><link>https://sspai.com/post/2</link></item></channel></rss>")


class BroadLists(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = load_studio_config(workspace_dir=Path(tmp.name), env={})
        sources.clear_trend_cache()
        self.addCleanup(sources.clear_trend_cache)

    def test_the_shared_reader_refuses_before_opening_a_connection(self):
        for url in BROAD:
            with self.subTest(url=url), patch.object(sources.urllib.request, "build_opener") as opener:
                with self.assertRaisesRegex(ValueError, "broad_trending_blocked"):
                    sources.http_fetch(url, timeout=1)
                opener.assert_not_called()
        self.assertFalse([url for url in LANE if sources.is_broad_list(url)])

    def test_a_redirect_is_not_followed(self):
        request = sources.urllib.request.Request("https://sspai.com/feed")
        self.assertIsNone(sources._NoRedirect().redirect_request(request, None, 302, "", {}, BROAD[0]))

    def test_every_entry_point_sends_no_broad_request(self):
        asked = []

        def fetch(url, **kwargs):
            asked.append(url)
            raise TimeoutError()

        now = datetime.now(UTC)
        with (patch.object(sources, "http_fetch", side_effect=fetch), patch.object(trends.time, "sleep"),
              patch.object(trends, "_video", return_value={"status": "unavailable"}),
              patch.object(sources, "assert_public_http_url", side_effect=lambda url, **kw: url)):
            trends.collect(self.config)
            vertical_feeds.collect(now=now)
            mcp_server.call_tool("studio_scan_topics", {}, config=self.config)
            args = cli.argparse.Namespace(studio_command="scan", workspace=str(self.config.workspace_dir), kmm_dir=None,
                                          offline=False, rss=(), query="", pillar="", top_n=3)
            cli.dispatch_studio_cli(args)
        self.assertGreater(len(asked), 15)
        self.assertEqual([url for url in asked if sources.is_broad_list(url)], [])

    def test_a_broad_feed_someone_configured_is_reported_as_blocked(self):
        with patch.object(sources, "assert_public_http_url", side_effect=lambda url, **kw: url):
            result = sources.fetch_public_trends(sources=(), rss_urls=("https://hnrss.org/frontpage",), use_cache=False)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["source_status"][0]["error"], "broad_trending_blocked")

    def test_only_titles_about_a_lane_are_kept(self):
        with (patch.object(sources, "http_fetch", return_value=FEED.format("某新剧首映", "Excel 表格怎么核对").encode()),
              patch.object(sources, "assert_public_http_url", side_effect=lambda url, **kw: url)):
            result = sources.fetch_public_trends(sources=(), rss_urls=("https://sspai.com/feed",), use_cache=False)
        item, = result["items"]
        self.assertEqual(item["lanes"], ["enterprise_admin_ai"])
        self.assertEqual((result["source_status"][0]["count"], result["source_status"][0]["read"]), (1, 2))

    def test_saved_broad_heat_is_isolated(self):
        old = {"heat": [{"id": "a", "terms": ["AI"], "lane": "opensource_automation", "score": 99}]}
        self.assertEqual(trends.lane_heat(old), [])
        self.assertEqual(trends.lane_heat({**old, "heat_scope": trends.HEAT_SCOPE}), old["heat"])
        self.assertEqual(trends._heat([{"title": "AI 工具", "source": "uapi:weibo", "score": 99}], []), [])
        account = {"heat": 99, "performance": {}, "pacing": "steady"}
        plan = {"pre_analysis_report": {"accounts": {"bilibili": account}}, "trend_intelligence": old}
        with patch.object(recipes, "make_recipe") as make:
            recipes.resolve_recipe(self.config, "bilibili", _strategy_snapshot=plan, recent_history=[])
            self.assertEqual(make.call_args.args[2]["bilibili"]["heat"], 0)
            plan["trend_intelligence"]["heat_scope"] = trends.HEAT_SCOPE
            recipes.resolve_recipe(self.config, "bilibili", _strategy_snapshot=plan, recent_history=[])
            self.assertEqual(make.call_args.args[2]["bilibili"]["heat"], 99)

    def test_each_lane_reports_fresh_and_evergreen_supply(self):
        now = datetime(2030, 5, 6, 9, tzinfo=UTC)
        row = dict(title="Excel 表格核对总漏一行", url="https://sspai.com/post/1", lane="", source="sspai", comments=90,
                   likes=900, views=9000, observed_at=now.isoformat(), published_at=(now - timedelta(hours=3)).isoformat())
        feeds = dict(items=[row, dict(row, source="uapi_weibo", title="猫砂盆怎么摆")], sources=[])
        report = recommendations.recommend(self.config, now=now, feeds=feeds)
        supply = report["lane_supply"]
        self.assertEqual(set(supply), set(recommendations.LANES))
        self.assertEqual(supply[recommendations.OFFICE]["fresh"], 1)
        self.assertEqual((supply[recommendations.PET]["fresh"], supply[recommendations.PET]["evergreen_only"]), (0, True))
        self.assertTrue(all(lane["evergreen"] >= 3 for lane in supply.values()), json.dumps(supply))
