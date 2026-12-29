from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import production, shoot, operations, gpu_worker


def checked_frame(pack, root):
    def draw(gpu, index, attempt, frames):
        path = Path(root) / f"{index}.png"
        path.write_bytes(bytes([index]))
        pack["scenes"][index].update(start_pose_verified=True, start_frame_sha256=shoot._digest(path))
        return path
    return draw


class BatchTests(TestCase):
    def test_gpu_stages_are_bounded_by_one_lease_before_delivery(self):
        events = []

        @contextmanager
        def lease(config):
            events.append("wake")
            try:
                yield "exclusive"
            finally:
                events.append("release")

        def stages(index):
            events.append(("text", index))
            session = yield Mock(spec=shoot.Film, complete=True, pack={}) if index < 7 else None
            if index < 7:
                self.assertEqual(session, "exclusive")
                events.append(("gpu", index))
            else:
                self.assertIsNone(session.client)
                events.append(("cpu", index))
            yield
            events.append(("local", index))
            return index

        cfg = SimpleNamespace(max_concurrent=3)
        with patch.object(production, "batch_session", lease), patch.object(production, "run_rounds"):
            jobs = [production.produce(cfg, stages(i), True) for i in range(11)]
            self.assertEqual(production.run_batch(cfg, jobs), list(range(11)))
        self.assertEqual(events[:11], [("text", i) for i in range(11)])
        self.assertEqual(events[11:15], [("cpu", i) for i in range(7, 11)])
        self.assertEqual(events[15:24], ["wake", *[("gpu", i) for i in range(7)], "release"])
        self.assertEqual(sorted(events[24:]), [("local", i) for i in range(11)])

    def test_single_failed_title_does_not_abort_its_peers(self):
        def stages(i):
            yield
            if i == 1:
                raise ValueError("private")
            yield
            if i == 2:
                raise OSError("private")
            return i

        tasks = [production.Production(stages(i)) for i in range(4)]
        cfg = SimpleNamespace(max_concurrent=2, gpu_mode="off")
        self.assertEqual(production.run_batch(cfg, tasks), [0, None, None, 3])
        self.assertEqual([job.error for job in tasks], [None, "ValueError", "OSError", None])

    def test_no_wake_for_all_rejected_text(self):
        def invalid():
            if False:
                yield
            return {"ok": False}

        with patch.object(production, "batch_session") as lease:
            tasks = [production.Production(invalid())]
            self.assertEqual(production.run_batch(SimpleNamespace(max_concurrent=1), tasks), [{"ok": False}])
            lease.assert_not_called()

    def test_failed_motion_has_one_initial_attempt_and_two_corrections(self):
        import tempfile
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            gpu = Mock(config=SimpleNamespace(pii_blocklist_file=None), images=0, reason="")
            scene = dict(scene=1, i2v=True, motion_prompt="She taps the screen.", negative_prompt="no distortion")
            pack = dict(scenes=[scene, dict(scene, scene=2)], pack_dir=tmp, visual_recipe={}, aspect="9:16")
            film = shoot.Film(pack, checked_frame(pack, tmp))
            with patch.object(shoot, "review_motion", side_effect=[
                    {"passed": False, "feedback": "Keep fingers steady."}, {"passed": True, "score": 9},
                    {"passed": False, "feedback": "Keep fingers steady."},
                    {"passed": False, "feedback": "Keep fingers steady."}]):
                shoot.run_rounds(gpu, [film])
                with self.assertRaisesRegex(ValueError, "motion_rejected"):
                    film.result()
            self.assertEqual(gpu.motion.call_count, 4)
            self.assertEqual(sum(c.args[0].startswith("She taps") and "01_take" in c.args[2].name
                                 for c in gpu.motion.call_args_list), 3)
            self.assertIn("Keep fingers steady", gpu.motion.call_args.args[0])
            self.assertNotIn("motion_paths", scene)

    def test_no_partial_motion_when_later_scene_is_rejected(self):
        import tempfile
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            gpu = Mock(config=SimpleNamespace(pii_blocklist_file=None), images=0, reason="")
            scenes = [dict(scene=i+1, i2v=True, motion_prompt="Tap.", negative_prompt="no distortion") for i in range(2)]
            pack = dict(scenes=scenes, pack_dir=tmp, visual_recipe={}, aspect="16:9")
            film = shoot.Film(pack, checked_frame(pack, tmp))
            with patch.object(shoot, "review_motion", side_effect=[
                    {"passed": True, "score": 9}, {"passed": False}]):
                shoot.run_rounds(gpu, [film])
                with self.assertRaisesRegex(ValueError, "motion_rejected"):
                    film.result()
            self.assertTrue(all("motion_paths" not in s for s in scenes))

    def test_workflow_releases_before_draft_and_video_delivery(self):
        order = []
        def stages(kind):
            order.append(kind)
            gpu = yield Mock(spec=shoot.Film, complete=True, pack={}) if kind == "video" else None
            self.assertEqual(gpu.reason, "not_configured" if kind == "video" else "")
            yield
            order.append("finish")
            return {"ok": True, "gate_passed": True, "job_id": kind, "assets": {}}
        def dispatch(*args, **kwargs):
            self.assertEqual(order.count("finish"), 2)
            self.assertIsNone(gpu_worker.CURRENT.get())
            if args[0] == "wechat":
                return dict(ok=True, status="draft_saved", archive_status="verified",
                            external_id="wechat:sample", readback={"verified": True})
            return dict(job_id="clip", ok=True, status="manual_pack_ready", archive_status="verified")
        slots = [dict(platform=name, time="", topic="猫咪", pillar="douyin_pet", angle="",
                      title_pattern="", content_style="") for name in ["douyin_pet", "wechat"]]
        from tempfile import TemporaryDirectory
        from content_platform.studio.config import load_studio_config
        cfg = load_studio_config(workspace_dir=self.enterContext(TemporaryDirectory()), env={"STUDIO_GPU_MODE": "auto"})
        self.enterContext(patch.object(operations, "_preflight", return_value=""))
        self.enterContext(patch.object(production, "run_rounds"))
        with patch.object(operations, "current_strategy", return_value={"calendar": dict.fromkeys(
                operations.DAYS, slots), "version": 4}), patch.object(
                operations, "build_video_pack", side_effect=lambda *a, **kw: production.Production(stages("video"))), patch.object(
                operations, "compose_master_and_adaptations", side_effect=lambda *a, **kw: production.Production(stages("article"))), patch.object(
                operations, "_deliver_video", side_effect=dispatch), patch.object(
                operations, "push_platform_draft", side_effect=dispatch), patch.object(operations, "_annotate", return_value=[]):
            result = operations.run_workflow(cfg, None)
        self.assertTrue(result["ok"])
        self.assertEqual(order, ["video", "article", "finish", "finish"])
