"""Offline visual grammar and binding checks. No live client or generated media."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import director, poster, video
from content_platform.studio.config import load_studio_config


class Director506Tests(TestCase):
    platform = "youtube_shorts"
    spec = dict(prop_id="cable_pouch", action="slide", start_state="on desk", end_state="the far side of the desk")

    def shot(self, pose, act="hook", **changes):
        motion, action, errors = director.compile_motion(dict(self.spec, **changes), pose, self.platform, 0)
        self.assertFalse(errors)
        scene = dict(scene=1, prompt=pose, action=action, motion=motion, narration="Slide the pouch.", anchor="pouch")
        return director._direction(scene, act, director.bible_for(self.platform, ""), 0)

    def test_planner_receives_positive_composition_but_validator_still_rejects_negatives(self):
        for platform in ("shipinhao", "kuaishou"):
            brief = director.instructions(platform, embedded_anchor=True)
            self.assertIn("positive descriptions only", brief)
            self.assertIn("turn_head", brief)
            self.assertNotIn("stationary locations", brief)
            visual = brief[brief.index("In each prompt"):]
            self.assertIsNone(director._FORBIDDEN.search(visual))
        self.shot("Side view, hands poised above the bare tabletop, soft daylight.")
        for exclusion in ("no text", "without logos", "no readable labels", "no watermark"):
            with self.subTest(exclusion=exclusion), self.assertRaisesRegex(director.StoryboardError, "remove_text"):
                self.shot("Frontal view with a plain white pouch, " + exclusion)

    def test_camera_notation_survives_normalization(self):
        raw = "  “３５mm（16：9）　 presenter’s  hands—still；left／right，　soft–light。”  "
        clean = director.clean_visual(raw)
        self.assertEqual(clean, "35mm(16:9) presenter's hands-still;left, right, soft-light.")
        self.assertEqual(director.clean_visual(clean), clean)
        director.check_visual("prompt", clean, "scenes[0]")
        self.assertIn(clean, self.shot(raw)["keyframe_prompt"])
        self.assertEqual(director.clean_visual("3/4 view"), "three-quarter view")

    def test_control_links_code_text_and_identity_remain_blocked(self):
        for suffix in ("\r", "\n", "\t", "\x00", "\x7f", "\u0085", "\u202e", "https://example.invalid",
                       "https：／／example.invalid", "example.invalid/a", "javascript:alert(1)", "eval('x')",
                       "import os", "<script>", "{example}", "readable notes", "A road sign",
                       "subtitle", "watermark", "swap her face", "identity change", "face—swap",
                       "face: swap", "water/mark"):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(director.StoryboardError, "unsafe_visual"):
                self.shot("Close view of a closed bag " + suffix)

    def test_structure_drives_the_actual_keyframe_motion_and_pose_review(self):
        for pose in ("A pouch resting on the wooden desk", "A traveler in profile, palms poised"):
            with self.subTest(pose=pose), patch.object(director, "_heads", side_effect=AssertionError):
                shot = self.shot(pose)
                frame = shot["keyframe_prompt"]
                self.assertIn("the cable pouch on desk", frame)
                self.assertNotIn("far side of the desk", frame)
                self.assertEqual(shot["motion_prompt"].count(shot["action"]), 1)
                self.assertIn("Frame 24:", shot["motion_prompt"])
                self.assertIn("Frame 48:", shot["motion_prompt"])
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cfg = load_studio_config(workspace_dir=folder, env={})
            gpu = Mock()
            gpu.keyframe.side_effect = RuntimeError("mock_boundary")
            with self.assertRaisesRegex(RuntimeError, "mock_boundary"):
                video._action_frame(cfg, root, self.platform, "", [shot], gpu, 0, 0, {}, 0)
            self.assertEqual(gpu.keyframe.call_args.args[0], "Eye-level camera. " + frame
                             + " Show the resting hand near the object, with the entire object visible and unmarked.")
            verdict = dict(image_observed=True, pose_matches=True, prop_matches=True, room_to_move=True,
                           target_pending=True)
            source = root / "fixture"
            source.write_bytes(b"mock")
            with patch.object(poster, "_visual", return_value=verdict) as inspect:
                self.assertTrue(director.check_start_pose(cfg, shot, source))
            initial = json.loads(inspect.call_args.args[-1])["frame_0"]
            self.assertIn(initial, frame)
            self.assertTrue(shot["motion_prompt"].startswith("Frame 0: " + initial + "."))

    def test_existing_bound_brief_unchanged_and_conflicting_positions_blocked(self):
        pose = "The traveler's cable pouch on the desk"
        shot = self.shot(pose, start_state="the desk")
        self.assertNotIn("Initial placement", shot["keyframe_prompt"])
        self.assertEqual(shot["motion_prompt"].count(pose), 1)
        for change in (dict(start_state="on floor"), dict(end_state="on the wooden desk"),
                       dict(end_state="at the desk surface"), dict(end_state="shoulder height while turning"),
                       dict(end_state="turning slowly"), dict(prop_id="face_swap"),
                       dict(action="lift and turn"), dict(action="imagine")):
            with self.subTest(change=change):
                _, action, errors = director.compile_motion(dict(self.spec, **change), pose, self.platform, 0)
                self.assertTrue(errors)
                self.assertIsNone(action)

    def test_modifier_is_not_an_extra_gesture(self):
        shot = self.shot("A close-up of the presenter's hands", prop_id="cutting_board",
                         start_state="on the lower shelf", end_state="the right side of the lower shelf")
        self.assertIn("cutting board on the lower shelf", shot["keyframe_prompt"])
        shot = self.shot("A close-up of the countertop", prop_id="rolling_pin", start_state="on a cutting board", end_state="the far side of the cutting board")
        self.assertIn("rolling pin on a cutting board", shot["keyframe_prompt"])
        for composition in ("A bowl and rolling pin on a cutting board", "A bowl and cutting board in soft light"):
            self.shot(composition, prop_id="bowl", start_state="on a cutting board", end_state="the far side of the cutting board")
        with self.assertRaisesRegex(director.StoryboardError, "single_motion"):
            self.shot("A woman holding a bowl and rolling a pin", prop_id="bowl")

    def test_stationary_nouns_preserved_but_commands_and_gestures_still_fail(self):
        pose = "Side view, hands poised above the bare tabletop"
        for location in ("the open floor", "the bag opening", "open palm", "in the open hand", "beside an open box",
                         "the top of the stack", "close to the chest", "a stack of towels"):
            with self.subTest(location=location):
                shot = self.shot(pose, act="pain", start_state=location)
                self.assertIn(location, shot["keyframe_prompt"])
                self.assertIn(location, shot["action"])
        for command in ("opening the bag", "the bag opening then push", "open the floor", "open the box", "close the drawer", "stack the towels", "open palm then turn",
                        "near the open hand waving", "close to the chest and spin", "the stack of towels turning",
                        "lower the shelf", "close to the chest while lifting"):
            with self.subTest(command=command):
                _, _, issues = director.compile_motion(dict(self.spec, start_state=command), pose, self.platform, 0)
                self.assertEqual(issues[0].reason, "use_short_stationary_position")
        _, _, issues = director.compile_motion(
            dict(self.spec, start_state="close to the chest", end_state="near chest"), pose, self.platform, 0)
        self.assertEqual(issues[0].reason, "position_must_change")

    def test_motion_cannot_hide_a_second_gesture_in_the_still(self):
        for prompt in ("A woman waves at the camera", "The presenter turns a corner", "She blinks at a pouch"):
            with self.subTest(prompt=prompt), self.assertRaisesRegex(director.StoryboardError, "single_motion"):
                self.shot(prompt)

    def test_explicit_position_conflicts_and_attached_gestures_block_full_plan(self):
        from tests.studio import test_cinema_506, test_content505

        for pose, reason in (
                ("A cable pouch on the floor, soft daylight", "position_conflicts_with_pose"),
                ("A cable pouch at shoulder height", "position_conflicts_with_pose"),
                ("Side view, a pouch is already held at shoulder height.", "position_conflicts_with_pose"),
                ("A woman is waving at the camera", "use_still_initial_pose"),
                ("A woman is lifting the cable pouch", "use_still_initial_pose")):
            with self.subTest(pose=pose):
                sample = test_content505._plan()
                sample["scenes"][0]["prompt"] = pose
                with self.assertRaisesRegex(director.StoryboardError, reason) as blocked:
                    test_cinema_506.Cinema506().run_plan(self.platform, sample, sample)
                self.assertEqual(blocked.exception.field, "scenes[0].prompt")
        for pose in ("A woman is holding a cable pouch on the wooden desk, soft daylight",
                     "A camera at shoulder height, soft light on the floor"):
            with self.subTest(pose=pose):
                self.assertIn("cable pouch", self.shot(pose)["keyframe_prompt"])
