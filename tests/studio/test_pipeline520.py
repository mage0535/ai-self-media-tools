"""Offline GPU scheduling, proof binding, and cancellation. No network or real renderer."""
import copy
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import (cinema_render, control, dashboard, gates, gpu_worker,
                                     motion_review, poster, production, progress, shoot)
from content_platform.studio.config import load_studio_config
from content_platform.studio.playbooks import get_playbook
from content_platform.studio.video import VIDEO_PLATFORMS


class PipelineTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.owner = threading.get_ident()
        self.gpu = SimpleNamespace(config=self.cfg, images=0, motion=self.render, client=True, reason="")
        self.events, self.generations, self.reviews, self.feedback = [], [], [], []
        self.delay = 0
        self.next_folder = 0
        self.enterContext(patch.object(progress, "emit",
                                      lambda stage, **kw: self.events.append((stage, kw))))
        self.enterContext(patch.object(motion_review, "_frames", self.frames))
        self.enterContext(patch.object(poster, "_visual", self.inspect_clip))
        self.addCleanup(gpu_worker.CURRENT.reset, gpu_worker.CURRENT.set(self.gpu))

    def frames(self, path):
        return b"sheet" + path.read_bytes(), dict(
            indices=[0, 32, 64], frames=65, fps=16, width=480, height=832,
            duration_s=65/16, uniform_indices=list(range(0, 65, 8)), uniform_delta=[2]*8)

    def rendered(self, kind, path):
        self.assertEqual(threading.get_ident(), self.owner)
        self.generations.append((kind, path))
        with gpu_worker.measure_phase("gpu_inference_s"):
            time.sleep(self.delay)
        path.write_bytes(str(path.name).encode())

    def render(self, direction, source, path, **options):
        self.rendered("motion", path)

    def inspect(self, kind, path):
        self.assertIs(gpu_worker.CURRENT.get(), self.gpu)
        self.assertIsNotNone(gpu_worker.SHOT.get())
        self.assertNotEqual(threading.get_ident(), self.owner)
        self.reviews.append((kind, path, threading.get_ident()))
        with gpu_worker.measure_phase("vlm_review_s"):
            time.sleep(self.delay)

    def inspect_clip(self, config, strip, instruction, context):
        self.inspect("motion", strip)
        return dict(image_observed=True, natural_anatomy=True, matches_action=True, consistent_identity=True,
                    dimensions=dict(anatomy=9, action=8.5, continuity=9.5))

    def film(self, platform="douyin_ai", mode="daily"):
        self.next_folder += 1
        root = self.root / str(self.next_folder)
        root.mkdir()
        actions = (0,) if platform != "bilibili" and mode == "daily" else (0, 3)
        scenes = [dict(scene=i+1, i2v=i in actions, motion_mode=mode, narration="Raise a cup",
                       motion_prompt="Raise the cup.", negative_prompt="static") for i in range(5)]

        def draw(gpu, index, number, frames, *, feedback=None):
            path = root / f"start_{index}_{number}.png"
            self.rendered("image", path)
            gpu.images += 1
            if feedback:
                self.feedback.append(feedback)

            def review():
                self.inspect("image", path)
                scenes[index].update(start_pose_verified=True, start_frame_sha256=shoot._digest(path), relevance=.72)
                return path
            return shoot.PendingFrame(review)

        return shoot.Film(dict(platform=platform, motion_mode=mode, scenes=scenes, pack_dir=str(root),
                               aspect="16:9" if platform == "bilibili" else "9:16"), draw)

    def test_daily_hook_and_acceptance_full_shots_under_one_lease(self):
        for mode, expected in (("daily", 8), ("acceptance", 14)):
            with self.subTest(mode=mode):
                self.events.clear()
                films = [self.film(platform, mode) for platform in VIDEO_PLATFORMS]
                leases = []

                @contextmanager
                def lease(config):
                    leases.append("open")
                    yield self.gpu
                    leases.append("closed")

                def stages(film):
                    yield film
                    yield
                    self.assertEqual(leases, ["open", "closed"])
                    return film.result()

                with patch.object(production, "batch_session", lease):
                    results = production.run_batch(self.cfg, [production.Production(stages(f)) for f in films])
                self.assertEqual([r[0] for r in results], [len(f.actions) for f in films])
                self.assertEqual(sum(r[0] for r in results), expected)
                self.assertEqual(leases, ["open", "closed"])
                passed = [e for k, e in self.events if k == "motion" and e["state"] == "passed"]
                self.assertEqual(len(passed), expected)
                self.assertEqual((passed[-1]["completed"], passed[-1]["total"]), (expected, expected))
                self.assertEqual({e["attempt"] for k, e in self.events if k == "gpu_wave"},
                                 {1, 2} if mode == "acceptance" else set())
                self.assertIsNone(gpu_worker.SHOT.get())

    def test_mode_and_real_proofs_not_counter_or_average(self):
        film = self.film()
        shoot.run_rounds(self.gpu, [film])
        self.assertEqual(film.result(), (1, 9))
        pack = film.pack
        pack.update(gpu_worker.metrics(shots=1, score=9))
        self.assertTrue(gates._motion_telemetry(pack))
        for changes in (dict(motion_mode="acceptance"), dict(platform="bilibili"),
                        dict(i2v_shots_count=True), dict(i2v_shots_count=2), dict(motion_mode=None)):
            self.assertFalse(gates._motion_telemetry(dict(pack, **changes)))
        for change in (dict(passed=True, score=9), dict(dimensions=dict(anatomy=10, action=8, continuity=9)),
                       dict(consistent_identity=False), dict(indices=[0, 31, 64]), dict(start_pose_verified=False)):
            tampered = copy.deepcopy(pack)
            proof = tampered["scenes"][0]["motion_reviews"][0]
            if change.keys() == {"passed", "score"}:
                proof.clear()
            proof.update(change)
            self.assertFalse(gates._motion_telemetry(tampered))
        bad = copy.deepcopy(pack)
        bad["scenes"][0].pop("motion_paths")
        self.assertFalse(gates._motion_telemetry(bad))
        proof = dict(pack["scenes"][0]["motion_reviews"][0], strip="evidence/shot_01_01.triptych.png")
        record = dict(motion_mode="daily", i2v_shots_count=1, vlm_motion_score=9,
                      files={proof["strip"]: proof["strip_sha256"]},
                      scene_manifest={"scenes": [dict(motion={"clips": [proof]})] + [dict(motion={})]*4})
        self.assertTrue(motion_review.valid_manifest("douyin_ai", record))
        for changes in (dict(motion_mode="acceptance"), dict(i2v_shots_count=2),
                        dict(vlm_motion_score=10), dict(files={})):
            self.assertFalse(motion_review.valid_manifest("douyin_ai", dict(record, **changes)))
        spec = get_playbook("douyin_ai")
        duration = (spec["min_seconds"] + spec["max_seconds"]) / 10
        cinema_render.timeline(spec, pack["scenes"], [{"duration_s": duration}]*5, "douyin_ai")
        self.assertEqual([i for i, s in enumerate(pack["scenes"]) if s.get("motion_window")], [0])
        pack["scenes"][0]["motion_mode"] = "acceptance"
        with self.assertRaisesRegex(ValueError, "motion_mode_mismatch"):
            motion_review.motion_indices("douyin_ai", pack["scenes"])

    def test_transient_502_and_timeout_recheck_identical_strip_once(self):
        for reason in ("http_502", "timeout"):
            self.generations.clear()
            film = self.film()
            calls = []

            def fail_once(*args):
                calls.append((args[1], args[1].read_bytes(), args[-1]))
                if len(calls) == 1:
                    raise poster.TransientVisionError(reason)
                return self.inspect_clip(*args)

            with patch.object(poster, "_visual", fail_once):
                shoot.run_rounds(self.gpu, [film])
            self.assertEqual(film.result(), (1, 9))
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0], calls[1])
            self.assertEqual([k for k, _ in self.generations], ["image", "motion"])

    def test_no_retry_after_clip_or_context_changes(self):
        film = self.film()

        def change(*args):
            next(film.root.glob("*.mp4")).write_bytes(b"replaced")
            raise poster.TransientVisionError("timeout")

        with patch.object(poster, "_visual", side_effect=change) as visual:
            shoot.run_rounds(self.gpu, [film])
        self.assertEqual(film.error, "motion_review_failed")
        visual.assert_called_once()
        self.assertFalse(film.accepted)

    def test_rejected_still_carries_only_boolean_guidance_and_no_motion_credit(self):
        film = self.film()
        details = dict(subject_matches=True, prop_visible=False, no_pseudo_text=False, anatomy_ok=True)
        old = self.inspect

        def veto_once(kind, path):
            old(kind, path)
            if len(self.reviews) == 1:
                raise shoot.FrameRejected("keyframe_relevance_low", dict(details, unexpected="ignored"))

        with patch.object(self, "inspect", veto_once):
            shoot.run_rounds(self.gpu, [film])
        self.assertEqual(film.result(), (1, 9))
        self.assertEqual(self.feedback, [dict(details, reason="keyframe_relevance_low")])
        self.assertEqual([e["redraws_used"] for k, e in self.events if k == "motion" and e["state"] == "passed"], [0])
        event = dict(seq=1, stage="keyframe", state="rejected", **details)
        self.assertEqual(dashboard._dashboard_job(dict(progress=dict(events=[event])))["progress"]["events"], [event])

    def test_denied_next_render_still_settles_paid_motion_review(self):
        first, second = self.film(), self.film("tiktok")
        reviewing, resume = threading.Event(), threading.Event()
        initial = self.inspect_clip

        def inspect(*args):
            reviewing.set()
            self.assertTrue(resume.wait(2))
            return initial(*args)

        def admit(frames, motions, kind, *, extra):
            if kind == "motion" and motions == 1:
                self.assertTrue(reviewing.wait(2))
                resume.set()
                return False
            return True

        with (patch.object(poster, "_visual", inspect), patch.object(gpu_worker.RenderBudget, "admit", staticmethod(admit))):
            shoot.run_rounds(self.gpu, [first, second])
        self.assertEqual(first.result(), (1, 9))
        self.assertEqual(second.error, "gpu_budget_exhausted")
        self.assertEqual(sum(k=="motion" for k, _ in self.generations), 1)

    def test_cancel_during_concurrent_review_drains_before_release(self):
        films = [self.film(p) for p in ("douyin_ai", "tiktok", "kuaishou")]
        cancel, drained = threading.Event(), threading.Event()
        old = self.inspect

        def intercept(kind, path):
            cancel.set()
            old(kind, path)
            drained.set()

        def check():
            if cancel.is_set():
                raise control.Cancelled()

        with (patch.object(self, "inspect", intercept), patch.object(control, "check", check),
              self.assertRaises(control.Cancelled)):
            shoot.run_rounds(self.gpu, films)
        self.assertTrue(drained.is_set())
        self.assertLessEqual(len(self.generations), 2)
        self.assertFalse(any(f.accepted for f in films))

    def test_overlap_first_frames_and_actions_without_rebilling_review_latency(self):
        self.delay = .035

        def run(enabled):
            films = [self.film(p) for p in VIDEO_PLATFORMS]
            start = time.perf_counter()
            shoot.run_rounds(self.gpu, films, pipeline=enabled)
            elapsed = time.perf_counter() - start
            self.assertTrue(all(f.result()[1] == 9 for f in films))
            self.assertLessEqual(sum(f.seconds for f in films), elapsed + .01)
            return elapsed

        serial, parallel = run(False), run(True)
        print(f"Offline serial={serial:.3f}s pipeline={parallel:.3f}s saved={1-parallel/serial:.1%}")
        self.assertLess(parallel, serial * .80)
        self.assertEqual(len(self.generations), 32)
        self.assertEqual(len(self.reviews), 32)
