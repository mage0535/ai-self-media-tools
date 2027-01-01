"""Completion rate has one stored unit (0-100) and one conversion."""
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import delivery, metrics, retention
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class CompletionUnits(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = load_studio_config(workspace_dir=Path(tmp.name), env={})
        self.ledger = StudioLedger(self.config.db_path)

    def test_percent_is_converted_once_for_scoring(self):
        for percent, bonus in ((0.8, .032), (1, .04), (1.01, .0404), (80, 3.2)):
            self.assertAlmostEqual(retention._signal_score({"completion_rate": percent}), bonus)

    def test_every_declared_unit_is_stored_as_percent(self):
        cases = [(0.8, "ratio", 80), (1, "ratio", 100), (0.8, "percent", .8), ("0.8%", "percent_string", .8), ("80%", None, 80)]
        for i, (value, unit, stored) in enumerate(cases):
            row = dict(platform="kuaishou", title=f"w{i}", completion_rate=value, **({"completion_rate_unit": unit} if unit else {}))
            self.assertTrue(metrics.import_metrics(self.ledger, [row], source="snapshot")["ok"], row)
            self.assertEqual({r["title"]: r["completion_rate"] for r in self.ledger.list_metrics()}[f"w{i}"], stored)

    def test_ambiguous_or_contradictory_units_are_rejected(self):
        for value, unit, source in ((0.8, None, "snapshot"), (1, None, "snapshot"), (80, "ratio", "manual"),
                                    ("80%", "ratio", "manual"), (80, "percent_string", "manual"), (1, "share", "manual")):
            row = dict(platform="kuaishou", title="w", completion_rate=value, **({"completion_rate_unit": unit} if unit else {}))
            self.assertEqual(metrics.import_metrics(self.ledger, [row], source=source)["rejected"], 1, row)

    def test_refreshing_views_keeps_the_earlier_completion_rate(self):
        now = datetime.now(timezone.utc)
        delivery.remember(self.ledger, dict(job_id="j", title="t", platform="kuaishou", archive_status="verified",
                          qc={"retention": {"archetype": "walkthrough", "hook": next(iter(retention.HOOKS))}},
                          created_at=(now - timedelta(days=3)).isoformat()))
        for age, values in ((2, dict(views=100, completion_rate=40)), (1, dict(views=300))):
            self.ledger.record_metrics(platform="kuaishou", job_id="j", recorded_at=(now-timedelta(days=age)).isoformat(), **values)
        (_, _, _, entry), = retention._history(self.config)
        self.assertEqual(entry, {"views": 300, "completion_rate": 40})

    def wechat(self, entry, calls=None):
        def api(url, **kw):
            if url.endswith("/token"):
                return {"access_token": "x"}
            if calls is not None:
                calls.append(kw["payload"]["begin_date"])
            return entry if "errcode" in entry else {"list": [entry]}
        with patch.object(metrics, "load_env_key_values", return_value={"WECHAT_APP_ID": "a", "WECHAT_APP_SECRET": "b"}), \
                patch.object(metrics, "_read", side_effect=api):
            return metrics._wechat(self.config)

    def test_wechat_identity_needs_message_and_index(self):
        detail = [{"stat_date": "2026-01-01", "read_user": 5}]
        calls = []
        status, rows = self.wechat(dict(msg_data_id=12003, idx=3, title="t", detail_list=detail), calls)
        self.assertEqual((status, {r["external_id"] for r in rows}), ("ok", {"12003_3"}))
        self.assertEqual(len(set(calls)), 14)
        self.assertEqual(self.wechat(dict(msgid="12003", title="t", detail_list=detail)), ("article_identity_missing", []))

    def test_refused_wechat_statistics_are_never_reported_as_verified(self):
        import json
        from dataclasses import replace
        path = self.config.workspace_dir / "perf.json"
        path.write_text(json.dumps([dict(platform="wechat", title="t", views=9)]))
        config = replace(self.config, perf_snapshot_path=path)
        for code in (48001, 40164):
            with patch.object(metrics, "load_env_key_values", return_value={"WECHAT_APP_ID": "a", "WECHAT_APP_SECRET": "b"}), \
                    patch.object(metrics, "_read", side_effect=lambda url, **kw: {"access_token": "x"} if "token" in url else {"errcode": code}):
                result = metrics.sync_metrics(config, self.ledger)
            self.assertIs(result["collectors"]["wechat"]["verified"], False)
            self.assertEqual(result["collectors"]["wechat"]["records_seen"], 0)
        self.assertEqual(self.ledger.list_metrics(platform="wechat")[0]["source"], "snapshot")
