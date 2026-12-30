"""Strict live-batch behavior using isolated stores and no network access."""

import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import cinema_script, jobs, operations, poster, production, shoot, video
from tests.studio.test_narration501 import reviewed_examples
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.llm import LLMResponse
from content_platform.studio.mcp_server import call_tool
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


class StrictBatchTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = load_studio_config(workspace_dir=tmp.name, env={
            "STUDIO_REQUIRE_WAN_MOTION": "true", "STUDIO_GPU_MODE": "auto"})
        self.ledger = StudioLedger(self.cfg.db_path, persistent=True)
        self.addCleanup(self.ledger.close)

    def test_all_prepares_once_and_uses_one_window_before_writes(self):
        events = []
        expected = (*operations.DRAFTS, operations.XHS, *video.VIDEO_PLATFORMS)

        def stages(account):
            events.append(("prepare", account))
            yield Mock(spec=shoot.Film, complete=True, pack={}) if account in video.VIDEO_PLATFORMS else None
            events.append(("gpu" if account in video.VIDEO_PLATFORMS else "local", account))
            yield
            return {"job_id": account, "gate_passed": True}

        @contextmanager
        def window(config):
            events.append(("wake", None))
            try:
                yield SimpleNamespace()
            finally:
                events.append(("release", None))

        def deliver(platform):
            events.append(("deliver", platform))
            ids = {"juejin": "juejin:42", "wechat": "wechat:sample", "zhihu": "https://zhuanlan.zhihu.com/p/42/edit"}
            if platform in ids:
                return dict(ok=True, status="draft_saved", archive_status="verified",
                            external_id=ids[platform], readback={"verified": True})
            return dict(job_id=platform, ok=True, status="manual_pack_ready", archive_status="verified")

        def approved(platform):
            return operations.LocalApproval({"input": Path(__file__)}, lambda: deliver(platform))

        with (patch.object(operations, "_preflight", return_value=""),
              patch.object(production, "run_rounds"),
              patch.object(operations, "build_video_pack",
                           side_effect=lambda cfg, **kw: production.Production(stages(kw["platform"]))),
              patch.object(operations, "compose_master_and_adaptations",
                           side_effect=lambda cfg, **kw: production.Production(stages(kw["platforms"][0]))),
              patch.object(production, "batch_session", window),
              patch.object(operations, "_deliver_video", side_effect=lambda *args, **kw: approved(args[4])),
              patch.object(operations, "push_platform_draft", side_effect=lambda p, *a, **kw: approved(p))):
            job = call_tool("studio_run_workflow", {"scope": "all", "use_llm": True},
                            config=self.cfg, ledger=self.ledger)
            jobs.drain()
            final = jobs.job_status(self.ledger, job["job_id"])
        self.assertEqual(final["status"], "succeeded")
        self.assertCountEqual(events[:11], [("prepare", name) for name in expected])
        self.assertCountEqual(events[11:15], [("local", name) for name in expected[:4]])
        self.assertEqual(events[15], ("wake", None))
        self.assertEqual(events[16:19], [("gpu", name) for name in ("douyin_ai", "shipinhao", "bilibili")])
        self.assertCountEqual(events[16:23], [("gpu", name) for name in expected[4:]])
        self.assertEqual(events[23], ("release", None))
        self.assertEqual(events[24:], [("deliver", name) for name in expected])

    def test_missing_or_rejected_motion_stops_before_fallback_and_writes_refusal(self):
        speech = dict(engine="edge-tts-concurrent", segments=["narration"] * 5)
        cues = [{"duration_s": 8}] * 5
        topic = ACCOUNT_SEEDS["douyin_pet"][0]
        for reason, available in (("gpu_batch_timeout_capped", False), ("disk_low", False),
                                   ("motion_rejected", True)):
            with (self.subTest(reason=reason), reviewed_examples("douyin_pet"),
                  patch.object(video, "synthesize_tts_segments", return_value=(speech, cues)),
                  patch.object(video, "_backgrounds") as fallback, patch.object(video, "render") as render,
                  patch.object(video, "_music", return_value=(None, {"category":get_playbook("douyin_pet")["bgm"],
                                                                    "bgm_match_reason":"ok"})),
                  patch.object(video, "_action_frame", side_effect=ValueError("motion_rejected")),
                  patch.object(shoot, "review_motion", return_value={"passed": False}),
                  patch.object(poster, "create_poster") as cover):
                def art(*args, **kwargs):
                    args[-1].touch()
                    return dict(path=args[-1], passed=True, score=9)

                cover.side_effect = art
                work = video.build_video_pack(self.cfg, platform="douyin_pet", topic=topic, _defer=True)
                self.assertTrue(work.ready)
                work.generate(SimpleNamespace(client=available, reason="" if available else reason, images=0,
                                                  motion=lambda *a, **kw: None, config=self.cfg))
                pack = work.finish()
                self.assertFalse(pack["ok"])
                self.assertFalse(pack["gate_passed"])
                self.assertEqual(pack["gpu_fallback_reason"], reason)
                receipt = json.loads(Path(pack["receipt_path"]).read_bytes())
                self.assertEqual(receipt["status"], "blocked")
                self.assertEqual(receipt["error"], reason)
                self.assertIsNone(receipt["render_backend"])
                self.assertIsNone(receipt["vlm_motion_score"])
                fallback.assert_not_called()
                render.assert_not_called()

    def test_strict_delivery_rejects_zero_fake_or_unscored_motion(self):
        wan = "digital_24g_wan22"
        for backend, count, score in (("v42_fallback", 3, 9), (wan, 0, 9), (wan, True, 9),
                                      (wan, 3, None), (wan, 3, 8.49), (wan, 3, float("nan"))):
            with self.subTest(backend=backend, count=count, score=score), patch.object(operations, "archive") as archive:
                pack = dict(ok=True, gate_passed=True, status="manual_pack_ready", render_backend=backend,
                            i2v_shots_count=count, vlm_motion_score=score)
                result = operations._deliver_video(self.cfg, self.ledger, pack, "test", "shipinhao", True)
                self.assertEqual(result["error"], "wan_motion_required")
                self.assertFalse(result["ok"])
                archive.assert_not_called()

    def test_one_editorial_repair_rechecks_every_direction_and_counts_all_calls(self):
        platform = "youtube_shorts"
        spec = get_playbook(platform)
        valid = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], spec, False, {})
        for row in valid["scenes"]:
            row["component"] = dict(kind="steps", items=[row["headline"], row["anchor"]], basis="demo",
                                    check="Open the bag and check each compartment in order.")
        valid_response = LLMResponse(json.dumps(valid), "fixture", "test", 8, 7, 6)
        valid["scenes"][0]["anchor"] = "nonexistent phrase"
        invalid = LLMResponse(json.dumps(valid), "fixture", "test", 1, 2, 3)
        args = self.cfg, platform, "What to pack?", spec, True
        costs = {}
        with patch.object(cinema_script, "StudioLLMClient") as client:
            complete = client.return_value.complete
            review = dict(checks=[dict(index=i, verdict="ok") for i in range(5)])
            complete.side_effect = [invalid, valid_response, LLMResponse(json.dumps(review), "fixture", "test", 4, 3, 2)]
            result = cinema_script.plan(*args, costs)
            self.assertIn("missing_narration_anchor", complete.call_args_list[1].kwargs["system_prompt"])
            self.assertNotIn("nonexistent phrase", complete.call_args_list[1].kwargs["system_prompt"])
            self.assertEqual(result["mode"], "llm")
            self.assertEqual([costs[k] for k in ("input_tokens", "output_tokens", "latency_ms")], [13, 12, 11])
            complete.reset_mock()
            complete.side_effect = [invalid, invalid]
            with self.assertRaisesRegex(ValueError, "missing_narration_anchor"):
                cinema_script.plan(*args, {})
            self.assertEqual(complete.call_count, 2)
