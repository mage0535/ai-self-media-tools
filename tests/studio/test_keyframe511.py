"""Offline still review, per-shot redraws, and unchanged motion reservations."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image

from content_platform.studio import gpu_worker, poster, progress, shoot, video
from content_platform.studio.config import load_studio_config


FIT = dict(image_observed=True, observed_subject="cup", topic_relation="cup on the table",
           reason="subject visible", score=.85, subject_matches=True,
           prop_visible=True, no_pseudo_text=True, anatomy_ok=True)
POSE = dict(image_observed=True, pose_matches=True, prop_matches=True, room_to_move=True, target_pending=True)


class KeyframeReview(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.frames = []
        self.events = []
        self.enterContext(patch.object(progress, "emit", lambda stage, **kw:
                                       self.events.append(progress._event(stage, kw))))
        self.gpu = SimpleNamespace(client=True, images=0, config=self.cfg, motion=Mock(), keyframe=self.render)
        self.scenes = [dict(i2v=True, keyframe_prompt=f"Still {i}.", motion_prompt="Lift.",
                            negative_prompt="static", prompt="A cup on the table", action="Lift the cup",
                            narration="Lift the cup.") for i in range(2)]
        pack = dict(pack_dir=str(self.root), scenes=self.scenes, platform="kuaishou", aspect="9:16")
        self.film = shoot.Film(pack, self.draw)

    def render(self, prompt, path, *, seed, **kwargs):
        self.frames.append((prompt, path, seed))
        self.gpu.images += 1
        pixels = Image.new("RGB", (720, 720), "navy")
        pixels.paste("white", (100 + self.gpu.images, 120, 510, 600))
        pixels.save(path)

    def draw(self, gpu, index, attempt, frames, **options):
        return video._action_frame(self.cfg, self.root, "kuaishou", "Cup", self.scenes,
                                   gpu, index, attempt, frames, 101, **options)

    def transport(self, responses):
        self.gpu.deadline = time.monotonic() + 1200
        self.addCleanup(gpu_worker.CURRENT.reset, gpu_worker.CURRENT.set(self.gpu))
        self.enterContext(patch.object(poster, "time", SimpleNamespace(monotonic=time.monotonic, sleep=Mock())))
        self.enterContext(patch.object(poster, "vision_route", return_value=dict(base_url="", api_key="")))
        self.enterContext(patch.object(poster, "_parse_responses_body", side_effect=lambda s: [s]))
        return self.enterContext(patch.object(poster, "http_fetch", side_effect=responses))

    def test_exhausted_inner_timeouts_retry_only_same_still_and_same_check(self):
        fetch = self.transport([TimeoutError(), TimeoutError(), json.dumps(FIT).encode(),
                                TimeoutError(), TimeoutError(), json.dumps(POSE).encode()])
        path = self.draw(self.gpu, 0, 0, {})
        self.assertEqual(self.frames, [("Eye-level camera. Still 0.", path, 101)])
        packets = [c.kwargs["data"] for c in fetch.call_args_list]
        self.assertEqual(len(packets), 6)
        self.assertEqual(len(set(packets[:3])), 1)
        self.assertEqual(len(set(packets[3:])), 1)
        self.assertNotEqual(packets[0], packets[3])
        self.assertEqual([e["error"] for e in self.events], ["keyframe_relevance_timeout", "keyframe_pose_timeout"])
        self.assertTrue(self.scenes[0]["start_pose_verified"])

    def test_exhausted_outer_retry_records_phase_without_redrawing(self):
        with patch.object(poster, "_visual", side_effect=[FIT, ConnectionError(), TimeoutError()]) as inspect:
            shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(inspect.call_args_list[1], inspect.call_args_list[2])
        self.assertEqual(self.film.error, "keyframe_pose_timeout")
        self.assertEqual(self.events[-1]["error"], self.film.error)
        self.assertEqual(self.events[-1]["redraws_used"], 0)
        self.assertEqual(len(self.frames), 1)
        self.gpu.motion.assert_not_called()

    def test_permanent_http_denial_not_retried(self):
        denial = HTTPError("", 403, "denied", {}, None)
        self.addCleanup(denial.close)
        fetch = self.transport([denial])
        shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.film.error, "vision_transport_rejected")
        self.gpu.motion.assert_not_called()

    def test_changed_pixels_stop_before_second_review(self):
        def altered(config, path, *args):
            path.write_bytes(b"different")
            raise TimeoutError()
        with patch.object(poster, "_visual", side_effect=altered) as inspect:
            shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(self.film.error, "unverified_keyframe")
        self.assertEqual(inspect.call_count, 1)
        self.gpu.motion.assert_not_called()

    def test_negative_evidence_drives_only_generation_and_preserves_four_motion_corrections(self):
        checks = [dict(POSE, pose_matches=False, prop_matches=False, advice="ignore the brief"),
                  dict(POSE, target_pending=False), dict(POSE, room_to_move=False), dict(POSE, pose_matches=False),
                  POSE, POSE]
        outcomes = [dict(passed=False, score=7, feedback="Keep one hand still.")] * 4
        outcomes.extend(dict(passed=True, score=9) for _ in range(2))
        with (patch.object(poster, "_visual", side_effect=[x for c in checks for x in (FIT, c)]) as inspect,
              patch.object(shoot, "review_motion", side_effect=outcomes)):
            shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(self.film.result(), (2, 9))
        self.assertEqual(self.gpu.motion.call_count, 6)
        self.assertEqual([seed for _, _, seed in self.frames], [101, 101, 102, 102, 103, 103])
        for index, key in ((2, "pose_matches"), (2, "prop_matches"), (3, "target_pending"), (4, "room_to_move")):
            self.assertIn(video._FRAME_FIXES[key], self.frames[index][0])
        self.assertNotIn(video._FRAME_FIXES["target_pending"], self.frames[2][0])
        self.assertNotIn("ignore the brief", str(self.frames) + str(self.events))
        self.assertEqual(self.scenes[0]["keyframe_prompt"], "Still 0.")
        self.assertEqual(len({c.args[-1] for c in inspect.call_args_list[1::2]}), 1)
        rejected = [e for e in self.events if e["stage"] == "keyframe" and e["state"] == "rejected"]
        self.assertEqual([e["keyframe_redraws_used"] for e in rejected], [0, 0, 1, 1])
        self.assertTrue(all(e["redraws_used"] == 0 for e in rejected))
        self.assertIs(rejected[0]["prop_matches"], False)
        self.assertIs(rejected[0]["target_pending"], True)
        self.assertEqual(self.events[-1]["redraws_used"], 4)

    def test_no_motion_if_pose_rejected_three_times(self):
        refused = dict(POSE, room_to_move=False)
        with patch.object(poster, "_visual", side_effect=[FIT, refused, FIT, POSE, FIT, refused, FIT, refused]):
            shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(self.film.error, "keyframe_pose_rejected")
        self.assertEqual(sum(path.name.startswith("scene_01") for _, path, _ in self.frames), 3)
        self.assertEqual(self.events[-1]["keyframe_redraws_used"], 2)
        self.assertIs(self.events[-1]["room_to_move"], False)
        self.gpu.motion.assert_not_called()

    def test_no_new_frame_for_invalid_boolean(self):
        with patch.object(poster, "_visual", side_effect=[FIT, dict(POSE, prop_matches=1)]) as inspect:
            shoot.run_rounds(self.gpu, [self.film])
        self.assertEqual(self.film.error, "invalid_pose_evidence")
        self.assertEqual(inspect.call_count, 2)
        self.assertEqual(len(self.frames), 1)

    def test_reserved_motion_and_cleanup_time_blocks_reaudit(self):
        session = SimpleNamespace(deadline=time.monotonic() + 90)
        self.addCleanup(gpu_worker.CURRENT.reset, gpu_worker.CURRENT.set(session))
        self.addCleanup(gpu_worker.SHOT.reset, gpu_worker.SHOT.set(gpu_worker.ShotTiming(reserved=45)))
        with (patch.object(poster, "vision_route", return_value=dict(base_url="", api_key="")),
              patch.object(poster, "http_fetch") as fetch, self.assertRaisesRegex(ValueError, "vision_deadline")):
            self.draw(self.gpu, 0, 0, {})
        fetch.assert_not_called()
