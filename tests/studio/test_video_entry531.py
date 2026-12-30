"""Seeded scripts are local previews. They can never become production candidates."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, mcp_server, operations, video, visual_sync
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


class VideoEntryTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.cfg = load_studio_config(workspace_dir=root, env={"STUDIO_GPU_MODE": "auto"})
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        for module, name in ((video.production, "batch_session"), (visual_sync, "ground_action"),
                             (video, "_attach_examples"), (video, "synthesize_tts_segments"),
                             (video, "render"), (operations, "archive")):
            guard = self.enterContext(patch.object(module, name, side_effect=AssertionError(name)))
            self.addCleanup(guard.assert_not_called)
        self.planner = self.enterContext(patch.object(cinema_script, "StudioLLMClient"))
        self.planner.return_value.available = False

    def test_all_seed_topics_require_authoring_when_production_omits_use_llm(self):
        for platform in video.VIDEO_PLATFORMS:
            args = dict(platform=platform, topic=ACCOUNT_SEEDS[platform][0])
            with self.subTest(platform=platform):
                for result in (
                    video.build_video_pack(self.cfg, **args),
                    mcp_server.call_tool("studio_build_video_pack", dict(args, sync_onedrive=False),
                                         config=self.cfg, ledger=self.ledger),
                ):
                    self.assertEqual(result["error"], "storyboard:model_unavailable")
                    self.assertFalse(result["gate_passed"])
        self.assertEqual(self.planner.call_count, 2 * len(video.VIDEO_PLATFORMS))

    def test_disabled_authoring_can_only_produce_local_preview(self):
        for platform in ("douyin_pet", "douyin_ai"):
            args = dict(platform=platform, topic=ACCOUNT_SEEDS[platform][0], use_llm=False)
            blocked = video.build_video_pack(self.cfg, **args)
            self.assertEqual(blocked["error"], "production_llm_required")
            preview = video.build_video_pack(self.cfg, **args, render_video=False)
            self.assertEqual(preview["error"], "preview_only")
            self.assertEqual(preview["generation_mode"], "editorial")
            self.assertFalse(preview["ok"])
        self.planner.assert_not_called()

    def test_restored_preview_cannot_enter_production(self):
        platform = "douyin_pet"
        topic = ACCOUNT_SEEDS[platform][0]
        legacy = cinema_script.plan(self.cfg, platform, topic, get_playbook(platform), False, {})
        with patch.object(video.checkpoints, "restore", return_value=dict(story=legacy)):
            result = video.build_video_pack(self.cfg, platform=platform, topic=topic)
        self.assertEqual(result["error"], "reviewed_storyboard_required")
        self.planner.assert_not_called()
