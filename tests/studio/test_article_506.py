"""Offline copy and replay checks. Only synthetic drafts enter this suite."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import article_panels, articles, checkpoints, gates
from content_platform.studio.llm import LLMResponse
from tests.studio.test_articles_v4 import _SQLITE_SOURCE, _article, _spec


LEAD = "检查 PDF 附件：订单、发票，页码和总数对得上吗？"


def draft(lead, name="复核"):
    body = _article(name).split("\n\n", 2)[2]
    return json.dumps(dict(title="订单金额复核", opening_hook=lead, body=body))


class Article506Tests(TestCase):
    cfg = SimpleNamespace(workspace_dir=Path("no-such-workspace"), pii_blocklist_file=None)

    def write(self, platform, *replies):
        send = Mock(side_effect=replies)
        _, body, report = articles._rewrite(send, self.cfg, platform, "demo", "复核订单", "", [],
                                           evidence_urls=[_SQLITE_SOURCE])
        return send, body, report

    def test_real_failure_shape_and_punctuation(self):
        self.assertEqual((len(gates.opening_text(LEAD)), gates.body_chars(LEAD)), (26, 18))
        for platform in ("master", "zhihu", "juejin", "wechat"):
            with self.subTest(platform=platform):
                send, body, report = self.write(platform, draft(LEAD, "母稿" if platform == "master" else "订单"))
                self.assertEqual(send.call_count, 1)
                self.assertTrue(report["passed"])
                self.assertTrue(body.startswith(LEAD + "\n\n"))
        cards = _spec()
        cards.update(opening_hook=LEAD, body=cards["body"].split("\n", 1)[1])
        send = Mock(side_effect=[json.dumps(cards)])
        _, approved, report = articles._xhs(send, self.cfg, "demo", "复核订单", "")
        self.assertTrue(report["passed"])
        self.assertTrue(approved["body"].startswith(LEAD + "\n"))
        self.assertEqual(send.call_count, 1)

    def test_shared_limits_and_no_unsupported_testimony(self):
        for lead in ("核对订单？", "订单核对：三步就能查出重复扣款。", "每天对账总是漏掉一笔。", "表" * 26 + "，对吗？"):
            with self.subTest(lead=lead):
                self.assertTrue(gates.PlainLanguageGate.has_hook(lead))
                self.assertEqual(articles._opening_question(lead), lead)
        for lead in ("太多？", "你知道吗？", "事情就是这样。", "先听我讲。漏了几笔？",
                     "表" * 27 + "对吗？", "表" * 26 + "，、对吗？", "我上周帮朋友核对了发票，怎么查？",
                     "亲测五分钟：能找回漏掉的订单吗？", "# 为什么订单错了？"):
            with self.subTest(lead=lead):
                self.assertFalse(articles._opening_question(lead))

    def test_concrete_feedback_and_only_a_lead_changed(self):
        long = "表" * 27 + "对吗？"
        send, body, report = self.write("zhihu", draft(long), json.dumps({"opening_hook": long}),
                                        json.dumps({"opening_hook": LEAD, "body": "不要采用这个版本"}))
        self.assertTrue(report["passed"])
        self.assertEqual(gates._without_disclosure(body), LEAD + "\n\n" + json.loads(draft(long))["body"].rstrip())
        for call in send.call_args_list[1:]:
            for reason in ("29字", "4–28字", "30字符"):
                self.assertIn(reason, call.args[0])
        self.assertIn("未改变", send.call_args_list[-1].args[0])
        self.assertEqual(send.call_count, 3)

    def test_malformed_lead_repair_never_exposes_response_metadata(self):
        wrong = '{"hook":"为什么订单丢了"}'
        for response, issue in ((wrong, "opening_hook"), ("{}", "opening_hook"),
                                (json.dumps({"opening_hook": wrong}), "大括号"),
                                (json.dumps({"opening_hook": "```为什么订单丢了？```"}), "代码围栏"),
                                ("~~~为什么订单丢了？~~~", "代码围栏")):
            with self.subTest(response=response):
                send, text, report = self.write("zhihu", draft("你知道吗？"), response, response)
                self.assertFalse(report["passed"])
                self.assertFalse(text)
                self.assertEqual(send.call_count, 3)
                self.assertIn(issue, send.call_args.args[0])
                self.assertNotIn(wrong, send.call_args.args[0])

    def test_first_claim_repair_and_bad_replacement_diagnostics(self):
        send, _, result = self.write("wechat", draft("亲测五分钟就能出结果。"),
                                      json.dumps({"opening_hook": "这是本次记录。"}),
                                      json.dumps({"opening_hook": "三步就能查出重复订单。"}))
        self.assertIn("真实性", send.call_args_list[1].args[0])
        self.assertIn("缺少句末问号", send.call_args_list[2].args[0])
        self.assertTrue(result["passed"])
        self.assertEqual(send.call_count, 3)

    def test_xhs_repair_does_not_rewrite_the_cards(self):
        original = _spec()
        original["body"] = "我昨天帮朋友找回订单。" + original["body"]
        send = Mock(side_effect=[json.dumps(original), json.dumps(dict(opening_hook="你知道吗？")),
                                 json.dumps(dict(opening_hook=LEAD, body="不可覆盖", cards=[]))])
        _, final, result = articles._xhs(send, self.cfg, "demo", "订单", "")
        self.assertTrue(result["passed"])
        self.assertEqual(final["cards"], original["cards"])
        self.assertEqual(gates._without_disclosure(final["body"]), LEAD + _spec()["body"])
        self.assertIn("真实性", send.call_args_list[1].args[0])
        self.assertIn("空泛", send.call_args_list[2].args[0])
        self.assertEqual(send.call_count, 3)

    def test_xhs_standalone_hook_must_be_one_sentence(self):
        cards = _spec()
        cards.update(opening_hook="漏掉了哪笔订单？再看这一笔。", body=cards["body"].split("\n", 1)[1])
        send = Mock(side_effect=[json.dumps(cards), json.dumps({"opening_hook": LEAD})])
        _, final, result = articles._xhs(send, self.cfg, "demo", "订单", "")
        self.assertTrue(result["passed"])
        self.assertEqual(send.call_count, 2)
        self.assertIn("只写一句", send.call_args_list[1].args[0])
        self.assertTrue(final["body"].startswith(LEAD))
        self.assertEqual(final["cards"], cards["cards"])

    def test_editorial_markdown_and_real_evidence_required(self):
        source = _article("复核")
        plain = "维度 | 实例\n:---\t|\t---:\n排序 | 倒序\n数量 | 五行"
        source = source.replace("| 维度 | 实例 |\n| --- | --- |\n| 排序 | 倒序 |\n| 数量 | 五行 |", plain)
        source = source.replace("## 对照", "  ##　对照").replace("```sql", "``` sql")
        source = source.replace("SELECT 1;", "SELECT 1;\n  ##　代码内保留原样")
        for platform in ("zhihu", "juejin", "wechat"):
            with self.subTest(platform=platform):
                _, body, report = self.write(platform, source.replace("\n", "\r\n"))
                self.assertTrue(report["passed"])
                self.assertIn("\n## 对照", body)
                self.assertIn("\n  ##　代码内保留原样", body)
                rows = [v for kind, v in article_panels.extracts(body).values() if kind == "表格"]
                self.assertEqual(rows, ["维度 | 实例", "排序 | 倒序", "数量 | 五行"])
                self.assertEqual(report["gates"]["depth"]["sections"], 5)
        for platform, invalid in (
                ("zhihu", source.replace(_SQLITE_SOURCE, "")), ("zhihu", source.replace("数量 | 五行", "")),
                ("zhihu", source.replace("---:", "--:")), ("juejin", source.replace("SELECT 1;", "只有描述"))):
            with self.subTest(platform=platform):
                send, body, report = self.write(platform, *([invalid] * 3))
                self.assertFalse(body)
                self.assertFalse(report["passed"])
                self.assertEqual(send.call_count, 3)

    def test_comparison_table_requires_real_cells_in_two_rows(self):
        source = _article("复核")
        for invalid in ("| --- | --- |\n| --- | --- |", "| 排序 | 倒序 |\n| 数量 | :---: |",
                        "| 排序 |   |\n| 数量 | 五行 |", "| 排序 | — |\n| 数量 | 五行 |",
                        "| 前 | 后 |\n| --- | --- |"):
            with self.subTest(invalid=invalid):
                body = source.replace("| 排序 | 倒序 |\n| 数量 | 五行 |", invalid)
                self.assertIn("comparison_or_citation_missing", gates.check_depth(body, "zhihu")["failures"])
                self.assertEqual(articles._markdown(body), body)
        self.assertFalse(list(gates._comparison_tables("--- | ---\n--- | ---\n甲 | 乙\n丙 | 丁")))

    def test_only_real_prose_tables_are_normalized(self):
        table = "维度 | 实例\n:--- | ---:\n| 排序 | 倒序\n数量 | 五行 |\n| 方向 | 从左到右 |"
        canonical = "| 维度 | 实例 |\n| :--- | ---: |\n| 排序 | 倒序 |\n| 数量 | 五行 |\n| 方向 | 从左到右 |"
        fixtures = ["订单 | 日期", "格式 | 示意\n--- | ---\n仅有 | 一行",
                    "```text\n" + table + "\n```", "~~~text\n" + table + "\n~~~",
                    "\n".join("    " + line for line in table.splitlines())]
        untouched = "前文\n\n" + "\n\n".join(fixtures)
        self.assertFalse(list(gates._comparison_tables(untouched)))
        original = untouched + "\n\n" + table + "\n\n尾段"
        result = articles._markdown(original)
        self.assertEqual(result, untouched + "\n\n" + canonical + "\n\n尾段")
        self.assertEqual(articles._markdown(result), result)
        self.assertEqual(list(gates._comparison_tables(result)), [canonical])

    def test_failed_extension_never_overwrites_approved_sections(self):
        lead, *sections = _article("母稿").split("## ")
        initial = lead + "".join("## " + section for section in [*sections[:2], sections[-1]])
        initial = initial.replace("订了两次，怎么找出多出来的那一笔？", LEAD)
        # A returned full draft must not replace the existing approved lead, evidence or ending.
        useless = "# 另一个标题\n\n亲测一分钟。\n\n## 对照第1组输出\n\n" + "重复段落" * 30
        additions = "".join("## " + section for section in sections[2:-1])
        send, text, result = self.write("master", initial, useless, additions)
        self.assertTrue(result["passed"])
        self.assertEqual(send.call_count, 3)
        self.assertTrue(text.startswith(LEAD))
        self.assertNotIn("重复段落", text)
        self.assertNotIn("亲测", send.call_args_list[2].args[0])
        self.assertEqual(text.count("## 对照第1组输出"), 1)
        self.assertIn(sections[-1], text)

    def test_extension_budget_targets_the_middle_without_restarting_zhihu(self):
        head, *parts = _article("复核").split("## ")
        short = head + "".join("## " + p for p in [*parts[:2], parts[-1]])
        extra = "".join("## " + p for p in parts[2:-1])
        send, final, result = self.write("zhihu", short, extra)
        self.assertTrue(result["passed"])
        self.assertEqual(send.call_count, 2)
        prompt = send.call_args.args[0].split("参考资料：")[0]
        units = re.search(r"补写(\d+)个独立分析小节，每节约(\d+)字，合计约(\d+)字", prompt)
        sections, size, target = map(int, units.groups())
        initial = gates.body_chars(short.split("\n", 1)[1])
        self.assertEqual(target + initial, 2300)
        self.assertLessEqual(abs(sections * size - target), sections // 2)
        self.assertIn(f"最多可补{2800 - initial}字", prompt)
        self.assertNotIn("首段用一个日常问题", prompt)
        self.assertNotIn("必须给出 Markdown 对比表", prompt)
        self.assertEqual(final.count(_SQLITE_SOURCE), 1)

    def test_short_draft_with_non_length_failures_must_be_rewritten(self):
        head, *parts = _article("复核").split("## ")
        short = head + "".join("## " + p for p in [*parts[:2], parts[-1]])
        for bad, reason in [(short + "\n下一期再讲第三个办法。", "continuation_without_series_plan"),
                            (short.split("```sql")[0], "missing_code_table_or_checklist")]:
            with self.subTest(reason=reason):
                send, _, report = self.write("wechat", bad, _article("复核"))
                self.assertTrue(report["passed"])
                self.assertIn(reason, send.call_args.args[0])
                self.assertIn("请重写不合格稿件", send.call_args.args[0])
                self.assertTrue(send.call_args.kwargs["structured"])

    def test_rejected_addition_retries_on_unchanged_body_within_original_budget(self):
        head, *parts = _article("复核").split("## ")
        short = head + "".join("## " + p for p in [*parts[:2], parts[-1]])
        extra = "".join("## " + p for p in parts[2:-1])
        rejected = extra.replace("观察", "我上周帮朋友看", 1)
        send, text, report = self.write("zhihu", short, rejected, extra)
        self.assertTrue(report["passed"])
        self.assertEqual(send.call_count, 3)
        self.assertIn("上次新增内容已舍弃", send.call_args.args[0])
        self.assertNotIn("我上周帮朋友", send.call_args.args[0])
        self.assertNotIn("我上周帮朋友", text)
        self.assertEqual(text.count("## 对照第3组输出"), 1)
        send, text, report = self.write("zhihu", short, rejected, rejected)
        self.assertFalse(report["passed"])
        self.assertFalse(text)
        self.assertEqual(send.call_count, 3)

    def test_replay_accepts_only_the_exact_previous_instruction(self):
        with TemporaryDirectory() as directory, patch.object(checkpoints, "save") as save:
            original_editor = articles._EDITOR.replace(articles._OPENING, articles._OPENING_505)
            client = Mock()
            client.complete.side_effect = [LLMResponse(_article("母稿"), "demo", "test"),
                                           LLMResponse(json.dumps(_spec()), "demo", "test")]

            def prepare(guide=""):
                return articles.produce_articles(
                    self.cfg, Mock(), Path(directory), _defer=True, topic="复核订单", pillar="demo",
                    summary="", platforms=["xiaohongshu"], note_text="", calendar=True, evidence_urls=[],
                    kmm_note_ref="", include_admin_template=False, voice=SimpleNamespace(raw_guide=guide),
                    date_str="2026-01-01", slug="test", client=client)

            with patch.object(articles, "_EDITOR", original_editor):
                prepared = prepare()
                self.assertTrue(prepared.ready)
                prepared.close()
            payload = save.call_args.args[0]
            with patch.object(checkpoints, "restore", return_value=payload):
                replay = prepare()
                self.assertTrue(replay.ready)
                replay.close()
                with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                    prepare("更换了写作指南")
                payload["master"][1] = "本人实测三分钟。" + payload["master"][1]
                with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
                    prepare()
            self.assertEqual(client.complete.call_count, 2)

    def test_overlong_master_repairs_prose_without_clipping_or_dropping_facts(self):
        source = "订单明细总是对不上？\n\n" + "".join(
            f"## 复核第{i}步\n" + "核对原订单日期和金额。" * 38 + "\n" for i in range(8))
        source += "## 核验\n[原始资料](" + _SQLITE_SOURCE + ")"
        send = Mock()
        def shorten(prompt, *, structured):
            self.assertIn("全文实测3114字，上限3000字", prompt)
            self.assertTrue(structured)
            return json.dumps(dict(sections=["核对原订单日期和金额。" * 25] * 2))
        send.side_effect = shorten
        result = articles._condense(send, source, 3114, articles.get_playbook("master"))
        self.assertIsNotNone(result)
        self.assertEqual(len(articles._chapter_starts(source)), len(articles._chapter_starts(result)))
        self.assertTrue(result.endswith(_SQLITE_SOURCE + ")"))
        self.assertLess(gates.body_chars(result), gates.body_chars(source))
        rejected = Mock(return_value=json.dumps(dict(sections=["新数字42" * 40] * 2)))
        self.assertEqual(articles._condense(rejected, source, 3114, articles.get_playbook("master")), source)

        for fact, wrong in [("10 GiB", "10 MiB"), ("3万美元", "3美元")]:
            changed = source.replace("核对原订单日期和金额。", f"核对{fact}和金额。", 1)
            shortened = [f"核对{wrong}和金额。" + "核对原订单日期和金额。" * 22, "核对原订单日期和金额。" * 22]
            reject = Mock(return_value=json.dumps(dict(sections=shortened)))
            self.assertEqual(articles._condense(reject, changed, 3114, articles.get_playbook("master")), changed)
        altered = source.replace("核对原订单日期和金额。", "核对费率-5.5%和金额。", 1)
        proposal = ["核对费率5.5和金额。" + "核对原订单日期和金额。" * 22, "核对原订单日期和金额。" * 22]
        bad = Mock(return_value=json.dumps(dict(sections=proposal)))
        self.assertEqual(articles._condense(bad, altered, 3114, articles.get_playbook("master")), altered)

    def test_structured_master_checklist_keeps_only_real_model_steps(self):
        raw = json.loads(draft(LEAD, "母稿"))
        raw["body"] = raw["body"].split("```sql")[0]
        _, text, issue = articles._draft_fields(json.dumps(raw), master=True)
        self.assertIn("missing_code_table_or_checklist", gates.check_depth(text, "master")["failures"])
        steps = ["按原订单号对照日期，确认两张发票属于同一天。",
                 "按行核对含税金额，发现差额就回看对应的收据。",
                 "核查订单的作废标记，排除已经取消的订单。"]
        for bad in (steps[:2], [steps[0]] * 3, [""] * 3, [steps[0] + "\n", *steps[1:]]):
            _, _, issue = articles._draft_fields(json.dumps(dict(raw, checklist=bad)), master=True)
            self.assertTrue(issue)
        _, text, issue = articles._draft_fields(json.dumps(dict(raw, checklist=steps)), master=True)
        self.assertFalse(issue)
        self.assertNotIn("missing_code_table_or_checklist", gates.check_depth(text, "master")["failures"])
        self.assertTrue(all(text.count(f"{n}. {step}") == 1 for n, step in enumerate(steps, 1)))
        self.assertTrue(gates.AntiSlopGate().audit(text.split("## 动手核验")[-1], min_chars=30).passed)

    def test_overlong_wechat_repairs_selected_sections_not_the_whole_draft(self):
        # Keep model input short and preserve the original closing checks.
        body = "订单明细总是对不上？\n\n" + "".join(
            f"## 复核第{i}组\n" + ("核对原订单日期和付款金额。" * 38) + "\n" for i in range(7))
        last = "## 核验\n1. 按原始订单号核对开票日期。\n2. 分开核查作废和已付记录。\n3. 逐条比对每一笔结算金额。"
        body += last
        self.assertGreater(gates.body_chars(body), 3200)
        def model(prompt, *, structured):
            if "只精简下面" not in prompt:
                return "# 长账单如何逐条核验\n\n" + body
            lines = json.loads(prompt[prompt.index("["):])
            return json.dumps(dict(sections=["核对原订单日期和付款金额。" * 20 for _ in lines]))
        send = Mock(side_effect=model)
        _, result, report = articles._rewrite(send, self.cfg, "wechat", "demo", "复核", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(send.call_count, 2)
        self.assertIn(last, result)
        self.assertLessEqual(report["gates"]["depth"]["chars"], 3200)
