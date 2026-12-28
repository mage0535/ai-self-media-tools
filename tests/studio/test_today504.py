"""Daily production must reach the same preflight and motion gates as a full batch."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import operations
from content_platform.studio.config import load_studio_config


class DailyPreflightTests(TestCase):
    def setUp(self):
        self.config = load_studio_config(workspace_dir=self.enterContext(TemporaryDirectory()),
                                         env={"STUDIO_GPU_MODE": "auto"})
        self.plan = self.enterContext(patch.object(operations, "current_strategy"))
        self.batch = self.enterContext(patch.object(operations.production, "run_batch"))
        self.video = self.enterContext(patch.object(operations, "build_video_pack"))
        self.events = self.enterContext(patch.object(operations.progress, "emit"))

    def run_daily(self, *accounts):
        slots = [dict(platform=p, time="", topic="daily") for p in accounts]
        self.plan.return_value = dict(version=4, calendar=dict.fromkeys(operations.DAYS, slots))
        return operations.run_workflow(self.config, None, "today")

    def test_no_slots_never_reports_a_delivery(self):
        with patch.object(operations, "_preflight") as check:
            result = self.run_daily()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_scheduled_work")
        self.assertEqual((result["total"], result["succeeded"]), (0, 0))
        check.assert_not_called()
        self.batch.assert_not_called()

    def test_missing_official_code_stops_before_preparation(self):
        with patch("content_platform.studio.draft_media.official_target", return_value=""):
            result = self.run_daily("shipinhao")
        self.assertEqual(result["error"], "official_code_unreadable")
        self.events.assert_called_with("preflight", state="blocked", error="official_code_unreadable")
        self.video.assert_not_called()
        self.batch.assert_not_called()

    def test_auto_mode_requires_motion_even_when_not_set_in_environment(self):
        self.video.return_value.error = "motion_rejected"
        with patch.object(operations, "_preflight", return_value="") as check:
            result = self.run_daily("douyin_pet")
        self.assertFalse(result["ok"])
        self.assertEqual(check.call_args.args[1], {"douyin_pet"})
        for call in (check, self.video, self.batch):
            call.assert_called_once()
            self.assertTrue(call.call_args.args[0].require_wan_motion)
        self.assertFalse(self.config.require_wan_motion)
