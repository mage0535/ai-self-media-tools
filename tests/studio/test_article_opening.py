"""Only repair a missing question and short copy together when all other checks permit it."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from content_platform.studio import articles, gates
from tests.studio.test_articles_v4 import _SQLITE_SOURCE, _article, _spec


class ArticleOpeningTests(unittest.TestCase):
    cfg = SimpleNamespace(pii_blocklist_file=None)
    question = "买了两次怎么查？"

    def draft(self, platform, *replies):
        request = Mock(side_effect=replies)
        _, body, report = articles._rewrite(request, self.cfg, platform, "enterprise_admin_ai",
                                           "怎么找重复订单", "对照两张小票", [], evidence_urls=[_SQLITE_SOURCE])
        prompts = [call.args[0] for call in request.call_args_list]
        self.assertTrue(all("4–28字" in p and "问号" in p for p in prompts))
        return prompts, body, report

    def parts(self, name):
        header, *sections = _article(name).split("## ")
        initial = header.splitlines()[0] + "\n\n这份记录来自三个不同日期的小票。\n\n"
        initial += "".join("## " + part for part in [*sections[:2], sections[-1]])
        return initial, "".join("## " + part for part in sections[2:-1])

    def test_short_master_and_channel_keep_existing_sections_when_repairing_both(self):
        for account in ("master", "wechat", "zhihu"):
            with self.subTest(platform=account):
                initial, additions = self.parts("母稿" if account == "master" else "订单")
                prompts, body, report = self.draft(account, initial, self.question + "\n\n" + additions)
                self.assertEqual(len(prompts), 2)
                self.assertIn("首行只补写", prompts[1])
                self.assertIn("新增小节", prompts[1])
                self.assertTrue(report["passed"])
                self.assertTrue(body.startswith(self.question))
                self.assertEqual(body.count("## 对照第1组输出"), 1)
                self.assertLess(body.index("## 对照第4组输出"), body.index("## 对照第5组输出"))
                self.assertGreaterEqual(gates.body_chars(body), 2200 if account == "master" else 1800)

    def test_section_only_reply_triggers_question_only_repair(self):
        initial, sections = self.parts("母稿")
        prompts, body, report = self.draft("master", initial, sections, self.question)
        self.assertIn("只输出这一句开场", prompts[-1])
        self.assertTrue(report["passed"])
        self.assertEqual(body.count(self.question), 1)
        self.assertIn("## 对照第4组输出", body)

    def test_repeat_extension_keeps_accepted_opening(self):
        initial, sections = self.parts("母稿")
        part = sections.split("## 对照第4组输出")[0]
        prompts, body, report = self.draft("master", initial, self.question + "\n\n" + part, sections)
        self.assertIn("开场由系统保留", prompts[-1])
        self.assertTrue(report["passed"])
        self.assertEqual(body.count(self.question), 1)

    def test_bad_hooks_or_jargon_never_qualify(self):
        initial, sections = self.parts("母稿")
        for answer in ("你知道吗？", "这是一句陈述。", "每次开会以后大家都没有及时写下各自需要做的事和具体负责人该怎么办？"):
            with self.subTest(answer=answer):
                _, body, report = self.draft("master", initial, answer + "\n\n" + sections, answer)
                self.assertFalse(body)
                self.assertFalse(report["passed"])
                self.assertFalse(report["gates"]["opening_hook"]["passed"])
        opaque = initial + "\n覆盖索引、慢查询、执行计划。"
        prompts, body, report = self.draft("master", opaque, opaque, opaque)
        self.assertIn("请重写不合格稿件", prompts[1])
        self.assertFalse(body)
        self.assertFalse(report["gates"]["plain_language"]["passed"])

    def test_ordinary_benefit_pain_or_curiosity_and_technical_exemption(self):
        for account, opening in (("master", "三步就能查出多扣的一笔钱。"),
                                 ("wechat", "每次都把两笔订单看成一笔。"),
                                 ("zhihu", "原来小票上的编号也会重复。"),
                                 ("juejin", "三个日期的订单怎样去重？")):
            with self.subTest(account=account):
                initial, sections = self.parts("母稿" if account == "master" else "订单")
                source = initial.replace("这份记录来自三个不同日期的小票。", opening)
                prompts, body, report = self.draft(account, source, sections)
                self.assertTrue(report["passed"])
                self.assertTrue(body.startswith(opening))
                self.assertIn("开场由系统保留", prompts[1])
                self.assertNotIn("opening_question", report["gates"])
                if account == "juejin":
                    self.assertNotIn("plain_language", report["gates"])

    def test_technical_legacy_copy_also_needs_a_hook(self):
        initial, _ = self.parts("订单")
        _, body, report = self.draft("juejin", initial, initial, initial)
        self.assertFalse(body)
        self.assertFalse(report["gates"]["opening_hook"]["passed"])

    def test_card_prompt_requests_question_but_accepts_real_benefit(self):
        good = _spec()
        good["body"] = "三步就能查到订单。\n" + good["body"].split("\n", 1)[1]
        bad = {**good, "body": "以下为本周收集的记录。" * 4 + good["body"]}
        request = Mock(side_effect=[json.dumps(bad), json.dumps(good)])
        _, data, report = articles._xhs(request, self.cfg, "enterprise_admin_ai", "找重复订单", "核对小票")
        self.assertTrue(report["passed"])
        self.assertTrue(data["body"].startswith("三步就能查到订单。"))
        self.assertEqual(request.call_count, 2)
        self.assertTrue(all("4–28字" in c.args[0] for c in request.call_args_list))
