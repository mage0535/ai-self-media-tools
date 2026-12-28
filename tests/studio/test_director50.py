"""CPU-only checks for the direction plan, before any GPU or publisher access."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from content_platform.studio import cinema_script, director
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


def editorial(platform):
    return cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})


def draft(platform):
    story = editorial(platform)
    del story["director_digest"]
    return story


class DirectorPlanTests(unittest.TestCase):
    def test_seven_video_routes_have_five_acts_and_visible_action_cues(self):
        for platform in cinema_script.ACCOUNTS:
            with self.subTest(platform=platform):
                story = editorial(platform)
                shots = story["scenes"]
                acts = ["hook", "pain", "solution", "payoff", "cta"]
                if platform == "bilibili":
                    acts.insert(3, "solution")
                self.assertEqual([s["act"] for s in shots], acts)
                self.assertEqual(shots[0]["hook_seconds"], 3.0)
                self.assertIn("first three seconds", shots[0]["motion_prompt"])
                self.assertTrue(all("hook_seconds" not in s for s in shots[1:]))
                self.assertRegex(shots[-1]["narration"], "[?？]")
                full = platform in ("douyin_pet", "kuaishou", "youtube_shorts", "tiktok")
                self.assertEqual([s["act"] for s in shots if s["i2v"]],
                                 acts if full else ["hook", "pain", "payoff"])
                self.assertEqual(len({s["action"] for s in shots}), len(shots))
                bible = story["bible"]
                for shot in shots:
                    frame, motion = shot["keyframe_prompt"], shot["motion_prompt"]
                    for v in bible["character"].values():
                        self.assertIn(str(v), frame)
                    for key in ("lighting", "palette", "setting", "style", "camera"):
                        self.assertIn(bible[key], frame)
                    self.assertTrue(frame.isascii() and motion.isascii())
                    self.assertIn("35mm", frame)
                    self.assertIn("lower quarter clear", frame)
                    self.assertIn(shot["anchor"], shot["narration"])
                    self.assertIn(shot["action"], motion)
                    self.assertNotIn(shot["action"], frame)
                    self.assertIn("Camera", motion)
                    self.assertIn("smooth 24fps physics", motion)
                    self.assertIn("extra fingers", shot["negative_prompt"])
                    self.assertIn("morphing", shot["negative_prompt"])

    def test_split_uses_successive_actions_without_replaying_the_hook(self):
        story = editorial("bilibili")
        hook = story["scenes"][0]
        self.assertEqual(director.motion_for_part(hook, 0, 1), hook["motion_prompt"])
        parts = [director.motion_for_part(hook, i, 4) for i in range(4)]
        for i, beat in enumerate(("raises both tickets", "slides the tickets apart", "turns one ticket",
                                  "points at the corner")):
            self.assertIn(beat, parts[i])
            self.assertIn("smooth 24fps physics", parts[i])
            self.assertEqual("first three seconds" in parts[i], i == 0)
            self.assertEqual("last frame" in parts[i], i != 0)
            self.assertEqual(sum(beat in part for part in parts), 1)
        extra = director.motion_for_part(hook, 1, 5)
        self.assertIn("without restarting", extra)
        self.assertNotIn("first three seconds", extra)
        for index, count in ((-1, 2), (3, 3), (0, 0), (True, 2), (0, 2.5)):
            with self.assertRaises(ValueError):
                director.motion_for_part(hook, index, count)
        director.validate(story, "bilibili")

    def test_unchanged_after_round_trip_but_rejects_character_prompt_and_plan_drift(self):
        raw = json.dumps(editorial("douyin_pet"))
        story = json.loads(raw)
        story["scenes"][0].update(start_s=0, duration_s=4, source="test")
        self.assertEqual(director.direct(story, "douyin_pet"), story)
        for field in ("eyes", "coat", "features"):
            changed = json.loads(raw)
            changed["bible"]["character"][field] = "different"
            with self.assertRaisesRegex(ValueError, "director_plan_changed"):
                director.direct(changed, "douyin_pet")
        for field in ("narration", "motion_prompt", "keyframe_prompt", "i2v", "act"):
            changed = json.loads(raw)
            changed["scenes"][3][field] = "different"
            with self.assertRaisesRegex(ValueError, "director_plan_changed"):
                director.validate(changed, "douyin_pet")
        with self.assertRaisesRegex(ValueError, "director_plan_changed"):
            director.validate(story, "kuaishou")

    def test_pet_lane_does_not_force_ai_or_the_wrong_species(self):
        pet = editorial("douyin_pet")
        self.assertIn("orange tabby", pet["bible"]["character"]["species"])
        self.assertIn("sniffs the rim", pet["scenes"][3]["motion_prompt"])
        self.assertNotIn("AI", "".join(s["narration"] for s in pet["scenes"]))
        self.assertIn("执业兽医", pet["scenes"][-1]["narration"])
        self.assertEqual(director.bible_for("douyin_pet", "怎么陪狗狗玩")["character"]["species"], "corgi")
        self.assertIn("kitchen", editorial("kuaishou")["bible"]["setting"])
        self.assertIn("supermarket", editorial("tiktok")["bible"]["setting"])

    def test_rejects_invalid_five_act_scripts_and_unrelated_or_unsafe_directions(self):
        short = draft("shipinhao")
        short["scenes"].pop()
        with self.assertRaisesRegex(ValueError, "five_acts_required"):
            director.direct(short, "shipinhao")
        for index, field, invalid, error in [
            (0, "narration", "如何把复杂的查询计划直接提供给所有的观众？", "plain_language"),
            (0, "narration", "为什么每次开会之前大家都弄不清楚到底几点见？", "opening_must_fit_hook"),
            (2, "narration", "单独列出来，先留给自己。", "ai_solution_required"),
            (4, "narration", "记得核对日期。", "specific_invitation"),
            (0, "anchor", "明天下午", "missing_narration_anchor"),
            (0, "action", "The worker lifts an apple from a basket", "motion_not_grounded"),
            (0, "action", "The phone is on the desk", "motion_not_grounded"),
            (0, "prompt", "a phone showing a title in bold text", "unsafe_visual_direction"),
            (0, "prompt", "worker wearing a different suit", "unsafe_visual_direction"),
            (0, "action", "The worker taps the phone and says hello", "unsafe_visual_direction"),
            (0, "prompt", "a new worker with ginger hair holding a phone", "unsafe_visual_direction"),
            (0, "action", "点击手机", "unsafe_visual_direction"),
        ]:
            with self.subTest(field=field, error=error):
                story = draft("shipinhao")
                story["scenes"][index][field] = invalid
                with self.assertRaisesRegex(ValueError, error):
                    director.direct(story, "shipinhao")

    def test_all_editorial_motion_clips_have_complete_successive_physical_directions(self):
        total = 0
        for platform in cinema_script.ACCOUNTS:
            for shot in editorial(platform)["scenes"]:
                if not shot["i2v"]:
                    continue
                total += 1
                actions = [a.strip() for a in shot["action"].split(".") if a.strip()]
                self.assertGreaterEqual(len(actions), 3)
                for count in (2, 3, 4, 5):
                    clips = [director.motion_for_part(shot, index, count) for index in range(count)]
                    self.assertEqual(len(clips), len(set(clips)))
                    for action in actions:
                        self.assertIn(action, " ".join(clips))
        self.assertEqual(total, 29)

    def test_generated_story_uses_its_own_prop_before_leasing_and_checks_private_terms(self):
        data = draft("youtube_shorts")
        data["scenes"][0].update(narration="Forgot your adapter? Check the small pocket.", anchor="adapter",
                                  prompt="the traveler beside an open case with a loose adapter",
                                  action="The traveler lifts the adapter from the case")
        with patch.object(cinema_script, "StudioLLMClient") as client, tempfile.TemporaryDirectory() as folder:
            model = client.return_value
            model.complete.return_value = LLMResponse(json.dumps(data), "test", "fixture")
            cfg = SimpleNamespace(pii_blocklist_file=Path(folder) / "terms")
            args = (cfg, "youtube_shorts", "A travel adapter", get_playbook("youtube_shorts"), True, {})
            film = cinema_script.plan(*args)
            self.assertIn("lifts the adapter", film["scenes"][0]["motion_prompt"])
            inputs = json.loads(model.complete.call_args.kwargs["user_prompt"])
            self.assertEqual(inputs["bible"], film["bible"])
            self.assertNotIn("empty pouch", film["scenes"][0]["motion_prompt"])
            cfg.pii_blocklist_file.write_text("lifts the adapter", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "visual_prompt_rejected"):
                cinema_script.plan(*args)
