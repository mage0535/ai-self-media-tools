"""Offline faults 27–28. Use preserved failure shapes, never private draft bodies."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import articles, checkpoints, cinema_script, control, director, gates, progress
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from tests.studio.test_articles_v4 import _article, _spec


def _reply(data):
    return LLMResponse(json.dumps(data), "fixture", "fixture", 2, 3, 5)


def _plan():
    platform = "youtube_shorts"
    story = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})
    # Preserve the original legacy gesture in this compatibility fixture.
    story["scenes"][0]["narration"] = "Forgotten the cable? Slide the cable pouch and check inside it before you zip up your bag."
    motions = [
        ("cable_pouch", "slide", "the desk", "the far side of the desk"),
        ("towel", "lift", "the headphones", "the high shelf"),
        ("charger", "turn", "the left side", "the right side"),
        ("zipper", "pull", "the far corner on the table", "the near corner on the table"),
        ("cables", "slide", "the floor", "the travel pouch"),
    ]
    for scene, (prop, action, start, end) in zip(story["scenes"], motions, strict=True):
        scene["prompt"] = "  The traveler’s " + prop.replace("_", " ") + " on " + start + "  "
        scene["motion"] = dict(prop_id=prop, action=action, start_state=start, end_state=end)
        scene["narration"] = list(scene["narration"].partition(scene.pop("anchor")))
        del scene["action"]
    return story


class Content505Tests(TestCase):
    cfg = SimpleNamespace(workspace_dir=Path("no-such-workspace"), pii_blocklist_file=None, require_wan_motion=True)
    platform, topic = "youtube_shorts", "Travel packing from a photo"

    def test_27_exact_missing_opening_position_and_local_repair(self):
        # Anonymized equivalent. The first question mark was character 34, editorial count 22.
        lead = "检查 PDF 文档、Excel 附件，页与页之间列出的数据全都对吗？"
        self.assertEqual((len(gates.opening_text(lead)), gates.body_chars(lead)), (34, 22))
        self.assertFalse(gates.PlainLanguageGate.has_hook(lead))
        body = _article("母稿").split("\n\n", 2)[2]
        data = dict(title="长文档订单复核", opening_hook=lead, body=body)
        request = Mock(side_effect=[json.dumps(data), json.dumps({"opening_hook": lead}),
                                    json.dumps({"opening_hook": "订单数字全对吗？", "body": "丢弃修改"})])
        _, text, report = articles._rewrite(request, self.cfg, "master", "demo", "订单复核", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(gates._without_disclosure(text), "订单数字全对吗？\n\n" + body.rstrip())
        self.assertEqual(request.call_count, 3)
        self.assertTrue(all(call.kwargs["structured"] for call in request.call_args_list))

    def test_claims_are_not_testimony_and_unchanged_lead_fails(self):
        for claim in ("我上周帮朋友查了文件。", "亲测 3 分钟就能搞定。", "我亲自试过了。"):
            report = gates.run_all_gates("订单数字全对吗？" + claim + _article("母稿"), platform="wechat")
            self.assertFalse(report.gates["authenticity"]["passed"])
        self.assertFalse(gates.unsupported_testimony("我建议，我们可以先对照清单。"))
        initial = _article("母稿").replace("订了两次，怎么找出多出来的那一笔？", "我上周帮朋友核对了订单。")
        request = Mock(side_effect=[initial, '{"opening_hook":"你知道吗？"}', '{"opening_hook":"你知道吗？"}'])
        _, text, report = articles._rewrite(request, self.cfg, "master", "demo", "订单", "", [])
        self.assertFalse(text)
        self.assertFalse(report["passed"])
        self.assertEqual(request.call_count, 3)

    def test_xhs_repairs_only_the_lead_and_rechecks_every_card(self):
        data = _spec()
        data["body"] = "以下为本次演示记录。" + "请依次查看表格中的各个项目。" * 3 + data["body"]
        original = data["body"].split("。", 1)[1]
        request = Mock(side_effect=[json.dumps(data), json.dumps(dict(opening_hook="小票重复了吗？",
                                                                      body="丢弃正文", cards=[]))])
        _, fixed, report = articles._xhs(request, self.cfg, "demo", "订单", "")
        self.assertTrue(report["passed"])
        self.assertEqual(gates._without_disclosure(fixed["body"]), "小票重复了吗？" + original)
        self.assertEqual(fixed["cards"], data["cards"])

    def test_checkpoint_full_review_without_new_copy_or_remote_calls(self):
        with TemporaryDirectory() as folder, patch.object(checkpoints, "save") as save:
            client = Mock()
            client.complete.side_effect = [LLMResponse(_article("母稿"), "fixture", "test"), _reply(_spec())]

            def prepare():
                return articles.produce_articles(
                    self.cfg, Mock(), Path(folder), _defer=True, topic="检查重复订单", pillar="demo",
                    summary="", platforms=["xiaohongshu"], note_text="", calendar=True,
                    evidence_urls=[], kmm_note_ref="", include_admin_template=False,
                    voice=SimpleNamespace(raw_guide=""), date_str="2026-01-01", slug="test", client=client)

            initial = prepare()
            self.assertTrue(initial.ready)
            initial.close()
            payload = json.loads(json.dumps(save.call_args.args[0]))
            with patch.object(checkpoints, "restore", return_value=payload):
                restored = prepare()
                self.assertTrue(restored.ready)
                restored.close()
                payload["approved"]["xiaohongshu"]["body"] = "亲测三分钟"
                with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                    prepare()
                payload["master"] = None
                with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                    prepare()
            self.assertEqual(client.complete.call_count, 2)

    def _produce(self, *replies):
        with patch.object(cinema_script, "StudioLLMClient") as client:
            llm = client.return_value.complete
            llm.side_effect = [_reply(r) for r in replies]
            story = cinema_script.plan(self.cfg, self.platform, self.topic, get_playbook(self.platform), True, {})
            self.assertEqual(llm.call_count, len(replies))
            return story, llm

    def test_28_packing_faults_together_freeze_other_fields_and_recheck_them(self):
        # Only the scene/field/error trace survived. These are explicit, synthetic visual phrases.
        broken = _plan()
        broken["scenes"][0]["prompt"] = "The traveler's cable pouch on the desk with a watermark"
        broken["scenes"][1]["motion"].update(action="secretvalue", prop_id="unrelated_prop")
        expected = deepcopy(broken)
        fixed = _plan()
        fixed["scenes"][1]["headline"] = "Attempted override"
        fixed["scenes"][3]["motion"]["action"] = "shift"
        with patch.object(progress, "emit") as emit:
            story, llm = self._produce(broken, fixed)
        issues = story["storyboard_issues"]
        self.assertEqual({i["field"] for i in issues}, {
            "scenes[0].prompt", "scenes[1].motion.action", "scenes[1].motion.prop_id"})
        self.assertTrue(all("locator" in issue and issue["attempt"] == 1 for issue in issues))
        self.assertNotIn("secretvalue", json.dumps(issues) + str(emit.call_args_list) + str(llm.call_args))
        self.assertEqual(story["scenes"][1]["headline"], expected["scenes"][1]["headline"])
        self.assertEqual(story["scenes"][3]["motion"], expected["scenes"][3]["motion"])
        self.assertIn("slides the cable pouch", story["scenes"][0]["action"])
        self.assertTrue(story["scenes"][0]["prompt"].startswith("The traveler's"))
        self.assertEqual(sum(s["i2v"] for s in story["scenes"]), 2)
        director.validate(story, self.platform)

    def test_shared_adjective_cannot_change_prop_and_hidden_actions_stay_blocked(self):
        scene = dict(prompt="A bright chair on the floor", action="She hoists a bright suitcase",
                     anchor="lift", narration="Please lift the case.")
        with self.assertRaisesRegex(ValueError, "motion_not_grounded"):
            director._direction(scene, "hook", director.bible_for(self.platform, ""), 0)
        motion = dict(prop_id="chair", action="lift", start_state="the floor", end_state="waist height")
        for patch_ in (dict(prop_id="bright"), dict(prop_id="suitcase"), dict(action="two gestures"),
                       dict(end_state="floor"), dict(end_state="waist height and turns"),
                       dict(start_state="table"), dict(end_state="readable titles")):
            with self.subTest(patch=patch_):
                _, action, errors = director.compile_motion(dict(motion, **patch_), scene["prompt"], self.platform, 0)
                self.assertIsNone(action)
                self.assertTrue(errors)
        plan = _plan()
        plan["scenes"][0]["motion"]["action"] = "lift and shake"
        with self.assertRaises(director.StoryboardError) as ctx:
            self._produce(plan, plan)
        self.assertEqual([i["attempt"] for i in ctx.exception.storyboard_issues], [1, 2])

    def test_checkpoint_recompiles_motion_and_discards_old_timing(self):
        spec = get_playbook(self.platform)
        story, _ = self._produce(_plan())
        initial = deepcopy(story)
        story["scenes"][1].update(start_s=21, duration_s=4)
        self.assertEqual(cinema_script.revalidate(self.cfg, self.platform, self.topic, spec, story), initial)
        story["scenes"][1]["motion"]["action"] = "turn"
        story["director_digest"] = director._digest(story, self.platform)
        with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
            cinema_script.revalidate(self.cfg, self.platform, self.topic, spec, story)

    def test_missing_anchor_in_broken_narration_repairs_the_whole_spoken_field(self):
        invalid = _plan()
        invalid["scenes"][0]["narration"] = "An incomplete spoken idea."
        corrected, _ = self._produce(invalid, _plan())
        self.assertEqual(corrected["storyboard_issues"][0]["field"], "scenes[0].narration")
        self.assertIn(corrected["scenes"][0]["anchor"], corrected["scenes"][0]["narration"])

    def test_cancel_during_first_round_does_not_spend_on_a_second_attempt(self):
        bad = _plan()
        bad["scenes"][0]["motion"]["action"] = "unsupported"
        with patch.object(control, "check", side_effect=[None, control.Cancelled()]), \
                patch.object(cinema_script, "StudioLLMClient") as client:
            client.return_value.complete.return_value = _reply(bad)
            with self.assertRaises(control.Cancelled):
                cinema_script.plan(self.cfg, self.platform, self.topic, get_playbook(self.platform), True, {})
            client.return_value.complete.assert_called_once()
