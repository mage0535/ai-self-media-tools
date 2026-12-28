"""Opt-in protection against resubmitting a prior editorial run."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import delivery, publishers
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class DraftExclusions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "workspace"
        self.cfg = self.config("a23456789bcd, b23456789bcd")
        self.cfg.ensure_workspace()
        self.db = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.db.close)
        self.saved = self.prior("juejin", self.cfg.exclude_draft_jobs[0], "draft_saved")
        self.pending = self.prior("wechat", self.cfg.exclude_draft_jobs[1], "unconfirmed")
        self.fresh = {"title": "核对文件名有什么办法", "markdown": "怎样把发信前的附件和版本两两对照？"}

    def config(self, jobs):
        return load_studio_config(workspace_dir=self.root, env={"STUDIO_EXCLUDE_DRAFT_JOBS": jobs})

    def prior(self, platform, job, status):
        root = self.cfg.drafts_dir / job
        root.mkdir()
        self.db.record_job(job_id=job, topic="示例", pillar="opensource_automation",
                           status="composed", bundle_dir=str(root))
        path = root / f"{platform}_draft_packet.json"
        body = "有票就能直接进场吗？先核对每个入口，再找出转赠票的规定。" + "请按原文复核日期和时间。" * 12
        data = {"title": "ＡＩ 查漏项！", "markdown": body + "![旧图](assets/first.png)",
                "platform": platform, "draft_only": True}
        path.write_text(json.dumps(data))
        key, _ = delivery.reserve_draft(self.db, platform, data, job)
        identifier = ""
        if status == "draft_saved":
            identifier = "juejin:123"
            delivery.confirm_draft(self.db, key, identifier)
        self.db.record_delivery(job_id=job, platform=platform, status=status, mode="fixture",
                                artifact_path=str(path), external_id=identifier)
        return path

    def check(self, platform="juejin", cfg=None, **changes):
        return delivery.draft_exclusion_reason(cfg or self.cfg, self.db, platform, {**self.fresh, **changes})

    def test_enabled_only_for_configured_jobs_and_same_platform(self):
        self.assertEqual(self.check(), "")
        self.assertEqual(self.check("zhihu", title="AI查漏项"), "")
        self.assertEqual(self.check(cfg=self.config(""), title="AI查漏项"), "")
        for raw in (" ", "missing", "abcdef123456,", "abcdef123456,abcdef123456", "../other"):
            with self.assertRaisesRegex(ValueError, "invalid_draft_exclusions"):
                self.config(raw)
        self.assertEqual(self.check(cfg=self.config("000000000000")), "prior_draft_unverifiable")

    def test_before_reservation_for_both_saved_and_unconfirmed(self):
        with self.db._tx() as db:
            before = db.execute("SELECT * FROM studio_draft_intents").fetchall()
        for platform, path in (("juejin", self.saved), ("wechat", self.pending)):
            body = json.loads(path.read_bytes())["markdown"]
            for changes in (dict(title="ai，查 漏 项"),
                            dict(markdown=body.replace("![旧图](assets/first.png)", "![新图](different.png)")),
                            dict(markdown=body.replace("有票就能直接进场吗？", "进门前先想想。")),
                            dict(markdown=body.replace("，", "  ").replace("。", "…") + "额外增加一节。")):
                with (self.subTest(platform=platform), patch.object(publishers, "reserve_draft") as reserve,
                      patch.object(publishers, "_push_juejin_live_draft") as first,
                      patch.object(publishers, "_push_wechat_live_draft") as second):
                    result = publishers._push_reviewed(self.cfg, self.db, platform=platform,
                              packet={**self.fresh, **changes}, pkt_path=None, files={},
                              bundle={"job_id": "new"}, checks={}, scores=[])
                    self.assertEqual(result["error"], "duplicate_draft")
                    self.assertFalse(result["ok"])
                    reserve.assert_not_called()
                    first.assert_not_called()
                    second.assert_not_called()
        with self.db._tx() as db:
            self.assertEqual(before, db.execute("SELECT * FROM studio_draft_intents").fetchall())

    def test_missing_ambiguous_changed_or_escaped_original_fails_closed(self):
        raw = self.saved.read_bytes()
        edited = json.loads(raw)
        edited.update(title="原始指纹已改变")
        for bad in (b"", b"null", b'{"title":"one","title":"two"}', json.dumps(edited).encode()):
            self.saved.write_bytes(bad)
            self.assertEqual(self.check(), "prior_draft_unverifiable")
        self.saved.unlink()
        self.assertEqual(self.check(), "prior_draft_unverifiable")
        outside = self.base / self.saved.name
        outside.write_bytes(raw)
        self.saved.symlink_to(outside)
        self.assertEqual(self.check(), "prior_draft_unverifiable")
        self.saved.unlink()
        self.saved.hardlink_to(outside)
        self.assertEqual(self.check(), "prior_draft_unverifiable")
        self.saved.unlink()
        self.saved.write_bytes(raw)
        with self.db._tx() as db:
            db.execute("UPDATE studio_deliveries SET external_id='mismatch' WHERE platform='juejin'")
        self.assertEqual(self.check(), "prior_draft_unverifiable")
        self.assertEqual(self.check("wechat"), "")
        with self.db._tx() as db:
            db.execute("DELETE FROM studio_draft_intents WHERE platform='wechat'")
        self.assertEqual(self.check("wechat"), "prior_draft_unverifiable")
