"""Editorial policy and presenter limits, with isolated delivery history."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import delivery, presenter, retention
from content_platform.studio.gates import PlainLanguageGate
from content_platform.studio.ledger import StudioLedger


class PolicyTests(TestCase):
    def test_visible_pet_breed_stays_on_its_own_lane(self):
        from content_platform.studio.playbooks import check_lane
        check_lane("douyin_pet", "柯基低头看地垫旁的毛巾")
        with self.assertRaisesRegex(ValueError, "pet_lane_mismatch"):
            check_lane("douyin_pet", "柯基和办公报表")

    def test_observable_harm_does_not_need_a_question_mark(self):
        for lead in ("箱口别堵住", "脚会挡退路", "纸箱挡前路", "箱角堵了路", "箱角挡了路", "导出漏一笔", "发通知漏确认", "走错登机口",
                     "表格导不进", "原表导不进", "没卡进不去", "文件打不开",
                     "别堵猫退路", "箱子挡住小狗的去路", "纸箱挡它的出口",
                     "A name vanished.", "Cold slows phones."):
            with self.subTest(lead=lead):
                self.assertTrue(PlainLanguageGate.has_hook(lead))
        for empty in ("纸箱在前面", "遮挡了一张图", "挡了路由器", "挡路由器", "漏一笔画",
                      "并非文件打不开", "不是表格导不进", "进不去", "文件导入", "表格演示",
                      "纸箱没有挡前路", "没有堵猫退路", "别堵猫", "报表并非漏一笔", "橘猫转头", "现在来看看今天的内容", "This is a simple example.", "你知道吗？"):
            self.assertFalse(PlainLanguageGate.has_hook(empty))

    def setUp(self):
        self.cfg = SimpleNamespace(db_path=Path(self.enterContext(TemporaryDirectory())) / "history.db")
        self.store = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.store.close)

    def archive(self, platform, index, status="verified", **qc):
        when = datetime.now(timezone.utc) - timedelta(days=index)
        delivery.remember(self.store, dict(job_id=f"{platform}-{index}", title="核对清单", platform=platform,
                          archive_status=status, qc=qc, created_at=when.isoformat()))

    def test_article_choices_follow_verified_archives_and_expire(self):
        for p in ("juejin", "zhihu", "wechat", "xiaohongshu"):
            initial = retention.choose(self.cfg, p, "核对清单")
            for i, state in ((0, "pending"), (15, "verified")):
                self.archive(p, i, state, retention=initial)
            self.assertEqual(initial, retention.choose(self.cfg, p, "核对清单"))
            self.archive(p, 1, retention=initial)
            delivery.remember(self.store, dict(job_id=f"{p}-1", platform=p, status="blocked"))
            delivery.remember(self.store, dict(job_id=f"{p}-bad", platform=p, archive_status="verified",
                                               created_at="invalid", qc=dict(retention=initial)))
            self.assertNotEqual(initial["archetype"], retention.choose(self.cfg, p, "核对清单")["archetype"])
            with self.assertRaises(ValueError):
                retention.validate_choice(self.cfg, p, initial)
            self.assertIn(retention.HOOKS[initial["hook"]], retention.written_brief(p, initial))

    def test_precise_interface_steps_never_request_a_generic_reaction(self):
        from content_platform.studio import visual_sync
        for n in range(20):
            choice = retention.choose(self.cfg, "kuaishou", f"网购退货怎么给提醒加备注？第{n}步")
            self.assertEqual(visual_sync.route("kuaishou", choice), visual_sync.DEMO)
        self.assertFalse(retention._needs_diagram("kuaishou", "雨天进家门的故事"))
        self.assertEqual(visual_sync.route("kuaishou", dict(archetype="reversal", hook="myth")), "story")

    def test_real_openings_and_empty_boilerplate(self):
        for line in ("报销表有空行，总额可能少算。", "退货忘写备注，快递员可能白跑一趟。",
                     "清单不分类会多走回头路。", "猫躲纸箱旁，硬抱会吓跑它。", "期限一过钱就退不回来。",
                     "Losing one earbud can ruin the trip.", "Cold drains your phone."):
            self.assertTrue(PlainLanguageGate.has_hook(line))
        self.assertFalse(PlainLanguageGate.has_hook("接下来我们分享一件事。"))
        for line in ("本文将介绍三种方式。", "欢迎收看。", "谢谢大家的观看。"):
            self.assertTrue(retention.written_issues(line))
        self.assertFalse(retention.written_issues("删掉无效开头，例如 \x60本文将介绍\x60。"))

    @patch.dict(os.environ, STUDIO_PRESENTER_ENABLED="true", STUDIO_PRESENTER_ID="studio",
                STUDIO_PRESENTER_SOCKET="local")
    def test_rank_before_production_and_cap_verified_appearances(self):
        choice = dict(archetype="comparison", hook="contrast")

        def cast(topic, account="douyin_ai"):
            return presenter.intent(self.cfg, account, topic, choice)

        self.assertEqual(cast("职场误区"), "hook_tail")
        self.assertEqual(cast("误区"), "pip")
        self.assertEqual(cast("职场"), "none")
        self.assertEqual(cast("职场误区图表"), "none")
        self.assertEqual(cast("职场误区", "douyin_pet"), "none")
        self.assertEqual(cast("职场误区", "tiktok"), "none")
        for i in range(1, 5):
            self.archive("douyin_ai", i, presenter_state="verified")
        self.assertEqual(cast("职场误区"), "none")
        self.assertEqual(cast("职场误区", "shipinhao"), "hook_tail")
        with patch.object(presenter, "local_request") as bridge:
            state = presenter.prepare(dict(account="douyin_ai", scenes=[{}]), None, 24, config=self.cfg)
            self.assertEqual(state["state"], "frequency_limit")
            bridge.assert_not_called()

    def test_presenter_never_overlaps_detailed_evidence_or_cuts_a_phrase(self):
        first = dict(presenter_intent="pip", board=dict(kind="steps", route="remotion_demo"),
                     speech_start=0, speech_end=6, beats=[dict(text="第一步，", end=2)])
        data = dict(scenes=[first, {}])
        self.assertFalse(presenter._windows(data, 24))
        first["beats"][0]["text"] = "钱花在哪了？"
        self.assertEqual(presenter._windows(data, 24), [(0, 48)])
        for kind in ("source", "io", "metric", "branch"):
            first["board"].update(kind=kind)
            self.assertFalse(presenter._windows(data, 24))


class DemoIntegrityTests(TestCase):
    def test_resume_checks_scene_binding_and_every_cell(self):
        from copy import deepcopy
        from content_platform.studio import video, director, exposition
        story = dict(topic="报销核对", scenes=[dict(scene=1, headline="逐笔核对",
                     narration="核对报销总额。", component=dict(items=["原表", "汇总表"]),
                     semantic_review={"reviewed_sha256": "example"}, board={})])
        item = exposition._worksheet(dict(kind="grid", columns=["来源", "核验项", "值"], focus=1, rows=[
            dict(field="票据甲", values=["车票", "12"]), dict(field="票据乙", values=["文具", "8"])]))
        with patch.object(exposition, "examples", return_value=[item]) as make, \
                patch.object(director, "_digest", return_value="digest"), patch.object(director, "validate"):
            result = video._attach_examples(None, "douyin_ai", story, None)
            saved = dict(demonstrations=deepcopy(result))
            self.assertEqual(result, video._attach_examples(None, "douyin_ai", story, saved))
            make.assert_called_once()
            saved["demonstrations"][0]["example"]["rows"][1][1] = "99"
            with self.assertRaisesRegex(ValueError, "demonstration_changed"):
                video._attach_examples(None, "douyin_ai", story, saved)
            with self.assertRaisesRegex(ValueError, "incomplete_demonstrations"):
                video._attach_examples(None, "douyin_ai", story, dict(demonstrations=[]))
            with self.assertRaisesRegex(ValueError, "missing_example"):
                exposition.validate_example(dict(kind="grid", focus=1, rows=[["报销", "核对"], ["比对", "确认"]]),
                                            "douyin_ai", story["scenes"][0])


    def test_auditor_must_quote_the_bound_pair_and_preserve_actual_value(self):
        from content_platform.studio.exposition import cited_cell
        rows = [["Battery", "Dead"], ["实际", "1.5元"]]
        for evidence in ("Battery: Dead", " Battery ：  Dead ", "实际: 1.5元", "实际：1.5元"):
            self.assertTrue(cited_cell(evidence, rows))
        for evidence in ("Battery: Good", "实际 15元", "实际 Dead", "1.5", None, "", "Dead", "Battery",
                         "实际 1.5元", "1.5元", "实际: 15元", "实际: Dead", "battery: Dead", "Battery: dead"):
            self.assertFalse(cited_cell(evidence, rows))

    def test_cross_cell_quotation_requires_a_complete_contiguous_row(self):
        from content_platform.studio.exposition import cited_cell
        rows = [["A: Send it", "soon"], ["B: Send it by", "Friday"]]
        self.assertTrue(cited_cell("B: Send it by: Friday", rows))
        for evidence in ("Send it by Friday", "Send it Friday", "Send it by", "Send it by: Friday",
                         "B: Send it by", "B: Send it by: soon", "A: Send it: Friday"):
            self.assertFalse(cited_cell(evidence, rows))

    def test_writer_preserves_normal_routing_for_independent_review(self):
        from content_platform.studio.llm import demonstration_writer
        normal = SimpleNamespace(routes=[{"model": "text"}, {"model": "gpt-6.2-sol"}])
        self.assertEqual(demonstration_writer(normal).routes[0]["model"], "gpt-6.2-sol")
        self.assertEqual(normal.routes[0]["model"], "text")
        normal.routes.extend([{"model": "deepseek-v4-pro"}, {"model": "gpt-6.3-astra"}])
        self.assertEqual([r["model"] for r in demonstration_writer(normal).routes],
                         ["gpt-6.2-sol", "gpt-6.3-astra", "deepseek-v4-pro", "text"])
        local = SimpleNamespace(routes=[{"model": "local"}])
        self.assertIs(demonstration_writer(local), local)
