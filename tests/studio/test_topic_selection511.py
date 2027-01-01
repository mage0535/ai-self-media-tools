"""Only disposable SQLite databases and fake production stages. No network or shared compute."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform import image_provider
from content_platform.studio import jobs, mcp_server, operations, production, strategy, topic_selection
from content_platform.studio.config import load_studio_config
from content_platform.studio.delivery import CST, DRAFTS
from content_platform.studio.ledger import StudioLedger


class SelectionTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root / "studio", env={"STUDIO_GPU_MODE": "auto"})
        self.db = self.root / "cards.db"
        self.enterContext(patch.dict(os.environ, STUDIO_APPROVED_TOPICS_DB=str(self.db),
                                     STUDIO_APPROVED_TOPICS_DIR=str(self.root),
                                     STUDIO_TRUSTED_SOURCE_HOSTS="docs.example.org"))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("no network")))
        self.enterContext(patch.object(production, "batch_session", side_effect=AssertionError("no GPU")))
        self.conn = self.enterContext(closing(sqlite3.connect(self.db)))
        self.conn.execute("""CREATE TABLE selfmedia_topic_cards(id INTEGER PRIMARY KEY, title TEXT, status TEXT,
            date_cn TEXT, approved_at_cst TEXT, production_authorized INTEGER, source_verified INTEGER,
            evidence_urls TEXT, topic_version TEXT)""")
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.addCleanup(jobs.drain)
        self.plan = strategy.current_strategy(self.cfg, self.ledger)
        self.card = self.insert(8)
        self.version = self.card["topic_version"]
        self.mapping = {"wechat": self.version, "zhihu": self.version}

    def insert(self, identity, *, age=1, **changes):
        stamp = datetime.now(CST) - timedelta(hours=age)
        row = dict(id=identity, title="怎么对照原文核实 AI 摘要？", status="approved_for_media",
                   date_cn=stamp.date().isoformat(), approved_at_cst=stamp.isoformat(),
                   production_authorized=True, source_verified=True,
                   evidence_urls=["https://docs.example.org/plan.html"], topic_version=f"topic-{identity}-v1")
        row.update(changes)
        (self.root / f"topic-{identity}.json").write_text(json.dumps(row))
        with self.conn:
            self.conn.execute("""INSERT OR REPLACE INTO selfmedia_topic_cards VALUES
                (:id,:title,:status,:date_cn,:approved_at_cst,:production_authorized,:source_verified,
                 :evidence_urls,:topic_version)""", dict(row, evidence_urls=json.dumps(row["evidence_urls"])))
        return row

    def preview(self, scope="all", mode="daily"):
        return mcp_server.call_tool("studio_strategy", dict(action="preview", scope=scope, mode=mode), config=self.cfg)

    def request(self, scope="all", mode="daily"):
        plan = self.preview(scope, mode)
        return dict(scope=scope, mode=mode, plan_digest=plan["plan_digest"], account_overrides=self.mapping)

    def submit(self, params):
        return mcp_server.call_tool("studio_run_workflow", params, config=self.cfg, ledger=self.ledger)

    def test_read_only_calendar_matches_execution_without_bootstrap(self):
        fresh = load_studio_config(workspace_dir=self.root / "empty", env={})
        self.insert(9, production_authorized=False)
        self.insert(10, status="proposed")
        self.insert(11, age=180)
        self.insert(12, age=-1)
        self.insert(13, title="请联系 user@example.org")
        self.insert(14, source_verified=False, production_authorized=False, evidence_urls=[])
        with self.conn:
            self.conn.execute("UPDATE selfmedia_topic_cards SET evidence_urls=NULL WHERE id=14")
        before = self.db.read_bytes()
        with (patch.object(mcp_server, "StudioLedger", side_effect=AssertionError),
              patch.object(jobs, "enqueue", side_effect=AssertionError)):
            empty = mcp_server.call_tool("studio_strategy", {"action": "preview", "scope": "all"}, config=fresh)
            self.assertFalse(empty["ok"])
            self.assertFalse(fresh.db_path.exists())
            plan, today = self.preview(), self.preview("today")
        self.assertTrue(plan["ok"])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(mcp_server.TOOLS), 16)
        self.assertRegex(plan["plan_digest"], "^[0-9a-f]{64}$")
        self.assertNotEqual(plan["plan_digest"], today["plan_digest"])
        self.assertEqual(len(plan["slots"]), 11)
        self.assertTrue(all(s["alternative"] and s["tier"] == "周策略未分层" for s in plan["slots"]))
        expected = {s["platform"]: s["topic"] for day in self.plan["calendar"].values() for s in day}
        self.assertEqual({s["platform"]: s["topic"] for s in plan["slots"]}, expected)
        self.assertEqual({c["id"]: c["production_authorized"] for c in plan["options"]},
                         {8: True, 9: False, 14: False})
        self.assertNotIn("docs.example.org", json.dumps(plan))

    def test_latest_twenty_and_untrusted_or_off_calendar_requests(self):
        params = self.request()
        with patch.object(jobs._POOL, "submit") as submit:
            for invalid in ({"douyin_pet": self.version}, {"unknown": self.version}, {"wechat": "topic-8-v2"},
                            {"wechat": {"topic": "forged"}}, {"wechat": ""}, {}, None):
                with self.subTest(invalid=invalid):
                    self.assertFalse(self.submit(dict(params, account_overrides=invalid))["ok"])
            self.assertFalse(self.submit(dict(params, topic="全局单题"))["ok"])
            self.assertFalse(self.submit(dict(scope="all", account_overrides=self.mapping))["ok"])
            self.assertFalse(self.submit(self.request("today"))["ok"])
            for i in range(20, 41):
                self.insert(i, age=0)
            self.assertEqual(len(self.preview()["options"]), 20)
            submit.assert_not_called()
            # Twenty newer cards hide this one from the menu. They do not withdraw its approval.
            self.assertIsNone(self.submit(params).get("error"))

    def test_file_database_and_official_sources_must_agree(self):
        params = self.request()
        with patch.object(jobs._POOL, "submit") as submit:
            for change in (dict(production_authorized=False), dict(source_verified=False),
                           dict(evidence_urls=["https://untrusted.example.org/article"]),
                           dict(evidence_urls=[]), dict(age=200), dict(status="pending")):
                self.insert(8, **change)
                self.assertEqual(self.submit(params)["error"], "topic_not_authorized")
            self.insert(8)
            with self.conn:
                self.conn.execute("UPDATE selfmedia_topic_cards SET title='变更后的标题'")
            self.assertEqual(self.submit(params)["error"], "topic_not_authorized")
            submit.assert_not_called()

    def test_day_mode_strategy_and_idempotency_are_bound(self):
        params = dict(self.request(), client_request_id="original")
        with patch.object(jobs._POOL, "submit") as submit:
            self.assertEqual(self.submit(dict(params, mode="acceptance"))["error"], "plan_changed")
            with patch.object(topic_selection, "datetime") as clock:
                clock.now.return_value = datetime.now(CST) + timedelta(days=1)
                self.assertEqual(self.submit(params)["error"], "plan_changed")
            first = self.submit(params)["workflow_id"]
            reverse = dict(reversed(list(self.mapping.items())))
            self.assertEqual(self.submit(dict(params, account_overrides=reverse))["workflow_id"], first)
            other = dict(params, account_overrides={"wechat": self.version})
            self.assertEqual(self.submit(other)["error"], "client_request_conflict")
            self.assertNotEqual(self.submit(dict(other, client_request_id="other"))["workflow_id"], first)
            strategy.save_strategy(self.cfg, self.ledger, {"styles": self.plan["styles"]})
            self.assertEqual(self.submit(params)["workflow_id"], first)
            self.assertEqual(self.submit(dict(params, account_overrides={"zhihu": self.version},
                                              client_request_id="new"))["error"], "plan_changed")
            self.assertEqual(submit.call_count, 2)

    def stages(self, *, before=None, during=None, blocked=None):
        self.seen, self.sent = {}, []

        def prepare(_cfg, **kwargs):
            name = kwargs.get("platform") or kwargs["platforms"][0]
            self.seen[name] = kwargs
            if before and name == "wechat":
                before()
            failed = blocked and name == "wechat"
            result = dict(job_id="a" * 12, gate_passed=not failed)
            if failed:
                result.update(blocked)
            return Mock(ready=not failed, result=result, error=None)

        def deliver(*args, **kwargs):
            name = args[4] if len(args) > 4 else args[0]
            self.sent.append(name)
            return dict(ok=True, job_id="a" * 12, status="manual_pack_ready", archive_status="verified")

        self.enterContext(patch.object(operations, "_preflight", return_value=""))
        self.enterContext(patch.object(operations, "compose_master_and_adaptations", side_effect=prepare))
        self.enterContext(patch.object(operations, "build_video_pack", side_effect=prepare))
        self.enterContext(patch.object(operations, "_deliver_video", side_effect=deliver))
        self.enterContext(patch.object(operations, "push_platform_draft", side_effect=deliver))
        return self.enterContext(patch.object(production, "run_batch", side_effect=during))

    def run_job(self, params):
        wid = self.submit(params)["workflow_id"]
        jobs.drain()
        return jobs.job_status(self.ledger, wid)

    def test_only_the_two_authorized_accounts_change_and_checkpoints_bind_them(self):
        self.stages()
        result = self.run_job(self.request())
        self.assertEqual(len(self.seen), 11)
        plan = {s["platform"]: s["topic"] for s in self.preview()["slots"]}
        for name, options in self.seen.items():
            self.assertEqual(options["topic"], self.card["title"] if name in self.mapping else plan[name])
            if name in self.mapping:
                self.assertFalse(options["_calendar"])
                self.assertEqual(list(options["evidence_urls"]), self.card["evidence_urls"])
            elif name in DRAFTS or name == "xiaohongshu":
                self.assertTrue(options["_calendar"])
        with self.ledger._tx() as db:
            rows = db.execute("SELECT platform,context FROM studio_preparation WHERE workflow_id=?",
                              (result["workflow_id"],)).fetchall()
        self.assertEqual({p for p, c in rows if "override_digest" in c}, self.mapping.keys())
        self.assertFalse(any("docs.example.org" in c for _, c in rows))

    def test_today_uses_only_a_scheduled_account(self):
        self.stages()
        today = self.preview("today")
        name = next(s["platform"] for s in today["slots"] if s["platform"] != "douyin_pet")
        self.run_job(dict(self.request("today"), account_overrides={name: self.version}))
        self.assertEqual(self.seen[name]["topic"], self.card["title"])
        self.assertEqual(set(self.seen), {s["platform"] for s in today["slots"]})

    def test_revocation_before_delivery(self):
        def revoke(*_):
            with closing(sqlite3.connect(self.db)) as conn, conn:
                conn.execute("UPDATE selfmedia_topic_cards SET production_authorized=0")
        batch = self.stages(during=revoke)
        self.run_job(self.request())
        batch.assert_called_once()
        self.assertTrue(self.sent)
        self.assertTrue(set(self.mapping).isdisjoint(self.sent))

    def test_revoke_during_preparation_stops_before_gpu(self):
        def revoke():
            (self.root / "topic-8.json").unlink()
        batch = self.stages(before=revoke)
        result = self.run_job(self.request())
        batch.assert_not_called()
        self.assertFalse(self.sent)
        self.assertEqual(result["result"]["error"], "confirmation_invalid")

    def test_preparation_failure_reaches_progress_and_terminal_summary(self):
        result = {"gates": {"master_draft": {"passed": False, "gates": {
            "depth": {"passed": False, "chars": 730, "findings": [{"kind": "word_count"}]}}}}}
        self.stages(blocked=result)
        job = self.run_job(self.request(mode="acceptance"))
        row = next(i for i in job["result"]["items"] if i["platform"] == "wechat")
        event = next(e for e in job["progress"]["events"] if e["stage"] == "prepare" and e["state"] == "blocked")
        self.assertEqual(row["prepare_error"], event["error"])
        self.assertIn("word_count", row["prepare_error"])
        for key in ("body_chars", "min_chars", "max_chars"):
            self.assertEqual(row[key], event[key])
        self.assertEqual(event["body_chars"], 730)

    def history(self, platform, topic, *, title=None, status="draft_saved"):
        job = "old-" + platform
        folder = self.cfg.workspace_dir / job
        folder.mkdir(exist_ok=True)
        packet = folder / (platform + "_draft_packet.json")
        packet.write_text(json.dumps(dict(platform=platform, draft_only=True, title=title or topic,
                                          markdown="分析工具开源和使用细节，从原始要求开始。")))
        with self.ledger._tx() as db:
            db.execute("INSERT INTO studio_jobs(id,topic,pillar,status,bundle_dir,created_at) VALUES(?,?,?,?,?,?)",
                       (job, topic, "p", status, str(folder), "2021-01-01"))
            db.execute("""INSERT INTO studio_deliveries(id,job_id,platform,mode,status,artifact_path,created_at)
                          VALUES(?,?,?,?,?,?,?)""", (job, job, platform, "draft", status, str(packet), "2021-01-01"))

    def test_auto_replace_old_draft_bind_at_confirmation_and_execution(self):
        old = self.preview()
        topics = {s["platform"]: s["topic"] for s in old["slots"]}
        self.history("juejin", topics["juejin"] + "！", title="原来的标题已经改写过")
        new = self.preview()
        changed = [r for r in new["slots"] if r["topic"] != topics[r["platform"]]]
        self.assertEqual([r["platform"] for r in changed], ["juejin"])
        self.assertIn(changed[0]["tier"], (1, 2, 3))
        params = dict(scope="all", mode="daily", plan_digest=old["plan_digest"])
        self.assertEqual(self.submit(params)["error"], "plan_changed")
        self.stages()
        self.run_job(dict(params, plan_digest=new["plan_digest"]))
        self.assertEqual(self.seen["juejin"]["topic"], changed[0]["topic"])
        self.assertEqual(self.seen["douyin_pet"]["topic"], topics["douyin_pet"])

    def test_saved_title_and_exhausted_pool_cannot_bypass_or_duplicate(self):
        topic = next(s["topic"] for s in self.preview()["slots"] if s["platform"] == "wechat")
        self.history("wechat", self.card["title"], title=topic, status="draft_saved")
        with patch.object(topic_selection.recommendations, "recommend", side_effect=OSError), \
                patch.object(jobs._POOL, "submit") as submit:
            preview = self.preview()
            self.assertTrue(next(s for s in preview["slots"] if s["platform"] == "wechat")["blocked"])
            params = dict(scope="all", mode="daily", plan_digest=preview["plan_digest"])
            strict = self.preview(mode="acceptance")
            self.assertEqual(self.submit(dict(params, mode="acceptance", plan_digest=strict["plan_digest"]))["error"],
                             "duplicate_draft")
            slots, _ = topic_selection.selection(self.cfg, self.plan, "all", datetime.now(CST).date())
            self.assertEqual(topic_selection.resolve(self.cfg, self.plan, slots, "all", "daily",
                                                     params["plan_digest"], {}, repair=["kuaishou"]), {})
            with self.assertRaisesRegex(topic_selection.SelectionError, "invalid_account_overrides"):
                topic_selection.resolve(self.cfg, self.plan, slots, "all", "daily",
                                        params["plan_digest"], self.mapping, repair=["kuaishou"])
            self.assertEqual(self.submit(dict(params, account_overrides=self.mapping))["error"], "duplicate_draft")
            submit.assert_not_called()

    def test_daily_exhausted_pool_excludes_both_draft_and_video_from_production(self):
        topics = {s["platform"]: s["topic"] for s in self.preview()["slots"]}
        self.history("wechat", topics["wechat"])
        self.history("douyin_pet", topics["douyin_pet"], status="manual_pack_ready")
        self.stages()
        with patch.object(topic_selection.recommendations, "recommend", side_effect=OSError):
            plan = self.preview()
            params = dict(scope="all", mode="daily", plan_digest=plan["plan_digest"])
            result = self.run_job(params)["result"]
            errors = {i["platform"]: i["error"] for i in result["items"] if i["status"] == "blocked"}
            self.assertEqual(errors, {"wechat": "duplicate_draft", "douyin_pet": "duplicate_delivery"})
            self.assertEqual(set(self.seen), topics.keys() - errors.keys())
            self.assertEqual(set(self.sent), set(self.seen))
            self.assertNotIn("douyin_pet", operations._preflight.call_args.kwargs["wan_accounts"])
            self.seen.clear()
            self.sent.clear()
            result = self.run_job(dict(scope="all", mode="daily"))["result"]
            self.assertEqual(set(self.seen), topics.keys() - errors.keys())
            self.assertEqual(set(self.sent), set(self.seen))

    def test_night_excludes_exhausted_gpu_and_new_pending_write_still_blocks(self):
        topics = {s["platform"]: s["topic"] for s in self.preview()["slots"]}
        self.history("wechat", topics["wechat"])
        self.history("douyin_pet", topics["douyin_pet"], status="manual_pack_ready")
        self.stages()
        with patch.object(topic_selection.recommendations, "recommend", side_effect=OSError):
            plan = self.preview()
            needed = [s["platform"] for s in plan["slots"] if s["compute"] == "gpu" and not s.get("blocked")]
            due = datetime.now(CST).replace(hour=0, minute=10, second=0, microsecond=0)
            if due <= datetime.now(CST):
                due += timedelta(days=1)
            args = dict(scope="all", mode="daily", plan_digest=plan["plan_digest"], production_part="articles",
                        schedule_policy="split", schedule_gpu=needed, schedule_id="night-" + "f"*32,
                        client_request_id="exhausted", schedule_due=int(due.timestamp()),
                        schedule_timezone="Asia/Shanghai", plan_date=plan["business_date"])
            self.assertEqual(self.submit(dict(args, schedule_gpu=needed + ["douyin_pet"]))["error"], "plan_changed")
            day = self.run_job(args)["result"]
            self.assertEqual(set(self.seen), topics.keys() - {"wechat", "douyin_pet"} - set(needed))
            self.assertEqual(set(self.sent), set(self.seen))
            self.assertEqual({i["platform"] for i in day["items"] if i["status"] == "blocked"}, {"wechat", "douyin_pet"})
            slots, _ = topic_selection.selection(self.cfg, self.plan, "all", datetime.now(CST).date())
            with self.ledger._tx() as db:
                db.execute("UPDATE studio_deliveries SET status='unconfirmed' WHERE platform='wechat'")
            with self.assertRaisesRegex(topic_selection.SelectionError, "reconcile_required"):
                topic_selection.scheduled_accounts(self.cfg, slots, {})

    def test_pending_cannot_be_displaced_by_fresh_reserves_or_override(self):
        topic = next(s["topic"] for s in self.preview()["slots"] if s["platform"] == "wechat")
        self.history("wechat", topic, status="unconfirmed")
        preview = self.preview()
        row = next(s for s in preview["slots"] if s["platform"] == "wechat")
        self.assertEqual((row["reason"], row["alternative"]), ("reconcile_required", ""))
        params = dict(scope="all", mode="daily", plan_digest=preview["plan_digest"])
        with patch.object(jobs._POOL, "submit") as submit:
            self.assertEqual(self.submit(params)["error"], "reconcile_required")
            self.assertEqual(self.submit(dict(params, account_overrides=self.mapping))["error"], "reconcile_required")
            submit.assert_not_called()

    def test_identified_history_is_excluded_without_resending_or_certifying_it(self):
        topic = next(s["topic"] for s in self.preview()["slots"] if s["platform"] == "wechat")
        self.history("wechat", topic, status="unconfirmed")
        with self.ledger._tx() as db:
            db.execute("UPDATE studio_deliveries SET external_id='wechat:old' WHERE job_id='old-wechat'")
        preview = self.preview()
        row = next(s for s in preview["slots"] if s["platform"] == "wechat")
        self.assertFalse(row.get("blocked"))
        self.assertNotIn(topic, [row["topic"], *row["alternative"].split("；")])
        with self.ledger._tx() as db:
            self.assertTrue(topic_selection._duplicate(db, self.cfg, "wechat", topic))
            self.assertEqual(db.execute("SELECT status FROM studio_deliveries").fetchone()[0], "unconfirmed")

    def test_cross_midnight_preserves_confirmed_calendar_not_expired_authority(self):
        params = self.request()
        day = datetime.now(CST).date()
        slots, _ = topic_selection.selection(self.cfg, self.plan, "all", day)
        with patch.object(topic_selection, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(CST) + timedelta(days=1)
            checked = topic_selection.resolve(self.cfg, self.plan, slots, "all", "daily",
                                              params["plan_digest"], self.mapping, started_on=day)
            self.assertEqual(set(checked), set(self.mapping))
            clock.now.return_value += timedelta(days=7)
            with self.assertRaisesRegex(topic_selection.SelectionError, "topic_not_authorized"):
                topic_selection.resolve(self.cfg, self.plan, slots, "all", "daily",
                                        params["plan_digest"], self.mapping, started_on=day)

    def test_manual_history_reserves_and_languages(self):
        slots = self.preview()["slots"]
        for s in slots:
            if s["platform"] not in DRAFTS:
                self.history(s["platform"], s["topic"], status="manual_pack_ready")
        after, shown = topic_selection.selection(self.cfg, self.plan, "all", datetime.now(CST).date())
        self.assertEqual(sum(s.get("replaced") == "duplicate_delivery" for s in after), 8)
        seen = set()
        for s, visible in zip(after, shown, strict=True):
            name = s["platform"]
            choices = s["fallbacks"]
            self.assertEqual(len(choices), 2)
            self.assertEqual(visible["alternative"].split("；"), [x["topic"] for x in choices])
            for x in choices:
                self.assertEqual((x["platform"], x["pillar"]), (name, strategy._ACCOUNT_LANE[name]))
                self.assertEqual(x["topic"].isascii(), name in strategy.ENGLISH)
                self.assertNotIn(x["topic"], seen)
                seen.add(x["topic"])
                strategy.check_lane(name, x["topic"])

    def test_only_local_editorial_faults_use_reserves(self):
        from content_platform.studio.preparation import fallback_reason

        self.assertEqual(fallback_reason({"error": "duplicate_draft", "reconcile_required": True}), "")
        for reason in ("tts_connect_timeout", "prior_draft_unverifiable", "reconcile_required", "speech_failed",
                       "checkpoint_invalid", "unauthorized", "approved_topic_required", "visual_prompt_rejected"):
            self.assertFalse(fallback_reason({"error": reason}))
        for key in ("enterprise_pii", "pet_safety", "platform_compliance", "ai_compliance", "authenticity"):
            self.assertFalse(fallback_reason({"gates": {"gates": {key: {"passed": False},
                                                                    "depth": {"passed": False}}}}))
        for code in ("zhihu_evidence_required", "duplicate_draft"):
            self.assertEqual(fallback_reason({"error": code}), code)
        self.assertTrue(fallback_reason({"gates": {"master_draft": {"gates": {"depth": {"passed": False}}}}}))

    def test_independent_topic_repair_limits_and_pointed_authority(self):
        from collections import defaultdict
        from content_platform.studio import checkpoints

        self.stages()
        attempts = defaultdict(list)
        closed = []
        reason = "invalid_motion scenes[2].prompt position_conflicts_with_pose"

        def prepare(_cfg, **kw):
            name = kw.get("platform") or kw["platforms"][0]
            attempts[name].append(kw["topic"])
            problem = {}
            if name == "douyin_pet" and len(attempts[name]) < 3:
                problem = dict(error="storyboard:" + reason, storyboard_issues=[{"error": reason}])
            elif name == "douyin_pet":
                checkpoints.save({"test": True})
            elif name == "bilibili":
                problem = dict(error="speech_failed")
            elif name in ("wechat", "juejin", "zhihu"):
                problem = dict(error="duplicate_draft", gates={})
            result = dict(job_id="a" * 12, gate_passed=not problem, **problem)
            return Mock(ready=not problem, result=result, error=None, close=lambda: closed.append(name))

        request = self.request()
        with patch.object(operations, "compose_master_and_adaptations", side_effect=prepare), \
                patch.object(operations, "build_video_pack", side_effect=prepare):
            job = self.run_job(request)
        self.assertEqual(len(attempts), 11)
        self.assertEqual(sorted(closed), ["douyin_pet"] * 2 + ["juejin"] * 2)
        for name, topics in attempts.items():
            count = 3 if name in ("douyin_pet", "juejin") else 1
            self.assertEqual(len(topics), count)
            self.assertEqual(len(set(topics)), count)
        events = [e for e in job["progress"]["events"] if e["stage"] == "topic_fallback"]
        self.assertEqual(sorted((e["platform"], e["attempt"]) for e in events),
                         [(p, i) for p in ("douyin_pet", "juejin") for i in (1, 2)])
        self.assertNotIn(self.card["title"], json.dumps(events, ensure_ascii=False))
        with self.ledger._tx() as db:
            row = db.execute("SELECT payload FROM studio_preparation WHERE workflow_id=? AND platform=?",
                             (job["workflow_id"], "douyin_pet")).fetchone()
            self.assertEqual(json.loads(row[0])["fallback"], 2)
        self.assertIn("douyin_pet", self.sent)

    def test_old_version_without_confirmed_fallback_blocked(self):
        old = self.request()
        day = datetime.now(CST).date()
        stale = topic_selection.slots_for(self.plan, "all", day)
        old["plan_digest"] = topic_selection._binding(self.plan, "all", "daily", day, stale)
        with patch.object(jobs._POOL, "submit") as submit:
            self.assertEqual(self.submit(old)["error"], "plan_changed")
            submit.assert_not_called()

    def test_schedule_window_is_bound_at_submission_and_execution(self):
        from zoneinfo import ZoneInfo
        from content_platform.studio import nightly

        day = datetime.now(CST).replace(hour=12, minute=0, second=0, microsecond=0)
        local = ZoneInfo("America/Los_Angeles")
        due = day.astimezone(local).replace(hour=0, minute=10) + timedelta(days=1)
        self.assertEqual(due.astimezone(CST).date(), day.date())
        params = dict(self.request(), production_part="articles", plan_date=day.date().isoformat(),
                      schedule_id="night-"+"a"*32, schedule_timezone=local.key,
                      schedule_due=int(due.timestamp()), client_request_id="register")
        video = dict(params, production_part="videos", client_request_id="run")
        now = day

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        with patch.object(jobs._POOL, "submit") as submit, patch.object(nightly, "datetime", Clock):
            for key in ("schedule_due", "schedule_timezone"):
                invalid = params.copy()
                invalid.pop(key)
                self.assertEqual(self.submit(invalid)["error"], "invalid_schedule")
            for bad in (dict(schedule_due=True), dict(schedule_due=params["schedule_due"]+1),
                        dict(schedule_timezone="UTC"), dict(schedule_due=params["schedule_due"]+3*86400),
                        dict(schedule_due=int(due.replace(hour=12).timestamp()))):
                self.assertEqual(self.submit(dict(params, **bad))["error"], "invalid_schedule")
            submit.assert_not_called()
            registered = self.submit(params)["workflow_id"]
            with self.ledger._tx() as db:
                db.execute("UPDATE studio_workflow_jobs SET status='succeeded' WHERE job_id=?", (registered,))
            now = due - timedelta(seconds=1)
            self.assertEqual(self.submit(video)["error"], "outside_nightly_window")
            now = due + timedelta(minutes=4)
            tamper = dict(video, schedule_due=params["schedule_due"]+60)
            self.assertEqual(self.submit(tamper)["error"], "schedule_not_ready")
            wid = self.submit(video)["workflow_id"]
            self.assertEqual(self.submit(video)["workflow_id"], wid)
            self.assertEqual(self.submit(tamper)["error"], "client_request_conflict")
            self.assertEqual(submit.call_count, 2)
            key = topic_selection.digest(params["schedule_id"])
            rest = ("videos", params["plan_date"], "all", params["plan_digest"], self.mapping)
            when = (params["schedule_due"], local.key)
            self.assertEqual(len(nightly.snapshot(self.ledger, key, wid, *rest, *when)), 11)
            with self.assertRaisesRegex(ValueError, "schedule_not_authorized"):
                nightly.snapshot(self.ledger, key, wid, *rest, tamper["schedule_due"], local.key)
            now = due + timedelta(minutes=15)
            with self.assertRaisesRegex(ValueError, "outside_nightly_window"):
                nightly.snapshot(self.ledger, key, wid, *rest, *when)

    def test_legacy_low_peak_cannot_skip_five_after_slow_preparation(self):
        from zoneinfo import ZoneInfo
        from content_platform.studio import gpu_worker, nightly

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        for zone in ("America/Los_Angeles", "Asia/Shanghai"):
            due = datetime(2030, 3, 10, 4, 55, tzinfo=ZoneInfo(zone))
            day = due.astimezone(CST).date().isoformat()
            params = dict(production_part="videos", plan_date=day, schedule_timezone=zone,
                          schedule_due=int(due.timestamp()))
            session = gpu_worker.Session(self.cfg)
            now = due
            with self.subTest(zone=zone), patch.object(nightly, "datetime", Clock), \
                    patch.object(gpu_worker.subprocess, "run") as run, patch.object(session, "_live", return_value=90):
                self.assertEqual(nightly.window("videos", day, int(due.timestamp()), zone).isoformat(), day)
                for minute in range(56, 60):
                    with self.assertRaisesRegex(ValueError, "invalid_night_slot"):
                        nightly.window("articles", day, int(due.replace(minute=minute).timestamp()), zone)

                def prepare(*args, **kwargs):
                    nonlocal now
                    self.assertTrue(nightly.may_wake())
                    now += timedelta(minutes=5)
                    with self.assertRaisesRegex(ValueError, "outside_nightly_window"):
                        nightly.window("videos", day, int(due.timestamp()), zone)
                    with self.assertRaisesRegex(gpu_worker.Unavailable, "outside_nightly_window"):
                        session.open()
                    with self.assertRaisesRegex(gpu_worker.Unavailable, "outside_nightly_window"):
                        session._control("start", {b"starting"})
                    run.assert_not_called()
                    self.assertFalse(session.wake_sent)
                    # Work already in progress may still reach readiness or release.
                    run.return_value = Mock(returncode=0, stdout=b"ready")
                    self.assertEqual(session._control("ready", {b"ready"}), b"ready")

                with patch.object(operations, "run_workflow", side_effect=prepare):
                    jobs._execute(self.cfg, self.ledger, "all", params)
                # The single-threaded executor must not retain the previous batch's restriction.
                self.assertTrue(nightly.may_wake())
                run.return_value = Mock(returncode=0, stdout=b"starting")
                self.assertEqual(session._control("start", {b"starting"}), b"starting")

    def test_nightly_day_replay_next_day_binding_and_wrong_owner(self):
        from content_platform.studio import nightly
        now = datetime.now(CST)
        args = dict(self.request(), production_part="articles", schedule_id="night-"+"b"*32,
                    plan_date=now.date().isoformat(), client_request_id="day-1")
        video = dict(args, production_part="videos", client_request_id="night-1")
        with patch.object(jobs._POOL, "submit") as submit:
            day = self.submit(args)["workflow_id"]
            self.assertEqual(self.submit(args)["workflow_id"], day)
            self.assertEqual(self.submit(video)["error"], "outside_nightly_window")
            due = (now + timedelta(days=1)).replace(hour=2, minute=0)
            with patch.object(nightly, "datetime") as clock:
                clock.now.return_value = due
                self.assertEqual(self.submit(video)["error"], "schedule_not_ready")
                with self.ledger._tx() as db:
                    db.execute("UPDATE studio_workflow_jobs SET status='succeeded' WHERE job_id=?", (day,))
                self.assertEqual(self.submit(dict(video, account_overrides={"wechat":self.version}))["error"],
                                 "schedule_not_ready")
                wid = self.submit(video)["workflow_id"]
                self.assertNotEqual(day, wid)
                self.assertEqual(self.submit(video)["workflow_id"], wid)
                key = topic_selection.digest(args["schedule_id"])
                rest = ("videos", args["plan_date"], "all", args["plan_digest"], self.mapping)
                with self.assertRaisesRegex(ValueError, "schedule_not_authorized"):
                    nightly.snapshot(self.ledger, key, day, *rest)
                self.assertEqual(len(nightly.snapshot(self.ledger, key, wid, *rest)), 11)
                clock.now.return_value = due + timedelta(minutes=15)
                with self.assertRaisesRegex(ValueError, "outside_nightly_window"):
                    nightly.snapshot(self.ledger, key, wid, *rest)
            self.assertEqual(submit.call_count, 2)

    def test_split_compute_and_route_binding(self):
        from content_platform.studio import nightly

        plan = self.preview()
        routes = {s["platform"]: s["compute"] for s in plan["slots"]}
        self.assertEqual(list(routes.values()).count("article"), 4)
        self.assertEqual(routes["douyin_pet"], "gpu")
        self.assertEqual({p for p, r in routes.items() if r == "cpu"} - {"kuaishou"},
                         {"tiktok", "youtube_shorts", "bilibili", "shipinhao", "douyin_ai"})
        needed = sorted(k for k, v in routes.items() if v == "gpu")
        due = datetime.now(CST).replace(hour=0, minute=10, second=0, microsecond=0)
        if due <= datetime.now(CST):
            due += timedelta(days=1)
        args = dict(self.request(), production_part="articles", schedule_policy="split",
                    schedule_gpu=needed, schedule_id="night-" + "b"*32, client_request_id="split-day",
                    schedule_due=int(due.timestamp()), schedule_timezone="Asia/Shanghai",
                    plan_date=plan["business_date"])
        self.stages()
        with patch.object(jobs._POOL, "submit") as submit:
            self.assertEqual(self.submit(dict(args, schedule_gpu=[]))["error"], "plan_changed")
            # Any video account may need the GPU, but only the accounts the plan chose.
            self.assertEqual(self.submit(dict(args, schedule_gpu=["tiktok"]))["error"], "plan_changed")
            self.assertEqual(self.submit(dict(args, schedule_gpu=["wechat"]))["error"], "invalid_schedule")
            submit.assert_not_called()
        day = self.run_job(args)
        self.assertEqual(set(self.seen), set(routes) - set(needed))
        self.assertEqual(len(day["result"]["items"]), 11 - len(needed))
        self.assertNotIn("douyin_pet", self.sent)
        night = dict(args, production_part="videos", client_request_id="split-night")
        clock = due + timedelta(hours=3)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.astimezone(tz)

        with patch.object(nightly, "datetime", Clock), patch.object(jobs._POOL, "submit") as submit:
            self.assertEqual(self.submit(dict(night, schedule_policy="night"))["error"], "schedule_not_ready")
            wrong = ["douyin_pet"] if len(needed) == 2 else ["douyin_pet", "kuaishou"]
            self.assertEqual(self.submit(dict(night, schedule_gpu=wrong))["error"], "schedule_not_ready")
            self.assertNotEqual(self.submit(night)["workflow_id"], day["workflow_id"])
            self.assertEqual(submit.call_count, 1)

    def test_elastic_window_respects_local_cutoff_and_budget_before_start(self):
        from zoneinfo import ZoneInfo
        from content_platform.studio import nightly, gpu_worker

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        for zone in ("America/Los_Angeles", "Asia/Shanghai"):
            due = datetime(2030, 3, 10, 0, 10, tzinfo=ZoneInfo(zone))
            now = due.replace(hour=4, minute=55)
            day = due.astimezone(CST).date().isoformat()
            args = dict(schedule_timezone=zone, schedule_due=int(due.timestamp()), schedule_policy="night",
                        schedule_gpu=["douyin_pet", "kuaishou"])
            with self.subTest(zone=zone), patch.object(nightly, "datetime", Clock):
                with nightly.wake_window(dict(args, production_part="articles")):
                    self.assertFalse(nightly.may_wake(2700))
                with nightly.wake_window(dict(args, production_part="videos")):
                    self.assertEqual(nightly.window("videos", day, args["schedule_due"], zone, "night").isoformat(), day)
                    self.assertFalse(nightly.may_wake(200))
                    self.assertTrue(nightly.may_wake(2700))
                    now += timedelta(minutes=5)
                    self.assertFalse(nightly.may_wake(2700))
                    with self.assertRaisesRegex(ValueError, "outside_nightly_window"):
                        nightly.window("videos", day, args["schedule_due"], zone, "night")
                    session = gpu_worker.Session(self.cfg)
                    with patch.object(session, "_live", return_value=2700), patch.object(gpu_worker.subprocess, "run") as call:
                        with self.assertRaisesRegex(gpu_worker.Unavailable, "outside_nightly_window"):
                            session._control("start", {b"starting"})
                        call.assert_not_called()
                        self.assertFalse(session.wake_sent)
                self.assertTrue(nightly.may_wake())

    def test_isolate_daily_access_failure_but_never_bypass_shared_safety(self):
        from content_platform.studio import articles, config, draft_media, ledger, poster, publishers
        root = self.root / "composition"
        root.mkdir()
        (root / "index.jsx").touch()
        preflight = operations._preflight
        batch = self.stages()
        operations._preflight.side_effect = preflight
        with (patch.dict(os.environ, STUDIO_REMOTION_DIR=str(root)),
              patch("shutil.which", return_value="fake"),
              patch("os.access", return_value=True),
              patch.object(articles, "zhihu_source_ready", return_value=True),
              patch.object(poster, "vision_route"),
              patch.object(publishers, "_wechat_qr_hash", return_value=True),
              patch.object(draft_media, "official_target", return_value="valid"),
              patch.object(publishers, "check_wechat_token_health", return_value={"ok": False}),
              patch.object(ledger, "collect_cookie_warnings", return_value={
                  "items": [dict(platform=p, days_left=10) for p in ("juejin", "zhihu")]}),
              patch.object(publishers, "_resolve_cookie_storage", return_value=(True, True)),
              patch.object(config, "delivery_remote", return_value="archive"),
              patch("subprocess.run", return_value=Mock(returncode=0, stdout=b'{"IsDir":true}')) as probe):
            job = self.run_job(self.request())
            self.assertEqual(job["status"], "partial")
            self.assertNotIn("wechat", self.seen)
            self.assertNotIn("wechat", self.sent)
            self.assertEqual(len(self.seen), 10)
            row = next(x for x in job["result"]["items"] if x["platform"] == "wechat")
            self.assertEqual(row["error"], "wechat_access_unavailable")
            self.seen.clear()
            self.sent.clear()
            batch.reset_mock()
            strict = self.run_job(self.request(mode="acceptance"))
            self.assertEqual(strict["status"], "failed")
            self.assertFalse(self.seen or self.sent)
            batch.assert_not_called()
            probe.return_value.returncode = 1
            self.assertEqual(preflight(self.cfg, {"wechat", "douyin_ai"}, isolated={}), "archive_unavailable")
            with patch.object(articles, "zhihu_source_ready", return_value=False):
                isolated = {}
                probe.return_value.returncode = 0
                self.assertEqual(preflight(self.cfg, {"zhihu", "douyin_ai"}, isolated=isolated), "")
                self.assertEqual(isolated, {"zhihu": "zhihu_evidence_required"})
                self.assertEqual(preflight(self.cfg, {"zhihu", "douyin_ai"}, isolated={}, external=True),
                                 "zhihu_evidence_required")

    def test_card_disabled_daily_prepares_a_pet_film_when_a_footage_library_is_set(self):
        from dataclasses import replace

        self.cfg = replace(self.cfg, gpu_mode="off", require_wan_motion=True)
        self.stages()
        planned = self.preview()["slots"]
        self.assertIn("douyin_pet", wan := {row["platform"] for row in planned if row["compute"] == "gpu"})
        with patch.object(image_provider, "stock_video_providers", return_value=["pexels"]):
            self.run_job(self.request())
        self.assertEqual(set(self.seen) & wan, {"douyin_pet"})
        self.assertEqual(operations._preflight.call_args.kwargs["wan_accounts"], set())

    def test_card_disabled_daily_continues_demo_and_article_without_wan(self):
        from dataclasses import replace

        self.cfg = replace(self.cfg, gpu_mode="off", require_wan_motion=True)
        self.stages()
        planned = self.preview()["slots"]
        wan = {row["platform"] for row in planned if row["compute"] == "gpu"}
        job = self.run_job(self.request())
        self.assertEqual(job["status"], "partial")
        self.assertIn("douyin_ai", self.sent)
        self.assertIn("wechat", self.sent)
        self.assertEqual(set(self.seen), {row["platform"] for row in planned} - wan)
        self.assertFalse(set(self.sent) & wan)
        for item in job["result"]["items"]:
            if item["platform"] in wan:
                self.assertEqual(item["error"], "wan_motion_required")
        self.seen.clear()
        strict = self.run_job(self.request(mode="acceptance"))
        self.assertEqual(strict["result"]["error"], "wan_motion_required")
        self.assertFalse(self.seen)

    def test_all_night_reuses_editorial_day_for_reserves_and_rechecks_authority(self):
        from content_platform.studio import nightly, recommendations

        day = datetime.now(CST)
        real = recommendations.recommend
        now = day
        due = (day + timedelta(days=1)).replace(hour=0, minute=10, second=0, microsecond=0)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        with patch.object(recommendations, "recommend", wraps=real) as choose, \
                patch.object(recommendations, "datetime", Clock), patch.object(nightly, "datetime", Clock), \
                patch.object(jobs, "datetime", Clock), patch.object(topic_selection, "datetime", Clock), \
                patch.object(jobs._POOL, "submit") as submit:
            preview = self.preview()
            gpu = [x["platform"] for x in preview["slots"] if x["compute"] == "gpu"]
            req = dict(self.request(), production_part="articles", schedule_policy="night",
                       schedule_gpu=gpu, schedule_id="night-" + "e"*32, client_request_id="delayed",
                       schedule_due=int(due.timestamp()), schedule_timezone="Asia/Shanghai",
                       plan_date=preview["business_date"])
            self.assertEqual(self.submit(req)["error"], "outside_nightly_window")
            submit.assert_not_called()
            now = due
            accepted = self.submit(req)
            self.assertEqual(accepted["status"], "queued")
            self.assertEqual(choose.call_args.kwargs["now"].date(), day.date())
            with self.conn:
                self.conn.execute("UPDATE selfmedia_topic_cards SET production_authorized=0 WHERE id=8")
            other = dict(req, schedule_id="night-" + "f"*32, client_request_id="revoked")
            self.assertEqual(self.submit(other)["error"], "topic_not_authorized")
            self.assertEqual(submit.call_count, 1)
