"""Production-only video boundaries. No media generation, network or account access."""
import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_review, comfy_client, delivery, operations, production, video
from tests.studio.test_narration501 import reviewed_examples
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.playbooks import ACCOUNT_SEEDS


def archive_proof(platform, root, files, recipe):
    qc = dict.fromkeys(("dimensions", "audio_stream", "duration", "loudness", "ducking", "ai_metadata",
                        "motion", "subtitles", "prescreen", "cinema", "body_visual", "verdict", "three_tracks"), True)
    if platform in ("youtube_shorts", "tiktok"):
        qc["english_ocr"] = True
    evidence = root / f"{platform}.json"
    checks = dict(renderer="remotion+ffmpeg", fallback_reason="", bgm={"category": recipe["bgm_mood"]},
                  transitions=recipe["transitions"], render_backend="digital_24g_wan22",
                  i2v_shots_count=2, vlm_motion_score=9, motion_mode="acceptance",
                  outro_qr_embedded=platform == "shipinhao", schema_version=2)
    rows = [dict(motion={}) for _ in range(5)]
    for i in (0, 3):
        name = f"evidence/shot_{i+1:02d}_01.triptych.png"
        files.setdefault(name, files["cover.png"])
        rows[i]["motion"]["clips"] = [dict(
            passed=True, score=9, model="gpt-6.2-sol", image_observed=True,
            width=832 if platform == "bilibili" else 480, height=480 if platform == "bilibili" else 832,
            consistent_identity=True, natural_anatomy=True, matches_action=True,
            dimensions=dict(anatomy=9, action=9, continuity=9), start_pose_verified=True,
            indices=[0, 24, 48], fps=16, frames=49, duration_s=49/16, uniform_delta=[2]*8,
            uniform_indices=list(range(0, 49, 6)), start_frame_sha256="f"*64, sha256=str(i)*64,
            scene_sha256="e"*64, strip=name, strip_sha256=video.digest(files[name]))]
    evidence.write_text(json.dumps(dict(platform=platform, visual_recipe=recipe, qc=qc, **checks,
                                        scene_manifest=dict(scenes=rows),
                                        files={k: video.digest(p) for k, p in files.items()
                                               if k != "cinema_evidence.json"})))
    files["cinema_evidence.json"] = evidence
    return dict(visual_recipe=recipe, checks=dict(**checks, **qc, evidence_sha256=video.digest(evidence)))


class HandoffTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = load_studio_config(workspace_dir=self.root, env={"STUDIO_GPU_MODE": "auto"})
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.enterContext(patch.object(production, "batch_session", side_effect=AssertionError("no session")))
        self.enterContext(patch.object(video, "synthesize_tts_segments", side_effect=AssertionError("no speech")))

    def test_experimental_schedule_never_reaches_production(self):
        with (patch.dict(os.environ, STUDIO_WAN_STEPS="6"),
              reviewed_examples("douyin_pet")):
            self.assertEqual(operations._preflight(self.cfg, {"douyin_pet"}), "invalid_wan_steps")
            with self.assertRaisesRegex(ValueError, "invalid_wan_steps"):
                comfy_client._graph("i2v_action_clip", "lift the cup", seed=1, image="input.png", wide=False,
                                    prefix="sample", production=True)
            result = video.build_video_pack(self.cfg, topic=ACCOUNT_SEEDS["douyin_pet"][0],
                                             platform="douyin_pet")
            self.assertEqual(result["error"], "preflight:invalid_wan_steps")

    def test_single_video_stops_before_spend_and_preview_never_probes_remote(self):
        args = dict(platform="shipinhao", topic=ACCOUNT_SEEDS["shipinhao"][0], use_llm=False)
        with (patch.object(operations, "archive") as archive, patch.object(operations, "_preflight") as probe):
            probe.return_value = "archive_unavailable"
            result = operations.video_delivery(self.cfg, self.ledger, **args)
            self.assertEqual(result["error"], "archive_unavailable")
            self.assertTrue(probe.call_args.args[0].require_wan_motion)
            self.assertEqual(probe.call_args.args[1], {"shipinhao"})
            preview = operations.video_delivery(self.cfg, self.ledger, **args, render_video=False)
            self.assertEqual(preview["error"], "preview_only")
            with reviewed_examples("shipinhao"):
                local = operations.video_delivery(self.cfg, self.ledger, **dict(args, use_llm=True), sync_onedrive=False)
            self.assertEqual(local["error"], "official_code_unreadable")
            off = operations.video_delivery(replace(self.cfg, gpu_mode="off"), self.ledger, **args)
            self.assertEqual(off["error"], "archive_unavailable")
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(probe.call_args.kwargs["wan_accounts"], set())
            pet = operations.video_delivery(replace(self.cfg, gpu_mode="off"), self.ledger,
                                            topic=ACCOUNT_SEEDS["douyin_pet"][0], platform="douyin_pet")
            self.assertEqual(pet["error"], "wan_motion_required")
            self.assertEqual(probe.call_count, 2)
            archive.assert_not_called()

    def test_no_cross_account_or_fallback_archive_even_without_strict_flag(self):
        pack = dict(ok=True, platform="tiktok", status="manual_pack_ready", gate_passed=True,
                    render_backend="digital_24g_wan22", i2v_shots_count=2, vlm_motion_score=9)
        with patch.object(operations, "archive") as archive:
            for data, code in ((pack.copy(), "video_account_mismatch"),
                               (dict(pack, render_backend="v42_fallback"), "wan_motion_required")):
                result = operations._deliver_video(self.cfg, self.ledger, data, "sample", "youtube_shorts", True)
                self.assertEqual(result["error"], code)
                self.assertFalse(result["ok"])
            archive.assert_not_called()

    def test_all_seven_actual_handoff_text_files_and_tamper(self):
        for platform in video.VIDEO_PLATFORMS:
            with self.subTest(platform=platform):
                pack = video.build_video_pack(self.cfg, platform=platform, topic=ACCOUNT_SEEDS[platform][0],
                                               offline_only=True)
                script = Path(pack["script_path"]).read_text()
                card = Path(pack["paste_card_path"]).read_text()
                check = cinema_review._copy_ok
                self.assertTrue(check(self.cfg, pack, script, card))
                self.assertFalse(check(self.cfg, pack, script + "extra", card))
                self.assertFalse(check(self.cfg, pack, script, card.replace(pack["disclosure"], "")))
                original = pack["paste_summary"]["body"]
                for text in ("加微信", "片内禁用词", "中文" if platform in ("youtube_shorts", "tiktok")
                             else "喂巧克力很安全" if platform == "douyin_pet" else "扫码加群"):
                    blocked = self.root / "blocklist"
                    blocked.write_text("片内禁用词")
                    new = original + "\n" + text
                    pack["paste_summary"]["body"] = new
                    self.assertFalse(check(replace(self.cfg, pii_blocklist_file=blocked),
                                           pack, script, card.replace(original, new)), text)

    def test_arbitrary_metadata_tags_and_incomplete_qc_never_attest_disclosure(self):
        tags = dict(ai_disclosure="GB 45438-2025", comment="AI-Assisted visuals and narration (GB 45438-2025)")
        self.assertTrue(cinema_review._metadata_ok(dict(ok=True, tags=tags)))
        for changes in (dict(comment="edited"), dict(ai_disclosure="")):
            self.assertFalse(cinema_review._metadata_ok(dict(ok=True, tags={**tags, **changes})))
        self.assertFalse(cinema_review._metadata_ok(dict(ok=False, tags=tags)))
        self.assertFalse(cinema_review._qc_ok("tiktok", {"dimensions": True}))

    def test_archive_blocks_missing_review_zero_shots_and_post_review_swap(self):
        asset = self.root / "fixture"
        asset.write_bytes(b"original")
        names = ["short_9x16.mp4", "cover.png", "cover.review.json", "script.md", "captions.srt",
                 "发布粘贴卡.md", "jianying_draft/draft_content.json"]
        files = dict.fromkeys(names, asset)
        bundle = archive_proof("tiktok", self.root, files, video.resolve_recipe(None, "tiktok"))
        options = dict(platform="tiktok", job_id="sample", topic="brief", title="sample",
                       status="manual_pack_ready", files=files, gates=[dict(name="cinema_final", passed=True)], **bundle)
        with patch.object(delivery, "sync_to_onedrive") as upload:
            for change in [dict(gates=[dict(passed=True)]),
                           dict(checks=dict(bundle["checks"], i2v_shots_count=0))]:
                with self.assertRaisesRegex(PolicyViolationError, "missing video final review"):
                    delivery.archive(self.cfg, self.ledger, **{**options, **change})
            replaced = self.root / "replacement"
            replaced.write_bytes(b"modified")
            files["short_9x16.mp4"] = replaced
            with self.assertRaisesRegex(PolicyViolationError, "differs from final review"):
                delivery.archive(self.cfg, self.ledger, **options)
            upload.assert_not_called()

    def test_old_receipts_stay_readable_but_a_new_film_needs_the_scene_contract(self):
        asset = self.root / "fixture"
        asset.write_bytes(b"original")
        names = ["short_9x16.mp4", "cover.png", "cover.review.json", "script.md", "captions.srt",
                 "发布粘贴卡.md", "jianying_draft/draft_content.json"]
        files = dict.fromkeys(names, asset)
        bundle = archive_proof("tiktok", self.root, files, video.resolve_recipe(None, "tiktok"))
        evidence = files["cinema_evidence.json"]
        record = json.loads(evidence.read_bytes())
        del record["schema_version"], bundle["checks"]["schema_version"]
        evidence.write_text(json.dumps(record))
        bundle["checks"]["evidence_sha256"] = video.digest(evidence)
        options = dict(platform="tiktok", job_id="sample", topic="brief", title="sample", date="2026-01-01",
                       status="manual_pack_ready", files=files, gates=[dict(name="cinema_final", passed=True)], **bundle)
        with patch.object(delivery, "sync_to_onedrive", return_value=dict(synced=False)):
            with self.assertRaisesRegex(PolicyViolationError, "scene evidence contract missing"):
                delivery.archive(self.cfg, self.ledger, **options)
            folder = self.cfg.workspace_dir / "deliveries/tiktok/2026-01-01-brief"
            self.assertFalse((folder / "receipt.json").exists())
            with patch("content_platform.studio.scene_media.SCHEMA", None):
                delivery.archive(self.cfg, self.ledger, **options)   # As an earlier release stored it.
            again = delivery.archive(self.cfg, self.ledger, **options)
        self.assertTrue(Path(again["archive_dir"]).is_dir())

    def test_approved_music_is_bound_to_mix_input(self):
        path = self.root / "fixture"
        path.write_bytes(b"original")
        track = {"sha256": video.digest(path)}
        snapshot = video._mix_source(path, track, self.root)
        path.write_bytes(b"swapped")
        self.assertEqual(snapshot.read_bytes(), b"original")
        with self.assertRaisesRegex(ValueError, "track_changed"):
            video._mix_source(path, track, self.root)

    def test_cpu_knowledge_path_retains_qr_and_delivery_checks_without_wan(self):
        from content_platform.studio import mcp_server
        cfg = replace(self.cfg, gpu_mode="off")
        with (patch.dict(os.environ, STUDIO_WAN_STEPS="6"),
              patch.object(operations, "archive") as archive,
              patch.object(comfy_client, "wan_steps", side_effect=AssertionError("no Wan preflight")),
              reviewed_examples("shipinhao"),
              patch("content_platform.studio.draft_media.official_target", return_value="") as qr):
            item = mcp_server.call_tool("studio_build_video_pack", dict(
                platform="shipinhao", topic=ACCOUNT_SEEDS["shipinhao"][0], sync_onedrive=False),
                config=cfg, ledger=self.ledger)
            self.assertEqual(item["error"], "official_code_unreadable")
            qr.assert_called_once()
            archive.assert_not_called()

    def test_single_cpu_account_must_still_pass_final_review(self):
        cfg = replace(self.cfg, gpu_mode="off")
        data = dict(ok=True, status="manual_pack_ready", platform="douyin_ai", gate_passed=True,
                    render_backend="remotion_demo", motion_mode="acceptance")
        with (patch.object(operations, "archive") as archive,
              patch.object(operations, "_preflight", return_value="") as preflight,
              patch.object(operations, "build_video_pack", return_value=data),
              patch("content_platform.studio.visual_sync.demo_metrics", return_value=True),
              patch("content_platform.studio.visual_sync.verified", return_value=True),
              patch.object(operations.gates, "final_video_check", return_value={"passed": False}) as review):
            result = operations.video_delivery(cfg, self.ledger, topic=ACCOUNT_SEEDS["douyin_ai"][0],
                                               platform="douyin_ai", use_llm=True)
            self.assertEqual(preflight.call_args.kwargs["wan_accounts"], set())
            self.assertTrue(preflight.call_args.args[0].require_wan_motion)
            review.assert_called_once()
            self.assertEqual(result["error"], "video_final_review")
            archive.assert_not_called()
