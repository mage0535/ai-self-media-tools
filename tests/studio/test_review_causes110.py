"""Replay visual vetoes without recording the reviewer's arbitrary text."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import poster, visual_sync as sync
from tests.studio.test_visual_consistency110 import _config, _plate, _reply


class ReviewCausesTests(TestCase):
    def setUp(self):
        self.good = dict.fromkeys(sync.REQUIRED, True)
        self.good["score"] = .72

    def test_existing_approved_rows_and_boundary_keep_their_schema(self):
        legacy = dict(self.good, diagnostic="")
        self.assertTrue(sync.approved(legacy))
        self.assertEqual(sync._review_fields(dict(self.good, diagnostic="none", subcause="none")), legacy)
        failed = sync._review_fields(dict(self.good, score=.7199, diagnostic="values"))
        self.assertEqual(failed["failed_dimensions"], ["score"])
        self.assertEqual(failed["subcause"], "missing_subcause")
        self.assertFalse(sync.approved(failed))

    def test_dimensions_come_from_the_vetoes_not_reviewer_text(self):
        for field in sync.REQUIRED:
            with self.subTest(field=field):
                for value in (False, 1, "private", ["private"], None):
                    verdict = dict(self.good, score=1, failed_dimensions=["private"])
                    verdict[field] = value
                    row = sync._review_fields(verdict)
                    self.assertFalse(sync.approved(row))
                    self.assertEqual(row["failed_dimensions"], [field])
                    self.assertNotIn("private", json.dumps(row))

    def test_invalid_values_never_enter_receipts_or_remove_a_veto(self):
        for value in (True, float("nan"), float("inf"), -1, 1.001, "private", {"comment": "private"}, []):
            verdict = dict(self.good, score=value, diagnostic=value, subcause=value, readable=False)
            row = sync._review_fields(verdict)
            self.assertEqual(row["failed_dimensions"], ["readable", "score"])
            self.assertEqual((row["diagnostic"], row["subcause"]), ("other", "invalid_subcause"))
            self.assertIsNone(row["score"])
            self.assertFalse(sync.approved(row))
            self.assertNotIn("private", json.dumps(row, allow_nan=False))

    def test_actual_receipt_preserves_only_closed_failure_dimensions_and_subcause(self):
        with TemporaryDirectory() as tmp:
            pack = _plate(Path(tmp), ("Source A", "Source B"), "The value changed.", "Compare two records.")

            def replay(url, *, data, **kwargs):
                query = json.loads(data)
                self.assertIn("missing_operand", query["instructions"])
                fmt = query["text"]["format"]
                self.assertTrue(fmt["strict"])
                self.assertIn("subcause", fmt["schema"]["required"])
                causes = fmt["schema"]["properties"]["subcause"]["enum"]
                self.assertNotIn("unspecified", causes)
                for code in ("missing_contrast", "missing_value", "unclear_hierarchy", "unrelated_example"):
                    self.assertIn(code, causes)
                    row = sync._review_fields(dict(self.good, specific_visual=False, subcause=code))
                    self.assertEqual(row["subcause"], code)
                    self.assertFalse(sync.approved(row))
                context = json.loads(query["input"][0]["content"][0]["text"])
                if context["is_opening"]:
                    return _reply(score=.84, specific_visual=False, diagnostic="test",
                                  subcause="test_contradiction")
                return _reply(score=.80, specific_visual=False, diagnostic="evidence",
                              subcause="missing_operand", notes="private")

            with patch.object(poster, "http_fetch", side_effect=replay) as send:
                receipt = sync.audit(_config(True), pack)
            self.assertEqual(send.call_count, 2)
            self.assertNotIn("private", json.dumps(receipt))
            for row, cause in zip(receipt["rows"], ("test_contradiction", "missing_operand"), strict=True):
                self.assertEqual(row["subcause"], cause)
                self.assertEqual(row["failed_dimensions"], ["specific_visual"])
                self.assertFalse(sync.approved(row))
