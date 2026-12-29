"""Offline regressions for the physical three-second clip and its review contract."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, director, motion_review, poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from tests.studio.test_content505 import _plan
from tests.studio.test_motion50 import accepted


class Motion523Tests(TestCase):
    def test_small_props_blocked_in_both_motion_slots_without_banning_vector_scenes(self):
        plan = _plan()
        for index in (0, 3, 1):
            for prop in ("mouse", "wireless_mouse", "computer_mouse", "pen", "ballpoint_pen", "pencil",
                         "stylus", "coin", "eraser", "usb_drive", "usb_stick", "paperclip"):
                with self.subTest(index=index, prop=prop):
                    row = plan["scenes"][index]
                    original = row.copy()
                    row.update(prompt="Seated presenter in soft daylight",
                               motion=dict(prop_id=prop, action="slide", start_state="the desk",
                                           end_state="the right side of the desk"),
                               narration=["Lost a cable? Slide ", "the " + prop.replace("_", " "),
                                          " to check underneath."])
                    issues, _ = cinema_script._inspect(plan, "youtube_shorts", True, True, False)
                    plan["scenes"][index] = original
                    if index == 1:
                        self.assertFalse(issues)
                    else:
                        self.assertIn((f"scenes[{index}].motion.prop_id", "use_large_motion_prop"),
                                      [(e.field, e.reason) for e in issues])
                        self.assertIn(f"scenes[{index}].narration", [e.field for e in issues])

    def test_saved_mouse_shot_cannot_bypass_render_admission(self):
        platform = "douyin_ai"
        story = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})
        story["scenes"][0].update(
            prompt="Seated presenter in soft daylight", narration="数字对吗？把鼠标推向桌面中央。",
            anchor="鼠标", action="The presenter slides the wireless mouse from the left edge to the center",
            motion=dict(prop_id="wireless_mouse", action="slide", start_state="the left edge", end_state="the center"),
            motion_prompt="Slide the wireless mouse from the left edge to the center.")
        story["director_digest"] = director._digest(story, platform)
        director.validate(story, platform)
        with self.assertRaisesRegex(ValueError, "motion.prop_id"):
            director.for_render(story, platform, "daily")

    def test_full_size_object_and_one_way_hold_reach_the_render_prompt(self):
        platform = "douyin_ai"
        pose = "A seated presenter in soft daylight"
        for prop in ("closed_laptop", "ceramic_mug", "closed_plain_folder", "water_bottle", "plain_box"):
            with self.subTest(prop=prop):
                motion = dict(prop_id=prop, action="slide", start_state="the tabletop", end_state="the right side of the desk")
                _, action, issues = director.compile_motion(motion, pose, platform, 0)
                self.assertFalse(issues)
                scene = dict(prompt=pose, action=action, motion=motion,
                             narration="Slide the " + prop.replace("_", " "), anchor="Slide")
                shot = director._direction(scene, "hook", director.bible_for(platform, ""), 0)
                prompt = director.motion_for_part(shot, 0, 1)
                self.assertIn(action, prompt)
                self.assertIn("slowly and steadily for the first 2.5 seconds of this 3-second clip", prompt)
                self.assertIn("reaching the final resting position and holding completely still "
                              "without returning or reversing", prompt)
                self.assertLess(prompt.index("Frame 0:"), prompt.index("Frame 24:"))
                self.assertLess(prompt.index("Frame 24:"), prompt.index("Frame 48:"))

    def test_physical_review_distinguishes_overlays_and_keeps_every_gate(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        config = load_studio_config(workspace_dir=root, env={})
        clip = root / "clip.mp4"
        clip.write_bytes(b"fixture")
        shot = dict(narration="Slide the mug. Check the chart.", motion_prompt="Slide the mug across the desk.")
        with patch.object(motion_review, "_frames", return_value=(b"fixture", {"indices": [0, 24, 48]})), \
                patch.object(poster, "_visual", return_value=accepted()) as vision:
            self.assertTrue(motion_review.review_motion(config, clip, shot)["passed"])
            instruction, context = vision.call_args.args[-2:]
            self.assertIn(shot["motion_prompt"], context)
            for term in ("0", "24", "48", "remotion"):
                self.assertIn(term, instruction.casefold())
            self.assertRegex(instruction.casefold(), "revers|return")
            self.assertRegex(instruction.casefold(), "halfway|intermediate|midway")
            for field in ("image_observed", "natural_anatomy", "matches_action", "consistent_identity"):
                with self.subTest(field=field):
                    vision.return_value = accepted(**{field: False})
                    self.assertFalse(motion_review.review_motion(config, clip, shot)["passed"])
            for key in ("anatomy", "action", "continuity"):
                with self.subTest(dimension=key):
                    vision.return_value = accepted()
                    vision.return_value["dimensions"][key] = 8.49
                    self.assertFalse(motion_review.review_motion(config, clip, shot)["passed"])
