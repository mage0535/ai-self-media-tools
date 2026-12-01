"""Regression tests for d118:
1. WeChat adaptive cover layout_key compliance (no 'casebook' invalid key), angle-bracket URL normalization & HTML rendering, and removal of unverified cross-platform collection promises.
2. Pipeline humanize guard against dropping '示例推演' or '##' sections, _sync_draft_opening_metadata re-syncing meta['sections'] and article_recipe, and DraftGenerator._article_sections keeping real headings without fake padding.
3. Juejin/Zhihu content_blueprint operational user_pain (not raw boundaries) and platform-aware cta_plan, pre-generation input binding in strategy_brief, and explicit plan-only flags on non-WeChat knowledge card plans/recipes while keeping media_quality passing.
4. hot_viral_intelligence ADJACENT_PLATFORMS['shipinhao'] includes bilibili + douyin_ai for fallback_ready.
"""
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from content_platform.content_blueprint import build_content_blueprint
from content_platform.formatters import format_for_platform
from content_platform.generator import DraftGenerator
from content_platform.hot_viral_intelligence import BREAKDOWN_DIMENSIONS, build_hot_viral_intelligence
from content_platform.media_quality import validate_article_packet
from content_platform.pipeline import Pipeline
from content_platform.wechat_toolchain import (
    ALLOWED_ADAPTIVE_COVER_LAYOUTS,
    _build_packet_fields,
    _normalize_wechat_markdown_links,
    _write_brief,
)


def test_wechat_cover_layout_angle_links_and_cta_truthfulness(tmp_path: Path):
    assert _normalize_wechat_markdown_links("背景：<https://www.bilibili.com/video/BV1abc>") == "背景：https://www.bilibili.com/video/BV1abc"

    brief_path = tmp_path / "brief.md"
    _write_brief(brief_path, "会议纪要整理工作流", {"body": "## 一\n正文。\n\n## 二\n核对。\n\n## 三\n清单。"}, {})
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "公众号合集与知乎/掘金同专题继续查看" not in brief_text
    assert "Never invent column issue numbers" in brief_text

    packet = _build_packet_fields(
        {"topic": "会议纪要整理工作流", "brief": {"creative_combination": {"cover_style": "evidence_interface"}}},
        {"title": "会议纪要怎么整理才不漏项"},
        "## 一、问题\n正文。\n\n## 二、流程\n步骤。\n\n## 三、清单\n核对。",
        {"tool": "hermes_writer"},
        tmp_path,
    )
    assert packet["visual_template_selection"]["cover_layout_key"] == "evidence_interface"
    assert packet["cover_design"]["layout_key"] == "evidence_interface"
    assert packet["visual_template_selection"]["cover_layout_key"] in ALLOWED_ADAPTIVE_COVER_LAYOUTS

    packet_fallback = _build_packet_fields(
        {"topic": "会议纪要整理工作流", "brief": {}},
        {"title": "会议纪要怎么整理才不漏项"},
        "## 一、问题\n正文。\n\n## 二、流程\n步骤。\n\n## 三、清单\n核对。",
        {"tool": "hermes_writer"},
        tmp_path,
    )
    fk = packet_fallback["visual_template_selection"]["cover_layout_key"]
    assert fk in ALLOWED_ADAPTIVE_COVER_LAYOUTS
    assert fk != "casebook"
    assert packet_fallback["cover_design"]["layout_key"] == fk
    assert packet_fallback["cover_design"]["adaptive_cover_layout_policy_compliant"] is True

    ic = packet_fallback["growth_strategy"]["wechat_growth_playbook"]["interaction_conversion"]
    assert "公众号专题合集及知乎/掘金" not in ic["active_slot_cta_plan"]["cross_channel_handoff"]

    formatted = format_for_platform(
        {
            "title": "会议纪要怎么整理才不漏项",
            "body": "## 参考来源\n- 视频简介：<https://www.bilibili.com/video/BV1test?p=2&t=10>",
            "brief": {"sources": ["https://www.bilibili.com/video/BV1test?p=2&t=10"]},
            "draft_meta": {},
        },
        "wechat",
    )
    assert "&lt;https://" not in formatted["html"]
    assert '<a href="https://www.bilibili.com/video/BV1test?p=2&amp;t=10"' in formatted["html"]


def test_zhihu_humanize_preserves_walkthrough_and_syncs_sections():
    body_4 = (
        "## 先把工位规程变成能标注的动作\n第一部分详细说明输入与边界约束。" * 15
        + "\n\n## 模型识别动作，规则判断先后\n第二部分拆解动作识别与顺序规则。" * 15
        + "\n\n## 示例推演（非真实实测）：输入 → 易错初稿 → 复核修订\n输入示例：三工位视频；错判：漏序；人工复核修订：补核时间窗。" * 10
        + "\n\n## 逐段装配顺序核对表：把误报和漏报分开验\n第四部分给出完整核对清单与人工签字。" * 15
    )
    sections = DraftGenerator._article_sections(body_4, "视觉 AI 质检")
    assert len(sections) == 4
    assert [s["title"] for s in sections] == [
        "先把工位规程变成能标注的动作",
        "模型识别动作，规则判断先后",
        "示例推演（非真实实测）：输入 → 易错初稿 → 复核修订",
        "逐段装配顺序核对表：把误报和漏报分开验",
    ]

    item = {
        "title": "视觉AI质检验收",
        "body": body_4,
        "draft_meta": {
            "sections": [{"id": "section_1", "title": "旧标题", "role": "hook"}],
            "strategy_brief": {"topic_basis": "视觉 AI 质检"},
            "article_recipe": {
                "platform": "zhihu",
                "content_type": "long_article",
                "knowledge_card_summary": {"card_count": 3, "applied_to_rendered_images": False, "actual_delivery_asset_mode": "text_free_scene_illustrations_only"},
            },
        },
    }
    Pipeline._sync_draft_opening_metadata(item)
    assert len(item["draft_meta"]["sections"]) == 4
    assert item["draft_meta"]["article_recipe"]["structure_plan"]["section_count"] == 4
    assert item["draft_meta"]["article_recipe"]["knowledge_card_summary"]["applied_to_rendered_images"] is False

    # Verify humanize rejects rewrite that drops 示例推演 or drops a ## heading
    events = []

    class FakeStore:
        def record_event(self, job_id, ev, detail):
            events.append((job_id, ev, detail))

    pipe = object.__new__(Pipeline)
    pipe.config = {"generator": {"timeout": 60}}
    pipe.store = FakeStore()
    pipe._sync_draft_opening_metadata = Pipeline._sync_draft_opening_metadata
    pipe._validate_draft_structure = lambda _item: None

    gen_result_missing_section = {
        "ok": True,
        "title": "视觉AI质检验收",
        "body": (
            "## 先把工位规程变成能标注的动作\n" + "展开内容第一段。" * 120
            + "\n\n## 模型识别动作，规则判断先后\n" + "展开内容第二段。" * 120
            + "\n\n## 逐段装配顺序核对表：把误报和漏报分开验\n" + "展开内容第三段。" * 120
        ),
        "score": 60,
        "patterns_detected": {"ai_vocabulary": 1},
    }
    draft_item = {
        "title": "视觉AI质检验收",
        "body": body_4,
        "draft_meta": {"strategy": {"content_form": "long_article", "primary_platforms": ["zhihu"]}, "sections": sections},
    }
    with mock.patch("content_platform.humanizer.humanize_text", return_value=gen_result_missing_section):
        pipe._humanize_draft("job-zhihu-1", draft_item)
    assert "示例推演" in draft_item["body"]
    assert any(ev == "humanize_rejected_section_dropped" for _, ev, _ in events)


def test_juejin_blueprint_user_pain_cta_and_plan_only_cards():
    slot = {
        "platform": "juejin",
        "content_form": "technical_article",
        "scenario_contract": {
            "actor": "B2B制造企业获客负责人",
            "inputs": "点胶设备官网资料与产品手册参数",
            "process": "核对官网型号与适用胶材后再更新对外页面",
            "outcome": "确保对外口径与原文一致（待人工核验）",
            "boundaries": "岗位分工和步骤为拟议方案，原摘要未披露",
            "human_handoff": "由产品负责人核对具体型号、工艺条件和出处",
        },
        "source_brief": {"url": "https://juejin.cn/post/7001"},
        "evidence_refs": ["https://juejin.cn/post/7001"],
    }
    matrix = {"evidence_domain": "real_world_ai_implementation", "trend_evidence": {"samples": [{"url": "https://juejin.cn/post/7001"}]}}
    bp = build_content_blueprint("juejin", "制造企业 AI 获客复盘", slot, matrix)
    assert "原摘要未披露" not in bp["user_pain"]
    assert "原摘要未披露" not in bp["hook_plan"]["problem_or_boundary"]
    assert bp["hook_plan"]["unverified_boundary"] == "岗位分工和步骤为拟议方案，原摘要未披露"
    assert "公众号专题合集" not in bp["cta_plan"]["cross_channel_handoff"]
    assert "自查" in bp["cta_plan"]["reader_action"]

    bp_wc = build_content_blueprint("wechat", "制造企业 AI 获客复盘", dict(slot, platform="wechat"), matrix)
    assert "评论区" in bp_wc["cta_plan"]["reader_action"]
    assert "已上线" in bp_wc["cta_plan"]["cross_channel_handoff"]

    gen = DraftGenerator(config={})
    brief = {
        "platforms": ["juejin"],
        "bounded_model_input": {"stage": "generate", "contract_sha256": "abc123", "payload_sha256": "def456"},
    }
    context = {"trend_angle": "practical", "niche_report": {}}
    dm = {
        "strategy": {"primary_platforms": ["juejin"], "content_form": "technical_article"},
        "content_form": "technical_article",
        "sources": ["https://juejin.cn/post/7001"],
        "growth_strategy": {},
    }
    body = "## 一、背景\n正文。\n\n## 二、验证\n```python\nprint(1)\n```\n\n## 三、清单\n核对。"
    gen._attach_article_packet_evidence("制造企业 AI 获客复盘", brief, body, context, dm)
    assert dm["strategy_brief"]["full_ops_workflow"]["pre_generation_input_binding"]["payload_sha256"] == "def456"
    assert dm["knowledge_card_plan"]["applied_to_rendered_images"] is False
    assert dm["knowledge_card_plan"]["actual_delivery_asset_mode"] == "text_free_scene_illustrations_only"
    assert dm["image_text_card_recipe"]["applied_to_rendered_images"] is False
    assert dm["article_recipe"]["knowledge_card_summary"]["applied_to_rendered_images"] is False
    # Ensure media_quality still validates the non-WeChat article packet cleanly (with minimal cover/bg fields)
    dm["cover_design"].update({"title_text": "t", "title_present": True, "title_readable": True, "title_no_overflow": True, "manual_visual_review": "passed"})
    dm["body"] = body
    gate = validate_article_packet(dm)
    assert gate["gates"]["article_recipe"]["passed"] is True
    assert gate["gates"]["knowledge_card_recipe"]["passed"] is True
    assert gate["gates"]["embedded_knowledge_cards"]["passed"] is True


def test_shipinhao_hot_viral_adjacent_fallback():
    now_iso = datetime.now(timezone.utc).isoformat()
    bd = {dim: f"sample-{dim}" for dim in BREAKDOWN_DIMENSIONS}
    samples = [
        {
            "platform": "bilibili",
            "lane": "ai_application",
            "source": "bilibili_api",
            "canonical_url": "https://www.bilibili.com/video/BV1test",
            "author": "creatorA",
            "published_at": now_iso,
            "observed_at": now_iso,
            "views": 12000,
            "content_evidence": "真实产线排产案例",
            "breakdown": bd,
        },
        {
            "platform": "youtube",
            "lane": "ai_application",
            "source": "youtube_api",
            "canonical_url": "https://www.youtube.com/watch?v=abc123",
            "author": "creatorB",
            "published_at": now_iso,
            "observed_at": now_iso,
            "views": 8000,
            "content_evidence": "Factory scheduling demo",
            "breakdown": bd,
        },
    ]
    res = build_hot_viral_intelligence(
        target_platform="shipinhao",
        lane="ai_application",
        samples=samples,
        source_statuses={"bilibili_api": "ready", "youtube_api": "ready"},
    )
    assert res["status"] == "fallback_ready"
    assert res["evidence_grade"] == "B_cross_platform_content"
    assert res["strategy_context"]["not_target_platform_viral_proof"] is True
