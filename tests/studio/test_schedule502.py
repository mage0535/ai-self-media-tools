"""Whole-queue checks with ordinary local files and no renderer or network."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, Mock

from content_platform.studio import gpu_worker, operations, production, shoot
from content_platform.studio.config import load_studio_config


class RoundTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = load_studio_config(workspace_dir=temp.name, env={"STUDIO_GPU_MODE": "auto"})
        self.gpu = SimpleNamespace(client=True, images=0, config=self.config, reason="", motion=self.motion)
        self.log = []
        self.films = [self.make_film(i) for i in range(7)]

    def make_film(self, i):
        root = self.root / str(i)
        root.mkdir()
        scenes = [dict(i2v=True, motion_prompt=f"Raise {i} {j}.", negative_prompt="static") for j in range(2)]

        def draw(gpu, index, number, frames):
            gpu.images += 1
            self.log.append(("frame", i, index, number))
            path = root / f"{index}-{number}.png"
            path.write_bytes(bytes([i, index, number]))
            scenes[index].update(start_pose_verified=True, start_frame_sha256=shoot._digest(path))
            return path
        return shoot.Film(dict(pack_dir=str(root), aspect="9:16", scenes=scenes), draw)

    def motion(self, prompt, source, destination, **kwargs):
        i, j, _ = source.read_bytes()
        self.log.append(("action", i, j, prompt))
        destination.write_bytes(bytes([i, j]))

    def test_two_rounds_across_seven_accounts_then_four_shared_retries(self):
        def audit(config, path, scene):
            self.assertNotIn("steady", scene["motion_prompt"])
            if len(self.log) <= 28:
                return dict(passed=False, feedback="Keep the same hand steady.")
            return dict(passed=True, score=9)
        with patch.object(shoot, "review_motion", side_effect=audit):
            shoot.run_rounds(self.gpu, self.films)
        self.assertEqual([e[0] for e in self.log], ["frame"]*14 + ["action"]*18)
        self.assertEqual([e[1:3] for e in self.log[14:28]], [(i, j) for j in range(2) for i in range(7)])
        self.assertTrue(all("steady" in e[-1] for e in self.log[28:]))
        self.assertTrue(all(f.error for f in self.films))

    def test_network_retry_never_regenerates_or_revises_the_brief(self):
        with patch.object(shoot, "review_motion", side_effect=[
                dict(error="motion_review_unavailable"), dict(passed=True, score=9),
                dict(passed=True, score=8.6)]) as review:
            shoot.run_rounds(self.gpu, self.films[:1])
        self.assertEqual(self.films[0].result(), (2, 8.6))
        self.assertEqual(len(self.log), 4)
        self.assertEqual(review.call_args_list[0], review.call_args_list[1])

    def test_pose_repair_first_and_missing_evidence_without_render(self):
        film = self.films[0]
        original = film.draw

        def draw(*args):
            path = original(*args)
            if args[1:3] != (0, 0):
                return path
        film.draw = draw
        with patch.object(shoot, "review_motion", return_value=dict(passed=True, score=9)):
            shoot.run_rounds(self.gpu, [film])
        self.assertEqual(film.result(), (2, 9))
        self.assertEqual([e[0] for e in self.log], ["frame"]*3 + ["action"]*2)
        self.assertEqual(film.frames[0].name, "0-1.png")
        film.frames[0].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "unverified_keyframe"):
            shoot._attempt(self.gpu, film, 0, 1, "")
        self.assertEqual(len(self.log), 5)

    def test_dynamic_budget_and_early_cleanup(self):
        gpu = gpu_worker.Session(self.config)
        gpu._live = Mock(return_value=1700)
        budget = gpu_worker.RenderBudget(gpu)
        self.assertTrue(budget.admit(0, 14, "motion", extra=True))
        budget.record("motion", 181)
        budget.record("motion", 118)
        self.assertFalse(budget.admit(0, 14, "motion", extra=False))
        gpu._live.return_value = 1600
        self.assertTrue(budget.admit(0, 13, "motion", extra=False))
        self.assertFalse(budget.admit(0, 13, "motion", extra=True))
        gpu.client = True
        gpu._live.return_value = 80
        with patch.object(gpu, "motion") as render:
            shoot.run_rounds(gpu, self.films)
            render.assert_not_called()
        self.assertFalse(self.log)
        self.assertEqual({f.error for f in self.films}, {"gpu_budget_exhausted"})

    def test_failed_film_isolated_and_ordinary_art_outside_lease(self):
        timeline = []

        def stages(film=None):
            gpu = yield film
            timeline.append(bool(gpu.client))
            yield
            self.assertEqual(timeline[-1], "released")
            return film.result() if film else "ready"

        @contextmanager
        def session(cfg):
            self.assertEqual(timeline, [False])
            yield self.gpu
            timeline.append("released")

        def check(cfg, path, scene):
            return dict(passed=path.read_bytes()[0] != 2, score=9)
        tasks = [production.Production(stages(f)) for f in self.films]
        tasks.append(production.Production(stages()))
        with patch.object(production, "batch_session", session), patch.object(shoot, "review_motion", check):
            result = production.run_batch(self.config, tasks)
        self.assertEqual(result.count((2, 9)), 6)
        self.assertIsNone(result[2])
        self.assertEqual(result[-1], "ready")

    def test_unreadable_follow_card_stops_all_before_planning_and_power(self):
        with patch.object(operations, "current_strategy") as strategy, patch.object(
                production, "batch_session") as wake, patch.object(
                operations, "compose_master_and_adaptations") as draft, patch.object(
                operations, "build_video_pack") as build:
            platforms = [*operations.DRAFTS, operations.XHS, *operations.VIDEO_PLATFORMS]
            slots = [dict(platform=p, time="") for p in platforms]
            strategy.return_value = dict(calendar=dict.fromkeys(operations.DAYS, slots), version=1)
            result = operations.run_workflow(self.config, None, scope="all")
            self.assertEqual(result["error"], "channels_code_missing")
            self.assertEqual(len(result["items"]), 11)
            for task in [wake, draft, build]:
                task.assert_not_called()
