"""Surface contact, camera framing and field repair before the GPU lease."""
import json
from copy import deepcopy
from unittest import TestCase

from content_platform.studio import cinema_script, director
from tests.studio.test_content505 import _plan


class SupportedMotionTests(TestCase):
    def test_suspension_and_unrelated_surfaces_are_not_end_stops(self):
        for verb, start, end in (
            ("lift", "the desk", "chest height"), ("hoist", "the desk", "shoulder height"),
            ("raise", "the desk", "mid air"), ("move", "the table", "above the table"),
            ("push", "the desk", "beyond the right edge of the desk"),
            ("move", "the desk", "beside the desk"), ("slide", "the shelf", "the floor"),
            ("shift", "waist height", "the table"), ("turn", "the tray", "in the hand"),
        ):
            with self.subTest(verb=verb, end=end):
                spec = dict(prop_id="plain_box", action=verb, start_state=start, end_state=end)
                with self.assertRaisesRegex(director.StoryboardError, "require_supported_stop"):
                    director._require_supported_motion({"motion": spec}, 0)

    def test_support_and_rotation(self):
        for verb, start, end in (("slide", "left side of the desk", "the right-hand side of the desk"),
                                 ("rotate", "on the table facing left", "on the table facing forward"),
                                 ("push", "on the desktop", "on the desk beside the tray"),
                                 ("shift", "on the rug", "the far side of the rug")):
            with self.subTest(verb=verb):
                spec = dict(prop_id="plain_box", action=verb, start_state=start, end_state=end)
                director._require_supported_motion(dict(motion=spec), 0)

    def test_repair_preserves_other_scenes_and_recovers_both_spoken_and_planned_motion(self):
        accepted = _plan()
        broken = deepcopy(accepted)
        scene = broken["scenes"][0]
        scene["motion"].update(action="hoist", end_state="shoulder height")
        scene["narration"] = ["Forgotten the cable? Hoist ", "the cable pouch",
                              " and check inside it before you zip up your bag."]
        def inspect(d):
            return cinema_script._inspect(d, "youtube_shorts", True, True, False)[0]
        errors = inspect(broken)
        self.assertIn("require_supported_stop", {e.reason for e in errors})
        self.assertIn("scenes[0].narration", {e.field for e in errors})
        reply = deepcopy(accepted)
        reply["scenes"][1]["headline"] = "Discard this edit"
        fixed = cinema_script._merge_corrections(broken, reply, errors)
        self.assertEqual(fixed, accepted)
        self.assertFalse(inspect(fixed))

    def test_two_repeats_get_separate_routes_without_accepting_copies(self):
        original = _plan()
        data = deepcopy(original)
        for i in (3, 4):
            data["scenes"][i]["prompt"] = ("Relaxed traveler in soft light" if i == 3 else
                                           "Seated traveler in warm daylight")
            data["scenes"][i]["motion"] = deepcopy(data["scenes"][0]["motion"])

        def inspect(plan):
            return cinema_script._inspect(plan, "youtube_shorts", True, True, False)[0]

        errors = inspect(data)
        repeats = [e.field for e in errors if e.code == "repeated_shot"]
        self.assertEqual(repeats, ["scenes[3].motion", "scenes[4].motion"])
        request = json.loads(cinema_script._correction_input(
            None, '{"platform":"youtube_shorts"}', data, errors))
        notes = request["repair_notes"]
        self.assertNotEqual(notes[repeats[0]], notes[repeats[1]])
        self.assertEqual(request["fixed_fields"]["scenes[0].motion"], data["scenes"][0]["motion"])
        self.assertTrue(inspect(cinema_script._merge_corrections(data, data, errors)))
        self.assertFalse(inspect(cinema_script._merge_corrections(data, original, errors)))

    def test_both_generations_of_examples_are_blocked(self):
        for line in ("".join(cinema_script._EN_EXAMPLE),
                     "Lost a cable? Lift the pouch and match each cord to a device.",
                     "".join(cinema_script._ZH_CADENCE["douyin_ai"][1]).replace("推开", "拿起")):
            self.assertTrue(cinema_script._copied_example(line))

    def test_recomputed_old_plan_cannot_get_a_lease(self):
        from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
        account = "douyin_ai"
        story = cinema_script.plan(None, account, ACCOUNT_SEEDS[account][0], get_playbook(account), False, {})
        story["scenes"][0].update(action="The presenter lifts the plain box to chest height",
            motion=dict(prop_id="plain_box", action="lift", start_state="the desk", end_state="chest height"))
        story["director_digest"] = director._digest(story, account)
        with self.assertRaisesRegex(director.StoryboardError, "require_supported_stop"):
            director.for_render(story, account, "daily")
