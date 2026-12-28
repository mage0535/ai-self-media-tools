"""The two phrases share the same queued production dispatch and fail closed on partial delivery."""
from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch

from content_platform.studio import jobs, operations
from content_platform.studio.cli import build_studio_parser
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.mcp_server import TOOLS, call_tool
from content_platform.studio.strategy import PLATFORMS, current_strategy


class Workflows(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.cfg = load_studio_config(workspace_dir=space.name, env={})
        self.store = StudioLedger(self.cfg.db_path, persistent=True)
        self.addCleanup(self.store.close)
        self.plan = current_strategy(self.cfg, self.store)

    def call(self, name, **params):
        return call_tool(name, params, config=self.cfg, ledger=self.store)

    def test_draft_comparison_ignores_only_cdn_authorization(self):
        from content_platform.studio.publishers import _juejin_markdown

        left = "甲 ![图](https://a.juejin.cn/image-a?rev=1)"
        right = "甲 ![图](https://b.juejin.cn/image-a?rev=2)"
        self.assertEqual(_juejin_markdown(left), _juejin_markdown(right))
        for changed in (right.replace("甲", "乙"), right.replace("image-a", "image-b"),
                        right.replace("juejin.cn", "example.org")):
            self.assertNotEqual(_juejin_markdown(left), _juejin_markdown(changed))

    def test_reconciliation_closes_only_the_matching_blocker(self):
        def add(status, identifier):
            self.store.record_delivery(job_id="work", platform="juejin", mode="draft",
                                       status=status, external_id=identifier, error="check" if status=="failed" else "")

        add("failed", "first")
        add("draft_saved", "second")
        self.assertEqual(len(self.store.summary_counts()["blockers"]), 1)
        add("draft_saved", "first")
        add("draft_saved", "first")
        self.assertFalse(self.store.summary_counts()["blockers"])
        self.assertEqual(self.store.summary_counts()["drafts_remote_total"], 2)

    def test_legacy_tools_and_phrases(self):
        original = {"scan_topics", "generate_bundle", "push_draft", "check_gates", "health_digest",
                    "record_metrics", "build_video_pack", "build_podcast", "export_garden", "sync_metrics"}
        self.assertLessEqual({"studio_" + n for n in original}, set(TOOLS))
        self.assertEqual(len(TOOLS), 16)
        for phrase in ("开始今日自媒体", "开始全平台自媒体"):
            self.assertEqual(build_studio_parser().parse_args(["run", phrase]).scope, phrase)
        self.assertEqual(self.call("studio_strategy")["version"], self.plan["version"])
        with self.assertRaises(ValueError):
            self.call("studio_run_workflow", scope="all", auto_publish=True)
        measured = self.call("studio_record_metrics", platform="douyin_ai", title="模拟数据", views=41)
        self.assertEqual(measured["recorded"]["views"], 41)
        self.assertEqual(self.call("studio_import_metrics", records=[
            {"platform": "xiaohongshu", "title": "示例", "completion_rate": 20}
        ])["inserted"], 1)

    def test_queue_all_eleven_and_today(self):
        def deliver(platform, *args, **kwargs):
            self.assertFalse(kwargs.get("auto_publish"))
            if platform == operations.XHS:
                return dict(ok=True, status="manual_pack_ready", archive_status="verified")
            ids = {"juejin": "juejin:42", "wechat": "wechat:sample", "zhihu": "https://zhuanlan.zhihu.com/p/42/edit"}
            return dict(ok=True, status="draft_saved", archive_status="verified",
                        external_id=ids[platform], readback={"verified": True})

        with (patch.object(operations, "compose_master_and_adaptations",
                           return_value={"job_id": "item", "gate_passed": True}),
              patch.object(operations, "push_platform_draft", side_effect=deliver) as drafts,
              patch.object(operations, "video_delivery", return_value={
                  "job_id": "item", "ok": True, "status": "manual_pack_ready",
                  "archive_status": "verified", "paste_summary": {"title": "示例"}}) as videos):
            strict = self.call("studio_run_workflow", scope="all")
            jobs.drain()
            blocked = self.call("studio_job_status", workflow_id=strict["workflow_id"])
            self.assertEqual(blocked["result"]["error"], "wan_motion_required")
            drafts.assert_not_called()
            videos.assert_not_called()
            job = self.call("studio_run_workflow", scope="all", mode="daily")
            jobs.drain()
            status = self.call("studio_job_status", job_id=job["job_id"])
            self.assertEqual(status["status"], "succeeded")
            self.assertEqual(drafts.call_count, 4)
            self.assertEqual(videos.call_count, 7)
            self.assertEqual({i["platform"] for i in status["result"]["items"]}, set(PLATFORMS))
            today = operations.run_workflow(self.cfg, self.store)
            day = operations.DAYS[operations.datetime.now(operations.CST).weekday()]
            self.assertEqual([x["platform"] for x in today["items"]],
                             [x["platform"] for x in self.plan["calendar"][day]])

    def test_blocked_workflow_does_not_send(self):
        with (patch.object(operations, "compose_master_and_adaptations",
                           return_value={"job_id": "blocked", "gate_passed": False, "gates": {}}),
              patch.object(operations, "push_platform_draft") as send,
              patch.object(operations, "video_delivery", side_effect=RuntimeError)):
            result = operations.run_workflow(self.cfg, self.store, scope="all", use_llm=False)
            self.assertFalse(result["ok"])
            self.assertEqual(result["succeeded"], 0)
            self.assertEqual(len(result["items"]), 11)
            send.assert_not_called()
