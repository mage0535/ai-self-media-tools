"""Offline tests. Neither uploads nor real authentication are part of this suite."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import metrics, strategy
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.ledger import _CST, StudioLedger, collect_cookie_warnings
from content_platform.studio.llm import LLMResponse


class FlywheelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.cfg = load_studio_config(workspace_dir=self.dir, env={})
        self.store = StudioLedger(self.cfg.db_path, persistent=True)
        self.addCleanup(self.store.close)
        self.today = datetime.now(_CST).date()
        radar = strategy.trends.collect(self.cfg, offline_only=True)
        self.enterContext(patch.object(strategy.trends, "collect", return_value=radar))
        self.enterContext(patch("content_platform.studio.vertical_feeds.collect", return_value={"items": [], "sources": []}))

    def test_legacy_migration_and_history(self):
        path = self.dir / "v3.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE studio_metrics(
                id TEXT PRIMARY KEY, job_id TEXT, platform TEXT, title TEXT, views INTEGER, likes INTEGER,
                saves INTEGER, comments INTEGER, shares INTEGER, recorded_at TEXT)""")
            for index, when in enumerate([self.today - timedelta(days=1), self.today]):
                db.execute("INSERT INTO studio_metrics VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (str(index), "", "wechat", "开源自动化", index, 1, 1, 0, 1, str(when)))
        old = StudioLedger(path)
        with old._tx() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            archived = db.execute("SELECT snapshot FROM studio_metric_legacy_duplicates").fetchone()[0]
            self.assertEqual(json.loads(archived)["id"], "0")
        self.assertEqual(len(old.list_metrics()), 1)
        self.assertEqual(old.list_metrics()[0]["views"], 1)
        the_same = old.record_metrics(platform="wechat", title="开源自动化", views=50)
        self.assertEqual(the_same["id"], "1")
        self.assertEqual(len(metrics.metrics_dashboard(StudioLedger(path))["trend"]), 2)
        self.assertEqual(the_same["shares"], 1)

    def test_mixed_import_and_missing_values(self):
        jid = self.store.record_job(topic="公开模板", pillar="enterprise_admin_ai", status="ready")
        records = [
            {"platform": "xhs", "job_id": jid, "点赞": 8, "收藏": 2, "content_style": "模板"},
            {"platform": "douyin_pet", "title": "记录", "views": 0, "完播率": "63.5%", "title_pattern": "问答"},
            {"platform": "youtube_shorts", "title": "空指标"},
            {"platform": "douyin_ai", "title": "无效", "views": -1},
            {"platform": "douyin_ai", "title": "无效", "completion_rate": 150},
            {"platform": "douyin_ai", "title": "无效", "likes": True},
        ]
        result = metrics.import_metrics(self.store, records)
        self.assertEqual((result["inserted"], result["rejected"]), (2, 4))
        self.assertEqual(metrics.import_metrics(self.store, records[:2])["skipped"], 2)
        dash = metrics.metrics_dashboard(self.store)
        rows = {r["platform"]: r for r in dash["groups"]}
        self.assertEqual(rows["xiaohongshu"]["pillar"], "enterprise_admin_ai")
        self.assertEqual(rows["xiaohongshu"]["content_style"], "模板")
        self.assertIsNone(rows["xiaohongshu"]["views"])
        self.assertEqual(rows["douyin_pet"]["views"], 0)
        self.assertEqual(rows["douyin_pet"]["completion_rate"], 63.5)
        self.assertEqual(len(dash["top"]), 2)
        self.assertNotEqual(dash["top"][0]["id"], dash["bottom"][0]["id"])

    def test_observations_do_not_add_totals_or_overwrite_newer_values(self):
        base = dict(platform="zhihu", title="复盘", external_id="a")
        before = str(self.today - timedelta(days=1))
        items = [{**base, "views": 30, "date": str(self.today)},
                 {**base, "views": 10, "date": before},
                 {**base, "views": 15, "external_id": "b"}]
        metrics.import_metrics(self.store, items)
        self.assertEqual(len(self.store.list_metrics()), 2)
        data = metrics.metrics_dashboard(self.store)
        self.assertEqual(data["groups"][0]["views"], 45)
        self.assertEqual([r["views"] for r in data["trend"]], [10, 45])
        self.assertEqual(len(data["weights"]), 2)
        self.assertEqual(self.store.list_metrics(platform="zhihu")[0]["platform"], "zhihu")

    def test_snapshot_real_counts_only(self):
        path = self.dir / "snapshot.json"
        cfg = replace(self.cfg, perf_snapshot_path=path)
        rows = {"results": {"juejin": [{"title": "复盘", "view_count": "12", "digg_count": 2}]},
                "platforms": {"wechat": {"account_metrics": {"views": 999}}}}
        path.write_text(json.dumps(rows))
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(metrics.sync_metrics(cfg, self.store)["inserted"], 1)
            self.assertEqual(metrics.sync_metrics(cfg, self.store)["skipped"], 1)
            self.assertEqual(self.store.list_metrics()[0]["views"], 12)
            path.write_text("not-json")
            bad = metrics.sync_metrics(cfg, self.store)
        self.assertTrue(bad["ok"])
        self.assertIn("unavailable", bad["collectors"]["snapshot"]["status"])
        self.assertEqual(bad["inserted"], 0)

    def test_dated_snapshot_does_not_overwrite_more_recent_data(self):
        import os

        path = self.dir / "snapshot.json"
        path.write_text(json.dumps([{"platform": "juejin", "title": "话题", "views": 5}]))
        captured = (datetime.now(_CST) - timedelta(days=45)).timestamp()
        os.utime(path, (captured, captured))
        _, rows = metrics._snapshot(replace(self.cfg, perf_snapshot_path=path))
        metrics.import_metrics(self.store, rows)
        self.assertEqual(metrics.metrics_dashboard(self.store)["posts"], 0)
        self.store.record_metrics(platform="juejin", title="话题", views=50)
        metrics.import_metrics(self.store, rows)
        self.assertEqual(self.store.list_metrics()[0]["views"], 50)

    def test_session_filters_expired_and_foreign_entries(self):
        path = self.dir / "health.json"
        config = replace(self.cfg, cookie_status_file=path)
        entry = {"name": next(iter(metrics.REQUIRED_COOKIE_NAMES["juejin"])), "value": object()}
        with patch.dict("os.environ", {}, clear=True), patch("content_platform.studio.publishers._resolve_cookie_storage") as resolver:
            resolver.return_value = None, [{**entry, "expires": 1}, {**entry, "domain": "invalid.example"}]
            self.assertFalse(bool(metrics._session(config, "juejin")[0]))
            resolver.return_value = None, [{**entry, "domain": ".juejin.cn"}]
            self.assertTrue(bool(metrics._session(config, "juejin")[0]))
            path.write_text(json.dumps({"platforms": {"juejin": {"logged_in": False, "days_left": 4}}}))
            self.assertFalse(bool(metrics._session(config, "juejin")[0]))

    def test_article_fetches_and_data_source_isolation(self):
        def serve(url, **kwargs):
            if url.endswith("/query_list"):
                return {"data": [{"article_info": {"title": "实操", "article_id": "1", "user_id": "10",
                                                    "view_count": 210, "digg_count": 16, "collect_count": 8}},
                                 {"article_info": {"title": "别人的内容", "user_id": "11", "view_count": 200}}]}
            if url.endswith("/articles"):
                return {"data": [{"id": "4", "title": "案例", "voteup_count": 5, "comment_count": 6},
                                 {"title": "外部", "author": {"id": "2"}, "comment_count": 80},
                                 {"title": "异常", "voteup_count": -1}]}
            raise TimeoutError("private failure")

        with (patch.object(metrics, "_session", return_value=("", "10")),
              patch.object(metrics, "_read", side_effect=serve),
              patch.object(metrics, "_wechat", side_effect=TimeoutError("private failure"))):
            result = metrics.sync_metrics(self.cfg, self.store)
        self.assertEqual(result["inserted"], 2)
        self.assertNotIn("private failure", str(result))
        self.assertEqual(result["collectors"]["wechat"]["status"], "unavailable:TimeoutError")
        self.assertEqual(self.store.list_metrics(platform="zhihu")[0]["likes"], 5)
        self.assertNotIn("views", self.store.list_metrics(platform="zhihu")[0]["observed"])
        self.assertEqual(self.store.list_metrics(platform="juejin")[0]["saves"], 8)

    def test_wechat_uses_latest_cumulative_detail_only(self):
        def api(url, **kw):
            if url.endswith("/token"):
                return {"access_token": object()}
            if kw["payload"]["begin_date"] != str(self.today - timedelta(days=1)):
                return {"list": []}
            return {"list": [{"msgid": "2_1", "title": "办公",
                              "detail_list": [{"stat_date": str(self.today - timedelta(days=2)), "read_user": 8},
                                              {"stat_date": str(self.today - timedelta(days=1)),
                                               "read_user": 10, "read_finish_rate": 0.321, "comment_count": 4}]}]}
        with patch.object(metrics, "load_env_key_values", return_value={"WECHAT_APP_ID": object(), "WECHAT_APP_SECRET": object()}):
            with patch.object(metrics, "_read", side_effect=api):
                status, rows = metrics._wechat(self.cfg)
                self.assertEqual(status, "ok")
                self.assertEqual(rows[0]["views"], 10)
                self.assertEqual(rows[0]["completion_rate"], 32.1)
            with patch.object(metrics, "_read", side_effect=[{"access_token": object()}, {"errcode": 48001}]):
                self.assertEqual(metrics._wechat(self.cfg), ("statistics_permission_required_48001", []))
            with patch.object(metrics, "_read", return_value={"errcode": 40164}):
                self.assertEqual(metrics._wechat(self.cfg), ("whitelist_required", []))

    def test_no_credentials_no_requests_and_no_draft_engagement(self):
        self.store.record_delivery(job_id="sample", platform="wechat", mode="draft", status="draft_saved")
        with patch.dict("os.environ", {}, clear=True), patch.object(metrics, "_read") as network:
            result = metrics.sync_metrics(self.cfg, self.store)
            network.assert_not_called()
        self.assertEqual(result["inserted"], 0)
        self.assertEqual(result["drafts"]["remote_last_24h"], {"wechat": 1})
        self.assertEqual(result["drafts"]["items"][0]["job_id"], "sample")
        self.assertEqual(result["pillar_weights"], {})

    def test_cookie_days_and_no_redirect(self):
        path = self.dir / "status.json"
        path.write_text(json.dumps({"platforms": {"juejin": {"days_left": 5}, "zhihu": {"days_left": 11}}}))
        result = collect_cookie_warnings(replace(self.cfg, cookie_status_file=path), include_all=True)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIsNone(metrics._NoRedirect().redirect_request(None, None, None, None, None, None))
        with self.assertRaises(ValueError):
            metrics._read("https://invalid.example/redirect")

    def test_archived_dimensions_match_by_job_or_unique_title(self):
        with self.store._tx() as db:
            db.execute("CREATE TABLE studio_archives(job_id TEXT,platform TEXT,detail TEXT)")
            for jid, name in (("j1", "采购"), ("j2", "复盘"), ("j3", "复盘")):
                fields = dict(title=name, pillar="enterprise_admin_ai", content_style="案例", title_pattern="表格")
                db.execute("INSERT INTO studio_archives VALUES(?,?,?)", (jid, "juejin", json.dumps(fields)))
        linked = self.store.record_metrics(platform="juejin", title="采购", views=8)
        self.assertEqual((linked["job_id"], linked["content_style"]), ("j1", "案例"))
        unknown = self.store.record_metrics(platform="juejin", title="复盘", views=9)
        self.assertEqual(unknown["job_id"], "")
        explicit = self.store.record_metrics(platform="juejin", job_id="j3", likes=1)
        self.assertEqual((explicit["title"], explicit["title_pattern"]), ("复盘", "表格"))
        for jid in ("j2", "j3"):
            self.store.record_metrics(platform="juejin", job_id=jid, title="复盘", views=16)
        jobs = {r["job_id"] for r in self.store.list_metrics() if r["title"] == "复盘"}
        self.assertIn("j2", jobs)
        self.assertIn("j3", jobs)

    def test_weekly_strategy_five_elements_and_automatic_idempotence(self):
        for pillar, views in (("enterprise_admin_ai", 1000), ("manufacturing_ai", 5)):
            self.store.record_metrics(platform="wechat", title=pillar, pillar=pillar, views=views,
                                      title_pattern="对照表", content_style="案例讲解")
        initial = strategy.current_strategy(self.cfg, self.store)
        self.assertEqual(initial["source"], "initial")
        with patch.object(strategy, "sync_metrics") as sync:
            doc = strategy.review_week(self.cfg, self.store, automatic=True, use_llm=False)
            again = strategy.review_week(self.cfg, self.store, automatic=True)
            sync.assert_called_once()
        self.assertEqual(doc, again)
        self.assertEqual(doc["version"], initial["version"] + 1)
        self.assertEqual(sum(doc["pillar_mix"].values()), 100)
        self.assertGreater(doc["pillar_mix"]["enterprise_admin_ai"], 30)
        self.assertGreater(doc["pillar_weights"]["enterprise_admin_ai"], 0)
        self.assertLess(doc["pillar_weights"]["manufacturing_ai"], 0)
        self.assertEqual(doc["styles"]["enterprise_admin_ai"]["title_pattern"], "对照表")
        self.assertTrue(doc["experiments"])
        self.assertTrue(doc["topic_pool"])
        slots = [s for day in doc["calendar"].values() for s in day]
        self.assertEqual(set(s["platform"] for s in slots), set(strategy.PLATFORMS))
        self.assertEqual(len(slots), 11)
        self.assertEqual(json.loads((self.dir / "weekly_strategy.json").read_bytes()), doc)
        self.assertEqual(len(list((self.dir / "weekly_strategy_history").glob("*.json"))), 2)

    def test_manual_override_and_optimistic_lock(self):
        active = strategy.current_strategy(self.cfg, self.store)
        edits = {k: dict(v) for k, v in active["styles"].items()}
        edits["douyin_pet"]["title_pattern"] = "观察方法"
        new = strategy.save_strategy(self.cfg, self.store, {"styles": edits})
        self.assertEqual(new["source"], "manual")
        self.assertEqual(strategy.current_strategy(self.cfg, self.store), new)
        self.assertEqual(strategy.strategy_history(self.cfg, self.store), [new, active])
        with self.assertRaises(FileExistsError):
            strategy.save_strategy(self.cfg, self.store, active)
        with self.assertRaises(ValueError):
            strategy.save_strategy(self.cfg, self.store, {"pillar_mix": {}})
        with self.assertRaises(ValueError):
            strategy.save_strategy(self.cfg, self.store, {"calendar": active["calendar"], "auto_publish": True})
        active["calendar"]["monday"][0]["platform"] = "unlisted"
        with self.assertRaises(ValueError):
            strategy.save_strategy(self.cfg, self.store, {"calendar": active["calendar"]})
        self.assertEqual(strategy.current_strategy(self.cfg, self.store), new)

    def test_restore_active_plan_and_preserve_manual_calendar(self):
        active = strategy.current_strategy(self.cfg, self.store)
        path = self.dir / "weekly_strategy.json"
        path.unlink()
        self.assertEqual(strategy.current_strategy(self.cfg, self.store), active)
        self.assertEqual(json.loads(path.read_bytes()), active)
        active["calendar"]["monday"][0]["time"] = "22:22"
        strategy.save_strategy(self.cfg, self.store, {"calendar": active["calendar"]})
        active["experiments"][0]["a"] = "分步讲解"
        new = strategy.save_strategy(self.cfg, self.store, {"experiments": active["experiments"]})
        self.assertEqual(new["calendar"], active["calendar"])
        with patch.object(strategy, "sync_metrics") as sync:
            self.assertEqual(strategy.review_week(self.cfg, self.store, automatic=True, week_start=new["week_start"]), new)
            sync.assert_not_called()

    def test_ai_response_and_offline_fallback(self):
        initial = strategy.current_strategy(self.cfg, self.store)
        fields = {k: initial[k] for k in ("topic_pool", "styles", "experiments")}
        fields["topic_pool"][0]["angle"] = "从单页办公模板开始"
        with patch.object(strategy, "StudioLLMClient") as client:
            client.return_value.complete.return_value = LLMResponse(json.dumps(fields), "fixture", "fixture", 12, 24)
            updated = strategy.review_week(self.cfg, self.store)
            self.assertEqual(updated["source"], "ai")
            self.assertEqual(updated["topic_pool"][0]["angle"], "从单页办公模板开始")
            client.return_value.complete.return_value = LLMResponse('{"topic_pool": []}', "fixture", "fixture")
            self.assertEqual(strategy.review_week(self.cfg, self.store)["source"], "rules")
            client.return_value.complete.side_effect = TimeoutError()
            self.assertEqual(strategy.review_week(self.cfg, self.store)["source"], "rules")

    def test_concurrent_initialization_and_read_only_notes(self):
        def read(_):
            return strategy.current_strategy(self.cfg, StudioLedger(self.cfg.db_path))
        with ThreadPoolExecutor(max_workers=6) as pool:
            plans = list(pool.map(read, range(12)))
        self.assertEqual({plan["version"] for plan in plans}, {1})
        blocked = replace(self.cfg, kmm_notes_dir=self.dir)
        with self.assertRaises(PolicyViolationError):
            strategy.review_week(blocked, self.store, use_llm=False)
        self.assertEqual(len(strategy.strategy_history(self.cfg, self.store)), 1)


if __name__ == "__main__":
    unittest.main()
