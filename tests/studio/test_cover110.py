"""Duplicate-heading decisions are separate from headline recall and residual text."""
from unittest import TestCase

from content_platform.cover_quality import _ocr_metrics, _recall


def metrics(second, *, top=624, height=36, confidence=96.6, headline="Due Date", read=None):
    full = dict(text=read or headline, confidence=96.6, left=216, top=186, width=626,
                height=110, block=1, line=1)
    other = dict(text=second, confidence=confidence, left=132, top=top, width=516,
                 height=height, block=2, line=1)
    return _ocr_metrics(dict(available=True, words=[full, other]), headline, 1080, 1920)


class CoverHeadingTests(TestCase):
    def test_separated_field_and_value_matches_do_not_repeat_a_heading(self):
        line = "Draft line due: Not stated"
        self.assertAlmostEqual(_recall("Due Date", line), 6/7)
        result = metrics(line)
        self.assertEqual(result["duplicate_title_count"], 1)
        self.assertEqual(result["title_recall"], 1)
        self.assertEqual(result["text_block_count"], 2)
        self.assertFalse(result["background_residual_suspected"])

    def test_full_phrase_and_ocr_variants_are_never_exempt_as_small_print(self):
        for text in ("Due Date", "DUE DATE", "Due Dat3", "Draft: Due Date not stated",
                     "Draft: Due Dote not stated", "Draft: Due-Date not stated"):
            with self.subTest(text=text):
                self.assertEqual(metrics(text)["duplicate_title_count"], 2)
        self.assertEqual(metrics("说明：会议截止日未注明", headline="截止日")["duplicate_title_count"], 2)

    def test_ambiguous_position_scale_or_reading_remains_blocked(self):
        text = "Draft line due: Not stated"
        for kwargs in (dict(top=310), dict(height=90), dict(confidence=39), dict(read="Due Dote")):
            with self.subTest(**kwargs):
                self.assertEqual(metrics(text, **kwargs)["duplicate_title_count"], 2)
        self.assertEqual(metrics(text.replace(":", ""))["duplicate_title_count"], 2)
        result = metrics(text, confidence=20)
        self.assertTrue(result["background_residual_suspected"])
        self.assertEqual(result["duplicate_title_count"], 2)
