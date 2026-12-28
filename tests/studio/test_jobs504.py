"""Offline RPC, idempotency, migration and concurrent progress contracts."""
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from content_platform.studio import jobs, progress
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.mcp_server import process_rpc_request


class WorkflowContract(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.config = load_studio_config(workspace_dir=root.name, env={})

    def rpc(self, name, **arguments):
        response = process_rpc_request({
            "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments},
        }, config=self.config)
        self.assertNotIn("error", response)
        self.assertFalse(response["result"]["isError"])
        value = response["result"]["structuredContent"]
        self.assertEqual(json.loads(response["result"]["content"][0]["text"]), value)
        return value

    def lookup(self, **selector):
        return self.rpc("studio_job_status", **selector)

    def start(self, **arguments):
        return self.rpc("studio_run_workflow", scope="all", **arguments)

    def test_missing_and_content_ids_are_business_results_without_database_initialization(self):
        self.assertFalse(self.config.db_path.exists())
        for _ in range(5):
            for selector, error in (
                ({"workflow_id": "a" * 32}, "record_not_found"),
                ({"job_id": "b" * 12}, "wrong_id_type"),
                ({"workflow_id": "b" * 12}, "wrong_id_type"),
                ({"client_request_id": "lost"}, "record_not_found"),
                ({"active": True, "recent": True}, "invalid_selector"),
                ({"content_id": "c" * 12}, "wrong_id_type"),
            ):
                result = self.lookup(**selector)
                self.assertEqual((result["ok"], result["code"], result["error"]), (False, -32004, error))
        self.assertEqual(self.lookup(active=True)["items"], [])
        self.assertEqual(self.lookup(recent=True)["items"], [])
        self.assertFalse(self.config.db_path.exists())

    def test_typed_handles_survive_redaction_but_free_text_is_still_filtered(self):
        digits = "7" * 18
        content = "a1" + "3" * 10
        fields = {"content_id": content, "workflow_id": digits + "f" * 14,
                  "external_id": "juejin:" + digits, "draft_url": "https://juejin.cn/editor/drafts/" + digits}
        self.assertEqual(jobs.public_result(fields), fields)
        self.assertNotIn(digits, str(jobs.public_result({"text": digits, "draft_id": digits})))

    def test_read_only_legacy_database_and_additive_migration(self):
        db_path = self.config.db_path
        db_path.parent.mkdir(exist_ok=True, parents=True)
        prior = "d" * 32
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("""CREATE TABLE studio_workflow_jobs(
                job_id TEXT PRIMARY KEY, action TEXT, request_hash TEXT, status TEXT, owner INTEGER,
                created_at TEXT, updated_at TEXT, result TEXT, error TEXT)""")
            conn.execute("""INSERT INTO studio_workflow_jobs VALUES (?, 'all','legacy','running',?,
                            '', '', '', '')""", (prior, os.getpid() + 1))
        before = db_path.read_bytes()
        with patch.object(jobs.os, "kill", side_effect=ProcessLookupError):
            old = self.lookup(job_id=prior)
            if os.name == "posix":
                self.assertEqual(old["status"], "interrupted")
            self.assertEqual(old["workflow_id"], prior)
            self.assertEqual(old["progress"], {})
            self.assertEqual(self.lookup(client_request_id="never")["code"], -32004)
        self.assertEqual(db_path.read_bytes(), before)
        with patch.object(jobs._POOL, "submit"):
            self.start(client_request_id="fresh")
        with closing(sqlite3.connect(db_path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM studio_workflow_jobs").fetchone()[0], 2)
            self.assertIn("progress", jobs._columns(conn))
            self.assertIn("client_request_ids", jobs._columns(conn))

    def test_closed_executor_does_not_leave_a_permanent_queue(self):
        with patch.object(jobs._POOL, "submit", side_effect=RuntimeError("closed")) as submit:
            response = self.start(client_request_id="submission-test")
            again = self.start(client_request_id="submission-test")
        self.assertEqual(response["status"], "interrupted")
        self.assertEqual(response["workflow_id"], again["workflow_id"])
        submit.assert_called_once()

    def test_aliases_survive_disconnect_and_expiry_and_reject_changed_intent(self):
        keys = ["request-" + str(i) for i in range(7)]
        with patch.object(jobs._POOL, "submit") as dispatch:
            with ThreadPoolExecutor(max_workers=4) as pool:
                replies = list(pool.map(lambda k: self.start(client_request_id=k), keys * 2))
            workflow = replies[0]["workflow_id"]
            self.assertRegex(workflow, r"^[a-f0-9]{32}$")
            self.assertEqual({r["job_id"] for r in replies}, {workflow})
            self.assertEqual(self.lookup(active=True)["items"][0]["workflow_id"], workflow)
            old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
            with closing(sqlite3.connect(self.config.db_path)) as conn, conn:
                conn.execute("UPDATE studio_workflow_jobs SET status='succeeded',updated_at=?", (old,))
            self.assertEqual(self.lookup(active=True)["items"], [])
            for key in keys:
                result = self.lookup(client_request_id=key)
                self.assertEqual(result["workflow_id"], workflow)
                self.assertNotIn(key, json.dumps(result))
                replay = self.start(client_request_id=key, use_llm=True, topic=" ")
                self.assertEqual(replay["workflow_id"], workflow)
            collision = self.start(client_request_id=keys[0], topic="a different topic")
            self.assertEqual(collision["error"], "client_request_conflict")
            self.assertEqual(self.lookup(recent=True)["items"][0]["status"], "succeeded")
            dispatch.assert_called_once()
            self.assertNotEqual(self.start(client_request_id="later")["workflow_id"], workflow)
            self.assertEqual(self.start(client_request_id=keys[0])["workflow_id"], workflow)

    def test_real_time_events_and_recovery_across_reusable_pool_calls(self):
        published, resume = threading.Event(), threading.Event()
        proof = ["https://example.org/review"]
        received = {}
        content = "1a" * 6

        def step(index):
            return progress.emit("motion", platform="douyin_pet", shot=index, state="passed",
                                 score=9, arbitrary_text="discard", error="free text is not an error code")

        def fake(config, ledger, **options):
            received.update(options)
            progress.emit("preflight", state="ready")
            with ThreadPoolExecutor(max_workers=3) as pool:
                emitted = list(pool.map(progress.wrap(step), range(1, 15)))
            if all(emitted):
                published.set()
            resume.wait(4)
            progress.emit("delivery", state="verified", content_id=content)
            return {"ok": True, "items": [{"job_id": content, "external_id": "juejin:sample"}]}

        with patch("content_platform.studio.operations.run_workflow", side_effect=fake):
            try:
                launched = self.start(client_request_id="team-8", topic="approved study",
                                      topic_version="topic-8-v2", evidence_urls=proof)
                self.assertTrue(published.wait(3))
                running = self.lookup(workflow_id=launched["workflow_id"])
                self.assertEqual(running["status"], "running")
                events = running["progress"]["events"]
                self.assertEqual([e["seq"] for e in events], list(range(1, 16)))
                self.assertEqual({e["shot"] for e in events[1:]}, set(range(1, 15)))
                self.assertFalse(any("arbitrary_text" in e or "error" in e for e in events))
                self.assertFalse(progress.emit("unbound"))
            finally:
                resume.set()
                jobs.drain()
        self.assertEqual(received, {"scope": "all", "topic": "approved study", "use_llm": True,
                                    "topic_version": "topic-8-v2", "evidence_urls": proof})
        done = self.lookup(client_request_id="team-8")
        self.assertEqual(done["progress"]["stage"], "delivery")
        self.assertEqual(done["result"]["items"][0]["content_id"], content)
        self.assertEqual(done["result"]["items"][0]["external_id"], "juejin:sample")
        with closing(sqlite3.connect(self.config.db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self.assertTrue(progress.append(db, done["workflow_id"], "gpu_power", state="stopped"))
        with progress.bind(self.config.db_path, done["workflow_id"]):
            self.assertFalse(progress.emit("delivery", state="started"))
        observed = self.lookup(workflow_id=done["workflow_id"])
        self.assertEqual(observed["updated_at"], done["updated_at"])
        self.assertEqual(observed["progress"]["events"][-1]["state"], "stopped")

    def test_progress_contention_does_not_fail_the_worker_or_overwrite_status(self):
        store = StudioLedger(self.config.db_path)
        with patch.object(jobs._POOL, "submit"):
            key = jobs.enqueue(self.config, store, "today")["workflow_id"]
        with store._tx() as db:
            db.execute("UPDATE studio_workflow_jobs SET status='running'")
        with progress.bind(store.db_path, key):
            with store._tx() as db, self.assertLogs("studio", level="WARNING"):
                db.execute("BEGIN IMMEDIATE")
                self.assertFalse(progress.emit("gpu_cleanup", state="released"))
            self.assertTrue(progress.emit("gpu_power", state="stopped"))
        self.assertEqual(jobs.job_status(store, key)["progress"]["stage"], "gpu_power")
