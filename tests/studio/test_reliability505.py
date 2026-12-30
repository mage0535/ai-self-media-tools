"""Real SQLite and worker threads. All transports are replaced before execution."""
import queue
from contextvars import Context
import tempfile
import threading
import unittest
from unittest.mock import Mock
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from content_platform.studio import (
    checkpoints, control, delivery, jobs, media, operations, production, sync,
)
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class Reliability(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = load_studio_config(workspace_dir=self.root, env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_RCLONE_REMOTE": "fixture:",
        })
        self.ledger = StudioLedger(self.config.db_path)
        self.addCleanup(self.ledger.close)
        self.addCleanup(jobs.drain)
        self.packet = dict(title="reviewed", markdown="a unique reviewed article")

    def queue(self, key="submit", **kwargs):
        with patch.object(jobs._POOL, "submit"):
            return jobs.enqueue(self.config, self.ledger, "all", dict(client_request_id=key, **kwargs))

    def cancel(self, wid=None, key="submit"):
        return jobs.cancel(self.ledger, wid, key, "cancel-" + key)

    def status(self, wid):
        return jobs.job_status(self.ledger, wid)

    @contextmanager
    def execution(self, fn, **params):
        with patch.object(jobs, "_execute", side_effect=fn):
            wid = self.queue(**params)["workflow_id"]
            jobs._run(self.config, self.ledger, wid, "all", params)
            yield self.status(wid)

    def test_08_cancel_queued_and_conditional_claim(self):
        wid = self.queue()["workflow_id"]
        self.assertEqual(self.cancel(wid)["status"], "cancelled")
        with patch.object(jobs, "_execute") as call:
            jobs._run(self.config, self.ledger, wid, "all", {})
            call.assert_not_called()
        self.assertEqual(self.cancel(wid)["status"], "cancelled")
        self.assertEqual([e["stage"] for e in self.status(wid)["progress"]["events"]],
                         ["cancel_requested", "cancelled"])

    def test_09_cancel_preparing_never_acquires(self):
        def prepare(*args, **kwargs):
            self.cancel()
            control.check()
        with (patch.object(operations, "_preflight", return_value=""),
              patch.object(operations, "compose_master_and_adaptations", side_effect=prepare),
              patch.object(operations, "build_video_pack", side_effect=prepare),
              patch.object(production, "batch_session") as gpu):
            wid = self.queue()["workflow_id"]
            jobs._run(self.config, self.ledger, wid, "all", {})
            self.assertEqual(self.status(wid)["status"], "cancelled")
            gpu.assert_not_called()

    def test_10_cancel_during_revision(self):
        from content_platform.studio import articles
        calls = []

        def request(*args, **kwargs):
            calls.append(1)
            self.cancel()
            return "# 临时示例标题\n\n请核对这一段内容。"

        def revise(*args):
            articles._rewrite(request, self.config, "master", "opensource_automation", "图表", "evidence", [])
        with self.execution(revise) as result:
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(calls, [1])

    def test_11_original_submit_permanent_even_across_dates(self):
        wid = self.queue()["workflow_id"]
        self.cancel(wid)
        with self.ledger._tx() as db:
            db.execute("UPDATE studio_workflow_jobs SET business_date='2000-01-01'")
        self.assertEqual(self.queue(mode="acceptance")["workflow_id"], wid)
        self.assertEqual(self.queue(mode="daily")["error"], "client_request_conflict")

    def test_12_new_after_clean_cancel(self):
        wid = self.queue()["workflow_id"]
        self.cancel(wid)
        self.assertNotEqual(self.queue("new")["workflow_id"], wid)

    def test_13_cancel_while_running_and_late_submit(self):
        started, release = threading.Event(), threading.Event()

        def hold(*args):
            started.set()
            release.wait(5)
            control.check()
        with patch.object(jobs, "_execute", side_effect=hold):
            wid = jobs.enqueue(self.config, self.ledger, "all", {"client_request_id": "submit"})["workflow_id"]
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.queue("alias")["workflow_id"], wid)
                self.assertEqual(self.cancel(wid)["status"], "cancelling")
                self.assertEqual(self.queue("new")["error"], "cancelling")
            finally:
                release.set()
                jobs.drain()
            self.assertEqual(self.status(wid)["status"], "cancelled")

    def reserve(self):
        return delivery.reserve_draft(self.ledger, "juejin", self.packet, "abcdef123456")[0]

    def test_14_never_dispatched_released(self):
        def write(*args):
            key = self.reserve()
            self.cancel()
            with control.draft(key):
                control.before_write()
        with self.execution(write) as result:
            self.assertEqual(result["status"], "cancelled")
            self.assertTrue(self.reserve())

    def test_15_inflight_write_drains_before_cancel(self):
        def write(*args):
            key = self.reserve()
            with control.draft(key):
                control.before_write()
                self.cancel()
                delivery.confirm_draft(self.ledger, key, "juejin:37")
                control.before_write()
        with self.execution(write) as result:
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(delivery.reserve_draft(self.ledger, "juejin", self.packet, "abcdef123456"),
                             ("", "juejin:37"))

    def test_16_browser_expired_callback(self):
        stream = queue.Queue()
        calls = []
        def dispatch(*args):
            with (patch.object(media, "_BROWSER_QUEUE", stream),
                  patch.object(media, "_BROWSER_THREAD", SimpleNamespace(is_alive=lambda: True))):
                with self.assertRaises(queue.Empty):
                    media.run_in_browser(calls.append, timeout=0.001)
                fn, _ = stream.get_nowait()
                with self.assertRaises(control.Cancelled):
                    fn(object())
                return {"ok": True}
        with self.execution(dispatch) as result:
            self.assertEqual(result["status"], "succeeded")
            self.assertFalse(calls)

    def test_17_lost_all_receipts_blocks_already_queued_and_new(self):
        def send(*args):
            with control.draft(self.reserve()):
                control.before_write()
                raise TimeoutError()
        sibling = self.queue("sibling", mode="daily")["workflow_id"]
        with self.execution(send) as result:
            self.assertEqual(result["status"], "reconcile_required")
            self.assertEqual(self.queue("next")["error"], "reconcile_required")
            jobs._run(self.config, self.ledger, sibling, "all", {"mode": "daily"})
            self.assertEqual(self.status(sibling)["status"], "interrupted")
            self.assertFalse(self.reserve())
            key = delivery._intent_key("juejin", self.packet)
            delivery.confirm_draft(self.ledger, key, "juejin:37", packet=dict(asset_hashes={"cover": "ok"}),
                                   readback={"verified": True})
            self.assertEqual(self.status(result["workflow_id"])["error"], "reconciled_read_only")
            self.assertFalse(self.reserve())

    def test_claim_error_never_leaves_zombie_queue(self):
        wid = self.queue()["workflow_id"]
        with patch.object(jobs, "_worker_lock", side_effect=PermissionError):
            jobs._run(self.config, self.ledger, wid, "all", {})
        self.assertEqual(self.status(wid)["status"], "interrupted")

    def test_detached_browser_event_inherits_expiry(self):
        from content_platform.studio import progress
        expired = threading.Event()
        callbacks = []
        def simulate(*args):
            def queue_callback(browser):
                callbacks.append(progress.wrap(control.before_write))
            control.guard_browser(queue_callback, expired)(None)
            expired.set()
            with self.assertRaises(control.Cancelled):
                Context().run(callbacks[0])
            return {"ok": True}
        with self.execution(simulate) as result:
            self.assertEqual(result["status"], "succeeded")

    def test_18_saved_draft_preserved(self):
        packet = dict(self.packet, asset_hashes={"cover": "ok"})
        def complete(*args):
            key = self.reserve()
            control.begin_send("draft", key)
            delivery.confirm_draft(self.ledger, key, "juejin:37", packet=packet, readback={"verified": True})
            self.cancel()
            control.check()
        with self.execution(complete) as result:
            self.assertEqual(result["status"], "cancelled")
            self.assertTrue(delivery.saved_proof(self.ledger, "juejin", packet, "juejin:37")["verified"])
            self.assertFalse(self.reserve())

    def test_19_cancel_during_partial_cloud_copy_only_lists(self):
        src = self.root / "reviewed"
        src.mkdir()
        (src / "clip").write_bytes(b"local")
        calls = []
        def remote(cmd, **kwargs):
            calls.append(cmd[1])
            if cmd[1] == "copy":
                self.cancel()
                return SimpleNamespace(returncode=1)
            return SimpleNamespace(returncode=0, stdout='[{"Path":"clip","Size":5}]')
        def upload(*args):
            result = sync.sync_to_onedrive(src, "demo/files", self.config)
            self.assertFalse(result["synced"])
            control.check()
        with (patch.object(sync.shutil, "which", return_value="rclone"),
              patch.object(sync.subprocess, "run", side_effect=remote),
              self.execution(upload) as result):
            self.assertEqual(calls, ["copy", "lsjson"])
            self.assertEqual(result["status"], "reconcile_required")

    def test_26_zero_films_no_lease(self):
        def article():
            session = yield
            self.assertIsNone(session.client)
            yield
            return True
        with patch.object(production, "batch_session") as gpu:
            self.assertEqual(production.run_batch(self.config, [production.Production(article())]), [True])
            gpu.assert_not_called()

    def test_29_daily_isolation_and_both_acceptance_barriers(self):
        sent = []
        failed = set()
        def prepare(*a, **options):
            platform = options.get("platform") or options["platforms"][0]
            if platform in failed:
                raise ValueError("invalid")
            return Mock(ready=True, error=None, result={"gate_passed": True, "job_id": "a"*12},
                                   close=lambda: None)
        def deliver(*args, **kw):
            p = args[4] if len(args) > 4 else args[0]
            sent.append(p)
            return dict(ok=True, job_id="a"*12, status="manual_pack_ready", archive_status="verified")
        with (patch.object(operations, "_preflight", return_value=""),
              patch.object(operations, "compose_master_and_adaptations", side_effect=prepare),
              patch.object(operations, "build_video_pack", side_effect=prepare),
              patch.object(production, "run_batch") as batch,
              patch.object(operations, "push_platform_draft", return_value={"error": "rejected"}),
              patch.object(operations, "_deliver_video", side_effect=deliver)):
            failed.add("youtube_shorts")
            failed.add("zhihu")
            first = operations.run_workflow(self.config, self.ledger, "all")
            self.assertEqual(first["error"], "batch_preflight_failed")
            batch.assert_not_called()
            daily = operations.run_workflow(self.config, self.ledger, "all", mode="daily")
            self.assertEqual(daily["outcome"], "partial")
            self.assertIn("bilibili", sent)
            failed.clear()
            with patch.object(operations, "_deliver_video", return_value={"error": "rejected"}):
                last = operations.run_workflow(self.config, self.ledger, "all")
            self.assertEqual(last["error"], "batch_local_gate_failed")

    def test_29_kuaishou_not_ready_isolated_and_repaired_once(self):
        sent = []
        blocked = {"kuaishou"}

        def prepare(*args, **kwargs):
            name = kwargs.get("platform") or kwargs["platforms"][0]
            ready = name not in blocked
            result = dict(gate_passed=ready, job_id="a" * 12)
            if not ready:
                result.update(ok=False, status="blocked", error="storyboard:narration_length")
            return Mock(ready=ready, result=result, error=None)

        def deliver(name, bundle, *args, **kwargs):
            if not bundle["gate_passed"]:
                return bundle
            sent.append(name)
            ids = {"juejin": "juejin:42", "wechat": "wechat:sample", "zhihu": "https://zhuanlan.zhihu.com/p/42/edit"}
            return dict(ok=True, job_id=bundle["job_id"], archive_status="verified",
                        status="draft_saved" if name in ids else "manual_pack_ready",
                        external_id=ids.get(name), readback={"verified": True})

        def run(key, mode="daily", **params):
            wid = self.queue(key, mode=mode, **params)["workflow_id"]
            jobs._run(self.config, self.ledger, wid, "all", dict(mode=mode, **params))
            return self.status(wid)

        with (patch.object(operations, "_preflight", return_value=""),
              patch.object(operations, "compose_master_and_adaptations", side_effect=prepare),
              patch.object(operations, "build_video_pack", side_effect=prepare),
              patch.object(production, "run_batch") as batch,
              patch.object(operations, "push_platform_draft", side_effect=deliver),
              patch.object(operations, "_deliver_video", side_effect=lambda *a, **kw: deliver(a[4], a[2]))):
            strict = run("strict", "acceptance")
            self.assertEqual(strict["result"]["error"], "batch_preflight_failed")
            self.assertEqual(strict["result"]["succeeded"], 0)
            batch.assert_not_called()
            self.assertFalse(sent)
            daily = run("daily")
            self.assertEqual((daily["status"], daily["result"]["succeeded"]), ("partial", 10))
            self.assertCountEqual(sent, set((*operations.DRAFTS, operations.XHS, *operations.VIDEO_PLATFORMS)) - blocked)
            blocked.clear()
            duplicate = run("duplicate", resume_from=daily["workflow_id"], accounts=["bilibili"])
            self.assertEqual(duplicate["status"], "failed")
            batch.assert_called_once()
            # The daily preview may already have replaced a delivered article.
            # The target's own snapshot, strategy and authorization must still match.
            with self.ledger._tx() as db:
                db.execute("UPDATE studio_preparation SET context=? WHERE workflow_id=? AND platform=?",
                           ('{"slot":{"topic":"previous topic"}}', daily["workflow_id"], "juejin"))
            repaired = run("repair", resume_from=daily["workflow_id"], accounts=["kuaishou"])
            self.assertEqual((repaired["status"], repaired["result"]["total"]), ("succeeded", 1))
            self.assertEqual(sent[10:], ["kuaishou"])

    def test_stage_cache_resume_and_cover_identity(self):
        slot = {"platform": "tiktok", "topic": "demo"}
        def plan(parent):
            return checkpoints.plan([slot], strategy={"version": 1}, topic="", sources=[], version="",
                                    mode="acceptance", use_llm=True, resume_from=parent, accounts=None)[1]
        before = self.root / "before"
        after = self.root / "after"
        for folder in (before, after):
            folder.mkdir()
            (folder / "script.md").write_bytes(b"cleared")
        script = before / "script.md"
        cover = before / "cover.png"
        proof = before / "cover.review.json"
        cover.write_bytes(b"image")
        proof.write_bytes(b"proof")
        key = checkpoints.cover_key("tiktok", script, script, {}, [])
        def one(*args):
            with checkpoints.bind("tiktok", plan(None)):
                checkpoints.partial("story", {"title": "good"})
                checkpoints.partial("demonstrations", {"title": "good"}, demonstrations=[1], assets=[script])
            return {"ok": False}
        with self.execution(one) as result:
            parent = result["workflow_id"]

        def two(*args):
            with checkpoints.bind("tiktok", plan(parent)):
                saved = checkpoints.restore()
                self.assertFalse(saved["passed"])
                self.assertEqual(saved["demonstrations"], [1])
                checkpoints.save(dict(saved, passed=True, stage="ready"), assets=[script])
            checkpoints.remember_cover("tiktok", key, cover)
            return {"ok": False}
        with self.execution(two, key="next", resume_from=parent) as child:
            next_id = child["workflow_id"]

        def three(*args):
            cached = plan(next_id)["tiktok"]
            self.assertEqual(checkpoints.previous_cover(cached, key, after), cover)
            with patch.dict("os.environ", STUDIO_ART_AUTHORIZATION_REVISION="changed"):
                self.assertNotEqual(key, checkpoints.cover_key("tiktok", script, script, {}, []))
            self.assertIsNone(checkpoints.previous_cover(cached, "changed", after))
            proof.write_bytes(b"swapped")
            self.assertIsNone(checkpoints.previous_cover(cached, key, after))
            return {"ok": True}
        with self.execution(three, key="third", resume_from=next_id) as final:
            self.assertEqual(final["status"], "succeeded")

    def test_environment_safety_applies_before_motion(self):
        from content_platform.studio.visual_sync import _safe_setting
        for cue in ("lilies", "xylitol", "open window", "a hot car", "essential oil", "pesticide"):
            with self.subTest(cue=cue), self.assertRaisesRegex(ValueError, "unsafe_exposure"):
                _safe_setting("douyin_pet", "clean mat", cue)
        _safe_setting("douyin_pet", "a closed window", "quiet resting mat")

    def test_30_checkpoint_digest_and_version(self):
        slot = {"platform": "wechat", "topic": "article"}
        def plan(parent, version=1):
            return checkpoints.plan([slot], strategy={"version": version}, topic="", sources=[], version="",
                                    mode="acceptance", use_llm=True, resume_from=parent, accounts=None)[1]
        def initial(*args):
            with checkpoints.bind("wechat", plan(None)):
                checkpoints.save({"passed": True}, assets=[self.root / "draft"])
            return {"ok": False}
        asset = self.root / "draft"
        asset.write_bytes(b"reviewed")
        with self.execution(initial) as first:
            parent = first["workflow_id"]
        def resume(*args):
            with checkpoints.bind("wechat", plan(parent)):
                self.assertTrue(checkpoints.restore()["passed"])
            with self.assertRaisesRegex(ValueError, "checkpoint_stale"):
                plan(parent, 2)
            asset.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checkpoint_asset_changed"):
                plan(parent)
            return {"ok": True}
        with self.execution(resume, key="child", resume_from=parent) as result:
            self.assertEqual(result["status"], "succeeded")

    def test_checkpoint_replays_actual_choice_after_pool_rotation(self):
        slot = {"platform": "douyin_pet", "topic": "新猫到家如何安置",
                "fallbacks": [{"platform": "douyin_pet", "topic": "如何给小狗挑选玩具"}]}

        def plan(parent, chosen):
            return checkpoints.plan([chosen], strategy={"version": 9}, topic="", sources=[], version="",
                                    mode="acceptance", use_llm=True, resume_from=parent, accounts=None,
                                    config=self.config)

        def initial(*args):
            with checkpoints.bind("douyin_pet", plan(None, slot)[1], fallback=1):
                checkpoints.save({"passed": True})
            return {"ok": False}

        with self.execution(initial) as first:
            parent = first["workflow_id"]

        def resume(*args):
            selected, restored = plan(parent, dict(slot, fallbacks=[]))
            self.assertEqual(selected[0]["topic"], slot["fallbacks"][0]["topic"])
            self.assertEqual(selected[0]["fallback_index"], 1)
            self.assertTrue(restored["douyin_pet"]["passed"])
            return {"ok": True}

        with self.execution(resume, key="child", resume_from=parent) as result:
            self.assertEqual(result["status"], "succeeded")
