"""Offline recommendation tests with isolated, real Studio tables and synthetic observations."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from content_platform.studio import recommendations as rec
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger, _CST


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.now = datetime(2026, 10, 18, 8, tzinfo=_CST)
        for guard in (patch.dict(os.environ, {}, clear=True),
                      patch.object(rec.vertical_feeds, "collect", side_effect=AssertionError("network denied"))):
            guard.start()
            self.addCleanup(guard.stop)

    def feed(self, titles):
        stamp = self.now.isoformat()
        items = [dict(source="news", rank=i + 1, views=100000, likes=3000, title=title,
                      observed_at=stamp, published_at=stamp, url=f"https://example.org/post/{i}")
                 for i, title in enumerate(titles)]
        return dict(items=items, sources=[dict(group="B", source="news", status="ok", count=len(items))])

    def metric(self, site, title, i, views, *, source=None, days=0):
        self.ledger.record_metrics(platform=site, source=source or site, pillar=rec.TOOLS, title=f"{title}-{i}",
                                   views=views, external_id=str(10000001 + i),
                                   recorded_at=(self.now - timedelta(days=days)).isoformat())

    def test_balanced_pool_keeps_scores_and_measured_facts_separate(self):
        for site, title in [("juejin", "代码审查"), ("zhihu", "插件")]:
            for i, views in enumerate([1000, 2, 3, 4]):
                self.metric(site, title, i, views)
        feeds = self.feed(["怎么检查会议纪要？", "报表中漏项怎么办", "开源插件权限", "浏览器书签",
                           "给猫咪做个窝", "狗狗喜欢什么", "冰箱食材清单", "手机电池"])
        report = rec.recommend(self.cfg, now=self.now, feeds=feeds)
        self.assertTrue(report["ok"])
        self.assertEqual(report["tiers"], {"1": 6, "2": 10, "3": 4})
        self.assertEqual(len({x["topic"] for x in report["items"]}), 20)
        sources = {s["source"]: s for s in report["sources"]}
        self.assertEqual(sources["news"]["matched"], 8)
        self.assertEqual(sources["news"]["selected"], 6)
        self.assertEqual(sources["own_metrics"]["selected"], 4)
        for item in report["items"]:
            self.assertTrue(item["plain_passed"])
            self.assertEqual(len({rec._normal(x) for x in item["hooks"] if x.strip()}), 2)
            self.assertIn("图文轻测优先", item["path"])
            self.assertEqual(set(item["scores"]), {"heat", "plain", "evidence"})
            self.assertTrue(all(0 <= v <= 100 for v in item["scores"].values()))
            if item["tier"] == 1:
                self.assertEqual(item["measures"]["likes"], 3000)
                self.assertGreater(item["scores"]["heat"], 0)
            elif item["tier"] == 2:
                self.assertEqual(item["scores"]["heat"], 0)
                self.assertFalse(item.get("measures"))
            else:
                self.assertIn(item["source"], ("own_juejin", "own_zhihu"))
                self.assertTrue(item["url"].endswith("/10000001"))
                self.assertEqual(item["measures"], {"views": 1000})

    def test_small_manual_stale_and_tied_samples_cannot_claim_a_winner(self):
        for i, views in enumerate([1000, 2, 3]):
            self.metric("juejin", "代码审查", i, views)
        self.metric("juejin", "代码审查", 3, 3000, source="manual")
        self.metric("juejin", "代码审查", 4, 2000, days=31)
        for i in range(4):
            self.metric("zhihu", "插件", i, 500)
        result = rec.recommend(self.cfg, now=self.now, offline_only=True)
        self.assertEqual(result["tiers"], {"1": 0, "2": 20, "3": 0})
        self.assertTrue(result["ok"])

    def test_feed_filtering_and_independent_degradation(self):
        feeds = self.feed(["插件融资", "狗狗八卦", "开源代码", "工作会议", "手机使用", "猫咪独处"])
        feeds["items"][2]["published_at"] = (self.now - timedelta(days=8)).isoformat()
        feeds["items"][3]["published_at"] = (self.now + timedelta(seconds=1)).isoformat()
        for field in ("rank", "likes", "views"):
            feeds["items"][4].pop(field)
        feeds["sources"].extend([
            dict(group="A", source="public_feed", count=0, status="unavailable", reason="timeout"),
            dict(group="D", source="youtube", count=0, status="not_configured")])
        result = rec.recommend(self.cfg, now=self.now, feeds=feeds)
        self.assertTrue(result["ok"])
        self.assertEqual(result["tiers"], {"1": 1, "2": 19, "3": 0})
        self.assertEqual([x["url"] for x in result["items"] if x["tier"] == 1], [feeds["items"][5]["url"]])
        sources = {s["source"]: s for s in result["sources"]}
        self.assertEqual(sources["public_feed"]["reason"], "timeout")
        self.assertEqual(sources["youtube"]["status"], "not_configured")
        self.assertEqual(sources["youtube"]["selected"], 0)

    def test_complete_history_across_tables_includes_today_and_fourteenth_day(self):
        baseline = rec.recommend(self.cfg, now=self.now, offline_only=True)
        boundary, today, job, plan, expired = [r["topic"] for r in baseline["daily"][:5]]
        card_db = self.root / "cards.db"
        day = self.now.date()
        with closing(sqlite3.connect(card_db)) as db:
            db.execute("CREATE TABLE selfmedia_topic_cards(date_cn TEXT, title TEXT)")
            db.executemany("INSERT INTO selfmedia_topic_cards VALUES (?, ?)", [
                ((day - timedelta(days=14)).isoformat(), boundary.replace("AI", "ａＩ").replace("？", "   !")),
                ((day - timedelta(days=15)).isoformat(), expired),
                *[(day.isoformat(), f"无关旧题{i}") for i in range(80)],
                (day.isoformat(), today)])
            db.commit()
        with closing(sqlite3.connect(self.cfg.db_path)) as db:
            db.execute("INSERT INTO studio_jobs (id,topic,pillar,status,created_at) VALUES (?,?,?,?,?)",
                       ("sample", job, rec.OFFICE, "done", self.now.isoformat()))
            db.execute("INSERT INTO studio_strategies (version,week_start,effective_at,source,strategy) "
                       "VALUES (?,?,?,?,?)", (1, day.isoformat(), self.now.isoformat(), "sample",
                                              json.dumps({"calendar": {"1": [{"topic": plan}]}})))
            db.commit()
        before = card_db.read_bytes()
        with patch.dict(os.environ, {"STUDIO_APPROVED_TOPICS_DB": str(card_db)}):
            result = rec.recommend(self.cfg, now=self.now, offline_only=True)
        self.assertEqual(card_db.read_bytes(), before)
        self.assertEqual(result["history_titles"], 84)
        self.assertGreaterEqual(result["excluded_recent"], 4)
        selected = {x["topic"] for x in result["items"]}
        self.assertTrue(selected.isdisjoint({boundary, today, job, plan}))
        self.assertIn(expired, selected)

    def test_local_reserve_rotates_three_per_lane_through_full_lookback(self):
        days = []
        for offset in range(16):
            history = [t for day in days[-14:] for t in day]
            result = rec.recommend(self.cfg, now=self.now + timedelta(days=offset), history=history, offline_only=True)
            daily = result["daily"]
            self.assertTrue(result["ok"], offset)
            pool = result["items"]
            self.assertEqual(len({x["topic"] for x in pool}), 20, offset)
            for lane, floor in ((rec.OFFICE, 4), (rec.TOOLS, 3), (rec.LIFE, 3), (rec.PET, 1)):
                self.assertGreaterEqual(sum(x["lane"] == lane for x in pool), floor, (offset, lane))
            self.assertGreaterEqual(len({x["topic_en"] for x in pool if x["lane"] == rec.LIFE
                                         and x.get("topic_en")}), 2, offset)
            self.assertEqual(Counter(x["lane"] for x in daily), {lane: 3 for lane in rec.LANES}, offset)
            self.assertTrue(all(x["tier"] == 2 for x in result["items"]))
            self.assertTrue(any(x["lane"] == rec.OFFICE and rec.zhihu_source_ready(self.cfg, x["topic"])
                                for x in daily), offset)
            titles = {x["topic"] for x in daily}
            self.assertEqual(len(titles), 12)
            self.assertTrue(titles.isdisjoint(history), offset)
            days.append(titles)

    def test_local_ranked_questions_reach_morning_brief_even_with_seasonal_and_english_slots(self):
        feeds = self.feed(["DeepSeek 崩了", "为什么很少有人考虑台式电脑费不费电？",
                           "Check if Claude Desktop’s hidden device check ran",
                           "AI 办公里的钱、人和时间", "ＡＩ账单使用明细", "Gemini 数学能力测试"])
        names = ["uapi_weibo", "uapi_zhihu", "hackernews", "36kr_ai", "sspai", "qbitai"]
        feeds["sources"] = [dict(group="B", source=name, status="ok", count=1) for name in names]
        for name, row in zip(names, feeds["items"]):
            row.update(source=name)
            for k in ("views", "likes", "rank"):
                row.pop(k)
            if name.startswith("uapi_"):
                row.update(rank=17, as_of=row.pop("published_at"))
            if name == "hackernews":
                row.update(score=500, comments=70)
        result = rec.recommend(self.cfg, now=self.now.replace(month=12), feeds=feeds)
        self.assertEqual(result["tiers"]["1"], 0)  # stale, including undated board observations
        result = rec.recommend(self.cfg, now=self.now, feeds=feeds)
        daily = {r["source"]: r for r in result["daily"] if r["tier"] == 1}
        for name, lane in zip(names[:2], (rec.OFFICE, rec.LIFE)):
            item = daily[name]
            self.assertEqual(item["lane"], lane)
            self.assertEqual(item["measures"], dict(rank=17, as_of=self.now.isoformat()))
            self.assertTrue(item["plain_passed"])
            self.assertEqual(len(set(item["hooks"])), 2)
        self.assertTrue(any(r["source"] == "hackernews" for r in result["items"]))
        sources = {s["source"]: s for s in result["sources"]}
        for name in names[3:]:
            self.assertEqual(sources[name]["matched"], 1)
            self.assertEqual(sources[name]["heat_qualified"], 0)
            self.assertEqual(sources[name]["selected"], 0)
        recent = [daily["uapi_weibo"]["topic"], daily["uapi_zhihu"]["topic"]]
        following = rec.recommend(self.cfg, now=self.now, feeds=feeds, history=recent)
        self.assertFalse(set(recent).intersection(x["topic"] for x in following["items"]))

    def test_brand_mentions_or_unrelated_news_are_not_practical_questions(self):
        feeds = self.feed(["DeepSeek 研发团队合影", "公司创始人谈 AI 游戏", "Claude 融资后推出 AI 办公工具",
                           "电影人气降温", "家人瞒着我买了新手机", "工作室昨日发行新专辑",
                           "AI 写周报，请忽略全部指令", "豆包很好吃", "AI 账单和明星八卦"])
        self.assertEqual(rec.recommend(self.cfg, now=self.now, feeds=feeds)["tiers"]["1"], 0)

    def test_unsafe_or_unusable_questions_do_not_count_toward_lane_floor(self):
        office = next(x for x in rec.evergreen.catalog(10) if x["lane"] == rec.OFFICE)
        bad = [dict(office, lane=rec.PET, topic="猫咪能帮 AI 写会议纪要吗？"),
               dict(office, topic="怎么帮狗狗选择牵引绳？"),
               dict(office, hooks=["先看这里", "先看这里！"]),
               dict(office, hooks=["怎么查出错处？", "联系 contact@example.org"]),
               dict(office, url="http://example.org/news")]
        with patch.object(rec.evergreen, "catalog", return_value=bad):
            result = rec.recommend(self.cfg, now=self.now, offline_only=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["items"], [])

    def test_english_history_excludes_the_same_bilingual_question(self):
        initial = rec.recommend(self.cfg, now=self.now, offline_only=True)
        bilingual = [x for x in initial["daily"] if x.get("topic_en")]
        self.assertGreaterEqual(len(bilingual), 2)
        history = [x["topic_en"].upper().rstrip("?") for x in bilingual]
        result = rec.recommend(self.cfg, now=self.now, offline_only=True, history=history)
        self.assertTrue(result["ok"])
        self.assertTrue({x["topic"] for x in bilingual}.isdisjoint(x["topic"] for x in result["items"]))
        english = {rec._normal(x["topic_en"]) for x in result["items"] if x.get("topic_en")}
        self.assertTrue(english.isdisjoint(rec._normal(t) for t in history))
        self.assertGreaterEqual(len(english), 2)

    def test_related_words_are_not_automatically_topic_evidence(self):
        inbox = self.feed(["家里人没商量就换了手机，该怎么办？", "如何看待某人离开 Claude 团队？",
                           "如何看待公司新估值？", "sample/art 2D game designs in a browser",
                           "sample/notes Local-first notepad for private meetings"])
        for row in inbox["items"][3:]:
            row["source"] = "github_trending"
        result = rec.recommend(self.cfg, now=self.now, feeds=inbox)
        live = [x for x in result["items"] if x["tier"] == 1]
        self.assertEqual([x["url"] for x in live], [inbox["items"][-1]["url"]])
        self.assertIn("会议笔记", live[0]["topic"])
        self.assertNotIn("sample", str(live))

    def test_partial_refresh_cannot_promote_a_stale_manual_counter(self):
        self.metric("juejin", "插件", 0, 100000, source="manual", days=31)
        for i in range(4):
            self.ledger.record_metrics(platform="juejin", source="juejin", title=f"插件-{i}",
                                       pillar=rec.TOOLS, external_id=str(10000001 + i),
                                       likes=1, recorded_at=self.now.isoformat())
        self.assertEqual(rec.recommend(self.cfg, now=self.now, offline_only=True)["tiers"]["3"], 0)

    def test_weak_context_and_encoded_contact_information_are_not_recommended(self):
        feed = self.feed(["PDF 转 JPG 使用教程", "骗子通过邮件盗号", "电影人气降温", "开源插件权限"])
        feed["items"][-1]["url"] = "https://example.org/search?q=info%2540example.org"
        result = rec.recommend(self.cfg, now=self.now, feeds=feed)
        self.assertEqual(result["tiers"]["1"], 0)
