"""Isolated editorial contract tests. No external image, model or publishing calls."""
import hashlib
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageDraw

from content_platform.studio import article_panels, articles, articles_visuals, cards, composer, diagrams, draft_media, gates, poster
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.llm import LLMResponse
from content_platform.studio.media import inject_png_text_metadata
from content_platform.studio.playbooks import get_playbook
from content_platform.studio.templates import render_wechat_html


def _png(number, width=960, height=540):
    image = Image.new("RGB", (width, height), "ivory")
    ImageDraw.Draw(image).rectangle((10, 10, width // 2 + number * 4, height - 10), fill="teal")
    buf = BytesIO()
    image.save(buf, "PNG")
    return inject_png_text_metadata(buf.getvalue(), {"AI-Assisted": "true", "Standard": "GB-45438-2025"})


_SQLITE_SOURCE = "https://www.sqlite.org/eqp.html"


def _article(name):
    intro = f"# {name}的订单复核\n\n订了两次，怎么找出多出来的那一笔？\n\n"
    sections = []
    for i in range(5):
        section = f"## 对照第{i + 1}组输出\n\n"
        for j in range(7 if name == "母稿" else 6):
            section += (
                f"观察{name}第{i + 1}组第{j + 1}次整理的订单，分别写下日期、金额和编号。"
                "对照原始小票。两件商品即便价格一样，店铺和下单日期也可能不同。"
                "先核对再删除。\n\n"
            )
        sections.append(section)
    return intro + "".join(sections) + "```sql\nSELECT 1;\n```\n\n| 维度 | 实例 |\n| --- | --- |\n| 排序 | 倒序 |\n| 数量 | 五行 |\n\n" + _SQLITE_SOURCE


def _plan():
    return dict(architecture=2, steps=["筛选样本", "对照小票", "核对结果"], pictures=[
        {"section": 4, "prompt": "Arrange two trays of sampled invoice slips in a brass filing cabinet with one row withdrawn.",
         "caption": "在筛选结果里定位订单"},
        {"section": 1, "prompt": "Split view showing an unsorted stack of records on the left and sorted compartments on the right.",
         "caption": "随手堆放与按日期整理后的小票对比"},
    ])


def _spec():
    return {
        "titles": ["怎样检查重复订单", "检查排序步骤", "用小票核对订单"],
        "body": "订单重复了，怎么查？\n1. 检查两张小票上的商品是否一致。\n2. 按时间先后排好订单。\n3. 核对小票和订单上的编号。",
        "steps": ["筛选订单", "找出小票", "对照编号"], "tags": ["#购物"],
        "cards": [dict(kind=kind, index=i + 1, headline="如何检查重复订单", kicker="生活笔记", footer="对照样本",
                       subtitle="对照小票编号", bullets=[f"核对第{n}个样本" for n in range(ct)],
                       left_title="整理前", right_title="整理后")
                  for i, (kind, ct) in enumerate(zip(("cover", "steps", "diagram", "comparison", "checklist"),
                                                     (0, 3, 2, 4, 3)))],
    }


def _judgment(passed=True):
    return dict(model="gpt-6.2-sol", passed=passed, image_observed=True, reason="观察到样例对照", score=0.94 if passed else 0.35,
                observed_subject="小票与订单", topic_relation="说明小票和订单之间的关系")


class ArticleTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = load_studio_config(workspace_dir=tmp.name, env={})
        self.poster = self.enterContext(patch.object(poster, "create_poster", side_effect=self._cover))
        self.images = self.enterContext(patch.object(poster, "background", side_effect=self._photo))
        self.review = self.enterContext(patch.object(poster, "review_relevance", return_value=_judgment()))
        self.enterContext(patch.object(diagrams, "render_html_batch", return_value=[_png(1)]))
        self.render = self.enterContext(patch.object(article_panels, "render_html_batch",
                                        side_effect=lambda items: [_png(self.render.call_count + 9, 1600, 900)]))
        client = self.enterContext(patch.object(composer, "StudioLLMClient"))
        self.complete = client.return_value.complete

    def _cover(self, config, platform, headline, subtitle, topic, output):
        book = get_playbook(platform)
        output.write_bytes(_png(0, book["width"], book["height"]))
        receipt = dict(path=str(output), passed=True, score=9.0, width=book["width"], height=book["height"],
                       platform=platform, model="gpt-6.2-sol", attempts=[{"score": 9.0}], image_observed=True,
                       relevant=True, title_readable=True, score_passed=True,
                       checks=dict(score_passed=True, image_observed=True, relevant=True, title_readable=True,
                                   local_quality_passed=True, review_available=True),
                       quality={"passed": True, "failures": []},
                       dimensions=dict.fromkeys(("composition", "lighting", "typography", "integrity"), 9.0),
                       sha256=hashlib.sha256(output.read_bytes()).hexdigest())
        output.with_suffix(".review.json").write_text(json.dumps(receipt))
        return receipt

    def _photo(self, config, platform, topic, prompt, output, *, skip_stock=False):
        output.write_bytes(_png(self.images.call_count + 1))
        return dict(source="cloudflare", path=str(output))

    def _compose(self, platform, *raw):
        self.complete.side_effect = [LLMResponse(r, "test", "fixture") for r in raw]
        return composer.compose_master_and_adaptations(
            self.cfg, topic="怎么核对重复订单", platforms=[platform], use_llm=True,
            evidence_urls=[_SQLITE_SOURCE] if platform == "zhihu" else ())

    def test_zhihu_calendar_slot_gets_scoped_source_and_rejects_unsupported_links(self):
        topic = "周报里待确认的事怎样用 AI 查错？"
        source = articles._ACCURACY_SOURCE
        raw = _article("观点")
        good = raw.replace(_SQLITE_SOURCE, f"重要信息应回到可靠来源核实。[帮助中心]({source})。")
        self.complete.side_effect = [LLMResponse(r, "test", "fixture") for r in (
            _article("母稿").replace(_SQLITE_SOURCE, ""), raw, good.replace("| 数量 | 五行 |", ""),
            good, json.dumps(_plan()))]
        result = composer.compose_master_and_adaptations(self.cfg, topic=topic, platforms=["zhihu"], use_llm=True)
        self.assertTrue(result["gate_passed"], result["gates"]["zhihu"]["gates"]["native_editorial"])
        self.assertEqual(result["evidence_urls"], [source])
        prompts = [call.kwargs["user_prompt"] for call in self.complete.call_args_list]
        self.assertIn(source, prompts[1])
        self.assertIn("不可作为模拟案例", prompts[1])
        self.assertIn("删除资料中没有的链接", prompts[2])
        self.assertIn("至少两行数据的 Markdown 对比表", prompts[3])
        self.assertIn(source, (Path(result["bundle_dir"]) / "zhihu.md").read_text())

    def test_zhihu_requires_relevant_evidence_even_if_model_supplies_url(self):
        privacy = gates.EnterprisePIIGate(None)
        self.assertEqual(articles._zhihu_material("AI 误判", [_SQLITE_SOURCE], privacy), ([_SQLITE_SOURCE], ""))
        for topic in ("纸袋如何收纳", "AI 绘制风景", "怎样核对收据"):
            self.assertEqual(articles._zhihu_material(topic, [], privacy), ([], ""))
        self.complete.side_effect = [LLMResponse(_article("母稿"), "test", "fixture")]
        result = composer.compose_master_and_adaptations(self.cfg, topic="纸袋如何收纳", platforms=["zhihu"], use_llm=True)
        self.assertFalse(result["gate_passed"])
        self.complete.assert_not_called()
        self.assertEqual(result["error"], "zhihu_evidence_required")
        self.assertIn("zhihu_evidence_required", result["gates"]["zhihu"]["gates"]["article_generation"]["hints"])
        self.poster.assert_not_called()

    def test_zhihu_rejects_invented_address_or_missing_citation_despite_valid_table(self):
        for invalid in ("", _SQLITE_SOURCE + "/unexpected", "[外部](" + articles._ACCURACY_SOURCE + ")"):
            raw = _article("观点").replace(_SQLITE_SOURCE, invalid)
            result = self._compose("zhihu", _article("母稿"), raw, raw, raw)
            self.assertFalse(result["gate_passed"])
            self.assertFalse(result["gates"]["zhihu"]["gates"]["native_editorial"]["passed"])
        self.poster.assert_not_called()

    def test_rewrite_single_account_and_all_assets_are_bound(self):
        result = self._compose("wechat", "内容不足", _article("母稿"), _article("读者"), json.dumps(_plan()))
        self.assertTrue(result["gate_passed"])
        self.assertFalse(result["offline_only"])
        self.assertIn("质检", self.complete.call_args_list[1].kwargs["user_prompt"])
        self.assertEqual(set(result["assets"]), {"wechat"})
        self.poster.assert_called_once()
        self.assertEqual(self.images.call_count, 2)
        self.assertEqual(self.review.call_count, 3)
        assets = result["assets"]["wechat"]
        root = Path(result["bundle_dir"])
        body = (root / "wechat.md").read_text()
        cover, images, rich = draft_media.article_files(root, "wechat", result["wechat_title"], body, assets)
        self.assertEqual(cover, root / "wechat/cover.png")
        arguments = dict(platform="wechat", title=result["wechat_title"], body=body, cover=cover,
                         images=images, bundle=result)
        review = gates.audit_article_delivery(self.cfg, **arguments)
        self.assertTrue(review.passed, review.gates["art_and_cover"]["findings"])
        images[1].write_bytes(_png(7))
        self.assertFalse(gates.audit_article_delivery(self.cfg, **arguments).passed)
        self.assertEqual([p.name for p in images], ["section-02.png", "diagram.png", "section-01.png"])
        self.assertIn('leaf="">01 ', rich)
        self.assertIn('leaf="">02 ', rich)
        self.assertEqual(assets["word_count"], gates.body_chars(body))
        self.assertGreaterEqual(assets["word_count"], 1800)
        self.assertFalse((root / "zhihu.md").exists())
        with self.assertRaises(PolicyViolationError):
            draft_media.article_files(root, "wechat", result["wechat_title"], body + "篡改", assets)

    def test_short_master_and_zhihu_keep_only_complete_new_sections(self):
        def split(name):
            chunks = _article(name).split("## ")
            initial = "## ".join([*chunks[:3], chunks[-1]])
            additions = ["## " + chunk for chunk in chunks[3:5]]
            return initial, additions
        master, sections = split("母稿")
        zhihu, more = split("知乎")
        result = self._compose("zhihu", master, sections[0], "".join(sections),
                               zhihu, "".join(more), json.dumps(_plan()))
        self.assertTrue(result["gate_passed"])
        for name, low, high in [("master_draft", 2200, 3000), ("zhihu", 1800, 2800)]:
            text = (Path(result["bundle_dir"]) / (name + ".md")).read_text()
            self.assertLessEqual(low, gates.body_chars(text))
            self.assertLessEqual(gates.body_chars(text), high)
            self.assertEqual(text.count("## 对照第3组输出"), 1)
            self.assertIn("## 对照第4组输出", text)
            self.assertIn("SELECT 1;", text)
            self.assertLess(text.index("## 对照第4组输出"), text.index("## 对照第5组输出"))

    def test_invalid_or_unavailable_copy_cannot_trigger_artwork(self):
        result = self._compose("juejin", *(["# 无法交付\n不足"] * 3))
        self.assertFalse(result["gate_passed"])
        self.assertFalse(result["gates"]["master_draft"]["gates"]["depth"]["passed"])
        self.poster.assert_not_called()
        self.images.assert_not_called()
        blocked = composer.compose_master_and_adaptations(self.cfg, topic="实操", use_llm=False)
        self.assertFalse(blocked["gate_passed"])
        self.assertFalse(blocked["offline_only"])

    def test_technical_panel_uses_verbatim_source_and_escapes_markup(self):
        source = "```sql\nCREATE INDEX by_key ON t(a, b);\nSELECT b FROM t WHERE a < 5;\n```\n"
        entry = {"extracts": article_panels.extracts(source)}
        rows = article_panels.select(entry, ["捏造结论", 2], False)
        self.assertTrue(all(t in source for _, t in rows))
        photo = self.cfg.workspace_dir / "photo.png"
        photo.write_bytes(_png(3))
        article_panels.render_panel(photo, photo.with_name("panel.png"), "范围查询", rows, False)
        markup = self.render.call_args.args[0][0][0]
        self.assertIn("CREATE INDEX by_key ON t(a, b);", markup)
        self.assertIn("WHERE a &lt; 5;", markup)
        self.assertNotIn("捏造", markup)

    def test_mismatch_regenerates_and_missing_observation_blocks(self):
        self.review.side_effect = [_judgment(), _judgment(False), _judgment(), _judgment()]
        first = self._compose("juejin", _article("母稿"), _article("技术"), json.dumps(_plan()),
                              json.dumps({"evidence": [2, 3]}))
        self.assertIn("观察到样例对照", self.complete.call_args_list[-1].kwargs["user_prompt"])
        self.assertTrue(first["gate_passed"])
        self.assertEqual(self.images.call_count, 3)
        self.review.side_effect = [_judgment(), {"passed": True, "score": 1.0}, {"passed": True, "score": 1.0}]
        second = self._compose("zhihu", _article("母稿"), _article("观点"), json.dumps(_plan()))
        self.assertFalse(second["gate_passed"])
        self.assertNotIn("zhihu", second["assets"])
        self.assertEqual(self.review.call_count, 7)

    def test_diagram_is_replanned_if_semantic_review_fails(self):
        self.review.side_effect = [_judgment(False), _judgment(), _judgment(), _judgment()]
        update = {"steps": ["汇总订单", "定位商户", "检查排序"]}
        result = self._compose("juejin", _article("母稿"), _article("实验"),
                               json.dumps(_plan()), json.dumps(update))
        self.assertTrue(result["gate_passed"])
        self.assertIn("定位商户", Path(result["diagram_svg"]).read_text())
        self.assertEqual(self.review.call_count, 4)

    def test_identical_pixels_are_rejected_despite_different_metadata(self):
        def duplicate(config, platform, topic, prompt, output, *, skip_stock=False):
            output.write_bytes(inject_png_text_metadata(_png(6), {"attempt": str(self.images.call_count)}))
            return {"source": "cloudflare", "path": str(output)}
        self.images.side_effect = duplicate
        result = self._compose("zhihu", _article("母稿"), _article("观点"), json.dumps(_plan()))
        self.assertFalse(result["gate_passed"])
        self.assertEqual(self.images.call_count, 3)

    def test_reviewed_carousel_cover_is_identical_and_no_production_fallback(self):
        result = self._compose("xiaohongshu", _article("母稿"), json.dumps(_spec()))
        self.assertTrue(result["gate_passed"])
        cover = Path(result["bundle_dir"]) / "xiaohongshu/cover.png"
        with patch.object(cards, "render_html_batch", return_value=[_png(i, 1080, 1440) for i in range(1, 5)]):
            pack = cards.render_xhs_carousel(self.cfg, result, cover_path=cover)
        self.assertEqual(len(pack["cards"]), 5)
        copied = Path(pack["cards"][0])
        self.assertEqual(copied.read_bytes(), cover.read_bytes())
        self.assertEqual(copied.with_suffix(".review.json").read_bytes(), cover.with_suffix(".review.json").read_bytes())
        with self.assertRaises(PolicyViolationError):
            cards.render_xhs_carousel(self.cfg, result, cover_path=cover, prefer_playwright=False)
        with self.assertRaises(RuntimeError):
            diagrams.render_excalidraw_diagram(["第一", "第二"], "流程", cover.parent / "x.svg",
                                              png_path=cover.parent / "x.png", prefer_playwright=False)

    def test_wechat_markup_does_not_inject_tags_or_unsafe_links(self):
        rich = render_wechat_html('## 标题<script>坏</script>\n\n[链接](javascript:alert)\n\n```sql\nSELECT 1;\n```')
        self.assertIn("<pre", rich)
        self.assertNotIn("<script>", rich)
        self.assertNotIn('href="javascript:', rich)

    def test_xhs_slots_only_repair_missing_and_overlong_text(self):
        slots = {key: f"核查{i}项" for i, key in enumerate(articles._SLOT_LIMITS)}
        slots["body"] = _spec()["body"]
        slots["comparison_bullet_4"] = "说明" * 18
        del slots["diagram_footer"]
        fix = {"comparison_bullet_4": "验证结果行数", "diagram_footer": "核对计划",
               "cover_headline": "不要改动既有标题"}
        result = self._compose("xiaohongshu", _article("母稿"), json.dumps(slots), json.dumps(fix))
        self.assertTrue(result["gate_passed"])
        spec = json.loads((Path(result["bundle_dir"]) / "xiaohongshu_spec.json").read_text())
        self.assertEqual(spec["cards"][0]["headline"], slots["cover_headline"])
        self.assertEqual(spec["cards"][2]["footer"], "核对计划")
        self.assertEqual(spec["cards"][3]["bullets"][-1], "验证结果行数")
        self.assertEqual([len(c.get("bullets", [])) for c in spec["cards"]], [0, 3, 2, 4, 3])
        requested = self.complete.call_args.kwargs["user_prompt"].split("本轮只填写下列键：")[-1]
        self.assertEqual(set(json.loads(requested)), {"comparison_bullet_4", "diagram_footer"})

    def test_xhs_does_not_pad_or_truncate_invalid_nodes(self):
        slots = {key: "核对样本" for key in articles._SLOT_LIMITS}
        slots.update(node_1="逐个对照多个字段再核查", body=_spec()["body"])
        result = self._compose("xiaohongshu", _article("母稿"), *([json.dumps(slots)] * 3))
        self.assertFalse(result["gate_passed"])
        self.poster.assert_not_called()

    def test_conflict_replans_only_the_diagram_in_free_sections(self):
        plan = _plan()
        plan["pictures"][0]["section"] = 2
        plan["pictures"][1]["section"] = 4
        revisions = iter([plan, {"architecture": 3, "steps": ["检查输入", "核对结果", "还原数据"]}])
        prompts = []

        def request(prompt, **kw):
            prompts.append(prompt)
            return json.dumps(next(revisions))
        _, idx, _, pics = articles_visuals._direction(request, self.cfg, "查询", _article("文章"))
        self.assertEqual(idx, 3)
        self.assertEqual(pics, plan["pictures"])
        options = json.loads(prompts[-1].split("可选小节：")[-1])
        self.assertEqual(set(options), {"1", "3", "5"})

    def test_oversize_flow_node_aborts_image_generation(self):
        plan = _plan()
        plan["steps"][0] = "没有得到压缩的超长节点"
        with self.assertRaises(ValueError):
            articles_visuals._direction(lambda *a, **kw: json.dumps(plan), self.cfg, "测试", _article("模板"))

    def test_plan_cannot_use_one_section_twice(self):
        bad = _plan()
        bad["pictures"][0]["section"] = 2
        with self.assertRaises(ValueError):
            articles_visuals._direction(lambda *a, **kw: json.dumps(bad), self.cfg, "测试", _article("模板"))
