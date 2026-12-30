"""No network, production database, TTS, video rendering or external delivery."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import cinema_script, delivery, director, retention
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


class RetentionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = SimpleNamespace(db_path=Path(tmp.name) / "work.sqlite", require_wan_motion=True)

    def test_rotation_and_weighted_hooks_use_only_matching_verified_work(self):
        config = self.config
        platform = "douyin_ai"
        topic = "核对报告"
        self.assertEqual(len(retention.ARCHETYPES), 6)
        self.assertGreaterEqual(len(retention.HOOKS), 8)
        first = retention.choose(config, platform, topic)
        self.assertEqual(first, retention.choose(config, platform, topic))
        self.assertFalse(config.db_path.exists())
        ledger = StudioLedger(config.db_path)
        now = datetime.now(timezone.utc)
        for job, status, age in (("a", "verified", 2), ("b", "pending", 1), ("c", "verified", 15)):
            delivery.remember(ledger, dict(job_id=job, title=topic, platform=platform,
                              archive_status=status, qc={"retention": first},
                              created_at=(now - timedelta(days=age)).isoformat()))
        ledger.record_metrics(platform=platform, job_id="b", views=400)
        ledger.record_metrics(platform=platform, job_id="c", views=99000, source="mock")
        ledger.record_metrics(platform=platform, job_id="a", likes=16)
        self.assertEqual(retention.report(config)[platform]["measured_works"], 0)
        ledger.record_metrics(platform=platform, job_id="a", views=8000)
        info = retention.report(config)
        self.assertEqual(len(info), 11)
        self.assertEqual(info[platform]["measured_works"], 1)
        self.assertEqual(info[platform]["recent_archetypes"], [first["archetype"]])
        self.assertGreater(info[platform]["hook_weights"][first["hook"]], 1)
        self.assertEqual(info["tiktok"]["recent_archetypes"], [])
        self.assertEqual(info["tiktok"]["measured_works"], 0)
        self.assertNotEqual(retention.choose(config, platform, topic)["archetype"], first["archetype"])
        with self.assertRaisesRegex(ValueError, "invalid_creative_choice"):
            retention.validate_choice(config, platform, first)

    def test_retention_ratios_boost_hook_weights_beyond_views(self):
        config = self.config
        platform = "douyin_ai"
        ledger = StudioLedger(config.db_path)
        now = datetime.now(timezone.utc)
        hooks = list(retention.HOOKS)
        h_views, h_ret = hooks[0], hooks[1]
        for job, hook in (("j1", h_views), ("j2", h_ret)):
            delivery.remember(ledger, dict(job_id=job, title="t", platform=platform,
                              archive_status="verified",
                              qc={"retention": {"archetype": "walkthrough", "hook": hook}},
                              created_at=(now - timedelta(days=1)).isoformat()))
        ledger.record_metrics(platform=platform, job_id="j1", views=1000)
        ledger.record_metrics(platform=platform, job_id="j2", views=1000,
                              saves=120, completion_rate=0.65)
        weights = retention.report(config)[platform]["hook_weights"]
        self.assertGreater(weights[h_ret], weights[h_views])
        self.assertGreater(weights[h_views], 1.0)

    def test_reject_pasted_screen_label_and_legacy_fragment_without_natural_boundary(self):
        for cue, rest in (("AI 可能编造", "把推荐语拆成关键词"), ("先查证再用", "查不到原文就换来源"),
                          ("让 AI 给线索", "请它列出作者、年份和出处")):
            with self.subTest(label=cue):
                legacy = dict(headline="对比结果", narration=["原文呢？", cue, rest])
                new = dict(headline=cue, narration=f"原文呢？{cue}{rest}", anchor="原文")
                for row in (legacy, new):
                    faults = list(retention.issues([cinema_script._spoken_text(row)], [row]))
                    self.assertIn((0, "pasted_label"), faults)
                row = dict(new, narration=f"原文呢？{cue}。{rest}。")
                self.assertFalse(list(retention.issues([row["narration"]], [row])))

    def test_headline_followed_by_destination_step_requires_boundary(self):
        platform = "douyin_ai"
        spec = get_playbook(platform)
        story = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], spec, False, {})
        row = story["scenes"][1]
        row.update(headline="AI 可能编造", anchor="发布机构",
                   narration="AI 可能编造去官网核对原文。没证据就删掉，保留原始文件名、日期和发布机构。")
        budget = cinema_script._speech_budget(story, False, cinema_script._speech_target(spec, False, True))
        errors, _ = cinema_script._inspect(story, platform, False, True, True, budget)
        self.assertEqual([(e.field, e.reason) for e in errors], [("scenes[1].narration", "pasted_label")])
        row["narration"] = row["narration"].replace("编造去", "编造。去")
        self.assertFalse(cinema_script._inspect(story, platform, False, True, True, budget)[0])
        for title, text, anchor in (("报告原文", "报告原文在哪里？", "在哪里"),
                                    ("报告原文", "报告原文去哪里核对？", "报告原文"),
                                    ("查来源", "请带着文件名去官网核对原文。", "文件名"),
                                    ("看出处", "下一步去官网核对原文。", "下一步"),
                                    ("AI 可能编造", "AI 可能编造报告里的数据。", "报告")):
            self.assertFalse(retention._pasted_label(text, title, anchor))
        self.assertTrue(retention._pasted_label("找到原文了吗？ AI 可能编造回到官网查证。",
                                                "AI 可能编造", "原文"))

    def test_retention_rejects_empty_teasers_generic_closings_and_repetition(self):
        long = "打开发布机构的官网，下载原件以后逐页核实原句。"
        lines = ["你知道吗？", long, long, "本期视频将介绍检查步骤。", "谢谢观看！"]
        issues = list(retention.issues(lines, [{}] * len(lines)))
        self.assertEqual(issues, [(0, "empty_hook"), (2, "repeated_sentence"),
                                  (3, "empty_filler"), (4, "empty_filler")])
        self.assertEqual(list(retention.issues(["Did you know?", "Thanks for watching!"], [{}, {}])),
                         [(0, "empty_hook"), (1, "empty_filler")])
        self.assertIn((0, "pasted_label"), list(retention.issues(
            ["Check the sourceClick the link."], [dict(headline="Check the source")])))

    def test_shortfall_adds_a_sentence_without_touching_approved_speech_or_anchor(self):
        original = {"scenes": [dict(narration="找到原文了吗？先把作者和年份逐项对照。", anchor="年份"),
                               dict(narration="在原文哪里？", anchor="原文")]}
        errors = [director.StoryboardError("narration_length", "scenes[0].narration", "pace_the_story")]
        extra = "把原句所在的页码写进备注。"
        reply = {"scenes": [dict(supplemental_sentence=extra, narration="覆盖原文。", anchor="覆盖")]}
        repaired = cinema_script._merge_corrections(original, reply, errors, {0: 12})
        self.assertEqual(repaired["scenes"][0]["narration"], original["scenes"][0]["narration"] + extra)
        self.assertEqual(repaired["scenes"][0]["anchor"], "年份")
        self.assertEqual(repaired["scenes"][1], original["scenes"][1])

    def test_new_spoken_schema_preserves_literal_anchor_through_repair_and_revalidation(self):
        platform = "douyin_ai"
        spec = get_playbook(platform)
        original = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], spec, False, {})
        broken = deepcopy(original)
        broken["scenes"][1].update(narration="AI 可能编造把推荐语拆成关键词，检查内容和逐字来源。", anchor="AI 可能编造")
        with patch.object(cinema_script, "StudioLLMClient") as client:
            complete = client.return_value.complete
            complete.side_effect = [LLMResponse(json.dumps(data), "fixture", "local") for data in (broken, original)]
            story = cinema_script.plan(self.config, platform, "核对报告", spec, True, {})
        self.assertEqual(complete.call_count, 2)
        first, repair = complete.call_args_list
        self.assertIn("single punctuated string", first.kwargs["system_prompt"])
        payload = json.loads(repair.kwargs["user_prompt"])
        self.assertEqual(payload["reply_shape"]["scenes"][1], {"narration": "", "anchor": ""})
        self.assertIn("pasted_label", story["storyboard_issues"][0]["error"])
        for compiled, expected in zip(story["scenes"], original["scenes"], strict=True):
            self.assertEqual(compiled["narration"], expected["narration"])
            self.assertEqual(compiled["headline"], expected["headline"])
            self.assertIn(compiled["anchor"], compiled["narration"])
        with patch.object(retention, "choose", side_effect=AssertionError("rerolled hook")):
            retained = cinema_script.revalidate(self.config, platform, "核对报告", spec, story)
        self.assertEqual(retained["retention"], story["retention"])
        legacy = deepcopy(story)
        legacy.pop("retention")
        legacy["director_digest"] = director._digest(legacy, platform)
        upgraded = cinema_script.revalidate(self.config, platform, "核对报告", spec, legacy)
        self.assertEqual(upgraded, retained)
        story["retention"]["hook"] = "invalid"
        with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
            cinema_script.revalidate(self.config, platform, "核对报告", spec, story)
