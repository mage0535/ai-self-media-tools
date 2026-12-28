"""Request equivalence, additive delivery evidence and planning before side effects."""

import sqlite3
import tempfile
from dataclasses import replace
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from content_platform.studio import articles, jobs, operations
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import QR_CHECKS, StudioLedger
from content_platform.studio.mcp_server import call_tool


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.config = load_studio_config(workspace_dir=root.name, env={"STUDIO_GPU_MODE": "auto"})
        self.ledger = StudioLedger(self.config.db_path)

    def submit(self, options):
        return call_tool("studio_run_workflow", {"scope": "all", **options},
                         config=self.config, ledger=StudioLedger(self.config.db_path))

    def test_normalized_clients_share_queued_running_and_recent_job(self):
        variants = [{}, {"use_llm": True}, {"topic": ""}, {"topic": "  ", "use_llm": True}]
        with patch.object(jobs._POOL, "submit") as dispatch:
            with ThreadPoolExecutor(max_workers=6) as clients:
                rows = list(clients.map(self.submit, variants * 3))
            first = rows[0]["job_id"]
            self.assertEqual({row["job_id"] for row in rows}, {first})
            for state in ("running", "failed", "succeeded", "interrupted"):
                with self.ledger._tx() as db:
                    db.execute("UPDATE studio_workflow_jobs SET status=?", (state,))
                self.assertEqual(self.submit({})["job_id"], first)
            dispatch.assert_called_once()
            with self.ledger._tx() as db:
                old = datetime.now(timezone.utc) - timedelta(hours=2)
                db.execute("UPDATE studio_workflow_jobs SET updated_at=?", (old.isoformat(),))
            second = self.submit({})["job_id"]
            self.assertNotEqual(first, second)
            self.assertNotEqual(self.submit({"use_llm": False})["job_id"], second)
            self.assertNotEqual(self.submit({"topic": "不同任务"})["job_id"], second)
            self.assertEqual(dispatch.call_count, 4)

    def test_legacy_equivalent_request_is_not_resubmitted(self):
        import hashlib
        import json
        old = hashlib.sha256(json.dumps({"use_llm": True}).encode()).hexdigest()
        with patch.object(jobs._POOL, "submit") as dispatch:
            first = self.submit({})
            with self.ledger._tx() as db:
                db.execute("UPDATE studio_workflow_jobs SET request_hash=?", (old,))
            self.assertEqual(self.submit({"topic": ""})["job_id"], first["job_id"])
            dispatch.assert_called_once()

    def test_zhihu_source_before_planning_and_remote_io(self):
        self.assertTrue(articles.zhihu_source_ready(self.config, "如何核验 AI 生成的周报"))
        self.assertFalse(articles.zhihu_source_ready(self.config, "如何整理桌面"))
        accounts = (*operations.DRAFTS, operations.XHS, *operations.VIDEO_PLATFORMS)
        slots = [dict(platform=p, time="", topic="如何核验 AI 生成的周报") for p in accounts]
        plan = dict(version=2, calendar={k: slots for k in operations.DAYS})
        with (patch.object(operations, "current_strategy", return_value=plan),
              patch("content_platform.studio.publishers._wechat_qr_hash", return_value="present"),
              patch("content_platform.studio.draft_media.official_target", return_value="match"),
              patch("content_platform.studio.publishers.check_wechat_token_health") as access,
              patch.object(operations, "build_video_pack") as film,
              patch.object(operations, "compose_master_and_adaptations") as draft,
              patch.object(operations.production, "batch_session") as lease):
            for scope, mode in (("all", "auto"), ("today", "auto"), ("all", "off")):
                cfg = replace(self.config, gpu_mode=mode)
                result = operations.run_workflow(cfg, self.ledger, scope, topic="如何整理桌面")
                self.assertEqual(result["error"], "zhihu_evidence_required")
                self.assertEqual(result["succeeded"], 0)
                for call in (access, film, draft, lease):
                    call.assert_not_called()

    def test_prior_deliveries_keep_unknown_evidence(self):
        path = self.config.db_path.with_name("prior.db")
        key = "previous"
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE studio_deliveries (
                id TEXT PRIMARY KEY, job_id TEXT, platform TEXT, mode TEXT, status TEXT, external_id TEXT,
                artifact_path TEXT, remote_path TEXT, error TEXT, created_at TEXT)""")
            db.execute("""INSERT INTO studio_deliveries (id, job_id, platform, mode, status)
                          VALUES (?, 'before', 'wechat', 'draft', 'draft_saved')""", (key,))
        migrated = StudioLedger(path)
        with migrated._tx() as db:
            row = db.execute("SELECT * FROM studio_deliveries WHERE id=?", (key,)).fetchone()
        self.assertTrue(all(row[k] is None for k in QR_CHECKS))
        with self.assertRaises(ValueError):
            self.ledger.record_delivery(job_id="unclear", platform="wechat", mode="draft",
                                        status="draft_saved", qr_checks=dict.fromkeys(QR_CHECKS, 1))
