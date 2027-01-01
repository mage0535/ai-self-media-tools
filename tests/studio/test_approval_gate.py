"""External topics need the live approval database."""
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import articles, gates, topic_selection
from content_platform.studio.config import load_studio_config
from tests.studio.approvals import approve

URL = "https://docs.example.org/quota"


class ApprovalGate(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / "cards.sqlite"
        self.enterContext(patch.dict(os.environ, STUDIO_APPROVED_TOPICS_DIR=str(self.root),
                                     STUDIO_TRUSTED_SOURCE_HOSTS="docs.example.org", STUDIO_APPROVED_TOPICS_DB=str(self.db)))
        self.config = load_studio_config(workspace_dir=self.root / "ws", env={})
        self.write()

    def card(self, identity=8, hours=1, **changes):
        stamp = datetime.now(timezone.utc) - timedelta(hours=hours)
        return {**dict(id=identity, title="额度怎么看", topic_version=f"topic-{identity}-v1", status="approved_for_media",
                       production_authorized=True, source_verified=True, approved_at_cst=stamp.isoformat(),
                       evidence_urls=[URL], verified_excerpts=[{"url": URL, "quote": "免费用户每天最多请求10次。"}]), **changes}

    def write(self, live=None, **changes):
        card = self.card(**changes)
        (self.root / "topic-8.json").write_text(json.dumps(card))
        approve(self.db, {**card, **(live or {})})

    def ready(self, **kw):
        quotes = []
        ok = articles._approved_sources("额度怎么看", [URL], "topic-8-v1", gates.EnterprisePIIGate(None),
                                        verified_excerpts=quotes, **kw)
        self.assertEqual(bool(quotes), ok)
        return ok

    def test_missing_database_blocks_everything_but_a_local_preview(self):
        self.assertTrue(self.ready())
        for value in (None, "", "relative.sqlite", str(self.root / "missing.sqlite")):
            with patch.dict(os.environ):
                os.environ.pop("STUDIO_APPROVED_TOPICS_DB")
                if value is not None:
                    os.environ["STUDIO_APPROVED_TOPICS_DB"] = value
                self.assertFalse(self.ready())
                self.assertEqual(self.ready(offline_only=True), not value)

    def test_exported_quotations_must_match_the_live_record(self):
        for live in ([{"url": URL, "quote": "免费用户每天最多请求100次。"}], []):
            self.write(live={"verified_excerpts": live})
            self.assertFalse(self.ready())

    def test_age_matters_at_admission_and_revocation_matters_always(self):
        for hours, admitted in ((6*24+21, True), (6*24+23, False), (8*24, False)):
            self.write(hours=hours)
            self.assertEqual((self.ready(), self.ready(admission=False)), (admitted, True))
        for live in (dict(status="revoked"), dict(topic_version="topic-8-v2"), dict(production_authorized=False)):
            self.write(live=live)
            self.assertFalse(self.ready(admission=False))

    def test_the_requested_version_is_found_behind_newer_cards(self):
        old = self.card(hours=50)
        (self.root / "topic-8.json").write_text(json.dumps(old))
        approve(self.db, old, *(self.card(i, hours=1) for i in range(100, 130)))
        now = datetime.now(articles.timezone.utc)
        self.assertEqual(len(list(topic_selection._cards(self.config, now))), 20)
        (card, _), = topic_selection._cards(self.config, now, {"topic-8-v1"})
        self.assertTrue(card["production_authorized"])
