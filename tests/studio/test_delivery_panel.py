"""Delivery projections against a real temporary ledger and local handoffs."""
import hashlib
from io import BytesIO
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from PIL import Image

from content_platform.studio.config import load_studio_config
from content_platform.studio.dashboard import Dashboard
from content_platform.studio.delivery import CST, remember
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.operations import mark_published


class DeliveryPanelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.ws = root / "workspace"
        self.cfg = load_studio_config(workspace_dir=self.ws, kmm_notes_dir=root / "notes", env={})
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.panel = Dashboard(self.cfg, self.ledger)

    def archive(self, jid, **kwargs):
        item = dict(job_id=jid, platform="zhihu", title="作品", status="draft_saved", archive_status="verified")
        item.update(kwargs)
        remember(self.ledger, item)

    def rows(self):
        return {r["job_id"]: r for r in self.panel.read("deliveries")["items"]}

    def test_calendar_fallback_and_history(self):
        day = datetime.now(CST).date().isoformat()
        self.archive("before", created_at="2026-12-31T15:59:59Z")
        self.archive("after", created_at="2026-12-31T16:00:00+00:00", archive_status="retired")
        self.archive("local", created_at="2027-01-01T23:30", archive_status="local")
        self.archive("undated", created_at="not a date")
        jid = self.ledger.record_job(topic="旧主题", pillar="test", status="blocked")
        self.archive(jid, status="not_ready", archive_status="blocked")
        for name in ("old", "before", "old"):
            self.ledger.record_delivery(job_id=name, platform="zhihu", mode="draft", status="draft_saved")
        self.assertEqual(self.panel.read("deliveries")["today"], day)
        rows = self.rows()
        self.assertEqual(len(self.panel.read("deliveries")["items"]), 6)
        self.assertEqual(rows["before"]["created_day"], "2026-12-31")
        self.assertTrue(rows["before"]["is_current"])
        self.assertEqual(rows["after"]["created_day"], "2027-01-01")
        self.assertEqual(rows["local"]["created_day"], "2027-01-01")
        self.assertTrue(rows["local"]["is_current"])
        self.assertEqual(rows["undated"]["created_day"], "")
        for name in (jid, "old"):
            self.assertEqual(rows[name]["created_day"], day)
            self.assertFalse(rows[name]["has_cover"])
        for name in (jid, "old", "after"):
            self.assertFalse(rows[name]["is_current"])
            self.assertTrue(rows[name]["history_reason"])

    def test_full_history_includes_oldest_archive_and_legacy_receipt(self):
        with self.ledger._tx() as db:
            from content_platform.studio.delivery import prepare
            prepare(db)
            db.executemany("INSERT INTO studio_archives(job_id,platform,detail) VALUES (?, 'zhihu',?)",
                           ((str(i), json.dumps(dict(job_id=str(i), platform="zhihu"))) for i in range(501)))
            db.executemany("""INSERT INTO studio_deliveries(id,job_id,platform,mode,status,created_at)
                       VALUES (?,?,'juejin','draft','draft_saved','2024-01-01')""",
                           ((str(i), "old" + str(i)) for i in range(501)))
        self.assertEqual(len(self.panel.read("deliveries")["items"]), 1002)

    def test_move_restore_reuse_and_missing_cover_are_read_only(self):
        folder = self.ws / "deliveries/zhihu/example"
        folder.mkdir(parents=True)
        file = folder / "cover.png"
        Image.new("RGB", (12, 8)).save(file)
        rec = folder / "receipt.json"
        rec.write_text(json.dumps(dict(job_id="work", platform="zhihu")))
        self.archive("work", archive_path="archive/zhihu/example",
                     sha256={"cover.png": hashlib.sha256(file.read_bytes()).hexdigest()})
        item = self.rows()["work"]
        self.assertTrue(item["is_current"] and item["has_cover"])
        self.assertNotIn("sha256", item)
        self.assertNotIn("cover_path", item)
        self.assertEqual(self.panel.thumbnail("work", "zhihu"), ("image/png", file.read_bytes()))
        backup = self.ws / "backup"
        folder.rename(backup)
        row = self.rows()["work"]
        self.assertFalse(row["is_current"] or row["has_cover"])
        with self.assertRaises(ValueError):
            mark_published(self.cfg, self.ledger, "work", "zhihu")
        backup.rename(folder)
        self.assertTrue(self.rows()["work"]["is_current"])
        Image.new("RGB", (12, 8), "red").save(file)
        self.assertFalse(self.rows()["work"]["has_cover"])
        file.unlink()
        self.assertTrue(self.rows()["work"]["is_current"])
        self.assertFalse(self.rows()["work"]["has_cover"])
        Image.new("RGB", (12, 8), "blue").save(file)
        self.archive("work", archive_path="archive/zhihu/example", cover_path=str(file))
        self.assertTrue(self.rows()["work"]["has_cover"])
        rec.write_text(json.dumps(dict(job_id="other", platform="zhihu")))
        self.assertFalse(self.rows()["work"]["has_cover"])
        with self.assertRaises(KeyError):
            self.panel.thumbnail("work", "zhihu")
        self.assertFalse(self.rows()["work"]["is_current"])

    def test_relative_workspace_and_legacy_title_collision(self):
        from dataclasses import replace

        cfg = replace(self.cfg, workspace_dir=Path(os.path.relpath(self.ws)))
        folder = self.ws / "deliveries/zhihu/new"
        folder.mkdir(parents=True)
        (folder / "receipt.json").write_text(json.dumps(dict(job_id="new", platform="zhihu")))
        self.archive("new", archive_path="zhihu/new")
        self.ledger.record_job(topic="作品", pillar="test", status="draft_saved", job_id="old")
        self.ledger.record_delivery(job_id="old", platform="zhihu", mode="draft", status="draft_saved")
        self.ledger.record_metrics(platform="zhihu", title="作品", views=13)
        self.ledger.record_metrics(platform="zhihu", job_id="new", title="作品", likes=2)
        items = Dashboard(cfg, self.ledger).read("deliveries")["items"]
        self.assertTrue(all(i["metrics"]["views"] is None for i in items))
        self.assertEqual([i["metrics"]["likes"] for i in items if i["is_current"]], [2])

    def test_large_preview_is_bounded_and_preserves_the_original(self):
        file = self.ws / "cover.png"
        Image.new("RGB", (1080, 1440), "orange").save(file)
        original = file.read_bytes()
        self.archive("large", cover_path=str(file))
        mime, data = self.panel.thumbnail("large", "zhihu")
        self.assertEqual(mime, "image/jpeg")
        self.assertEqual(Image.open(BytesIO(data)).size, (192, 256))
        self.assertEqual(file.read_bytes(), original)

    def test_cover_validation_and_invalidation(self):
        file = self.ws / "test.jpg"
        Image.new("RGB", (8, 8)).save(file)
        self.archive("work", cover_path=str(file))
        self.assertTrue(self.rows()["work"]["has_cover"])
        self.assertEqual(self.panel.thumbnail("work", "zhihu")[0], "image/jpeg")
        for data in (b"", b"\x89PNG\r\n\x1a\n", b"broken", b"x" * 8_000_001):
            file.write_bytes(data)
            self.assertFalse(self.rows()["work"]["has_cover"])
            with self.assertRaises(KeyError):
                self.panel.thumbnail("work", "zhihu")
        file.unlink()
        outside = self.ws.parent / "outside.png"
        Image.new("RGB", (8, 8)).save(outside)
        self.archive("outside", cover_path=str(outside))
        file.symlink_to(outside)
        self.assertFalse(any(r["has_cover"] for r in self.rows().values()))

    def test_unique_work_latest_observations_and_real_zero(self):
        metric = self.ledger.record_metrics
        metric(platform="zhihu", title="唯一", likes=0)
        metric(platform="zhihu", title="复用", views=500, saves=14, recorded_at="2026-11-05")
        self.archive("first", title="复用", archive_status="retired")
        self.archive("next", title="复用")
        self.archive("single", title="唯一")
        self.archive("different", title="唯一", platform="juejin")
        metric(platform="zhihu", job_id="next", title="复用", views=5, likes=3, recorded_at="2026-11-03")
        metric(platform="zhihu", job_id="next", title="复用", views=10, completion_rate=50,
               recorded_at="2026-11-04")
        rows = self.rows()
        self.assertEqual(rows["next"]["metrics"], dict(views=10, likes=3, saves=None, completion_rate=50, score=5.7))
        self.assertEqual(rows["single"]["metrics"]["score"], 0)
        self.assertEqual(rows["single"]["metrics"]["likes"], 0)
        for name in ("first", "different"):
            self.assertTrue(all(v is None for v in rows[name]["metrics"].values()))
