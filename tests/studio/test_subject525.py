"""Living subjects and pre-lease rejection of stale choreography."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, director, load_studio_config, poster
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from tests.studio.test_cinema_506 import draft


def subject_plan(account):
    pet = account == "douyin_pet"
    data = draft(account)
    for i, scene in enumerate(data["scenes"]):
        scene["motion"] = dict(prop_id="pet" if pet else "person", action=director.subject_actions(account)[i])
        scene["prompt"] = ("Relaxed animal" if pet else "Seated presenter") + f" in soft natural light near window {i}"
        scene.pop("action")
    return data


class Subjects(TestCase):
    def test_real_compiler_and_cached_shots(self):
        for platform in ("douyin_ai", "douyin_pet"):
            with self.subTest(platform=platform):
                data = subject_plan(platform)
                if platform == "douyin_ai":
                    data["scenes"][0]["narration"] = ["进度写错了？先核对", "每个动词", "，初稿发出还不能算作项目完成。"]
                cfg = SimpleNamespace(require_wan_motion=True)
                spec = get_playbook(platform)
                topic = ACCOUNT_SEEDS[platform][0]
                with patch.object(cinema_script, "StudioLLMClient") as model:
                    model.return_value.complete.return_value = LLMResponse(json.dumps(data), "fixture", "local")
                    story = cinema_script.plan(cfg, platform, topic, spec, True, {})
                    prompt = model.return_value.complete.call_args.kwargs["system_prompt"]
                    self.assertNotIn("plain_box", prompt)
                    self.assertNotIn("推开盒子", prompt)
                checked = cinema_script.revalidate(cfg, platform, topic, spec, story)
                for mode in ("daily", "acceptance"):
                    prepared = director.for_render(checked, platform, mode)
                    expected = 1 if mode == "daily" else 2
                    self.assertEqual(sum(s["i2v"] for s in prepared["scenes"]),
                                     expected if platform == "douyin_pet" else 0)
                    self.assertTrue(all(s["board"]["speech"] == s["narration"] for s in prepared["scenes"]))
                    legacy = deepcopy(checked)
                    legacy.pop("retention")
                    legacy["director_digest"] = director._digest(legacy, platform)
                    old = director.for_render(legacy, platform, mode)
                    self.assertEqual(sum(s["i2v"] for s in old["scenes"]), expected)
                first = prepared["scenes"][0]
                self.assertIn("turns the head", first["action"])
                self.assertIn("Frame 24:", first["motion_prompt"])
                self.assertNotIn("supporting surface", first["motion_prompt"])
                self.assertNotIn("resting hand", director.frame_brief(first)["composition"])
                if platform == "douyin_pet":
                    self.assertNotIn("owner", first["keyframe_prompt"])
                bad = deepcopy(story)
                bad["scenes"][0]["motion_prompt"] = "Push the box"
                bad["director_digest"] = director._digest(bad, platform)
                with self.assertRaisesRegex(ValueError, "director_plan_changed"):
                    director.for_render(bad, platform, "daily")

    def test_fixed_pose_pair_single_action_and_account(self):
        for account in cinema_script.ACCOUNTS:
            kind = "pet" if account == "douyin_pet" else "person"
            for i, verb in enumerate(director.subject_actions(account)):
                pose = "Relaxed animal in sunlight" if kind == "pet" else "Seated presenter in sunlight"
                spec = dict(prop_id=kind, action=verb)
                move, _, faults = director.compile_motion(spec, pose, account, i)
                self.assertFalse(faults)
                self.assertNotEqual(move["start_state"], move["end_state"])
                for invalid in (dict(spec, action="slide"), dict(spec, action="turn_head then wave"),
                                dict(spec, prop_id="person" if kind == "pet" else "pet"),
                                dict(move, end_state=move["start_state"])):
                    self.assertTrue(director.compile_motion(invalid, pose, account, i)[2])
                for bad in ("Presenter pushing a box", "A mug in her hands", "Holding a book",
                            "overhead view in daylight", "Subject facing the camera", "Person with a chart"):
                    self.assertTrue(director.compile_motion(spec, bad, account, i)[2])

    def test_wrong_subject_and_duplicate_repair(self):
        for platform, prompt in (("douyin_ai", "A relaxed pet cat in natural daylight"),
                                 ("douyin_ai", "A presenter gripping a bottle in bright sunlight"),
                                 ("douyin_pet", "A golden retriever in soft golden daylight")):
            data = subject_plan(platform)
            data["scenes"][0]["prompt"] = prompt
            data["scenes"][0]["motion"]["action"] = "look_down"
            errors, _ = cinema_script._inspect(data, platform, False, True, False)
            self.assertIn("subject_at_rest", {e.reason for e in errors})
            data["scenes"][0]["prompt"] = "Calm subject in daylight"
            errors, _ = cinema_script._inspect(data, platform, False, True, False)
            message = cinema_script._correction_input(None, json.dumps(dict(platform=platform)), data, errors)
            repair = json.loads(message)["repair_notes"]
            self.assertIn("turn_head", repair["scenes[0].motion"])
            self.assertNotIn("scenes[1].motion", repair)

    def test_house_directions_render_only_subjects(self):
        for name in cinema_script.ACCOUNTS:
            story = cinema_script.plan(None, name, ACCOUNT_SEEDS[name][0], get_playbook(name), False, {})
            result = director.for_render(story, name, "acceptance")
            actual = [s["motion"]["prop_id"] for s in result["scenes"] if s["i2v"]]
            subject = "pet" if name == "douyin_pet" else "person"
            animated = name == "douyin_pet" or (
                name == "kuaishou" and story["retention"]["archetype"] in {"postmortem", "reversal"})
            self.assertEqual(actual, [subject] * 2 if animated else [])
            self.assertNotIn("motion", story["scenes"][0])
            legacy = deepcopy(story)
            legacy.pop("retention")
            legacy["director_digest"] = director._digest(legacy, name)
            prepared = director.for_render(legacy, name, "acceptance")
            retained = [s["motion"]["prop_id"] for s in prepared["scenes"] if s["i2v"]]
            self.assertEqual(retained, [subject] * 2)

    def test_auto_repair_replaces_old_handling_before_gpu(self):
        plan = subject_plan("douyin_ai")
        plan["scenes"][0]["narration"] = ["进度写错了？", "推开盒子", "再确认项目的进展。"]
        plan["scenes"][0]["motion"] = dict(prop_id="plain_box", action="push",
                                            start_state="left of desk", end_state="right of desk")
        errors, _ = cinema_script._inspect(plan, "douyin_ai", False, True, True, require_subject=True)
        self.assertIn("use_subject_action", {e.reason for e in errors})
        self.assertIn("remove_prop_choreography", {e.reason for e in errors})
        fixed = subject_plan("douyin_ai")
        recovered = cinema_script._merge_corrections(plan, fixed, errors)
        self.assertEqual(recovered, fixed)
        self.assertFalse(cinema_script._inspect(recovered, "douyin_ai", False, True, True, require_subject=True)[0])

    def test_reject_old_prop_even_on_a_supported_surface(self):
        platform = "douyin_ai"
        story = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})
        story["scenes"][0]["motion"] = dict(prop_id="plain_box", action="push",
                                           start_state="left of desk", end_state="right of desk")
        story["director_digest"] = director._digest(story, platform)
        with self.assertRaisesRegex(ValueError, "use_subject_action"):
            director.for_render(story, platform, "daily")

    def test_narration_and_visibility_are_independent(self):
        spec = dict(prop_id="person", action="turn_head")
        for good in ("项目进度写错了？先核对时间。", "先在电脑上移动文件夹", "Drag the PDF into the folder", "别随意移动文件夹"):
            director.check_prop_cue(spec, good, 0)
        for bad in ("推开盒子", "Slide the mouse across the table", "双手把盒子举起来", "把盒子推开"):
            with self.assertRaisesRegex(ValueError, "remove_prop_choreography"):
                director.check_prop_cue(spec, bad, 0)
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        image = root / "frame.png"
        image.write_bytes(b"fixture")
        cfg = load_studio_config(workspace_dir=root, env={})
        scene = dict(prompt="Seated presenter in daylight", motion=spec, act="hook", action="turns the head",
                     keyframe_prompt="Seated presenter in profile")
        report = dict(image_observed=True, score=.72, observed_subject="presenter", topic_relation="speaker",
                      reason="in profile", prop_visible=True, anatomy_ok=True, no_pseudo_text=True, subject_matches=True)
        for key in (None, "prop_visible", "subject_matches", "anatomy_ok", "no_pseudo_text"):
            with patch.object(poster, "_visual", return_value=dict(report, **({key: False} if key else {}))) as vlm:
                r = poster.review_relevance(cfg, image, "Topic", "Example", keyframe=director.frame_brief(scene))
                self.assertIn("moving body region", vlm.call_args.args[2])
                self.assertEqual(r["passed"], key is None)
        verdict = dict(image_observed=True, prop_matches=True, room_to_move=True, target_pending=True, pose_matches=True)
        for key in verdict:
            if key == "image_observed":
                continue
            with patch.object(poster, "_visual", return_value=dict(verdict, **{key: False})) as vlm:
                self.assertFalse(director.check_start_pose(cfg, scene, image))
                self.assertIn("living subject", vlm.call_args.args[2])

    def test_directed_stills_stay_distinct_and_cannot_mask_bad_model_fields(self):
        for account in cinema_script.ACCOUNTS:
            rows = subject_plan(account)
            for r in rows["scenes"]:
                r.pop("prompt")
            def check():
                return cinema_script._inspect(rows, account, account in cinema_script.ENGLISH, True,
                                              account in cinema_script._COMPARISONS, require_subject=True)
            errors, parts = check()
            self.assertFalse(errors, [(e.field, e.reason) for e in errors])
            poses = [shot[2] for shot in parts[0]]
            self.assertEqual(len(poses), len(set(poses)))
            rows["scenes"][1]["prompt"] = poses[0]
            self.assertIn("use_distinct_shot", {e.reason for e in check()[0]})
            rows["scenes"][1]["prompt"] = "Woman leaning forward in high contrast cyan light."
            self.assertIn("subject_at_rest", {e.reason for e in check()[0]})
