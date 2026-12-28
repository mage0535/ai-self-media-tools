"""Audience and opening requirements apply to actual prose, captions and spoken scripts."""

import unittest

from content_platform.studio import cinema_script, gates, playbooks


class PlainLanguageTests(unittest.TestCase):
    def setUp(self):
        self.gate = gates.PlainLanguageGate()

    def test_jargon_cluster_blocks_even_in_long_friendly_article(self):
        opening = "怎么找回漏掉的订单？" + "先按日期把小票整理好。" * 5
        old = "SQLite 覆盖索引查看查询计划，先处理慢查询和回表。"
        article = opening + old + "再核对原文。" * 200
        for account in set(playbooks.PLAYBOOKS) - {"juejin"}:
            with self.subTest(platform=account):
                result = gates.run_all_gates(article, platform=account)
                self.assertFalse(result.passed)
                item = result.gates["plain_language"]
                self.assertFalse(item["passed"])
                self.assertIn("生活类比", "".join(item["hints"]))
                self.assertIn("人话", "".join(item["hints"]))
        # Only the beginner-language rule is exempted, never the existing editorial gates.
        self.assertNotIn("plain_language", gates.run_all_gates(article, platform="juejin").gates)
        self.assertFalse(gates.run_all_gates("短句", platform="juejin").passed)

    def test_explained_term_and_daily_instructions(self):
        for example in (
            "开完会总漏事？请把原话里的时间和负责人圈出来，再对一次清单。",
            "怕两个人同时改错账？事务隔离就像把各自未填完的表格先放在自己的抽屉里。",
            "怎么把笔记给同桌看？序列化，好比把桌上的积木按顺序装进一个小盒子。",
            "Ever packed two chargers but no cable? Try taking a photo before you leave.",
        ):
            with self.subTest(example=example):
                self.assertTrue(self.gate.audit(example).passed)
        for term in ("执行计划", "B+树", "回表", "事务隔离", "序列化", "容器编排", "JSON Schema 校验"):
            with self.subTest(term=term):
                self.assertFalse(self.gate.audit(f"怎么使用{term}？请看这段演示。").passed)
        self.assertFalse(self.gate.audit("怎么读懂序列化？序列化就是反序列化的反向操作。").passed)
        self.assertFalse(self.gate.audit("How to inspect a query plan and table lookup?").passed)

    def test_only_first_thirty_body_or_narration_characters_count(self):
        neutral = "今天我们分享一段日常记录。" * 3
        for text in ("# 怎么做周报？\n\n" + neutral, neutral + "周报怎么做？",
                     "![怕写错周报吗](sample.png)\n" + neutral,
                     "This is an introduction to the weekly meeting. Need help?"):
            with self.subTest(text=text):
                self.assertFalse(self.gate.audit(text).passed)
        report = gates.run_all_gates("周报怎么做？\n" + neutral, platform="bilibili", opening=neutral)
        self.assertFalse(report.gates["plain_language"]["passed"])
        self.assertTrue(self.gate.audit("甲" * 28 + "忘了存草稿").passed)
        self.assertFalse(self.gate.audit("甲" * 29 + "忘了存草稿").passed)

    def test_title_and_card_cannot_hide_jargon(self):
        intro = "小票怎么整理？按日期和商店分开摆。"
        self.assertFalse(self.gate.audit(intro, titles=["检查覆盖索引"]).passed)
        spec = dict(body=intro, cards=[dict(headline="对照记录", bullets=["执行计划", "回表"])])
        self.assertFalse(self.gate.audit_cards(spec).passed)
        spec["cards"][0]["bullets"] = ["看日期", "比对总价"]
        self.assertTrue(self.gate.audit_cards(spec).passed)

    def test_scripts_match_only_their_own_seed_and_account(self):
        self.assertEqual(set(playbooks.PLAYBOOKS), set(playbooks.ACCOUNT_SEEDS))
        for account, (topic, angle) in playbooks.ACCOUNT_SEEDS.items():
            with self.subTest(platform=account):
                self.assertIsNone(self.gate._jargon.search(topic + angle))
                spec = playbooks.get_playbook(account)
                self.assertTrue(spec["audience"])
                if spec["kind"] != "video":
                    continue
                film = cinema_script.plan(None, account, topic, spec, False, {})
                voice = " ".join(s["narration"] for s in film["scenes"])
                self.assertTrue(self.gate.audit(voice, platform=account, titles=[film["title"]]).passed)
                if account == "douyin_pet":
                    for warning in ("提手", "误吞", "塑料袋", "出口", "执业兽医"):
                        self.assertIn(warning, voice)
                with self.assertRaisesRegex(ValueError, "storyboard_required"):
                    cinema_script.plan(None, account, topic + "续篇", spec, False, {})
        with self.assertRaisesRegex(ValueError, "storyboard_required"):
            cinema_script.plan(None, "douyin_pet", playbooks.ACCOUNT_SEEDS["douyin_ai"][0],
                               playbooks.get_playbook("douyin_pet"), False, {})
