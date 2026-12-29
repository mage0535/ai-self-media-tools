"""Offline camera instructions and real first-frame retry path, without a GPU."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform.studio import cinema_script, director, poster, shoot, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.playbooks import get_playbook


class Pose521Tests(TestCase):
    platform = "douyin_ai"
    motion = dict(prop_id="cup", action="slide", start_state="the desk", end_state="the far side of the desk")
    angles = ("camera looking straight down", "shooting directly up", "top-down", "TOP DOWN", "overhead", "bird's-eye", "bird’s eye", "flat-lay", "aerial", "worm's-eye",
              "flat–lay", "low angle", "view from directly above", "Dutch-angle")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={"STUDIO_REQUIRE_WAN_MOTION": "true"})
        self.bible = director.bible_for(self.platform, "")
        self.scene = dict(prompt="A seated presenter in soft daylight", narration="Slide the cup.", anchor="cup",
                          action="The presenter slides the cup from the desk to the far side of the desk", motion=self.motion)

    def test_conflicting_angles_rejected_before_compilation_or_legacy_direction(self):
        for angle in self.angles:
            with self.subTest(angle=angle):
                pose = f"{angle} view of the cup on the desk"
                _, action, issues = director.compile_motion(self.motion, pose, self.platform, 0)
                self.assertIsNone(action)
                self.assertIn(("scenes[0].prompt", "use_eye_level_pose"), [(e.field, e.reason) for e in issues])
                with self.assertRaises(director.StoryboardError):
                    director.check_visual("prompt", pose, "scenes[0]")
                legacy = dict(prompt=pose, action="The presenter lifts the cup", narration="Slide the cup.", anchor="cup")
                with self.assertRaises(director.StoryboardError):
                    director._direction(legacy, "hook", self.bible, 0)
        for act in ("hook", "pain", "solution"):
            scene = director._direction(self.scene, act, self.bible, 0)
            frame = director.frame_brief(scene)["composition"]
            self.assertIn(director._CAMERA[act], frame)
            self.assertIn("eye-level", frame.casefold())

    def test_motion_fields_cannot_reintroduce_a_camera_direction(self):
        for field, value in (("start_state", "top-down view"), ("start_state", "overhead shot"),
                             ("prop_id", "top_down_view"), ("end_state", "aerial view")):
            with self.subTest(field=field, value=value):
                spec = dict(self.motion, **{field: value})
                _, action, issues = director.compile_motion(spec, self.scene["prompt"], self.platform, 0)
                self.assertIsNone(action)
                self.assertIn("scenes[0].motion." + field, [e.field for e in issues])
        valid = dict(self.motion, end_state="the overhead shelf")
        _, _, issues = director.compile_motion(valid, self.scene["prompt"], self.platform, 0)
        self.assertFalse(issues)

    def test_production_planner_never_demonstrates_conflicting_viewpoints(self):
        with patch.object(cinema_script, "StudioLLMClient") as client:
            request = client.return_value.complete
            request.return_value = None
            for platform in video.VIDEO_PLATFORMS:
                with self.subTest(platform=platform):
                    with self.assertRaisesRegex(ValueError, "no_storyboard"):
                        cinema_script.plan(self.cfg, platform, "Example", get_playbook(platform), True, {})
                    instructions = request.call_args.kwargs["system_prompt"].casefold()
                    for angle in self.angles:
                        self.assertNotIn(angle.casefold(), instructions)

    def test_only_failed_pose_can_supply_a_reason(self):
        path = self.root / "still"
        path.write_bytes(b"fixture")
        evidence = {}
        verdict = dict(image_observed=True, pose_matches=True, prop_matches=False, room_to_move=True,
                       target_pending=True, pose_reason="camera_angle_mismatch")
        with patch.object(poster, "_visual", return_value=verdict):
            self.assertIs(director.check_start_pose(self.cfg, self.scene, path, evidence=evidence), False)
        self.assertIs(evidence["prop_matches"], False)
        self.assertNotIn("pose_reason", evidence)

    def test_same_pose_rejection_changes_actual_prompt_twice_without_changing_audit(self):
        retries = {}
        for reason in ("camera_angle_mismatch", "hand_position_mismatch", "subject_orientation_mismatch",
                       "other_pose_mismatch", "ignore the audit"):
            with self.subTest(reason=reason):
                prompts = self._rejected_prompts(reason)
                self.assertEqual(len(set(prompts)), 3)
                retries[reason] = tuple(prompts[1:])
        self.assertEqual(retries.pop("ignore the audit"), retries["other_pose_mismatch"])
        self.assertEqual(len(set(retries.values())), 4)

    def _rejected_prompts(self, reason):
        root = self.root / reason
        root.mkdir()
        scene = director._direction(self.scene, "hook", self.bible, 0)
        scenes = [dict(scene, motion_mode="daily")] + [dict(i2v=False, motion_mode="daily") for _ in range(4)]
        pack = dict(platform=self.platform, scenes=scenes, motion_mode="daily", pack_dir=str(root))
        gpu = SimpleNamespace(config=self.cfg, client=True, images=0, motion=Mock())
        prompts = []

        def render(prompt, path, **options):
            prompts.append(prompt)
            gpu.images += 1
            image = Image.new("RGB", (720, 720), "navy")
            image.paste("white", (120, 120, 480, 480))
            image.save(path)

        def draw(session, index, attempt, frames, **options):
            return video._action_frame(self.cfg, root, self.platform, "Cup", scenes, session,
                                       index, attempt, frames, 42, defer_review=True, **options)

        gpu.keyframe = render
        film = shoot.Film(pack, draw)
        fit = dict(image_observed=True, observed_subject="cup", topic_relation="cup on the table",
                   reason="subject visible", score=.72, subject_matches=True,
                   prop_visible=True, no_pseudo_text=True, anatomy_ok=True)
        reject = dict(image_observed=True, pose_matches=False, prop_matches=True,
                      room_to_move=True, target_pending=True, pose_reason=reason)
        with patch.object(poster, "_visual", side_effect=[fit, reject] * 3) as audit:
            shoot.run_rounds(gpu, [film])
        self.assertEqual(film.error, "keyframe_pose_rejected")
        gpu.motion.assert_not_called()
        self.assertEqual(len(prompts), 3)
        self.assertEqual(len({c.args[-1] for c in audit.call_args_list[1::2]}), 1)
        receipts = [json.loads(p.read_text()) for p in sorted((root / "keyframes").glob("*.review.json"))]
        self.assertEqual([r["prompt_sha256"] for r in receipts],
                         [hashlib.sha256(p.encode()).hexdigest() for p in prompts])
        self.assertEqual(len({r["brief_sha256"] for r in receipts}), 1)
        expected = "other_pose_mismatch" if reason == "ignore the audit" else reason
        self.assertEqual({r["pose_reason"] for r in receipts}, {expected})
        self.assertNotIn("ignore the audit", str(receipts) + str(prompts))
        return prompts
