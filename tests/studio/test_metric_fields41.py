"""Per-field observation windows must survive partial imports and upgrades."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from content_platform.studio import ledger, recipes


class FieldWindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ledger.StudioLedger(Path(temp.name) / "metrics.db")
        self.addCleanup(self.store.close)
        self.today = datetime.now(timezone(timedelta(hours=8))).date()

    def record(self, days, *, title="购物清单", **fields):
        return self.store.record_metrics(platform="kuaishou", title=title,
                                         recorded_at=(self.today - timedelta(days=days)).isoformat(), **fields)

    def summary(self):
        return self.store.account_performance(["kuaishou"])["kuaishou"]

    def test_old_values_do_not_change_a_new_recipe(self):
        self.record(45, views=100, likes=3, completion_rate=10)
        self.record(0, views=150)
        counts = self.summary()
        self.assertEqual((counts["posts"], counts["views"], counts["views_samples"]), (1, 150, 1))
        for field in ("likes", "saves", "completion_rate"):
            self.assertIsNone(counts[field])
            self.assertEqual(counts[field + "_samples"], 0)
        self.assertEqual(self.store.list_metrics()[0]["completion_rate"], 10)
        selected = recipes.make_recipe("kuaishou", "购物清单", {"kuaishou": {"performance": counts}})
        self.assertEqual(selected["template_id"], "street_bold_sticker")
        self.assertEqual(selected["camera_moves"], recipes.make_recipe("kuaishou", "购物清单", {})["camera_moves"])
        self.record(0, completion_rate=10)
        self.assertEqual(self.summary()["completion_rate"], 10)
        self.assertIsNone(self.summary()["likes"])

    def test_window_boundaries_zero_and_out_of_order_reports(self):
        self.record(30, likes=1, saves=4)
        self.record(0, views=300)
        self.record(29, views=80, likes=0, completion_rate=0)
        self.record(3, likes=2)
        self.record(4, likes=99)
        self.record(1, title="旅行清单", views=0, saves=0, completion_rate=50)
        row = self.summary()
        self.assertEqual((row["posts"], row["views"], row["views_samples"]), (2, 300, 2))
        self.assertEqual((row["saves"], row["saves_samples"]), (0, 1))
        self.assertEqual((row["likes"], row["likes_samples"]), (2, 1))
        self.assertEqual((row["completion_rate"], row["completion_rate_samples"]), (25, 2))

    def test_migration_keeps_snapshots_and_only_uses_dated_evidence(self):
        self.record(42, likes=0, completion_rate=12, views=40)
        self.record(10, views=50, saves=0)
        self.record(1, views=60)
        totals = self.store.list_metrics()
        with self.store._tx() as db:
            history = db.execute("SELECT * FROM studio_metric_daily ORDER BY day").fetchall()
            db.execute("DROP TABLE studio_metric_fields")
        for _ in range(2):
            with self.store._tx() as db:
                ledger._migrate_metrics(db)
                self.assertEqual(db.execute("SELECT * FROM studio_metric_daily ORDER BY day").fetchall(), history)
            self.assertEqual(self.store.list_metrics(), totals)
            row = self.summary()
            self.assertEqual((row["views"], row["saves"], row["saves_samples"]), (60, 0, 1))
            self.assertIsNone(row["completion_rate"])
            self.assertIsNone(row["likes"])
        self.record(0, likes=0)
        self.assertEqual(self.summary()["likes"], 0)
