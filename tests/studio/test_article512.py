"""Length repairs and landscape title validation, using only local synthetic fixtures."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform import cover_quality
from content_platform.studio import articles, gates, poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import LLMResponse
from content_platform.studio.preparation import fallback_reason
from tests.studio.test_articles_v4 import _article, _spec
from tests.studio.test_depth511 import draft


class CondenseTests(TestCase):
    cfg = SimpleNamespace(workspace_dir=Path("no-such-workspace"), pii_blocklist_file=None)

    def test_wechat_boundaries_are_separate_from_master_and_zhihu(self):
        for size in (1800, 2601, 3200):
            send = Mock(return_value=draft(size))
            _, _, report = articles._rewrite(send, self.cfg, "wechat", "demo", "订单", "", [])
            self.assertEqual(send.call_count, 1)
            self.assertTrue(report["passed"])
            self.assertEqual(report["gates"]["depth"]["chars"], size)
        for site, size in (("wechat", 1799), ("wechat", 3201), ("zhihu", 2801), ("master", 3001)):
            self.assertIn("word_count", gates.check_depth(draft(size).split("\n", 1)[1], site)["failures"])

    def mixed(self):
        lead = "汇总表怎么和小票核对？\n\n"
        checks = "## 核验\n1. 按原始订单号核对开票日期。\n2. 分开核查作废和已付记录。\n3. 比对每笔金额与实付记录。"
        table = "| 时间 | 金额 |\n| --- | --- |\n| 今天 | 102 元 |\n| 昨天 | 75 元 |"
        citation = "[核对材料](https://www.sqlite.org/eqp.html)"
        quote = "> 先确认编号属于同一张订单。"
        paragraphs = [f"先核对第{i}组收据的含税金额。" + "保留原件逐条核对每笔订单。" * 28 for i in range(7)]
        mixed = [f"## 复核第{i}组\n\n{p}\n\n{(citation, table, quote)[i % 3]}" for i, p in enumerate(paragraphs)]
        body = lead + "\n\n".join(mixed) + "\n\n" + checks
        filler = "先在副本核对商品名称与金额" * 100
        body = body.replace(citation, filler[:3250 - gates.body_chars(body)] + "。\n\n" + citation, 1)
        self.assertEqual(gates.body_chars(body), 3250)
        return body

    def test_mixed_sections_preserve_opening_table_quotes_and_sources(self):
        body = self.mixed()
        before = []
        def send(prompt, *, structured):
            if "只精简下面" not in prompt:
                return "# 复核退款顺序\n\n" + body
            self.assertIn("超出50字", prompt)
            self.assertIn("本轮压缩50字", prompt)
            rows = json.loads(prompt[prompt.index("["):])
            self.assertFalse(any(any(symbol in row for symbol in ("|", ">", "https", "##", "汇总表")) for row in rows))
            before.append(rows[0])
            rows[0] = rows[0][:-51] + "。"
            return json.dumps(dict(sections=rows))
        _, result, report = articles._rewrite(send, self.cfg, "wechat", "demo", "核对订单", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["gates"]["depth"]["chars"], 3200)
        self.assertEqual(gates._without_disclosure(result), body.replace(before[0], before[0][:-51] + "。", 1))

    def test_unsafe_compaction_is_retried_on_original_and_full_gates_still_block(self):
        body = self.mixed()
        attempts = []
        def send(prompt, *, structured):
            if not attempts:
                attempts.append("first")
                return "# 复核退款顺序\n\n" + body
            self.assertIn("只精简下面", prompt)
            rows = json.loads(prompt[prompt.index("["):])
            self.assertNotIn("我上周帮朋友", str(rows))
            attempts.append(rows.copy())
            rows[0] = "我上周帮朋友核对订单。" + rows[0][:-110] + "。"
            return json.dumps(dict(sections=rows))
        _, result, report = articles._rewrite(send, self.cfg, "wechat", "demo", "核对订单", "", [])
        self.assertFalse(result)
        self.assertFalse(report["gates"]["authenticity"]["passed"])
        self.assertFalse(fallback_reason({"gates": {"wechat_md": report}}))
        self.assertEqual(len(attempts), 3)
        self.assertEqual(attempts[1], attempts[2])

    def test_wechat_3523_keeps_overshort_edit_original_and_rechecks_the_rest(self):
        body = self.mixed()
        filler = "收到凭证后先核对订单号和金额" * 30
        body = body.replace("## 核验", filler[:273] + "。\n\n## 核验")
        self.assertEqual(gates.body_chars(body), 3523)
        kept = []
        def send(prompt, *, structured):
            if "只精简下面" not in prompt:
                self.assertIn("每段约95至105", prompt)
                return "# 复核退款顺序\n\n" + body
            self.assertIn("超出323字", prompt)
            self.assertIn("第1段原", prompt)
            rows = json.loads(prompt[prompt.index("["):])
            kept.append(rows[-1])
            return json.dumps(dict(sections=[r[:len(r)*3//5] + "。" for r in rows[:-1]] + [rows[-1][:22] + "。"]))
        _, result, report = articles._rewrite(send, self.cfg, "wechat", "demo", "订单", "", [])
        self.assertTrue(report["passed"])
        self.assertEqual(len(kept), 1)
        self.assertIn(kept[0], result)
        self.assertIn("102 元", result)
        self.assertLessEqual(gates.body_chars(result), 3200)

    def test_no_editable_prose_never_triggers_full_rewrite(self):
        body = "对不上小票怎么办？\n\n" + "".join(
            f"## 凭据第{i}组\n> " + "先保存凭据原件再核算费用。" * 80 + "\n\n" for i in range(4))
        body += "## 操作\n1. 对照记录核对金额。\n2. 将每份退单单独归档。\n3. 确认所有凭证齐全。"
        send = Mock(return_value="# 凭据复核\n\n" + body)
        _, result, report = articles._rewrite(send, self.cfg, "wechat", "demo", "订单", "", [])
        self.assertFalse(result)
        self.assertIn("word_count", report["gates"]["depth"]["hints"])
        self.assertEqual(fallback_reason({"gates": {"wechat_md": report}}), "content_gate_failed")
        self.assertEqual(send.call_count, 1)


class RejectedEditorialTests(TestCase):
    cfg = SimpleNamespace(workspace_dir=Path("no-such-workspace"), pii_blocklist_file=None)

    def test_exhausted_xhs_card_language_preserves_safety_veto(self):
        for unsafe in (False, True):
            with self.subTest(unsafe=unsafe), tempfile.TemporaryDirectory() as folder:
                data = _spec()
                data["cards"][0]["headline"] = "核查覆盖索引"
                if unsafe:
                    data["cards"][1]["footer"] = "我上周帮朋友核对订单"
                client, store = Mock(), Mock()
                store.record_job.return_value = "a" * 12
                client.complete.side_effect = [LLMResponse(text, "fixture", "test") for text in
                                               [_article("母稿"), *([json.dumps(data)] * 3)]]
                work = articles.produce_articles(
                    self.cfg, store, Path(folder), _defer=True, topic="检查重复订单", pillar="demo",
                    summary="", platforms=["xiaohongshu"], note_text="", calendar=True,
                    evidence_urls=[], kmm_note_ref="", include_admin_template=False,
                    voice=SimpleNamespace(raw_guide=""), date_str="2026-01-01", slug="test", client=client)
                self.assertFalse(work.ready)
                self.assertFalse(work.result["gate_passed"])
                self.assertEqual(client.complete.call_count, 4)
                report = work.result["gates"]["xiaohongshu"]
                self.assertFalse(report["gates"]["card_language"]["passed"])
                self.assertEqual("card_copy" in report["gates"], unsafe)
                self.assertNotIn("redacted_text", report)
                self.assertEqual(fallback_reason(work.result), "" if unsafe else "content_gate_failed")

    def test_xhs_local_repair_exhaustion_and_invalid_replay(self):
        data = _spec()
        data["body"] = "以下为本次演示记录。" + "请依次查看表格中的各个项目。" * 3 + data["body"]
        send = Mock(side_effect=[json.dumps(data), "{}", "{}"])
        title, rejected, report = articles._xhs(send, self.cfg, "demo", "检查重复订单", "")
        self.assertFalse(title or rejected or report["passed"])
        self.assertFalse(report["gates"]["opening_hook"]["passed"])
        self.assertEqual(send.call_count, 3)
        with self.assertRaisesRegex(ValueError, "checkpoint_invalid"):
            articles._xhs(send, self.cfg, "demo", "检查重复订单", "", replay=data)
        data = _spec()
        data["cards"][0]["headline"] = "核查覆盖索引"
        send = Mock(side_effect=[json.dumps(data), "{}", "{}"])
        with self.assertRaisesRegex(ValueError, "xhs_editorial_rejected"):
            articles._xhs(send, self.cfg, "demo", "检查重复订单", "")


class WechatCoverTests(TestCase):
    def test_unrelated_high_scoring_cover_needs_new_copy_and_picture(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = load_studio_config(workspace_dir=temp, env={})
            path = Path(temp) / "cover.png"
            Image.new("RGB", (900, 383), "white").save(path)
            layout = poster._html("wechat", path, "核对账单", "先核对实付金额", 0)
            self.assertNotIn("STUDIO LAB", layout)
            self.assertNotIn("#0b2038f5", layout)
            self.assertFalse(cover_quality.lint_visual_template_css(layout))
            responses = [dict(image_observed=True, relevant=ok, title_readable=True,
                              dimensions=dict.fromkeys(poster._DIM, 9)) for ok in (False, True)]
            designs = [dict(scene="Desk", headline="整理桌面", deck="从空桌面开始"),
                       dict(scene="Receipt", headline="核对账单", deck="先核对实付金额")]
            def compose(*args):
                Image.new("RGB", (900, 383), (args[-1], 100, 32)).save(path)
                return dict(passed=True, failures=[])

            with (patch.object(poster, "_brief", side_effect=designs) as brief,
                  patch.object(poster, "background", return_value={"source": "test"}) as draw,
                  patch.object(poster, "_compose", side_effect=compose),
                  patch.object(poster, "_visual", side_effect=responses) as review):
                result = poster.create_poster(cfg, "wechat", "核验已付款项", "办公桌", "核验付款", path)
                self.assertTrue(result["passed"])
                self.assertEqual(result["headline"], "核对账单")
                self.assertIn("整理桌面", brief.call_args.args[-1])
                self.assertIn("Receipt", draw.call_args.args[3])
                self.assertIn("核验已付款项", review.call_args.args[-1])
                self.assertFalse(result["attempts"][0]["checks"]["relevant"])


class ZhihuCoverTests(TestCase):
    def test_title_read_requires_matching_pixels_and_unchanged_confidence(self):
        image = Image.new("RGB", (1280, 720), "white")
        box = [80, 250, 600, 406]
        for text, confidence, ok in (("核对收据", 75, True), ("副本错误", 98, False), ("核对收据", 44, False)):
            evidence = {"words": [dict(text=text, confidence=confidence)]}
            with patch.object(cover_quality, "_run_ocr", return_value=evidence) as reader:
                self.assertIs(cover_quality.read_poster_title(image, "核对收据", box), ok)
                self.assertEqual(reader.call_count, 1 if ok else 3)
        with patch.object(cover_quality, "_run_ocr") as reader:
            self.assertFalse(cover_quality.read_poster_title(image, "核对收据", [0, 0, 500, 150]))
            reader.assert_not_called()

    def test_landscape_layout_and_independent_vetoes(self):
        with tempfile.TemporaryDirectory() as temp:
            cfg = load_studio_config(workspace_dir=temp, env={})
            path = Path(temp) / "zhihu" / "cover.png"
            path.parent.mkdir()
            Image.new("RGB", (1280, 720), "white").save(path)
            layout = poster._html("zhihu", path, "核对新收据", "按票号比对原件", 0)
            self.assertNotIn("STUDIO LAB", layout)
            self.assertNotIn("white-space:normal", layout)
            self.assertIn("核对新收据", layout)
            self.assertFalse(cover_quality.lint_visual_template_css(layout))
            responses = [dict(image_observed=True, relevant=True, title_readable=True,
                              dimensions=dict.fromkeys(poster._DIM, value)) for value in (7.5, 7.75, 7.5)]
            quality = [dict(passed=True, ocr=1, thumbnail=1, delivery_ocr=True, failures=[]) for _ in range(2)]
            quality.append(dict(passed=False, ocr=0, thumbnail=1, delivery_ocr=False, failures=["delivery_pixel_or_ocr"]))
            def compose(*args):
                Image.new("RGB", (1280, 720), (args[-1], 110, 60)).save(path)
                return quality[args[-1]]

            brief = dict(scene="Ceramic mug", headline="核对新收据", deck="按票号比对原件")
            with (patch.object(poster, "_brief", return_value=brief),
                  patch.object(poster, "background", return_value={"source": "test"}) as draw,
                  patch.object(poster, "_compose", side_effect=compose),
                  patch.object(poster, "_visual", side_effect=responses)):
                with self.assertRaisesRegex(ValueError, "poster_review_rejected"):
                    poster.create_poster(cfg, "zhihu", "标题", "摘要", "示例", path)
                self.assertEqual(len({c.args[3] for c in draw.call_args_list}), 3)
            review = json.loads(path.with_suffix(".review.json").read_bytes())
            self.assertEqual([r["score"] for r in review["attempts"]], [7.5, 7.75, 7.5])
            self.assertTrue(all(set(r["dimensions"]) == set(poster._DIM) for r in review["attempts"]))
            self.assertFalse(review["attempts"][-1]["delivery_ocr"])
            self.assertFalse(review["passed"])
