"""Seasonality, working supply and editorial isolation without any online requests."""

from collections import Counter
from types import SimpleNamespace
from unittest import TestCase
from urllib.parse import urlsplit

from content_platform.studio import articles, evergreen, gates, playbooks, trends


class EvergreenTest(TestCase):
    def test_full_year_has_sixteen_days_of_distinct_questions_per_lane(self):
        for month in range(1, 13):
            entries = evergreen.catalog(month)
            self.assertEqual(len({r["topic"] for r in entries}), len(entries))
            self.assertEqual(Counter(r["lane"] for r in entries if not r["seasonal"]),
                             {lane: 48 for lane in trends._QUERIES})
            for lane in trends._QUERIES:
                pool = [r for r in entries if r["lane"] == lane and not r["seasonal"]]
                self.assertGreaterEqual(len({r["url"] for r in pool}), 3)
                self.assertGreaterEqual(len({r["family"] for r in pool}), 16)
            self.assertTrue(all(not r["seasonal"] or month in r["months"] for r in entries))
        for month in (0, 13, True, 1.5):
            with self.assertRaises(ValueError):
                evergreen.catalog(month)

    def test_seasonal_windows_and_no_state_leak(self):
        def active(m):
            return {e["family"] for e in evergreen.catalog(m) if e["seasonal"]}
        self.assertTrue({"冬季保暖", "春节寄养", "春节返乡", "年终总结"} <= active(12))
        self.assertTrue({"换季掉毛"} <= active(4))
        self.assertNotIn("冬季保暖", active(7))
        self.assertIn("夏季防暑", active(8))
        rows = evergreen.catalog(1)
        rows[0]["hooks"].clear()
        self.assertEqual(len(evergreen.catalog(1)[0]["hooks"]), 2)

    def test_language_sources_safe_and_independent(self):
        privacy = gates.EnterprisePIIGate(None)
        plain = gates.PlainLanguageGate()
        cfg = SimpleNamespace(pii_blocklist_file=None)
        rows = {e["topic"]: e for m in range(1, 13) for e in evergreen.catalog(m)}
        verified = 0
        for name, row in rows.items():
            with self.subTest(topic=name):
                link = urlsplit(row["url"])
                self.assertEqual(link.scheme, "https")
                self.assertTrue(link.hostname and link.path)
                self.assertFalse(link.username or link.password or link.query)
                self.assertFalse(trends.excluded(name))
                self.assertEqual(len(set(row["hooks"])), 2)
                values = [name, *row["hooks"]]
                if row["lane"] == "douyin_pet":
                    self.assertTrue(playbooks.check_lane("douyin_pet", name)["passed"])
                if row["lane"] == "enterprise_admin_ai":
                    verified += articles.zhihu_source_ready(cfg, name)
                if row["lane"] == "manufacturing_ai":
                    english = [row["topic_en"], *row["hooks_en"]]
                    self.assertTrue(all(text.isascii() for text in english))
                    self.assertEqual(len(set(row["hooks_en"])), 2)
                    values.extend(english)
                for text in values:
                    self.assertTrue(plain.audit(text, titles=[text]).passed, text)
                    self.assertTrue(privacy.audit(text).passed, text)
        self.assertGreaterEqual(verified, 3)
