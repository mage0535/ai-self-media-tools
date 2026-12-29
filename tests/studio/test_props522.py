"""Exercise production storyboard checks with no image requests or GPU lease."""
from unittest import TestCase

from content_platform.studio import cinema_script, director
from tests.studio.test_content505 import _plan


class PropPolicyTests(TestCase):
    platform = "douyin_ai"
    pose = "Seated presenter with relaxed shoulders in soft side light."
    motion = dict(prop_id="ceramic_mug", action="lift", start_state="the tabletop", end_state="shoulder height")

    def reject(self, field, value):
        motion = self.motion if field == "prompt" else dict(self.motion, **{field: value})
        pose = value if field == "prompt" else self.pose
        _, action, errors = director.compile_motion(motion, pose, self.platform, 2)
        self.assertIsNone(action)
        target = "scenes[2]." + (field if field == "prompt" else "motion." + field)
        self.assertIn(target, [error.field for error in errors])

    def test_printed_and_display_surfaces_blocked_even_outside_the_main_prop(self):
        for prop in ("book", "open_book", "open_notebook", "open_pages", "paper", "sheet", "documents",
                     "contract", "report", "receipt", "newspaper", "magazine", "whiteboard", "text_card",
                     "checklist", "notice", "lit_screen", "bar_chart_card"):
            with self.subTest(prop=prop):
                self.reject("prop_id", prop)
        for item in ("an open book", "OPEN NOTEBOOK", "open pages", "a sheet of paper", "a whiteboard",
                     "a folded newspaper", "a receipt", "a lit screen facing camera", "a text card"):
            with self.subTest(item=item):
                pose = "Presenter beside " + item + " in soft sunlight"
                self.reject("prompt", pose)
                with self.assertRaises(director.StoryboardError):
                    director.check_visual("prompt", pose, "scenes[2]")
        for field in ("start_state", "end_state"):
            for value in ("beside an open notebook", "a stack of papers", "near the receipt", "by the lit screen"):
                with self.subTest(field=field, value=value):
                    self.reject(field, value)

    def test_old_paper_briefs_and_revealing_actions_stay_blocked(self):
        for prop in ("notice", "checklist", "book", "paper"):
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                director.frame_brief(dict(motion=dict(prop_id=prop), keyframe_prompt="Still"))
        for prop, verb in (("phone_back", "turn"), ("tablet_back", "rotate"), ("closed_blank_book", "unfold")):
            with self.subTest(prop=prop):
                motion = dict(self.motion, prop_id=prop, action=verb)
                _, action, errors = director.compile_motion(motion, self.pose, self.platform, 0)
                self.assertIsNone(action)
                self.assertIn("scenes[0].motion.action", [e.field for e in errors])

    def directed(self, prop, narration, act="hook"):
        motion, action, errors = director.compile_motion(dict(self.motion, prop_id=prop, action="slide",
            end_state="the far side of the table"), self.pose, self.platform, 0)
        self.assertFalse(errors)
        scene = dict(prompt=self.pose, action=action, motion=motion, narration=narration, anchor=narration)
        return director._direction(scene, act, director.bible_for(self.platform, ""), 0)

    def test_controlled_objects_lock_the_surface_in_the_real_keyframe(self):
        cases = [
            ("closed_laptop", "拿起合盖的笔记本电脑", ("closed", "laptop")),
            ("closed_blank_book", "拿起合上的书", ("closed", "blank", "cover")),
            ("closed_plain_folder", "拿起素面文件夹", ("closed", "folder", "plain")),
            ("phone_back", "拿起手机", ("phone", "screen facing away")),
            ("dark_screen_phone", "拿起熄屏手机", ("phone", "dark", "screen")),
            ("tablet_back", "拿起平板", ("tablet", "screen facing away")),
        ]
        for prop, narration, terms in cases:
            with self.subTest(prop=prop):
                scene = self.directed(prop, narration)
                self.assertFalse(director.requires_vector(prop))
                brief = director.frame_brief(scene)
                for term in terms:
                    self.assertIn(term, scene["keyframe_prompt"].lower())
                    self.assertIn(term, brief["composition"].lower())
                self.assertIn("the tabletop", scene["keyframe_prompt"])

    def test_simple_physical_props_and_non_page_paper_objects(self):
        for prop, noun in (("ceramic_mug", "陶瓷杯"), ("wireless_mouse", "无线鼠标"),
                           ("desk_lamp", "台灯"), ("water_bottle", "水瓶"), ("charging_cable", "充电线"),
                           ("plain_box", "盒子"), ("fruit", "水果"), ("ceramic_bowl", "陶瓷碗"), ("paper_bag", "纸袋")):
            with self.subTest(prop=prop):
                scene = self.directed(prop, "拿起" + noun, "pain")
                self.assertIn(prop.replace("_", " "), scene["keyframe_prompt"].lower())
                self.assertFalse(director.requires_vector(prop))

    def test_action_and_prop_must_match_spoken_physical_cue(self):
        for prop, line in (("closed_blank_book", "柱子顺序乱了吗？先拿起一张纸，再核对数字。"),
                           ("ceramic_mug", "先拿起鼠标，检查图表。"),
                           ("wireless_mouse", "把鼠标推开，留出空间。"),
                           ("ceramic_mug", "Lift the phone to shoulder height.")):
            with self.subTest(line=line):
                with self.assertRaises(director.StoryboardError) as failure:
                    director.check_prop_cue(dict(self.motion, prop_id=prop), line, 2)
                self.assertTrue(failure.exception.field.startswith("scenes[2]."))
        for line in ("拿起陶瓷杯，再看图表。", "Lift the mug to shoulder height."):
            director.check_prop_cue(self.motion, line, 2)

    def test_negated_conflicting_or_incidental_objects_do_not_count_as_the_cue(self):
        for prop, action, line in (
                ("wireless_mouse", "lift", "别拿起鼠标。"),
                ("wireless_mouse", "lift", "Don't lift the mouse."),
                ("phone_back", "lift", "拿起纸张放在手机旁边。"),
                ("dark_screen_phone", "lift", "把亮屏手机举起。"),
                ("ceramic_mug", "slide", "Slide the mouse under the mug.")):
            with self.subTest(line=line), self.assertRaises(director.StoryboardError):
                director.check_prop_cue(dict(self.motion, prop_id=prop, action=action), line, 0)
        for action, line in (("slide", "Start by sliding the mouse under the mug."),
                             ("move", "Try moving the mouse to your left.")):
            with self.subTest(line=line):
                director.check_prop_cue(dict(self.motion, prop_id="wireless_mouse", action=action), line, 0)

    def test_prepare_checks_both_dynamic_scenes_before_admission(self):
        def inspect():
            return cinema_script._inspect(data, "youtube_shorts", True, True, False)[0]

        for index in (0, 3):
            with self.subTest(scene=index):
                data = _plan()
                row = data["scenes"][index]
                row.update(prompt=self.pose, motion={"prop_id": "plain_box", "action": "push",
                                                     "start_state": "the desk", "end_state": "the right side of the desk"},
                           narration=["Lost a cable? Push ", "the box", " to check underneath."])
                self.assertFalse(inspect())
                row["narration"][1] = "the mug"
                self.assertTrue(any(e.field.startswith(f"scenes[{index}].") for e in inspect()))
