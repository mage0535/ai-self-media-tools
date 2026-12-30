"""Replay the observed editorial failure classes without private copy or model access."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from content_platform.studio import articles, gates
from tests.studio.test_articles_v4 import _SQLITE_SOURCE, _spec
from tests.studio.test_depth511 import draft


class EditorialRepairTests(TestCase):
    cfg = SimpleNamespace(pii_blocklist_file=None)

    def test_3155_character_technical_article_keeps_code_and_final_section(self):
        source = draft(3155)

        def propose(prompt, *, structured):
            if "只精简下面" not in prompt:
                self.assertIn("含代码演示与末节核验", prompt)
                self.assertIn("自包含、可离线复现", prompt)
                return source
            self.assertIn("超出355字", prompt)
            self.assertIn("第1段原", prompt)
            paragraphs = json.loads(prompt[prompt.index("["):])
            self.assertTrue(all("SELECT" not in p and "|" not in p for p in paragraphs))
            paragraphs[0] = paragraphs[0][:-356] + "。"
            return json.dumps(dict(sections=paragraphs))

        send = Mock(side_effect=propose)
        with patch.object(articles.progress, "emit") as events:
            _, body, report = articles._rewrite(send, self.cfg, "juejin", "demo", "核对订单", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(send.call_count, 2)
        self.assertEqual(gates.body_chars(body), 2800)
        self.assertIn("SELECT 1;", body)
        self.assertTrue(gates._without_disclosure(body).endswith(source.strip().split("## ")[-1].strip()))
        self.assertEqual([call.kwargs["body_chars"] for call in events.call_args_list], [3155, 2800])

    def test_master_with_adequate_length_replaces_only_unapproved_teaser(self):
        promise = "下一期讲退费。"
        replacement = "请现在拿退款单和原订单逐条核对。"
        source = draft(2833, promise)
        send = Mock(side_effect=[source, replacement])
        _, body, report = articles._rewrite(send, self.cfg, "master", "demo", "订单核对", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(send.call_count, 2)
        self.assertIn("修正一句话", send.call_args.args[0])
        self.assertNotIn("新增小节", send.call_args.args[0])
        self.assertEqual(gates._without_disclosure(body), source.split("\n\n", 1)[1].replace(promise, replacement))
        for invalid in ("下一期再讲如何核对退款。", "我上周帮朋友对过所有退款单。", "把价格改成80元。"):
            send = Mock(side_effect=[source, invalid, invalid])
            _, body, report = articles._rewrite(send, self.cfg, "master", "demo", "订单核对", "", [])
            self.assertFalse(report["passed"] or body)
            self.assertEqual(send.call_count, 3)

    def test_cards_alone_do_not_make_a_verifiable_post(self):
        candidate = _spec()
        candidate["body"] = "订单重复怎么查？把收据放在一起，先看交易日期，再看是否是同一个订单号。"
        send = Mock(side_effect=[json.dumps(candidate), json.dumps(_spec())])
        _, accepted, report = articles._xhs(send, self.cfg, "demo", "订单核对", "")
        self.assertIn("在 body 正文中另起三行", send.call_args_list[0].args[0])
        self.assertIn("可核验事实", send.call_args.args[0])
        self.assertTrue(report["passed"])
        self.assertIn("1. 检查两张小票", accepted["body"])

    def test_zhihu_2849_condenses_prose_only_when_all_long_paragraphs_have_quoted_terms(self):
        intro = "订单金额对不上怎么办？"
        sample = "保留一份原始清单并按收款时间逐一核对每笔订单"
        sections = [f"## 核验第{i}组\n\n先核对“退款凭据”，再对照「原始订单」。" + (sample * 8)[:120] + "。"
                    for i in range(6)]
        quote = "> “" + sample * 6 + "”"
        citation = "[核验说明](" + _SQLITE_SOURCE + ")"
        table = "| 凭据 | 日期 |\n| --- | --- |\n| 收据 | 昨天 |\n| 订单 | 今天 |"
        fixed = "\n\n".join([intro, *sections, quote, citation, table, "## 验证结果"])
        filler = (sample * 120)[:2849 - gates.body_chars(fixed)]
        source = "# 如何核验重复订单\n\n" + fixed + "\n\n" + filler + "。"

        def response(prompt, *, structured):
            if "只精简下面" not in prompt:
                self.assertIn("出处和对比表也计入总数", prompt)
                return source
            self.assertIn("超出49字", prompt)
            self.assertIn("第1段原", prompt)
            chunks = json.loads(prompt[prompt.index("["):])
            self.assertTrue(all("“退款凭据”" in row and "「原始订单」" in row for row in chunks))
            chunks[0] = chunks[0][:-50] + "。"
            return json.dumps(dict(sections=chunks))

        send = Mock(side_effect=response)
        _, text, report = articles._rewrite(send, self.cfg, "zhihu", "demo", "核验", "", [], [_SQLITE_SOURCE])
        self.assertTrue(report["passed"])
        self.assertEqual(gates.body_chars(text), 2800)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(text.count("“退款凭据”"), 6)
        for untouched in (intro, quote, table, citation, filler):
            self.assertIn(untouched, text)

        def alter(prompt, *, structured):
            value = response(prompt, structured=structured)
            if "只精简" not in prompt:
                return value
            return json.dumps(json.loads(value), ensure_ascii=False).replace("退款凭据", "虚构订单")

        _, bad, report = articles._rewrite(alter, self.cfg, "zhihu", "demo", "核验", "", [], [_SQLITE_SOURCE])
        self.assertFalse(bad or report["passed"])

    def test_quote_lock_never_unprotects_citations_code_or_unbalanced_quotes(self):
        text = "先查“原始金额”，再留存原始清单。" * 7
        self.assertEqual(articles._locked_terms(text), ("“原始金额”",) * 7)
        for fragment in ("> " + text, "1. " + text, text + "[官网](" + _SQLITE_SOURCE + ")",
                         text + "“少一个引号", text + "“`片段`”", text + "| 项目 | 结果 |", "“" + "核对" * 60 + "”"):
            with self.subTest(fragment=fragment[:8]):
                self.assertIsNone(articles._locked_terms(fragment))
