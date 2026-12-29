"""Synthetic length regressions, no private drafts or network requests."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from content_platform.studio import articles, gates
from tests.studio.test_articles_v4 import _SQLITE_SOURCE, _article


def chapter(title, size):
    # Keep fixtures deterministic under the same count used in production.
    sample = "保留一份原始小票再逐项核对编号和付款日期"
    return f"## {title}\n\n" + (sample * size)[:size - gates.body_chars(title)] + "。"


def draft(size, promise=""):
    lead, *parts = _article("母稿").split("## ")
    first = lead + "## " + parts[0] + "## " + parts[1]
    last = "## " + parts[-1] + "\n\n" + promise
    missing = size - gates.body_chars((first + last).split("\n", 1)[1])
    return first + chapter("备份并比对", missing) + "\n\n" + last


class Depth511Tests(TestCase):
    def write(self, platform, *replies):
        send = Mock(side_effect=replies)
        cfg = SimpleNamespace(pii_blocklist_file=None)
        _, body, report = articles._rewrite(send, cfg, platform, "demo", "订单", "", [], [_SQLITE_SOURCE])
        return send, body, report

    def test_master_1980_keeps_first_successful_addition_and_recalculates(self):
        first = chapter("核对转账", 115)
        second = chapter("核对退款", 105)
        unused = chapter("检查快递", 150)
        send, text, report = self.write("master", draft(1980), first, second + "\n\n" + unused)
        self.assertTrue(report["passed"])
        self.assertEqual(report["gates"]["depth"]["chars"], 2200)
        self.assertEqual(send.call_count, 3)
        for turn, amount in ((1, 1980), (2, 2095)):
            prompt = send.call_args_list[turn].args[0]
            self.assertIn(f"当前实测{amount}字，距离下限还差{2200-amount}字", prompt)
        self.assertEqual(text.count(first), 1)
        self.assertEqual(text.count(second), 1)
        self.assertNotIn(unused, text)
        self.assertEqual(text.count(_SQLITE_SOURCE), 1)

    def test_master_2041_fixes_only_unapproved_promise_and_missing_depth(self):
        promise = "下一期再讲退款。"
        replacement = "现在请打开小票核对退款。"
        source = draft(2041, promise)
        more = chapter("核销边界", 159)
        send, text, report = self.write("master", source, replacement + "\n\n" + more)
        self.assertTrue(report["passed"])
        self.assertEqual(send.call_count, 2)
        self.assertIn("当前实测2041字，距离下限还差159字", send.call_args.args[0])
        self.assertIn("没有已核准的连载计划", send.call_args.args[0])
        self.assertEqual(gates._without_disclosure(text).replace(more + "\n\n", ""),
                         source.split("\n\n", 1)[1].replace(promise, replacement))

    def test_unresolved_promise_or_invented_experience_never_passes(self):
        source = draft(2041, "下一篇再讲退款。")
        for invalid in ("我上周帮朋友核对退款。", "下一期再讲退款。"):
            proposal = invalid + "\n\n" + chapter("新增验证", 200)
            send, body, report = self.write("master", source, proposal, proposal)
            self.assertEqual(send.call_count, 3)
            self.assertFalse(body)
            self.assertFalse(report["passed"])
            self.assertNotIn("新增验证", send.call_args.args[0])

    def test_platform_uses_its_own_range_and_never_truncates(self):
        for site, maximum in (("wechat", 3200), ("zhihu", 2800)):
            with self.subTest(site=site):
                source = draft(1650)
                too_long = chapter("超长段落", maximum - 1650 + 1)
                good = chapter("作废核对", 150)
                send, body, report = self.write(site, source, too_long, good)
                self.assertTrue(report["passed"])
                self.assertIn(f"距离下限还差150字，最多可补{maximum-1650}字", send.call_args.args[0])
                self.assertNotIn("超长段落", body)
                self.assertIn(good, body)
                self.assertEqual(gates.body_chars(body), 1800)

    def test_ambiguous_or_structured_promises_not_edited_in_place(self):
        for part in ("下一期讲小票。下一篇讲退款。", "## 下一篇预告", "| 下一期 | 退款 |",
                     "下一期讲金额为20元的情况。", "~~~\n下一期再讲。\n~~~"):
            self.assertFalse(articles._series_sentence("小票是否齐全？\n\n" + part))
