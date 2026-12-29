"""Offline correction contracts. No model, media or delivery requests."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script as script, director, progress
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


def draft(account):
    story = script.plan(None, account, ACCOUNT_SEEDS[account][0], get_playbook(account), False, {})
    for scene in story["scenes"]:
        scene["narration"] = list(scene["narration"].partition(scene.pop("anchor")))
    return story


class Cinema506(TestCase):
    def run_plan(self, account, *drafts):
        with patch.object(script, "StudioLLMClient") as client:
            self.complete = client.return_value.complete
            self.complete.side_effect = [LLMResponse(json.dumps(data), "fixture", "local") for data in drafts]
            return script.plan(SimpleNamespace(require_wan_motion=True), account, "A different topic",
                               get_playbook(account), True, {})

    def test_explicit_generation_always_uses_model_on_all_seven_seeds(self):
        cfg = SimpleNamespace(require_wan_motion=True)
        for account in script.ACCOUNTS:
            with self.subTest(account=account), patch.object(script, "StudioLLMClient") as client:
                topic, spec = ACCOUNT_SEEDS[account][0], get_playbook(account)
                story = draft(account)
                if account == "bilibili":
                    story["scenes"][0]["narration"] = ["有票就", "能进场", "吗？AI 说带上票就行，你敢直接出门吗？"]
                client.return_value.complete.return_value = LLMResponse(json.dumps(story), "fixture", "local")
                costs = {}
                result = script.plan(cfg, account, topic, spec, True, costs)
                self.assertEqual((result["mode"], costs["provider"]), ("llm", "fixture"))
                client.return_value.complete.assert_called_once()
                client.return_value.available = False
                with self.assertRaisesRegex(ValueError, "model_unavailable"):
                    script.plan(cfg, account, topic, spec, True, {})
                for use_llm in (None, False):
                    self.assertEqual(script.plan(cfg, account, topic, spec, use_llm, {})["mode"], "editorial")
                client.return_value.complete.assert_called_once()

    def test_failed_json_shape_and_long_visual_report_exact_safe_dimensions(self):
        account = "shipinhao"
        good = draft(account)
        broken = deepcopy(good)
        row = broken["scenes"][0]
        row["narration"] = "".join(row["narration"])
        row["prompt"] = "Z" * 466
        broken["scenes"][1]["narration"] = ["一段", "二段"]
        story = self.run_plan(account, broken, good)
        observed = {i["field"]: i for i in story["storyboard_issues"]}
        self.assertEqual(observed["scenes[0].narration"]["shape"], dict(type="str", anchor_missing=True))
        self.assertEqual(observed["scenes[1].narration"]["shape"], dict(type="list", fragments=2, expected=3))
        self.assertIn("length_466_exceeds_360", observed["scenes[0].prompt"]["error"])
        correction = self.complete.call_args.kwargs
        self.assertIn("8-15 words", correction["system_prompt"])
        self.assertIn("Maximum 360", json.loads(correction["user_prompt"])["repair_notes"]["scenes[0].prompt"])
        self.assertNotIn("Z" * 10, json.dumps(observed) + str(correction))

    def test_chinese_samples_match_each_accounts_per_scene_target(self):
        for platform, (_, sample) in script._ZH_CADENCE.items():
            with self.subTest(account=platform):
                target = script._speech_target(get_playbook(platform), False, True)
                counts = script._speech_budget({"scenes": [dict(narration=sample)] * 5}, False, target)["counts"]
                self.assertEqual(counts, [round(target / 5)] * 5)
                self.assertEqual(len(sample), 3)
                self.assertIn("？", sample[0])

    def test_bilibili_shortfall_repairs_only_with_model_authored_sentences(self):
        account = "bilibili"
        story = draft(account)
        story["scenes"] = story["scenes"][:5]
        lines = [
            ["每次开会常漏带线吗？拿起", "收纳袋", "，把出门要用的物品放在桌面上。"],
            ["现在仔细看", "接头", "，有的线只能用来充电，不能把画面传到大屏幕上。"],
            ["拍下物品，让 AI 按设备逐项整理", "清单", "，把看不清的地方单独列出来。"],
            ["接着提前把电脑连上", "投影仪", "，切换到演示画面，检查大屏有没有变化。"],
            ["你最容易忘带哪种", "配件", "？把问题打在弹幕里，觉得有用请三连。"],
        ]
        details = [
            "按使用顺序从左到右摆好电脑和电源，把不同设备的配件分开放。",
            "先看包装上有没有标明支持视频输出，再核对线缆两头的插头形状。",
            "提示里写清只列出照片可见的物品，缺失的配件单独放到待确认栏。",
            "如果屏幕仍然没有信号，先确认投影仪选中的输入口与插线位置一致。",
            "装好以后逐项勾掉清单上的名称，剩下没打勾的再到桌面找一次。",
        ]
        for scene, voice in zip(story["scenes"], lines, strict=True):
            scene["narration"] = voice
        correction = {"scenes": [{"supplemental_sentence": detail, "narration": ["over", "write", "ignored"]}
                                 for detail in details]}
        result = self.run_plan(account, story, correction)
        prompt = self.complete.call_args.kwargs["system_prompt"]
        self.assertIn("全篇现有133个汉字，比最低要求少93字", prompt)
        self.assertIn("每场三句", prompt)
        self.assertIn("scenes[2]已有26字", prompt)
        for i, scene in enumerate(result["scenes"]):
            original = "".join(lines[i])
            self.assertEqual(scene["narration"], details[i] + original if i == 4 else original + details[i])
            self.assertEqual(scene["anchor"], lines[i][1])
        self.assertIn("AI", result["scenes"][2]["narration"])
        self.assertIn("？", result["scenes"][-1]["narration"])
        self.assertNotIn(details[0], str(result["storyboard_issues"]))
        self.assertEqual(self.complete.call_count, 2)
        director.validate(result, account)

        for repeated in [details[0], details[0] + details[1], "".join(lines[1])]:
            with self.assertRaisesRegex(director.StoryboardError, "narration_length"):
                self.run_plan(account, story, {"scenes": [{"supplemental_sentence": repeated}] * 5}, {})
        correction["scenes"][0]["supplemental_sentence"] = "坏的句子{格式}。"
        with self.assertRaisesRegex(director.StoryboardError, "invalid_storyboard_text"):
            self.run_plan(account, story, correction)
        with self.assertRaisesRegex(director.StoryboardError, "narration_length"):
            self.run_plan(account, story, {"scenes": [dict(narration=lines[0])] * 5}, {})
        self.assertEqual(self.complete.call_count, 3)

    def test_one_character_deficit_only_opens_one_narration(self):
        budget = dict(actual=119, minimum=120, target=150, maximum=187,
                      counts=[24, 24, 24, 22, 25], unit="Chinese characters")
        errors = script._pace_issues(budget)
        self.assertEqual([e.field for e in errors], ["scenes[3].narration"])
        extra = script._supplements(draft("kuaishou"), budget, errors)
        self.assertEqual(extra, {3: 8})
        feedback = script._speech_feedback(budget, errors, extra)
        self.assertIn("比最低要求少1字", feedback)
        self.assertIn("新增约8个汉字", feedback)

    def test_counts_follow_spoken_text_not_cues_or_headings(self):
        for text, english, count in [(["Don't re", "-pack", " it!"], True, 3),
                                     (["别重", "打包", "！AI 123"], False, 4)]:
            data = dict(scenes=[dict(headline="Ignore me", narration=text)] * 5)
            budget = script._speech_budget(data, english, 82)
            self.assertEqual(budget["counts"], [count] * 5)
            self.assertEqual((budget["minimum"], budget["maximum"]), (66, 102))
            self.assertEqual(budget["actual"], count * 5)

    def test_only_unfreeze_outlier_never_overwrite_accepted_solution(self):
        account = "youtube_shorts"
        original = draft(account)
        broken = deepcopy(original)
        broken["scenes"][1]["narration"][2] += " Check one more pocket on your bag carefully."
        repair = deepcopy(original)
        repair["scenes"][2]["narration"] = ["This replacement ", "omits", " the required term."]
        repair["scenes"][1]["headline"] = "Unrelated edit"
        story = self.run_plan(account, broken, repair)
        self.assertEqual(self.complete.call_count, 2)
        self.assertEqual(story["scenes"][1]["headline"], original["scenes"][1]["headline"])
        self.assertEqual(story["scenes"][2]["narration"], "".join(original["scenes"][2]["narration"]))
        prompt = self.complete.call_args.kwargs["system_prompt"]
        self.assertIn("Last draft had 105 spoken English words", prompt)
        self.assertIn("Required total 66-102", prompt)
        self.assertIn("Only revise narration in scenes [1]", prompt)
        self.assertIn("Frozen speech contributes 72", prompt)
        issue, = story["storyboard_issues"]
        self.assertEqual(issue["field"], "scenes[1].narration")
        self.assertEqual(issue["speech"]["counts"], [17, 33, 19, 18, 18])
        self.assertNotIn("pocket", json.dumps(issue))
        director.validate(story, account)

    def test_ai_must_be_spoken_in_scene_three_even_when_resizing(self):
        account = "tiktok"
        good = draft(account)
        broken = deepcopy(good)
        third = broken["scenes"][2]
        third["narration"][0] = third["narration"][0].replace("AI", "it")
        third["narration"][2] += " Look over the grocery list one more time."
        story = self.run_plan(account, broken, good)
        self.assertIn("AI", story["scenes"][2]["narration"])
        for call in self.complete.call_args_list:
            self.assertIn("scenes[2].narration", call.kwargs["system_prompt"])
        second = self.complete.call_args.kwargs
        self.assertIn("name_ai_in_solution", second["system_prompt"])
        self.assertIn("Required total 56-87", second["system_prompt"])
        data = json.loads(second["user_prompt"])
        self.assertIn("Missing AI", data["repair_notes"]["scenes[2].narration"])
        self.assertNotIn("scenes[2].narration", data["fixed_fields"])
        self.assertNotIn("Look over the grocery", str(second))
        with self.assertRaisesRegex(director.StoryboardError, "ai_solution_required"):
            self.run_plan(account, broken, broken, broken)
        self.assertEqual(self.complete.call_count, 3)

    def test_still_over_budget_after_repair_blocks_before_a_fourth_call(self):
        broken = draft("kuaishou")
        broken["scenes"][2]["narration"][2] += "再看看食材。" * 12
        with self.assertRaisesRegex(director.StoryboardError, "narration_length") as exc:
            self.run_plan("kuaishou", broken, broken, broken)
        self.assertEqual(self.complete.call_count, 3)
        last = exc.exception.storyboard_issues[-1]
        self.assertEqual(last["attempt"], 3)
        self.assertEqual(last["speech"]["unit"], "Chinese characters")
        self.assertGreater(last["speech"]["actual"], last["speech"]["maximum"])

    def test_broken_cue_does_not_hide_another_scenes_missing_ai(self):
        account = "tiktok"
        good = draft(account)
        broken = deepcopy(good)
        broken["scenes"][1]["narration"][1] = None
        broken["scenes"][2]["narration"][0] = "Please group it by store section. Put "
        story = self.run_plan(account, broken, good)
        self.assertEqual({i["field"] for i in story["storyboard_issues"]},
                         {"scenes[1].narration[1]", "scenes[2].narration"})
        self.assertIn("name_ai_in_solution", self.complete.call_args.kwargs["system_prompt"])

    def test_pet_is_not_an_ai_tutorial(self):
        account = "douyin_pet"
        story = self.run_plan(account, draft(account))
        self.assertNotIn("AI", story["scenes"][2]["narration"])
        prompt = self.complete.call_args.kwargs["system_prompt"]
        self.assertNotIn("explicitly name AI", prompt)
        self.assertIn("执业兽医", prompt)
        self.assertEqual(self.complete.call_count, 1)

    def test_bad_visual_format_has_safe_repair_notes(self):
        account = "youtube_shorts"
        good = draft(account)
        broken = deepcopy(good)
        broken["scenes"][0]["prompt"] = "A secretphrase ☃ beside a window"
        with patch.object(progress, "emit") as emit:
            story = self.run_plan(account, broken, good)
        second = self.complete.call_args.kwargs
        note = json.loads(second["user_prompt"])["repair_notes"]["scenes[0].prompt"]
        self.assertIn("English letters", note)
        self.assertIn("Keep every narration unchanged", second["system_prompt"])
        self.assertNotIn("secretphrase", str(second) + str(emit.call_args_list) + str(story["storyboard_issues"]))

    def test_mixed_repair_preserves_index_and_allowed_verbs(self):
        errors = [director.StoryboardError("invalid_motion", "scenes[2].motion.action",
                                           "choose_single_supported_action"),
                  director.StoryboardError("narration_length", "scenes[2].narration", "pace_the_story")]
        rows = [{"narration": ["看看", "垫子", "放在哪儿。"], "motion": {"action": "fold"}}] * 5
        data = json.loads(script._correction_input(None, "{}", {"scenes": rows}, errors, {2: 9}))
        shape = data["reply_shape"]["scenes"]
        self.assertEqual([i for i, row in enumerate(shape) if row], [2])
        self.assertEqual(set(shape[2]), {"motion", "supplemental_sentence"})
        self.assertEqual(set(shape[2]["motion"]), {"action"})
        self.assertNotIn("fold", data["repair_notes"][errors[0].field].split(", "))
        self.assertNotIn("fold", director._VERBS)

    def test_last_question_must_fit_the_frozen_budget(self):
        budget = dict(actual=84, counts=[14, 17, 18, 17, 18], target=70, minimum=56, maximum=87, unit="English words")
        err = director.StoryboardError("specific_invitation_required", "scenes[4].narration", "end_with_specific_question")
        note = script._speech_feedback(budget, [err])
        self.assertIn("Hard combined limit 21 words", note)
        self.assertIn("one concise question", note)

    def test_bilibili_last_scene_repair_carries_forward_the_invitation(self):
        rows = [{"narration": ["哪个接口最容易插错？欢迎发弹幕讨论，有用的话请三连。"]} for _ in range(5)]
        err = director.StoryboardError("invalid_storyboard_text", "scenes[4].narration", "expected_three_fragments")
        def feedback():
            payload = script._correction_input(None, json.dumps(dict(platform="bilibili")), {"scenes": rows}, [err])
            return json.loads(payload)["repair_notes"][err.field]
        note = feedback()
        for part in ("问号", "弹幕", "三连", "不能因修订丢失"):
            self.assertIn(part, note)
        rows[4]["narration"] = ["你会先接", "哪根线", "？"]
        self.assertIn("上次缺少：弹幕、三连", feedback())

    def test_pet_safety_requirement_cannot_disappear_on_repair(self):
        original = draft("douyin_pet")
        missing = deepcopy(original)
        for row in missing["scenes"]:
            row["narration"] = [v.replace("执业兽医", "专业人员") for v in row["narration"]]
        result = self.run_plan("douyin_pet", missing, original)
        self.assertIn("执业兽医", result["scenes"][-1]["narration"])
        self.assertEqual(self.complete.call_count, 2)
        with self.assertRaisesRegex(director.StoryboardError, "vet_disclaimer_missing"):
            self.run_plan("douyin_pet", missing, missing)

    def test_echoed_repair_schema_is_not_valid_speech(self):
        for account in ("tiktok", "youtube_shorts", "kuaishou"):
            data = draft(account)
            if account == "kuaishou":
                data["scenes"][3]["narration"] = ["在桌面上", "检查", "菜色。"]
            else:
                voice = data["scenes"][1]
                voice["narration"] = "".join(voice["narration"])
            def echo(**kw):
                payload = json.loads(kw["user_prompt"])
                reply = payload.get("reply_shape", data)
                return LLMResponse(json.dumps(reply), "fixture", "local")
            with self.subTest(account=account), patch.object(script.StudioLLMClient, "complete", side_effect=echo) as call:
                with patch.object(script, "StudioLLMClient") as factory:
                    factory.return_value.complete = call
                    with self.assertRaises(director.StoryboardError):
                        script.plan(SimpleNamespace(require_wan_motion=True), account, "other",
                                    get_playbook(account), True, {})
                    self.assertEqual(call.call_count, 3 if account == "kuaishou" else 2)
                    self.assertIn("reply_shape", json.loads(call.call_args.kwargs["user_prompt"]))
        for value in ("replacement", "beforespoken cueafter", "桌面上。另写本场独有的实操细节。"):
            with self.assertRaisesRegex(director.StoryboardError, "placeholder"):
                script._text(value, "narration")

    def test_repeated_composition_repair_knows_frozen_viewpoints(self):
        original = draft("tiktok")
        broken = deepcopy(original)
        broken["scenes"][4]["prompt"] = broken["scenes"][0]["prompt"]
        result = self.run_plan("tiktok", broken, original)
        self.assertEqual(len({s["prompt"] for s in result["scenes"]}), 5)
        job = json.loads(self.complete.call_args.kwargs["user_prompt"])
        self.assertIn("scenes[0].prompt", job["fixed_fields"])
        self.assertNotIn("scenes[4].prompt", job["fixed_fields"])
        note = job["repair_notes"]["scenes[4].prompt"]
        self.assertIn("Vary the natural resting pose", note)
        self.assertIn("eye level", note)
        with self.assertRaises(director.StoryboardError) as denied:
            self.run_plan("tiktok", broken, broken)
        self.assertTrue(any("repeated_shot" in e["error"] and e["attempt"] == 2 for e in denied.exception.storyboard_issues))

    def test_pacing_diagnosis_uses_shared_total_and_equal_shares(self):
        for account, counts, interval, opened in [
            ("bilibili", [44, 44, 42, 45, 38], (46, 70), [0, 1, 2, 3, 4]),
            ("douyin_ai", [19, 28, 26, 33, 24], (28, 43), [0, 2, 4]),
            ("kuaishou", [23, 23, 23, 20, 23], (24, 37), [0, 1, 2, 3, 4]),
            ("kuaishou", [38, 39, 40, 37, 39], (24, 37), [0, 1, 2, 4]),
        ]:
            with self.subTest(account=account, total=sum(counts)):
                target = script._speech_target(get_playbook(account), False, True)
                data = {"scenes": [dict(narration=["测" * (count-2), "示例", " AI。"]) for count in counts]}
                budget = script._speech_budget(data, False, target)
                self.assertEqual(script._line_window(*script._bounds(target), 5), interval)
                self.assertEqual(budget["counts"], counts)
                errors = script._pace_issues(budget)
                self.assertEqual([e.field for e in errors], [f"scenes[{i}].narration" for i in opened])
                prompt = script._speech_feedback(budget, errors, script._supplements(data, budget, errors))
                for i in opened:
                    self.assertIn(f"scenes[{i}]已有{counts[i]}字，口播全文建议", prompt)
                for boundary in script._bounds(target):
                    self.assertEqual(script._pace_issues(dict(budget, actual=boundary)), [])

    def test_short_then_long_rebuilds_only_outstanding_speech(self):
        initial = draft("kuaishou")
        for i, (row, count) in enumerate(zip(initial["scenes"], [23, 23, 23, 20, 23], strict=True)):
            lead = ["晚餐怎么搭？", "查看", "问 AI", "搭配", "还缺什么？"][i]
            spoken = [lead, "食材", "。"]
            current = script._speech_budget({"scenes": [dict(narration=spoken)] * 5}, False, 150)
            # Keep lines distinct so this pacing fixture does not also trip the repetition gate.
            spoken[-1] = "菜汤鱼盐面"[i] * (count - current["counts"][0]) + "。"
            row["narration"] = spoken
        extra = {"scenes": [dict(supplemental_sentence=ch * size + "。")
                            for ch, size in zip("甲乙丙丁戊", [15, 16, 17, 17, 16], strict=True)]}
        final = draft("kuaishou")
        final["scenes"][3]["narration"] = ["错误", "替换", "已合格场次。"]
        for row in final["scenes"]:
            row.update(prompt="UNWANTED", motion={}, headline="UNWANTED")
        result = self.run_plan("kuaishou", initial, extra, final)
        self.assertEqual(self.complete.call_count, 3)
        calls = [c.kwargs for c in self.complete.call_args_list]
        self.assertIn("每场建议24-37个汉字", calls[0]["system_prompt"])
        self.assertIn("Last draft had 112", calls[1]["system_prompt"])
        self.assertIn("Last draft had 193", calls[2]["system_prompt"])
        self.assertNotIn("Last draft had 112", calls[2]["system_prompt"])
        self.assertNotIn("supplemental_sentence", calls[2]["user_prompt"])
        shape = json.loads(calls[2]["user_prompt"])["reply_shape"]["scenes"]
        self.assertIsNone(shape[3])
        self.assertEqual([list(v) for v in shape if v], [["narration"]] * 4)
        self.assertEqual(result["scenes"][3]["narration"], "".join(initial["scenes"][3]["narration"]) + "丁" * 17 + "。")
        for earlier, later in zip(initial["scenes"], result["scenes"], strict=True):
            for key in ("prompt", "headline", "action"):
                self.assertEqual(earlier[key], later[key])
        director.validate(result, "kuaishou")

    def test_mixed_visual_and_speech_failure_has_no_third_call(self):
        bad = draft("kuaishou")
        bad["scenes"][3]["prompt"] = bad["scenes"][1]["prompt"]
        bad["scenes"][2]["narration"][2] += "核对食材。" * 18
        with self.assertRaises(director.StoryboardError) as failure:
            self.run_plan("kuaishou", bad, bad)
        self.assertEqual(self.complete.call_count, 2)
        for reason in ("narration_length", "repeated_shot"):
            self.assertTrue(any(reason in e["error"] for e in failure.exception.storyboard_issues))

    def test_uneven_frozen_voice_never_requests_an_impossible_supplement(self):
        budget = dict(actual=119, minimum=120, target=150, maximum=187,
                      counts=[68, 23, 8, 9, 11], unit="Chinese characters")
        errors = script._pace_issues(budget)
        extra = script._supplements(draft("kuaishou"), budget, errors)
        self.assertNotIn(1, extra)
        note = script._speech_feedback(budget, errors, extra)
        self.assertIn("about 29 each", note)
        self.assertIn("合计约29个汉字", note)
        self.assertNotIn("新增不超过6个汉字", note)
