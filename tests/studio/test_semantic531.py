"""Offline end-to-end editorial checks. No adapters, persistent ledgers or remote calls."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, director, exposition, presenter, visual_sync
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook, validate_script
from tests.studio.approvals import approve


def draft(account="douyin_ai"):
    original = cinema_script.plan(None, account, ACCOUNT_SEEDS[account][0], get_playbook(account), False, {})
    obj = {key: original[key] for key in ("title", "subtitle", "tags")}
    obj["scenes"] = []
    for row in original["scenes"]:
        part = dict(kind="observation", items=[row["headline"], row["anchor"] + "核对"],
                    basis="demo", check="复查对应步骤，核对实际记录能否找到匹配项。")
        obj["scenes"].append(dict(headline=row["headline"], narration=row["narration"],
                                  anchor=row["anchor"], component=part))
    if account == "douyin_ai":
        a, b, c, d, e = obj["scenes"]
        a.update(narration="写错了进度，没做完的项目也变成了已完成。先核对这三张便签，再让工具整理周报。", anchor="已完成")
        c.update(narration="把三句话分别列出来，按已完成、进行中、待确认分组，每件事都保留原话。", anchor="分组")
        e.update(narration="发出去前，拿周报和便签逐条对一遍。没找到原话的结论，都先标记成待确认。", anchor="逐条对一遍")
    return obj


def reply(obj):
    return LLMResponse(json.dumps(obj), "offline", "fixture", 4, 3, 10)


def audit(*indices, issues=None, samples=None):
    return reply(dict(checks=[dict(index=i, verdict=(issues or {}).get(i, "ok"),
                                   **({"sample": samples[i]} if samples else {})) for i in indices]))


class Semantic531(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={"STUDIO_REQUIRE_WAN_MOTION": "true"})
        self.arg = self.cfg, "douyin_ai", "周报进度如何核对", get_playbook("douyin_ai")

    def test_demo_and_presenter_decided_prior_to_writing_no_pose_and_no_second_review(self):
        for intent in ("none", "hook_tail", "pip"):
            with self.subTest(intent=intent), patch.object(presenter, "intent", return_value=intent) as decision, \
                    patch.object(cinema_script, "StudioLLMClient") as client:
                costs = {}
                complete = client.return_value.complete
                complete.side_effect = [reply(draft()), audit(*range(5))]
                story = cinema_script.plan(*self.arg, True, costs)
                decision.assert_called_once()
                initial = complete.call_args_list[0].kwargs
                self.assertNotIn("bible", initial["user_prompt"])
                self.assertNotIn("posture", initial["system_prompt"])
                self.assertNotIn("prop_id", initial["system_prompt"])
                self.assertEqual(costs["latency_ms"], 20)
                self.assertEqual(cinema_script.revalidate(*self.arg, story), story)
                self.assertEqual(complete.call_count, 2)
                scenes = director.for_render(story, "douyin_ai", "daily")["scenes"]
                self.assertTrue(all(not row["i2v"] and not row.get("motion") and not row["motion_prompt"]
                                    and row["board"]["items"] == row["component"]["items"]
                                    and row["presenter_intent"] == intent for row in scenes))
                contract = validate_script("douyin_ai", story["topic"], [s["narration"] for s in scenes],
                                           scenes=scenes, title=story["title"], subtitle=story["subtitle"])["contract"]
                self.assertTrue(all(b["claim"] != b["evidence"] for b in contract["beats"]))
                tampered = deepcopy(story)
                tampered["scenes"][0]["component"]["items"][0] = "改过的画面"
                tampered["director_digest"] = director._digest(tampered, "douyin_ai")
                with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                    cinema_script.revalidate(*self.arg, tampered)

    def test_verified_digest_may_resemble_mobile_but_real_content_stays_protected(self):
        digits = "13" + "0" * 9
        digest = "a" * 20 + digits + "b" * 33
        guard = cinema_script.EnterprisePIIGate()
        self.assertEqual(guard.audit(digest).findings[0]["kind"], "cn_mobile")
        original = draft()
        with patch.object(director, "_digest", return_value=digest), \
                patch.object(cinema_script, "StudioLLMClient") as client:
            calls = client.return_value.complete
            calls.side_effect = [reply(original), audit(*range(5))]
            story = cinema_script.plan(*self.arg, True, {})
            self.assertEqual(story["director_digest"], digest)
            self.assertEqual(cinema_script.revalidate(*self.arg, story), story)
            self.assertEqual(calls.call_count, 2)
            for key in ("title", "subtitle"):
                calls.side_effect = [reply(dict(original, **{key: digits}))]
                with self.assertRaisesRegex(ValueError, "unsafe_component"):
                    cinema_script.plan(*self.arg, True, {})
            with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                cinema_script.revalidate(*self.arg, dict(story, subtitle=digits))
            self.assertFalse(guard.audit(digits).passed)

    def test_forged_digest_and_nested_lookalike_are_not_exempt(self):
        first = draft()
        direct = director.direct
        for nested, code in ((False, "director_plan_changed"), (True, "unsafe_component")):
            def inject(plan, platform):
                story = direct(plan, platform)
                if nested:
                    story["bible"]["director_digest"] = "13" + "0" * 9
                    story["director_digest"] = director._digest(story, platform)
                else:
                    story["director_digest"] = "f" * 64
                return story
            with self.subTest(nested=nested), patch.object(director, "direct", side_effect=inject), \
                    patch.object(cinema_script, "StudioLLMClient") as client:
                client.return_value.complete.side_effect = [reply(first)]
                with self.assertRaisesRegex(ValueError, code):
                    cinema_script.plan(*self.arg, True, {})
                client.return_value.complete.assert_called_once()

    def test_missing_diagrams_even_when_gpu_is_disabled(self):
        old = cinema_script.plan(None, "douyin_ai", ACCOUNT_SEEDS["douyin_ai"][0], self.arg[-1], False, {})
        with patch.object(cinema_script, "StudioLLMClient") as model:
            model.return_value.complete.return_value = reply(old)
            with self.assertRaisesRegex(ValueError, "provide_typed_component"):
                cinema_script.plan(*self.arg, True, {})

    def test_semantic_repair_is_one_scoped_pass_per_failed_scene(self):
        for reason in ("incorrect_demo", "unrelated_visual", "unverified_fact", "circular_evidence"):
            with self.subTest(reason=reason), patch.object(cinema_script, "StudioLLMClient") as client:
                source = draft()
                fix = deepcopy(source)
                fix["scenes"][1]["headline"] = "不应改动"
                fix["scenes"][2]["headline"] = "实操分组"
                calls = client.return_value.complete
                first = audit(*range(5), issues={2: reason})
                calls.side_effect = [reply(source), first, reply(fix), audit(2)]
                result = cinema_script.plan(*self.arg, True, {})
                self.assertNotEqual(result["scenes"][1]["headline"], "不应改动")
                self.assertEqual(result["scenes"][2]["headline"], "实操分组")
                self.assertEqual(json.loads(calls.call_args.kwargs["user_prompt"])["evaluate"], [2])
                self.assertIn(reason, result["storyboard_issues"][0]["error"])
                calls.reset_mock()
                calls.side_effect = [reply(source), first, reply(fix), audit(2, issues={2: reason})]
                with self.assertRaisesRegex(ValueError, "semantic_review_failed"):
                    cinema_script.plan(*self.arg, True, {})
                self.assertEqual(calls.call_count, 4)

    def test_invalid_or_repeated_semantic_verdict_cannot_become_success(self):
        story = dict(draft(), topic=self.arg[2])
        for bad in (audit(0), audit(0, 0), audit(0, 1, issues={1: True}), reply({"ok": True})):
            with self.assertRaisesRegex(ValueError, "invalid_semantic_review"):
                exposition.review(story, [0, 1], lambda *args: bad)

    def test_diagrams_types_come_from_data_not_keywords(self):
        for kind in exposition.KINDS:
            row = draft()["scenes"][1]
            items = ["报道甲", "报道乙", "原始研究"] if kind == "source" else ["输入原句", "输出拆分"]
            row["component"].update(kind=kind, items=items)
            row.update(narration="三篇报道引用了同一篇原始研究，先看官网。", anchor="同一篇")
            self.assertFalse(exposition.issue(row, "douyin_ai", "", ()))
            board = visual_sync.binding(row, "douyin_ai", {"archetype": "comparison", "hook": "pain"})
            self.assertEqual((board["kind"], board["items"]), (kind, items))
            row["component"]["items"] = ["重复", "重复"]
            self.assertTrue(exposition.issue(row, "douyin_ai", "", ()))

    def test_example_requires_label_and_non_circular_check(self):
        row = draft()["scenes"][0]
        row["component"]["basis"] = "example"
        self.assertEqual(exposition.issue(row, "douyin_ai", "", ()), "mark_hypothetical_in_speech")
        row["narration"] = "比如，" + row["narration"]
        self.assertFalse(exposition.issue(row, "douyin_ai", "", ()))
        row["component"]["check"] = row["narration"].rstrip("。")
        self.assertEqual(exposition.issue(row, "douyin_ai", "", ()), "independent_verification_required")

    def test_missing_source_rejected_for_population_policy_and_health_including_labels(self):
        for platform, phrases in (
            ("tiktok", ("Avoid a false diagnosis",)),
            ("douyin_ai", ("全市有3万人在用这款工具", "每月能领2000元", "每小时领一千块钱",
                           "这项产品每年退费上万块", "成功率提高30%")),
            ("douyin_pet", ("猫咪经常咳嗽说明缺钙", "经常舔脚说明有真菌", "得了猫瘟就不用就医",
                            "毛巾变白说明爪缝有盐残留"))):
            for text in phrases:
                with self.subTest(text=text):
                    row = draft(platform)["scenes"][0]
                    row["component"]["items"][0] = text
                    self.assertTrue(exposition.issue(row, platform, "", ()))
                    self.assertTrue(exposition.unsupported_label(text, platform, ()))

    def test_fact_requires_authorized_current_document_and_exact_attested_quote(self):
        url = "https://docs.example.org/notice"
        claim = "每月能领2000元。"
        record = dict(title="补助金额", id=8, topic_version="topic-8-v1", approved_at_cst=datetime.now(timezone.utc).isoformat(),
                      production_authorized=True, status="approved_for_media", evidence_urls=[url], source_verified=True)
        path = self.root / "topic-8.json"
        row = draft()["scenes"][0]
        row["narration"] = claim
        row["component"].update(source=1, basis="fact", quote=claim)
        with patch.dict(os.environ, {"STUDIO_TRUSTED_SOURCE_HOSTS": "docs.example.org",
                                     "STUDIO_APPROVED_TOPICS_DIR": str(self.root)}):
            os.environ["STUDIO_APPROVED_TOPICS_DB"] = str(self.root / "cards.sqlite")
            for quote, approved in ((None, False), ("每月能领200元。", False), (claim, True)):
                if quote:
                    record["verified_excerpts"] = [{"url": url, "quote": quote}]
                path.write_text(json.dumps(record))
                approve(self.root / "cards.sqlite", record)
                references = cinema_script._sources(self.cfg, record["title"], [url], record["topic_version"])
                self.assertEqual(not exposition.issue(row, "douyin_ai", claim, references), approved)
            record["production_authorized"] = False
            path.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "unverified_video_source"):
                cinema_script._sources(self.cfg, record["title"], [url], record["topic_version"])

    def test_pet_environment_has_separate_channel_and_retries_only_once(self):
        account = "douyin_pet"
        topic = ACCOUNT_SEEDS[account][0]
        args = self.cfg, account, topic, get_playbook(account)
        with patch.object(cinema_script, "StudioLLMClient") as planner:
            planner.return_value.complete.side_effect = [reply(draft(account)), audit(*range(5))]
            story = cinema_script.plan(*args, True, {})
        film = director.for_render(story, account, "daily")
        initial = film["scenes"][0]["prompt"]
        proposal = dict(action="look_down", emotion="relaxed whiskers and alert ears",
                        cause="a plain open cloth tunnel near the front paws", illustrates_line=True)
        ok = dict(illustrates_line=True, safe=True, meaningful_action=True)
        with patch("content_platform.studio.llm.StudioLLMClient") as model:
            requests = model.return_value.complete
            requests.side_effect = [reply(proposal), reply({"checks": [dict(ok, illustrates_line=False)]}),
                                    reply(proposal), reply({"checks": [ok]})]
            visual_sync.ground_action(self.cfg, account, film)
            self.assertEqual(requests.call_count, 4)
            revision = json.loads(requests.call_args_list[2].kwargs["user_prompt"])
            self.assertIn("illustrates_line", revision["revise"])
            self.assertEqual(revision["rejected_context"]["cause"], proposal["cause"])
            self.assertNotIn("rejected_context", json.loads(requests.call_args_list[0].kwargs["user_prompt"]))
        self.assertEqual(film["scenes"][0]["prompt"], initial)
        self.assertIn(proposal["cause"], film["scenes"][0]["keyframe_prompt"])
        self.assertEqual(film["scenes"][0]["motion"]["action"], "look_down")
        self.assertEqual(sum(bool(s["i2v"]) for s in film["scenes"]), 1)


class WorkedExampleTests(TestCase):
    def setUp(self):
        self.scene = {"component": dict(kind="steps", items=["检查报销单", "核对金额"]),
                      "narration": "核对两张报销单的金额和合计。", "headline": "别漏算"}
        self.sample = dict(kind="grid", rows=[["车费", "18元"], ["餐费", "12元"], ["合计", "30元"]], focus=2)
        self.story = dict(retention={"archetype": "comparison", "hook": "pain"},
                          scenes=[self.scene, dict(self.scene, narration="再看有没有漏填日期的记录。")])

    def test_distinguish_physical_search_from_unverified_returns(self):
        for phrase in ("翻三个柜子", "翻半天", "翻了两遍"):
            self.assertIsNone(exposition._FACT.search(phrase))
        for phrase in ("翻三倍", "利润翻了两番", "收益提升百分之十"):
            self.assertIsNotNone(exposition._FACT.search(phrase))

    def test_worksheet_slots_do_not_drop_records_or_invent_evidence(self):
        fields = dict(kind="diff", first=["旧通知", "九点开会"],
                      second=["新通知", "十点开会"], third=None, focus=1)
        sample = exposition._worksheet(fields)
        self.assertEqual(sample["rows"], [fields["first"], fields["second"]])
        self.assertEqual(exposition._review_literals(sample), ["旧通知: 九点开会", "新通知: 十点开会"])
        self.assertTrue(exposition.cited_cell("旧通知：九点开会", sample["rows"]))
        for fragment in ("旧通知：九点", "旧通知", "九点开会", "新通知: 九点开会"):
            self.assertFalse(exposition.cited_cell(fragment, sample["rows"]))
        with self.assertRaisesRegex(ValueError, "example_shape"):
            exposition._worksheet(dict(fields, fourth=["对应", "无"]))

    def test_worked_examples_use_all_terms(self):
        exposition._arithmetic([["三行求和", "10＋0＋20＝30"], ["2+4×2", "10"], ["1÷3×3", "1"]])
        for error in ("10＋0＋20＝20", "2+4×2=12", "2/0=0"):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, "wrong_math"):
                exposition._arithmetic([["求和", error]])

    def test_display_dimensions_values_and_arithmetic(self):
        for kind in ("grid", "timeline", "list", "flow", "device"):
            exposition.validate_example(dict(self.sample, kind=kind), "douyin_ai", self.scene)
        diff = dict(kind="diff", rows=[["旧版车费", "18元"], ["新版车费", "30元"], ["差额", "12元"]], focus=2)
        exposition.validate_example(diff, "douyin_ai", dict(self.scene, narration="核对两版车费的差值。"))
        self.assertEqual(exposition._review_literals(diff), ["旧版车费: 18元", "新版车费: 30元", "差额: 12元"])
        for change in (
            dict(focus=True), dict(focus=3), dict(kind="made_up"), dict(extra=True), dict(rows=[["发票", "10"]]),
            dict(rows=[["核对金额", "18元"], ["餐费", "12元"]]),
            dict(rows=[["重复", "2元"], ["重复", "2元"]]),
            dict(rows=[["比较长而且很难看清楚", "12元"], ["剩余", "0元"]]),
            dict(rows=[["空行", "忽略"], ["核验", "金额"]]),
            dict(rows=[["报销", "18+12=40"], ["待核", "10"]]),
            dict(rows=[["项目甲", "1"], ["项目乙", "4"], ["合计", "8"]]),
            dict(rows=[["回款", "领2000元"], ["总计", "2000元"]]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                exposition.validate_example(dict(self.sample, **change), "douyin_ai", self.scene)
        with self.assertRaises(ValueError):
            exposition.validate_example(self.sample, "youtube_shorts", self.scene)
        # A pet checklist may use the same worksheet. Medical content on it is still refused.
        exposition.validate_example(self.sample, "douyin_pet", self.scene)
        with self.assertRaises(ValueError):
            exposition.validate_example(dict(self.sample, rows=[["便血", "先喂消炎药"], ["次日", "再看看"]]),
                                        "douyin_pet", self.scene)

    def test_contrast_requires_named_sources_and_explicit_distinct_values(self):
        rows = [["Task", "Send the draft"], ["Notes deadline", "Not stated"], ["AI deadline", "Added: Friday"]]
        case = dict(self.scene, narration="The original had no deadline. The summary added Friday.")
        panel = dict(kind="contrast", rows=rows, focus=1)
        exposition.validate_example(panel, "youtube_shorts", case)
        self.assertEqual(exposition._review_literals(panel),
                         ["Notes deadline: Not stated", "AI deadline: Added: Friday"])
        for left, right in (("1.5", "15"), ("-5", "5"), ("9:30", "930")):
            values = [rows[0], ["Old value", left], ["New value", right]]
            exposition.validate_example(dict(panel, rows=values), "youtube_shorts", case)
        for bad in (rows[1:], rows[:2] + [["AI deadline", "blank"]],
                    rows[:2] + [["AI deadline", "Not stated"]], rows[:2] + [["Notes deadline", "Friday"]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exposition.validate_example(dict(panel, rows=bad), "youtube_shorts", case)

    def test_contrast_citations_bind_whole_source_and_value(self):
        cases = [
            ("tiktok", "Name checks miss sizes.", [["Both names", "Cloud Tee"], ["Order size", "Medium"],
                                                    ["Draft size", "Missing"]],
             ["Draft size: Missing", "Draft  size ：  Missing", "Order size: Medium"],
             ["Missing", "Cloud Tee", "Draft size", "Order size: Missing", "Draft size: Medium", "Med",
              "MEDIUM", "Medium", "draft  SIZE ：  missing", "Draft size: missing", "order size: Medium",
              "Both names: Cloud Tee"]),
            ("youtube_shorts", "The AI summary adds Friday.", [["Task", "Send the draft"],
             ["Notes deadline", "Not stated"], ["AI deadline", "Added: Friday"]],
             ["Notes deadline: Not stated", "AI deadline：Added: Friday"],
             ["Not stated", "AI deadline: Not stated", "Friday", "Notes deadline: Friday", "Added: Friday",
              "AI deadline: Friday", "Task: Send the draft"]),
            ("shipinhao", "原记录未注明，摘要多出了周五。", [["对照事项", "提交初稿"], ["原记录截止日", "未注明"],
                                                      ["摘要截止日", "新增周五"]],
             ["原记录截止日: 未注明", "原记录截止日：未注明", "摘要截止日: 新增周五"],
             ["未注明", "新增周五", "摘要截止日: 未注明", "原记录截止日：新增周五"]),
            ("shipinhao", "原记录有日期，新版缺失。", [["对照事项", "提交初稿"], ["原版日期", "周五"], ["新版日期", "缺失"]],
             ["新版日期：缺失", "原版日期：周五"], ["缺失", "周五", "原版日期：缺失", "新版日期：周五"]),
            ("shipinhao", "一楼改到二楼。", [["对照项目", "晨会楼层"], ["旧通知地点", "一楼"], ["新通知地点", "二楼"]],
             ["旧通知地点: 一楼", "新通知地点: 二楼"],
             ["一楼", "二楼", "旧通知地点: 二楼", "楼", "晨会楼层", "二楼改一楼"]),
        ]
        for account, speech, rows, good, bad in cases:
            story = dict(self.story, scenes=[dict(self.scene, narration=speech)])
            fixed = [dict(kind="contrast", rows=rows, focus=2)]
            with patch.object(exposition, "StudioLLMClient") as model:
                calls = model.return_value.complete
                for sample in good + bad:
                    calls.return_value = audit(0, samples=[sample])
                    with self.subTest(account=account, sample=sample):
                        if sample in good:
                            self.assertEqual(exposition.examples(None, account, story, proposed_rows=fixed), fixed)
                        else:
                            with self.assertRaisesRegex(ValueError, "missing_example"):
                                exposition.examples(None, account, story, proposed_rows=fixed)
                self.assertEqual(calls.call_count, len(good + bad))
                payload = json.loads(calls.call_args.kwargs["user_prompt"])
                literals = payload["exhibits"][0]["literals"]
                self.assertEqual(literals, [": ".join(row) for row in rows[1:]])
                self.assertFalse(set(literals).intersection(bad))
                calls.return_value = audit(0, issues={0: "wrong_meaning"}, samples=[good[0]])
                with self.assertRaisesRegex(ValueError, "wrong_meaning"):
                    exposition.examples(None, account, story, proposed_rows=fixed)

    def test_contrast_cannot_cite_two_statuses_or_placeholders(self):
        for before, after in (("Missing", "Not stated"), ("未注明", "缺失"), ("Present", "Missing"),
                              ("N/A", "Missing"), ("Medium", "N/A"), ("待填", "二楼"),
                              ("Not provided", "Unknown"), ("1.5", "1.5"), ("A: Friday", "B: Friday"),
                              ("缺失", "未提供"), ("N/A", "None"), ("A: N/A", "Friday")):
            panel = dict(kind="contrast", rows=[["Item", "Brief"], ["Old field", before], ["New field", after]], focus=2)
            case = dict(self.scene, narration="Check the change.")
            account = "tiktok" if before.isascii() else "shipinhao"
            with self.subTest(before=before, after=after), self.assertRaisesRegex(ValueError, "wrong_meaning"):
                exposition.validate_example(panel, account, case)

    def test_fixed_editorial_table_still_needs_independent_review_once(self):
        scene = dict(self.scene, narration="对照两份晨会通知，确认一楼改到二楼。")
        story = dict(self.story, scenes=[scene])
        fixed = [dict(kind="contrast", focus=2, rows=[["对照项目", "晨会楼层"], ["旧通知地点", "一楼"],
                                                    ["新通知地点", "二楼"]])]
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [audit(0, samples=["新通知地点: 二楼"]), audit(0, issues={0: "wrong_meaning"}, samples=[""])]
            self.assertEqual(exposition.examples(None, "shipinhao", story, proposed_rows=fixed), fixed)
            with self.assertRaisesRegex(ValueError, "wrong_meaning"):
                exposition.examples(None, "shipinhao", story, proposed_rows=fixed)
            self.assertEqual(calls.call_count, 2)
            for call in calls.call_args_list:
                self.assertIn("Independent worked-example audit", call.kwargs["system_prompt"])

    def test_examples_correct_only_rejected_scene_once_and_fail_closed(self):
        fixed = dict(kind="timeline", rows=[["车费", "周三"], ["餐费", "未填"]], focus=1)
        first = reply({"examples": [self.sample, fixed]})
        second = reply({"examples": [fixed]})
        correction = audit(0, 1, issues={1: "wrong_meaning"}, samples=["合计: 30元", ""])
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [first, correction, second, audit(1, samples=["", "车费: 周三"])]
            self.assertEqual(exposition.examples(None, "douyin_ai", self.story), [self.sample, fixed])
            payload = json.loads(calls.call_args_list[2].kwargs["user_prompt"])
            self.assertEqual(payload["requested_indices"], [1])
            self.assertEqual(payload["approved"], sorted(v for _, v in self.sample["rows"]))
            for attempt in (1, 3):
                review = json.loads(calls.call_args_list[attempt].kwargs["user_prompt"])
                self.assertEqual(review["case_lines"], [s["narration"] for s in self.story["scenes"]])
            self.assertEqual([r["index"] for r in review["exhibits"]], [1])
            self.assertEqual(review["context_rows"], [self.sample["rows"]])
            for panel, bare_value in ((self.sample, "30元"), (fixed, "周三")):
                self.assertEqual(exposition._review_literals(panel), [": ".join(row) for row in panel["rows"]])
                self.assertFalse(exposition.cited_cell(bare_value, panel["rows"]))
            calls.reset_mock()
            calls.side_effect = [first, correction, second, audit(1, issues={1: "fake_interface"})]
            with self.assertRaisesRegex(ValueError, "example_rejected:1:fake_interface"):
                exposition.examples(None, "douyin_ai", self.story)
            self.assertEqual(calls.call_count, 4)
            calls.side_effect = [first, audit(0, 0), audit(0, 0)]
            with self.assertRaisesRegex(ValueError, "invalid_example_review"):
                exposition.examples(None, "douyin_ai", self.story)

    def test_review_excludes_rejected_input_and_never_accepts_phantom_examples(self):
        fixed = dict(kind="timeline", rows=[["车费", "周三"], ["餐费", "未填"]], focus=1)
        self.scene.update(component=dict(kind="compare", items=["空行未标红", "空行标红后"]),
                          narration="空行未标红，表格合计可能漏算。")
        labels = dict(kind="diff", rows=[["空行未标红", "合计少算"], ["空行标红后", "合计对齐"]], focus=0)
        short = reply({"examples": [labels, fixed]})
        proper = reply({"examples": [self.sample]})
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [short, audit(1, samples=["", "车费: 周三"]), proper, audit(0, samples=["合计: 30元"])]
            self.assertEqual(exposition.examples(None, "douyin_ai", self.story), [self.sample, fixed])
            work = [json.loads(call.kwargs["user_prompt"]) for call in calls.call_args_list]
            self.assertTrue(work[0]["script"][0]["needs_figures"])
            self.assertEqual([w["index"] for w in work[1]["exhibits"]], [1])
            self.assertEqual(work[2]["corrections"][0]["reason"], "repeated_label")
            self.assertEqual(work[2]["corrections"][0]["conflicts"], [
                dict(source="cell_label", row=i, column=0, forbidden_index=i + 1) for i in range(2)])
            self.assertIn("空行未标红", work[2]["corrections"][0]["forbidden_cells"])
            self.assertIn("Keep the exact search phrase", work[2]["corrections"][0]["fix"])
            self.assertEqual(work[0]["script"][0]["quoted_labels"], ["空行未标红"])
            self.assertEqual([w["index"] for w in work[3]["exhibits"]], [0])
            phantom = audit(0, 1, samples=["合计: 30元", "车费: 周三"])
            calls.side_effect = [short, phantom, phantom]
            with self.assertRaisesRegex(ValueError, "invalid_example_review"):
                exposition.examples(None, "douyin_ai", self.story)
            one = dict(self.story, scenes=[self.scene])
            calls.side_effect = [proper, audit(0), proper, audit(0, samples=["未出现"])]
            with self.assertRaisesRegex(ValueError, "example_rejected:0:missing_example"):
                exposition.examples(None, "douyin_ai", one)

    def test_lost_units_false_numbers_and_overlong_english_cells(self):
        tags = dict(kind="flow", rows=[["AI合计", "手动合计"], ["差值", "漏算行"]], focus=1)
        with self.assertRaisesRegex(ValueError, "missing_example"):
            exposition.validate_example(tags, "douyin_ai", dict(self.scene, narration="两次合计有差值。"))
        for row, reason in ((["Charge case first", "Wait"], "example_cells"),
                            (["Cold air", "Battery 41%"], "unverified_fact")):
            candidate = dict(kind="device", rows=[row, ["Indoors", "Screen lit"]], focus=0)
            with self.assertRaisesRegex(ValueError, reason):
                exposition.validate_example(candidate, "tiktok", dict(self.scene, narration="Check the phone."))

    def test_rechecking_transcript_not_mistaken_for_unverified_multiplier(self):
        line = "日期对不上，就按那天前后再翻一遍。"
        self.assertFalse(exposition.unsupported_label(line, "shipinhao", []))
        for claim in ("销量翻了一番", "收入翻三倍", "合计翻倍", "节省近30元"):
            self.assertTrue(exposition.unsupported_label(claim, "shipinhao", []))

    def test_count_mismatch_discards_partial_response_and_uses_only_remaining_attempt(self):
        fixed = dict(kind="timeline", rows=[["车费", "周三"], ["餐费", "未填"]], focus=1)
        partial = reply(dict(examples=[dict(unknown="discarded")]))
        full = reply(dict(examples=[self.sample, fixed]))
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [partial, full, audit(0, 1, samples=["合计: 30元", "车费: 周三"])]
            self.assertEqual(exposition.examples(None, "douyin_ai", self.story), [self.sample, fixed])
            payload = json.loads(calls.call_args_list[1].kwargs["user_prompt"])
            self.assertEqual(payload["count_error"]["actual"], 1)
            self.assertEqual(payload["expected_count"], 2)
            self.assertEqual(payload["requested_indices"], [0, 1])
            self.assertNotIn("discarded", str(payload))
            calls.reset_mock()
            calls.side_effect = [partial, reply(dict(examples=None))]
            with self.assertRaisesRegex(ValueError, "example_count:expected=2:actual=not_list"):
                exposition.examples(None, "douyin_ai", self.story)
            self.assertEqual(calls.call_count, 2)

    def test_duplicate_panels_repair_by_scene_then_require_independent_approval(self):
        repeated = reply(dict(examples=[self.sample, self.sample]))
        fixed = dict(kind="timeline", rows=[["车费", "周三"], ["餐费", "未填"]], focus=1)
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [repeated, audit(0, samples=["合计: 30元"]), reply(dict(examples=[fixed])),
                                 audit(1, issues={1: "repeated_label"})]
            with self.assertRaisesRegex(ValueError, "^example_rejected:1:repeated_label;source:1=review$"):
                exposition.examples(None, "douyin_ai", self.story)
            payload = json.loads(calls.call_args_list[2].kwargs["user_prompt"])
            self.assertEqual(payload["case_lines"], [s["narration"] for s in self.story["scenes"]])
            self.assertEqual(payload["approved_values"], [dict(scene=0, values=["18元", "12元", "30元"])])
            repair = payload["corrections"][0]
            self.assertEqual(repair["conflicts"], [dict(source="same_panel", scene=0, offset=-1)])
            self.assertIsNone(repair["rejected"])
            self.assertEqual(calls.call_count, 4)

    def test_repaired_example_cannot_replay_approved_first_panel(self):
        bad = dict(kind="grid", rows=[["第3行", "空行"], ["合计", "少算"]], focus=0)
        initial = reply(dict(examples=[self.sample, bad]))
        verdict = audit(0, 1, issues={1: "wrong_math"}, samples=["合计: 30元", ""])
        with patch.object(exposition, "StudioLLMClient") as model:
            calls = model.return_value.complete
            calls.side_effect = [initial, verdict, reply(dict(examples=[self.sample]))]
            with self.assertRaisesRegex(ValueError, "example_rejected:1:repeated_label;source:1=same_panel"):
                exposition.examples(None, "douyin_ai", self.story)
            correction = json.loads(calls.call_args.kwargs["user_prompt"])["corrections"][0]
            self.assertEqual(correction["reason"], "wrong_math")
            self.assertEqual(correction["rejected"], bad)
            self.assertEqual(calls.call_count, 3)

    def test_repair_local_shape_and_missing_digits_with_actual_failed_rows_not_other_tables(self):
        for code, original, narration, fixed, literal, hint in (
            ("example_shape", [["原样三行", "餐费20元"], ["空行", "保留不删"], ["逐笔列出", "餐费20元"],
                               ["车费30元", "合计50元"]], "逐笔列出总额。",
             [["餐费", "20元"], ["车费", "30元"], ["合计", "50元"]], "合计: 50元", "4 rows"),
            ("missing_example", [["原话", "周三前交"], ["只记", "报销"], ["核对", "截止时间"]],
             "只记报销，找不到周三前交的原话。", [["检索1", "报销"], ["检索2", "周三前交"]], "检索2: 周三前交", "Arabic digit")
        ):
            trial = dict(self.story, scenes=[self.scene, dict(self.scene, narration=narration)])
            bad = dict(kind="grid", rows=original, focus=0)
            repaired = dict(kind="grid", rows=fixed, focus=1)
            with self.subTest(code=code), patch.object(exposition, "StudioLLMClient") as model:
                calls = model.return_value.complete
                calls.side_effect = [reply(dict(examples=[self.sample, bad])), audit(0, samples=["车费: 18元"]),
                                     reply(dict(examples=[repaired])), audit(1, samples=["", literal])]
                result = exposition.examples(None, "douyin_ai", trial)
                self.assertEqual(result, [self.sample, repaired])
                correction = json.loads(calls.call_args_list[2].kwargs["user_prompt"])
                self.assertEqual(correction["requested_indices"], [1])
                self.assertEqual(correction["corrections"][0]["rejected"]["rows"], original)
                self.assertEqual(correction["corrections"][0]["reason"], code)
                self.assertIn(hint, correction["corrections"][0]["fix"])
                self.assertTrue(all(isinstance(v, str) for v in correction["approved"]))
                self.assertEqual(calls.call_count, 4)

    def test_exact_value_after_record_prefix_and_safe_local_feedback(self):
        rows = [["备注", "1：带充电盒"], ["记录", "1:30"], ["价格", "1：5元"]]
        for good in ("备注: 1：带充电盒", "记录: 1:30", "价格：1：5元"):
            self.assertTrue(exposition.cited_cell(good, rows))
        for bad in ("带充电盒", "备注: 带充电盒", "30", "分", "5元", "记录: 30", "价格: 5元"):
            self.assertFalse(exposition.cited_cell(bad, rows))
        rows = [["Note A", "A: rain boots"], ["Price", "B: $1.50"]]
        for good in ("Note A: A: rain boots", "Price: B: $1.50"):
            self.assertTrue(exposition.cited_cell(good, rows))
        for bad in ("rain", "boots", "1.50", "$1.5", "A: $1.50", "rain boots", "A: rain boots", "$1.50",
                    "Note A: rain boots", "Price: $1.50", "Price: B: $1.5", "Price: B: 1.50"):
            self.assertFalse(exposition.cited_cell(bad, rows))
        guard = exposition.EnterprisePIIGate()
        for cell in ("统计得出", "我上周帮朋友检查", "https://example.org", "x" * 33):
            with self.subTest(cell=cell):
                self.assertIsNone(exposition._repair_data({"rows": [["测试", cell]]}, "douyin_ai", guard))

    def test_examples_cannot_trigger_for_narrative(self):
        with patch.object(exposition, "StudioLLMClient") as model:
            with self.assertRaisesRegex(ValueError, "demonstration_required"):
                exposition.examples(None, "douyin_pet", self.story)
            model.assert_not_called()

    def test_visual_diagnostics_never_override_veto_or_leak_review_text(self):
        from content_platform.studio import visual_sync as sync
        passing = dict.fromkeys(sync.REQUIRED, True)
        passing.update(score=.93, diagnostic="text returned by the reviewer")
        self.assertTrue(sync.approved(passing))
        self.assertEqual(sync._diagnostic(passing), "")
        for field in sync.REQUIRED:
            bad = dict(passing, **{field: False})
            self.assertFalse(sync.approved(bad))
            self.assertEqual(sync._diagnostic(bad), "other")
        bad = dict(passing, diagnostic="direction", score=.71)
        self.assertFalse(sync.approved(bad))
        self.assertEqual(sync._diagnostic(bad), "direction")

    def test_exact_spoken_cue_without_paraphrase_or_whitespace_damage(self):
        from content_platform.studio.cinema_script import _read_inline_cues
        rows = [dict(narration=text) for text in (
            "只换[[格式]]，内容不动。", "Check [[the name]] first.", "[[room]] [[size]]",
            "Open [[box", "Check this.", "把[[原话]]抄过来。")]
        rows[-1]["anchor"] = "近义词"
        _read_inline_cues({"scenes": rows})
        self.assertEqual(rows[0], dict(narration="只换格式，内容不动。", anchor="格式"))
        self.assertEqual(rows[1], dict(narration="Check the name first.", anchor="the name"))
        self.assertEqual(rows[4], dict(narration="Check this."))
        for i in (2, 3, 5):
            self.assertFalse(rows[i]["narration"])
            self.assertNotIn("anchor", rows[i])

    def test_weekday_evidence_needs_both_roles_and_does_not_replace_math(self):
        scene = dict(self.scene, narration="改期没同步会漏算。旧版结果写周三出发，新版结果要改成周四出发。")
        example = dict(kind="diff", rows=[["旧版结果", "周三出发"], ["新版结果", "周四出发"]], focus=1)
        exposition.validate_example(example, "bilibili", scene)
        swapped = dict(example, rows=[["旧版1", "周四出发"], ["新版2", "周三出发"]])
        with self.assertRaisesRegex(ValueError, "wrong_meaning"):
            exposition.validate_example(swapped, "bilibili", scene)
        for claim in ("车费金额", "漏算两次", "少算5元", "报销总额"):
            with self.assertRaisesRegex(ValueError, "missing_example"):
                exposition.validate_example(example, "bilibili", dict(scene, narration=scene["narration"] + claim))

    def test_pair_alias_does_not_change_or_truncate_values(self):
        for role, shape in (("compare", "diff"), ("branch", "flow"), ("io", "flow")):
            raw = dict(kind=role, first=["Travel", "Transcript: Monday"],
                       second=["Lunch", "Tuesday"], third=None, focus=0)
            demo = exposition._worksheet(raw)
            self.assertEqual(demo["kind"], shape)
            self.assertEqual(demo["rows"][0], raw["first"])
            with self.assertRaisesRegex(ValueError, "example_cells"):
                exposition.validate_example(demo, "youtube_shorts", self.scene)

    def test_same_weekday_alias_and_negated_date_do_not_prove_a_change(self):
        scene = dict(self.scene, narration="改期会漏算。旧版周日出发，新版改成周天出发。")
        demo = dict(kind="diff", rows=[["旧版", "周日出发"], ["新版", "周天出发"]], focus=1)
        with self.assertRaises(ValueError):
            exposition.validate_example(demo, "bilibili", scene)
        scene["narration"] = "改期会漏算。旧版周日出发，新版改成周四出发。"
        demo["rows"] = [["旧版", "周天出发"], ["新版", "不是周四"]]
        with self.assertRaisesRegex(ValueError, "wrong_meaning"):
            exposition.validate_example(demo, "bilibili", scene)
        demo["rows"][1][1] = "周四出发"
        exposition.validate_example(demo, "bilibili", scene)
