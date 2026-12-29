"""Budget boundaries and real scheduling with a local clock and fixed review inputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import gpu_worker, motion_review, poster, shoot
from content_platform.studio.config import load_studio_config
from tests.studio.test_motion50 import accepted
from tests.studio.test_subject_review525 import shot


class PortraitBudgetTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.gpu = gpu_worker.Session(load_studio_config(workspace_dir=self.root, env={}))
        self.gpu.client = True
        self.gpu.started = 100
        self.gpu.deadline = self.gpu.started + 1346
        self.now = self.gpu.started + 368
        self.gpu._live = lambda: self.gpu.deadline - self.now
        self.calls = []

    def test_reserve_applies_once_for_cold_boot_and_review(self):
        b = gpu_worker.RenderBudget(self.gpu)
        b.record("motion", 92)
        end = gpu_worker.work_deadline(self.gpu)
        self.assertEqual(end, self.gpu.deadline - 60)
        self.now = end - 92
        self.assertTrue(b.admit(0, 0, "motion", extra=True))
        self.assertFalse(b.admit(0, 1, "motion", extra=True))
        self.now += .01
        self.assertFalse(b.admit(0, 0, "motion", extra=True))
        self.gpu.deadline = self.gpu.started + 120
        self.assertEqual(gpu_worker.work_deadline(self.gpu), self.gpu.started + 96)

    def run_film(self, pass_at=None, subject="person"):
        s = shot(subject, "turn_head")
        s.update(motion_mode="daily", negative_prompt="static", scene=1)
        scenes = [s] + [dict(motion_mode="daily", i2v=False) for _ in range(4)]

        def draw(*args):
            self.now += 52
            pose = self.root / "start.png"
            pose.write_bytes(b"start")
            s.update(start_pose_verified=True, start_frame_sha256=shoot._digest(pose))
            return pose

        def render(direction, source, path, *, seed, **kw):
            self.now += 84
            self.calls.append((direction, seed))
            path.write_bytes(str(seed).encode())

        def inspect(*args):
            with gpu_worker.measure_phase("vlm_review_s"):
                self.now += 8
            if len(self.calls) == pass_at:
                return accepted()
            return accepted(matches_action=False, dimensions=dict(anatomy=9.4, action=7.5, continuity=9.2),
                            feedback="Keep both eyes on the lens at the end.")

        self.gpu.motion = render
        film = shoot.Film(dict(platform="douyin_ai", motion_mode="daily", pack_dir=str(self.root),
                               aspect="9:16", scenes=scenes), draw)
        info = dict(indices=[0, 24, 48], uniform_indices=list(range(0, 49, 6)), uniform_delta=[1]*8,
                    frames=49, fps=16, duration_s=49/16, width=480, height=832)
        with (patch.object(motion_review, "_frames", return_value=(b"strip", info)),
              patch.object(poster, "_visual", side_effect=inspect),
              patch.object(shoot, "time") as clock):
            clock.monotonic.side_effect = lambda: self.now
            self.enterContext(patch.object(gpu_worker, "time", clock))
            shoot.run_rounds(self.gpu, [film], pipeline=False)
        return film

    def test_three_corrections_can_finish_with_original_proof(self):
        film = self.run_film(pass_at=4)
        self.assertEqual(len({d for d, _ in self.calls}), 4)
        self.assertEqual(len({s for _, s in self.calls}), 4)
        self.assertEqual(film.result(), (1, 9))
        self.assertEqual(film.accepted[0][1]["retries"], 3)
        self.assertEqual(len(motion_review.approved_clips(self.root, film.pack["scenes"][0], False)), 1)

    def test_stop_on_first_pass(self):
        self.assertEqual(self.run_film(pass_at=1).result(), (1, 9))
        self.assertEqual(len(self.calls), 1)

    def test_fourth_rejection_never_delivers(self):
        film = self.run_film()
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(film.error, "motion_rejected")
        self.assertFalse(film.accepted)

    def test_tight_budget_cannot_start_last_redraw(self):
        self.gpu.deadline = self.now + 52 + 3*92 + 91 + 60
        film = self.run_film(pass_at=4)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(film.error, "gpu_budget_exhausted")

    def test_pet_redraw_limit_unchanged(self):
        film = self.run_film(subject="pet")
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(film.error, "motion_rejected")
