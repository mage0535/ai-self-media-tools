"""Local simulations of authorization, evidence and immutable article delivery."""
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from tests.studio.approvals import approve
from content_platform.studio import articles, delivery, gates, mcp_server, production, publishers
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.ledger import StudioLedger


class ArticleBoundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root / "workspace", env={})
        self.db = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.db.close)
        self.url = "https://docs.example.org/guide"
        self.topic = "如何核对 AI 周报"
        self.enterContext(patch.dict(os.environ, STUDIO_APPROVED_TOPICS_DIR=str(self.root),
                                     STUDIO_TRUSTED_SOURCE_HOSTS="docs.example.org"))
        os.environ.pop("STUDIO_APPROVED_TOPICS_DB", None)

    def test_arbitrary_urls_and_caller_calendar_flag_do_not_grant_approval(self):
        with (patch.object(production, "batch_session") as gpu,
              patch.object(articles, "_rewrite") as write,
              patch.object(mcp_server, "push_platform_draft") as push):
            for platform in articles.CHANNELS:
                result = mcp_server.call_tool("studio_generate_bundle", {
                    "topic": self.topic, "evidence_urls": [self.url], "platforms": [platform],
                    "_calendar": True, "topic_version": "topic-8-v1",
                }, config=self.cfg, ledger=self.db)
                self.assertFalse(result["gate_passed"])
                self.assertIn(result["error"], {"approved_topic_required", "zhihu_evidence_required"})
            gpu.assert_not_called()
            write.assert_not_called()
            push.assert_not_called()

    def test_approved_revision_is_bound_to_original_production_manifest(self):
        approval = self.root / "topic-8.json"
        req = dict(topic_version="topic-8-v1", evidence_urls=[self.url])
        card = dict(req, id=8, status="approved_for_media", title=self.topic,
                    approved_at_cst=datetime.now(UTC).isoformat(), production_authorized=True, source_verified=True)
        approval.write_text(json.dumps(card))
        approve(self.root / "cards.sqlite", card)
        os.environ["STUDIO_APPROVED_TOPICS_DB"] = str(self.root / "cards.sqlite")
        bundle = dict(req, job_id="a" * 12, bundle_dir=str(self.root), topic=self.topic,
                      platforms=["zhihu"], calendar=False)
        manifest = self.root / "bundle.json"
        manifest.write_text(json.dumps(bundle))

        def allowed(text):
            return articles.delivery_authorized(self.cfg, self.db, self.root, bundle, "zhihu", text)

        self.assertFalse(allowed(self.url))
        with self.db._tx() as db:
            db.execute("CREATE TABLE studio_article_approvals (job_id TEXT PRIMARY KEY, digest TEXT NOT NULL)")
            db.execute("INSERT INTO studio_article_approvals VALUES (?,?)",
                       (bundle["job_id"], articles._manifest_hash(bundle)))
        self.assertTrue(allowed("[参考](" + self.url + ")"))
        self.assertFalse(allowed(self.url + "/different"))
        self.assertFalse(allowed(chr(96) + self.url + chr(96)))
        approval.unlink()
        self.assertFalse(allowed(self.url))
        bundle.update(calendar=True, evidence_urls=[articles._ACCURACY_SOURCE])
        manifest.write_text(json.dumps(bundle))
        self.assertFalse(allowed(articles._ACCURACY_SOURCE))

    def test_ai_terms_are_not_a_disclosure_and_footer_is_not_word_count(self):
        gate = gates.AIComplianceGate()
        for platform in articles.CHANNELS:
            original = "怎么判别 AI 辅助写作？GB 45438-2025"
            self.assertFalse(gate.audit_text(original, platform).passed)
            fixed = gate.ensure_disclosure(original, platform)
            self.assertEqual(fixed, gate.ensure_disclosure(fixed, platform))
            self.assertTrue(gate.audit_text(fixed, platform).passed)
            self.assertFalse(gate.audit_text(fixed + "后续正文", platform).passed)
            self.assertEqual(gates.body_chars(fixed), gates.body_chars(original))
            self.assertNotIn("人工整理核验", fixed)
        with self.assertRaisesRegex(ValueError, "pii_blocklist_unavailable"):
            gates.EnterprisePIIGate(self.root / "missing")

    def test_zhihu_visible_text_and_redirect_destination_must_match(self):
        import urllib.parse
        body = Mock()
        targets = body.locator.return_value.evaluate_all
        targets.return_value = ["https://link.zhihu.com/?target=" + urllib.parse.quote(self.url, safe="")]
        original = "按 SQL 逐项核对[手册](" + self.url + ")"
        visible = "按 SQL 逐项核对手册"
        publishers._check_zhihu_text(original, visible, body)
        with self.assertRaises(ValueError):
            publishers._check_zhihu_text(original, visible.replace("SQL", "XML"), body)
        for urls in ([], [self.url + "/other"], [self.url, self.url]):
            targets.return_value = urls
            with self.assertRaises(ValueError):
                publishers._check_zhihu_text(original, visible, body)

    def test_zhihu_paired_text_fence_preserves_every_visible_word_and_number(self):
        source = "请核对\n```text\ntext 输入 25.6\n```\n结束"
        visible = "请核对\ntext 输入 25.6\n结束"
        publishers._check_zhihu_text(source, visible, Mock())
        for wrong in (visible.replace("text ", ""), visible.replace("25.6", "256"),
                      visible.replace("输入", "输出"), visible + "text"):
            with self.assertRaises(ValueError):
                publishers._check_zhihu_text(source, wrong, Mock())
        for wrong in (source.replace("\n```\n", "\n"), source.replace("```text", "text")):
            with self.assertRaises(ValueError):
                publishers._check_zhihu_text(wrong, visible, Mock())

    def test_readback_only_cannot_create_a_new_intent_or_sync(self):
        job = self.db.record_job(topic=self.topic, pillar="opensource_automation", status="prepared")
        cover = self.root / "cover.png"
        cover.write_bytes(b"reference")
        packet = dict(title="标题", markdown="文章", asset_hashes={"cover.png": publishers.digest(cover.read_bytes())},
                      inline_image_paths=["x", "y", "z"])
        def dispatch():
            return publishers._push_reviewed(self.cfg, self.db, platform="juejin", packet=packet,
                                              pkt_path=self.root / "packet.json", files={"cover.png": cover},
                                              bundle={"job_id": job}, checks={}, scores=[], readback_only=True)
        with (patch.object(publishers, "reserve_draft") as reserve, patch.object(publishers, "archive") as archive,
              patch.object(publishers, "_resolve_cookie_storage", return_value=(True, True)),
              patch.object(publishers, "_push_juejin_live_draft") as adapter):
            self.assertFalse(dispatch()["ok"])
            adapter.assert_not_called()
            key, _ = delivery.reserve_draft(self.db, "juejin", packet, job)
            state = dict(id="juejin:42", urls=[f"https://a.juejin.cn/{i}" for i in range(4)])
            publishers._pending_draft(self.db, key, "juejin", packet, job, state)
            adapter.return_value = publishers._saved(state["id"], dict(verified=True, cover_verified=True,
                                                                       body_chars=1900, remote_images=3))
            result = dispatch()
            self.assertEqual(result["archive_status"], "readback_only")
            self.assertEqual(adapter.call_args.kwargs["resume"], state)
            self.assertFalse(dispatch()["ok"])
            adapter.assert_called_once()
            reserve.assert_not_called()
            archive.assert_not_called()

    def test_old_archive_cannot_confirm_a_new_source_or_summary(self):
        source = self.cfg.workspace_dir / "card.md"
        source.write_text("甲")
        fields = dict(platform="xiaohongshu", job_id="b" * 12, topic=self.topic, title="样例",
                      status="manual_pack_ready", files={"card.md": source}, gates=[dict(passed=True)])
        with patch.object(delivery, "sync_to_onedrive", return_value={"synced": True}) as upload:
            delivery.archive(self.cfg, self.db, **fields)
            with self.assertRaises(PolicyViolationError):
                delivery.archive(self.cfg, self.db, **fields, summary={"title": "替换"})
            source.write_text("乙")
            with self.assertRaises(PolicyViolationError):
                delivery.archive(self.cfg, self.db, **fields)
            upload.assert_called_once()
