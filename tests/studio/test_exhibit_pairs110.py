"""Paired evidence for all worksheet formats. No provider calls or saved verdicts."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import exposition as ex


CASES = (
    ("tiktok", "diff", "Copy the missing size from the order.",
     [["Draft Cloud Tee", "Size missing"], ["Order Cloud Tee", "medium"], ["Draft fixed", "Cloud Tee/medium"]]),
    ("youtube_shorts", "contrast", "The notes never set a deadline. The summary adds Friday.",
     [["Task", "Send the draft"], ["Notes deadline", "Not stated"], ["Summary due", "Added: Friday"]]),
    ("shipinhao", "diff", "晨会从一楼改到二楼。",
     [["旧版晨会地点", "一楼"], ["新版晨会地点", "二楼"]]),
    ("bilibili", "flow", "比对两版班车的发车时间。",
     [["车次甲旧版", "9:30"], ["车次甲新版", "8:30"], ["发车变化", "提前1小时"]]),
    ("douyin_ai", "grid", "核对改期后的时间。",
     [["原文记录", "晨会九点"], ["更正后", "晨会十点"]]),
)


class ExhibitPairTests(TestCase):
    def test_five_accounts_require_full_local_evidence_and_an_independent_ok(self):
        for account, kind, voice, rows in CASES:
            with self.subTest(account=account), patch.object(ex, "StudioLLMClient") as llm:
                scene = dict(narration=voice, headline="Check", component=dict(kind="compare", items=["A", "B"]))
                story = dict(retention={"archetype": "comparison", "hook": "pain"}, scenes=[scene])
                fixed = [dict(kind=kind, rows=rows, focus=1)]
                reviewer = llm.return_value.complete
                eligible = rows[1:] if kind == "contrast" else rows
                pairs = [": ".join(row) for row in eligible]
                key, value = eligible[0]
                cases = [("ok", s, None) for s in pairs + [key + "：" + value]]
                cases.extend(("ok", s, "missing_example") for s in (
                    key, value, key + ": " + eligible[1][1], eligible[1][0] + ": " + value,
                    pairs[0][:-1], pairs[0] + " / " + pairs[1], None))
                cases.append(("wrong_meaning", pairs[0], "wrong_meaning"))
                for verdict, sample, reason in cases:
                    reviewer.return_value = SimpleNamespace(text=json.dumps(
                        dict(checks=[dict(index=0, verdict=verdict, sample=sample)])))
                    if reason:
                        with self.assertRaisesRegex(ValueError, "example_rejected:0:" + reason):
                            ex.examples(None, account, story, proposed_rows=fixed)
                    else:
                        self.assertEqual(ex.examples(None, account, story, proposed_rows=fixed), fixed)
                self.assertEqual(reviewer.call_count, len(cases))
                request = reviewer.call_args.kwargs
                self.assertEqual(json.loads(request["user_prompt"])["exhibits"][0]["literals"], pairs)
                self.assertEqual(request["temperature"], 0)

    def test_no_absent_product_or_status_only_change(self):
        scene = dict(narration="Restore the missing size.", component=dict(items=["Old", "New"]))
        for rows in (
            [["Draft: Missing", "Cloud Tee"], ["Order size", "medium"], ["Draft after", "Cloud Tee/medium"]],
            [["Draft missing", "Cloud Tee"], ["Fixed draft", "Cloud Tee/medium"]],
            [["Missing", "Cloud Tee"], ["Fixed draft", "Cloud Tee/medium"]],
            [["Draft size", "Missing"], ["Order size", "Not stated"], ["Product", "Cloud Tee"]],
            [["Old time", "A: 9:30"], ["New time", "B: 9:30"]],
            [["Order size", "M"], ["Order size", "L"]],
            [["旧版商品：缺失", "白衬衫"], ["新版商品", "白衬衫中码"]],
            [["原文日期", "未注明"], ["摘要日期", "缺失"]]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                ex.validate_example(dict(kind="diff", rows=rows, focus=1),
                                    "tiktok" if rows[0][0].isascii() else "shipinhao", scene)

    def test_named_original_and_correction_are_sources_not_absence_markers(self):
        scene = dict(narration="Compare departure days.", component=dict(items=["A", "B"]))
        ex.validate_example(dict(kind="diff", rows=[["Original", "Monday"], ["Updated", "Friday"]], focus=1),
                            "youtube_shorts", scene)

    def test_all_styles_keep_the_complete_pair_including_prefix_time_sign_and_units(self):
        rows = [["Trip A", "A: 9:30"], ["Trip B", "-1.50 km"]]
        for kind in ("grid", "list", "flow", "timeline", "device", "diff"):
            literals = ex._review_literals(dict(kind=kind, rows=rows))
            self.assertEqual(literals, ["Trip A: A: 9:30", "Trip B: -1.50 km"])
            for value in literals:
                self.assertTrue(ex.cited_cell(value, rows))
        for sample in ("Trip A", "A: 9:30", "Trip A: 9:30", "Trip B: 1.50 km", "Trip B: -1.50",
                       "Trip A: -1.50 km", "Trip B: -1.5 km", "Trip B: -1.50 KM"):
            self.assertFalse(ex.cited_cell(sample, rows))
