"""Regression tests for d112:
1. WeChat format_for_platform binds digest/author/geo_tag, avoids duplicating '### 参考来源', and removes contradictory '无外部链接' when URLs are attached.
2. _wechat_digest skips short subtitle/column kickers and terminates comma-cut digests cleanly.
3. gzh_design._md_to_html handles bare '>' quote markers and strips Markdown checkbox brackets '[ ] ' / '[x] '.
4. generator._attach_article_packet_evidence honors blueprint creative_combination.cover_style and omits knowledge_cards from non-WeChat preflight_manifest.required_assets.
"""
from content_platform.formatters import _wechat_digest, format_for_platform
from content_platform.generator import DraftGenerator
from content_platform.gzh_design import THEME_COLORS, _md_to_html


def test_wechat_format_binds_metadata_and_deduplicates_sources_heading():
    job = {
        "title": "工厂 AI 质检怎么验收？先查那件没出结果的工件",
        "body": (
            "工业现场手记\n\n"
            "视觉质检工位上线前，先查清三类没出结果的工件再签字。\n\n"
            "## 参考来源\n本文仅基于公开视频简介（无外部链接）。"
        ),
        "brief": {"sources": ["https://www.bilibili.com/video/BV1test999"]},
        "draft_meta": {
            "hashtags": ["工业AI", "视觉质检"],
            "strategy_brief": {"seo_geo_intent": "工厂AI视觉质检验收"},
        },
    }
    out = format_for_platform(job, "wechat")
    assert out["digest"] == out["summary"]
    assert len(out["digest"]) <= 54
    assert "视觉质检工位" in out["digest"]
    assert not out["digest"].startswith("工业现场手记")
    assert out["author"] == "马吉克AI工作台"
    assert out["geo_tag"] == "工厂AI视觉质检验收"
    assert out["html"].count("参考来源") == 1
    assert "无外部链接" not in out["html"]
    assert "https://www.bilibili.com/video/BV1test999" in out["html"]


def test_gzh_design_strips_bare_quote_markers_and_checkbox_brackets():
    md = (
        "# 验收表\n\n"
        "> 说明第一行\n"
        ">\n"
        "> 说明第二行\n\n"
        "- [ ] 核对过站记录\n"
        "- [x] 核对复判签字\n"
    )
    html_out = _md_to_html(md, "验收表", THEME_COLORS["摸鱼绿"], "摸鱼绿")
    assert "<span leaf=\"\">&gt;</span>" not in html_out
    assert "<span leaf=\"\">></span>" not in html_out
    assert "[ ]" not in html_out
    assert "[x]" not in html_out
    assert "核对过站记录" in html_out
    assert "核对复判签字" in html_out


def test_generator_honors_cover_style_and_scopes_knowledge_cards_to_wechat():
    gen = DraftGenerator(config={})
    brief = {
        "platforms": ["juejin"],
        "creative_combination": {"cover_style": "before_after"},
    }
    context = {"trend_angle": "practical", "niche_report": {}}
    dm = {"strategy": {"primary_platforms": ["juejin"], "content_form": "technical_article"}, "content_form": "technical_article"}
    gen._attach_article_packet_evidence("飞书妙记会议纪要", brief, "## 第一步\n正文内容。\n\n## 第二步\n验证代码。\n\n## 第三步\n复核。", context, dm)
    assert dm["cover_design"]["layout_key"] == "before_after"
    assert "knowledge_cards" not in dm["preflight_manifest"]["asset_requirements"]["required_assets"]

    dm_wc = {"strategy": {"primary_platforms": ["wechat"], "content_form": "long_article"}, "content_form": "long_article"}
    gen._attach_article_packet_evidence("工厂AI质检", {"platforms": ["wechat"]}, "## 第一步\n正文。\n\n## 第二步\n表。\n\n## 第三步\n清单。", context, dm_wc)
    assert "knowledge_cards" in dm_wc["preflight_manifest"]["asset_requirements"]["required_assets"]


def test_wechat_digest_skips_short_kicker_and_ends_cleanly():
    body = "AI实战笔记\n\n视觉质检工位上线前，先把过站记录、判定记录和处置凭证对齐，再决定是否签字放行。"
    d = _wechat_digest("工厂 AI 质检怎么验收", body, limit=30)
    assert len(d) <= 30
    assert not d.startswith("AI实战笔记")
    assert d.endswith("。")
