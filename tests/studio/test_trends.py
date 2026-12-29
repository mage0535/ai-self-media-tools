"""Offline signal fusion and attribution tests for the weekly strategy."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from content_platform.hot_viral_intelligence import BREAKDOWN_DIMENSIONS
from content_platform.studio import dashboard_ui, sources, strategy, trends
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class TrendsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})
        self.ledger = StudioLedger(self.config.db_path)
        self.addCleanup(self.ledger.close)

    def test_public_probe_local_proxy_filter(self):
        for url in ("https://name@localhost:5000", "http://example.org:5000", "http://localhost:5000/account"):
            with patch.dict(trends.os.environ, {"HTTPS_PROXY": url}, clear=True):
                self.assertFalse(trends._public_proxy())
        url = "http://localhost:5000"
        with patch.dict(trends.os.environ, {"HTTPS_PROXY": url}, clear=True):
            self.assertEqual(trends._public_proxy(), {"HTTP_PROXY": url, "HTTPS_PROXY": url})
        self.assertEqual(trends._video_url("bilibili", {"id": "123"}), "https://www.bilibili.com/video/av123")

    @patch.dict(trends.os.environ, {}, clear=True)
    def test_public_probe_isolated_from_browser_and_configuration(self):
        tool = self.root / "yt-dlp"
        tool.touch()
        calls = []

        def probe(cmd, **kwargs):
            calls.append(cmd)
            self.assertEqual(cmd[0], str(tool))
            self.assertEqual(set(kwargs["env"]), {"PATH", "HOME", "LANG"})
            self.assertEqual(kwargs["env"]["HOME"], kwargs["cwd"])
            for flag in ("--ignore-config", "--no-cookies", "--no-cookies-from-browser", "--no-plugin-dirs",
                         "--skip-download", "--no-cache-dir"):
                self.assertIn(flag, cmd)
            data = {"title": "How to test Python?", "id": "abcdefghijk", "view_count": 13111, "tags": ["Python"],
                    "subtitles": {"en": [{"ext": "vtt", "url": "https://www.youtube.com/timedtext"}]}}
            return subprocess.CompletedProcess([], 0, stdout=json.dumps(data).encode())

        subtitle = b"WEBVTT\n\n00:00:00.010 --> 00:00:02.500\n3 steps\n\n00:00:03.000 --> 00:00:04.500\nWhy now?"
        with (patch.object(trends.sys, "executable", str(self.root / "python")),
              patch.object(trends.subprocess, "run", side_effect=probe),
              patch.object(sources, "http_fetch", return_value=subtitle)):
            result = trends._video("youtube", "opensource_automation")
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["opening"], "steps")
        self.assertEqual(result["formula"], "question")
        self.assertNotIn("Why now?", json.dumps(result))
        self.assertEqual(result["tags"], ["Python"])

    def test_captions_untrusted_urls_and_missing_evidence(self):
        self.assertEqual(trends.caption_hook('{"body":[{"from":0,"content":"开头"},{"from":3,"content":"正文"}]}'), "开头")
        self.assertEqual(trends.caption_hook('{"events":[{"tStartMs":1000,"segs":[{"utf8":"Intro"}]}]}'), "Intro")
        self.assertEqual(trends._video_url("bilibili", {"id": "BVabcdefghij"}), "https://www.bilibili.com/video/BVabcdefghij")
        self.assertFalse(trends._video_url("tiktok", {"url": "https://www.tiktok.com.example.org/@test/video/1"}))
        unsafe = {"subtitles": {"zh": [{"ext": "json", "url": "https://youtube.com.example.org/timedtext"}]}}
        with patch.object(sources, "http_fetch") as request:
            self.assertFalse(trends._opening("youtube", unsafe))
            request.assert_not_called()
        with self.assertRaises(ValueError):
            sources.http_fetch("https://reader@example.org/feed", timeout=1)
        self.assertIsNone(sources._NoRedirect().redirect_request(None, None, 302, "", {}, "http://localhost"))

    def test_only_fresh_complete_snapshot_is_used(self):
        now = datetime.now(UTC)
        sample = {
            "platform": "douyin", "lane": "douyin_pet", "content_id": "sample", "source": "trusted",
            "author": "匿名样本", "published_at": (now - timedelta(days=15)).isoformat(),
            "observed_at": now.isoformat(), "metrics": {"views": 19000}, "content_evidence": "样本已核对",
            "breakdown": {k: "为什么先观察猫咪？" for k in BREAKDOWN_DIMENSIONS},
        }
        path = self.root / "viral-snapshot.json"
        self.assertEqual(trends._snapshot(self.config, now)[1], "missing")
        for delta, source_status, accepted in ((0, "ready", True), (0, "blocked", False), (8, "ready", False)):
            sample["observed_at"] = (now - timedelta(days=delta)).isoformat()
            path.write_text(json.dumps({"samples": [sample], "source_statuses": {"trusted": source_status}}))
            found, status = trends._snapshot(self.config, now)
            self.assertEqual(status == "ready", accepted)
            self.assertEqual("douyin/douyin_pet" in found, accepted)
            self.assertNotIn("匿名样本", json.dumps(found, ensure_ascii=False))

    def test_heat_lifecycle_and_score_effect_on_candidates(self):
        item = {"title": "Excel 表格", "source": "public:one", "score": 72}
        original = trends._heat([item, {"title": "无关内容"}], [])
        current = trends._heat([item, {**item, "source": "public:two"}], original)
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["stage"], "rising")
        self.assertEqual(current[0]["source_count"], 2)
        self.assertEqual(trends._heat([item], current)[0]["stage"], "cooling")
        slot = {"platform": "wechat", "pillar": "enterprise_admin_ai"}
        idea = {"topic": "Excel 表格复核", "angle": "统计空字段"}
        radar = trends.collect(self.config, offline_only=True)
        score = lambda: trends._rank(slot, idea, radar, {"enterprise_admin_ai": 2})["score"]
        base = score()
        radar["heat"] = current
        heated = score()
        radar["videos"]["youtube/enterprise_admin_ai"] = {
            "views": 40000, "terms": ["Excel"], "formula": "steps", "opening": "question"}
        self.assertGreater(heated, base)
        self.assertGreater(score(), heated)

    def test_full_review_survives_partial_failure_and_persists_safe_guides(self):
        rows = {"items": [{"title": "工作流 Python 例子", "source": "public:github", "score": 81}],
                "source_status": [{"source": "github", "status": "ok", "count": 1}]}
        (self.root / "viral-snapshot.json").write_text("{")
        with (patch.object(sources, "fetch_public_trends", return_value=rows),
              patch("content_platform.studio.vertical_feeds.collect", return_value={"items": [], "sources": []}),
              patch.object(trends, "_yt_dlp", side_effect=TimeoutError("private diagnostics"))):
            plan = strategy.review_week(self.config, self.ledger, use_llm=False)
        doc = json.loads((self.root / "weekly_strategy.json").read_text(encoding="utf-8"))
        self.assertEqual(doc, plan)
        self.assertNotIn("private diagnostics", json.dumps(doc))
        radar = doc["trend_intelligence"]
        self.assertEqual(radar["snapshot_status"], "invalid")
        self.assertEqual(set(radar["accounts"]), set(strategy.PLATFORMS))
        self.assertTrue(all(row["status"] == "unavailable" for row in radar["videos"].values()))
        slots = [slot for day in plan["calendar"].values() for slot in day]
        self.assertEqual(len({s["topic"] for s in slots}), 11)
        for slot in slots:
            self.assertEqual(slot["platform"] == "douyin_pet", slot["pillar"] == "douyin_pet")
            for key in ("hook", "keywords", "tags", "cta"):
                self.assertTrue(slot[key])
                if slot["platform"] in ("youtube_shorts", "tiktok"):
                    self.assertTrue(str(slot[key]).isascii())
        self.assertIn("trendPanel(v.trend_intelligence)", dashboard_ui.page(True, "test"))

    def test_bootstrap_and_manual_review_avoid_network_when_offline(self):
        with (patch.object(sources, "fetch_public_trends") as public,
              patch.object(trends, "_yt_dlp") as probe, patch.object(strategy, "sync_metrics") as metrics):
            strategy.current_strategy(self.config, self.ledger)
            strategy.review_week(self.config, self.ledger, offline_only=True, automatic=True)
            public.assert_not_called()
            probe.assert_not_called()
            metrics.assert_not_called()
