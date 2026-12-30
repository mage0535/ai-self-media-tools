"""Offline checks for the two-shot director and structured editorial corrections."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, director, poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


def _example():
    platform = "youtube_shorts"
    return cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})


def _response(data):
    return LLMResponse(json.dumps(data), "fixture", "test", 2, 3, 5)


class Director502Tests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = load_studio_config(workspace_dir=temp.name, env={"STUDIO_REQUIRE_WAN_MOTION": "true"})
        self.path = Path(temp.name).resolve() / "frame.png"
        self.path.write_bytes(b"mock visual data")
        # Legacy direction correction is tested offline, outside either production compute route.
        self.args = SimpleNamespace(require_wan_motion=True), "youtube_shorts", "How to pack", get_playbook("youtube_shorts"), True

    def test_pose_rejection_is_distinct_from_invalid_review(self):
        shot = _example()["scenes"][0]
        approved = dict(image_observed=True, pose_matches=True, prop_matches=True,
                        room_to_move=True, target_pending=True)
        with patch.object(poster, "_visual", return_value=approved) as audit:
            self.assertIs(director.check_start_pose(self.cfg, shot, self.path), True)
            self.assertEqual(audit.call_args.args[1], self.path)
            self.assertEqual(json.loads(audit.call_args.args[-1]),
                             {"frame_0": shot["prompt"], "framing": "Close-up eye-level 35mm",
                              "action": shot["action"]})
            for field in approved:
                with self.subTest(field=field):
                    if field != "image_observed":
                        audit.return_value = {**approved, field: False}
                        self.assertIs(director.check_start_pose(self.cfg, shot, self.path), False)
                    for value in ("true", 1, None):
                        audit.return_value = {**approved, field: value}
                        with self.assertRaisesRegex(ValueError, "invalid_pose_evidence"):
                            director.check_start_pose(self.cfg, shot, self.path)
            audit.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                director.check_start_pose(self.cfg, shot, self.path)

            def altered(*args):
                self.path.write_bytes(b"changed visual data")
                return approved

            audit.side_effect = altered
            with self.assertRaisesRegex(ValueError, "invalid_pose_evidence"):
                director.check_start_pose(self.cfg, shot, self.path)

    def test_visual_words_are_checked_for_intent(self):
        accepted = ("She reads the book with its cover facing us", "He says goodbye with a wave",
                    "She signs the form with a pen", "Short hair and a presenter wearing a jacket",
                    "The presenter starts to write with a pencil")
        rejected = ("Note reads hello", "A painted watermark", "Swap her face",
                    "His face morphs slowly", "The presenter writes HELLO on the page",
                    "A green logo", "The presenter says hello", "An identity shift")
        for description in accepted:
            self.assertIsNone(director._FORBIDDEN.search(description), description)
        for description in rejected:
            self.assertIsNotNone(director._FORBIDDEN.search(description), description)

    def test_secondary_gesture_and_text_on_a_prop_cannot_bypass_preflight(self):
        shot = dict(_example()["scenes"][0], prompt="A cable pouch and a note on the desk")
        bible = director.bible_for("youtube_shorts", "How to pack")
        for action, error in (
            ("She lifts the cable pouch while turning away.", "single_motion_required"),
            ("She writes a note saying HELLO.", "unsafe_visual_direction"),
        ):
            with self.subTest(action=action), self.assertRaisesRegex(director.StoryboardError, error):
                director._direction(dict(shot, action=action), "hook", bible, 0)
        for action in ("She lifts the cable pouch while wearing a jacket.", "She writes a note with a pen."):
            director._direction(dict(shot, action=action), "pain", bible, 1)
        director._direction(dict(shot, action="She slides the cable pouch across the desk while wearing a jacket."),
                            "hook", bible, 0)

    def test_multiple_independent_actions_and_blinks_are_rejected(self):
        for change in (" and blinks", ". She checks the backpack.", " and turns the backpack"):
            story = _example()
            del story["director_digest"]
            story["scenes"][0]["action"] += change
            with self.assertRaisesRegex(director.StoryboardError, "single_motion_required"):
                director.direct(story, "youtube_shorts")

    def test_repair_reports_field_and_cause_without_any_raw_content(self):
        cases = (
            ("headline", " ", "headline empty"),
            ("prompt", "sensitive prose\nline", "prompt remove_backslash"),
            ("prompt", "sensitive prose {flag}", "prompt remove_backslash"),
            ("action", "x" * 401, "action length_401_exceeds_360"),
            ("action", False, "action expected_string"),
            ("action", "The traveler adds a title to the pouch", "action remove_text"),
            ("narration", ["Need ", 12, " now?"], "narration[1] expected_string"),
            ("narration", ["Need ", "", " now?"], "narration[1] empty"),
            ("narration", ["Need ", "a break"], "narration expected_three_fragments"),
            ("anchor", "sensitive prose", "anchor use_exact_spoken_phrase"),
        )
        for field, bad, detail in cases:
            with self.subTest(detail=detail), patch.object(cinema_script, "StudioLLMClient") as llm:
                job = _example()
                good = _response(job)
                job["scenes"][0][field] = bad
                complete = llm.return_value.complete
                complete.side_effect = [_response(job), good]
                costs = {}
                story = cinema_script.plan(*self.args, costs)
                self.assertEqual(complete.call_count, 2)
                correction = complete.call_args.kwargs["system_prompt"]
                self.assertIn("scenes[0]." + detail, correction)
                self.assertNotIn("sensitive prose", correction)
                self.assertIn("scenes[0]." + detail, story["storyboard_issues"][0]["error"])
                self.assertNotIn("storyboard_issues", costs)
                director.validate(story, "youtube_shorts")

    def test_second_invalid_attempt_stays_blocked_with_diagnostics(self):
        job = _example()
        del job["scenes"][2]["headline"]
        with patch.object(cinema_script, "StudioLLMClient") as llm:
            complete = llm.return_value.complete
            complete.return_value = _response(job)
            with self.assertRaises(director.StoryboardError) as caught:
                cinema_script.plan(*self.args, {})
            self.assertEqual(complete.call_count, 2)
            self.assertEqual([v["attempt"] for v in caught.exception.storyboard_issues], [1, 2])
            self.assertIn("scenes[2].headline missing_field", str(caught.exception))
