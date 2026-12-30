"""Paired evidence for all worksheet formats. No provider calls or saved verdicts."""
import hashlib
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
    def test_comparison_inputs_are_independently_observable(self):
        def audit(rows, account="douyin_ai", kind="grid"):
            scene = dict(headline="Compare", narration="Compare the two times.",
                         component=dict(kind="io", items=["Read", "Compare both"]))
            ex.validate_example(dict(kind=kind, rows=rows, focus=1), account, scene)

        old, new, result = ["附件甲·旧版晨会", "9点"], ["附件乙·新版晨会", "10点"], ["输出晨会", "9点→10点"]
        audit([old, new, result])
        audit([new, old, result])
        audit([["旧版晨会", "9点"], ["新版晨会", "10点"]], kind="diff")
        audit([["Old train", "08:00"], ["New train", "09:15"], ["Time", "08:00→09:15"]], "tiktok")
        for rows in (
            [["附件甲", "旧版日程"], ["附件乙", "新版日程"], result],
            [["附件甲", "旧版日程"], new, result],
            [["旧版晨会", "19点"], new, result],
            [old, new, ["结果", "10点→9点"]],
            [old, new, ["结果", "9点→11点"]],
            [["记录甲", "9点或10点"], ["记录乙", "9点或10点"], result],
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "missing_example|wrong_meaning"):
                audit(rows)
        for kind in ("diff", "grid"):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "missing_example"):
                audit([["A file", "Old schedule"], ["B file", "New schedule"]], "tiktok", kind)
        # An explicitly absent source is a valid observation for a missing-input demonstration.
        audit([["甲旧版", "已贴9点"], ["乙新版", "未贴"], ["结果", "无法判断"]])
        audit([["项目", "空白"], ["数量", "2件"]])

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
            [["Draft not stated", "Cloud Tee"], ["Order size", "medium"]],
            [["草稿未填写", "白衬衫"], ["原单尺码", "中码"]],
            [["Draft Cloud Tee", "Size missing"], ["Order Cloud Tee", "Not stated"]],
            [["旧版日期", "截止日未注明"], ["新版日期", "缺失"]],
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

    def test_legacy_cache_checks_all_seals_then_requires_fresh_review(self):
        from content_platform.studio import director, video
        account, kind, voice, rows = CASES[0]
        scene = dict(scene=1, semantic_review="verified", headline="Item", narration=voice,
                     component=dict(items=["A", "B"]), board={})
        story = dict(topic="Receipt", scenes=[scene])
        item = ex._worksheet(dict(kind=kind, columns=["Source", "Item", "Value"], focus=2, rows=[
            dict(field="Before", values=["Cloud Tee", "Size missing"]),
            dict(field="Order", values=["Cloud Tee", "medium"]),
            dict(field="After", values=["Cloud Tee", "medium"])]))
        parts = [account, story["topic"], 1, scene["semantic_review"], item]
        digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        saved = dict(demonstrations=[dict(example=item, digest=digest)])
        with patch.object(ex, "examples") as review, patch.object(director, "_digest", return_value="bound"), \
                patch.object(director, "validate"):
            with self.assertRaisesRegex(ValueError, "demonstration_changed"):
                video._attach_examples(None, account, story, dict(demonstrations=[dict(example=item, digest="bad")]))
            review.assert_not_called()
            review.side_effect = ValueError("example_rejected")
            with self.assertRaisesRegex(ValueError, "example_rejected"):
                video._attach_examples(None, account, story, saved)
            self.assertEqual(scene["board"], {})
            review.reset_mock(side_effect=True)
            review.return_value = [item]
            updated = video._attach_examples(None, account, story, saved)
            review.assert_called_once_with(None, account, story, proposed_rows=[item])
            self.assertNotEqual(updated[0]["digest"], digest)
            self.assertEqual(saved["demonstrations"][0]["digest"], digest)
            video._attach_examples(None, account, story, dict(demonstrations=updated))
            review.assert_called_once()


class MatrixContract(TestCase):
    def test_explicit_cells_project_only_to_exact_signed_pairs(self):
        from copy import deepcopy
        scene = dict(narration="Check the order for size.", component=dict(items=["A", "B"]))
        for kind in ("grid", "diff"):
            raw = dict(kind=kind, columns=["Source", "Item", "Value"], focus=1, rows=[
                dict(field="Draft fixed", values=["Size", "medium"]),
                dict(field="Earlier", values=["Size", "Missing"])])
            panel = ex._worksheet(raw)
            ex.validate_example(panel, "tiktok", scene)
            self.assertEqual(ex._review_literals(panel), ["Draft fixed Size: medium", "Earlier Size: Missing"])
            for key in ("columns", "rows"):
                corrupt = deepcopy(panel)
                if key == "columns":
                    corrupt["matrix"][key][1] = "Other"
                else:
                    corrupt["matrix"][key][0]["values"][1] = "large"
                with self.assertRaises(ValueError):
                    ex.validate_example(corrupt, "tiktok", scene)
            with self.assertRaisesRegex(ValueError, "example_shape"):
                ex._worksheet(dict(raw, rows=panel["rows"]))

    def test_contrast_and_rejection_before_review(self):
        scene = dict(headline="Read the order", narration="Check the size.", component=dict(items=["A", "B"]))
        raw = dict(kind="contrast", columns=["Field", "Order", "Draft"], focus=2, rows=[
            dict(field="Name", values=["Cloud Tee", "Cloud Tee"]),
            dict(field="Size", values=["medium", "Missing"])])
        panel = ex._worksheet(raw)
        ex.validate_example(panel, "tiktok", scene)
        self.assertEqual(ex._review_literals(panel), ["Order Size: medium", "Draft Size: Missing"])
        raw["rows"][0]["values"][1] = "Different"
        with self.assertRaisesRegex(ValueError, "wrong_meaning"):
            ex._worksheet(raw)
        with patch.object(ex, "StudioLLMClient") as model:
            with self.assertRaisesRegex(ValueError, "example_shape"):
                ex.examples(None, "tiktok", dict(retention=dict(archetype="comparison", hook="pain"), scenes=[scene]),
                            proposed_rows=[dict(kind="contrast", rows=panel["rows"], focus=2)],
                            require_matrix=True)
            model.return_value.complete.assert_not_called()
