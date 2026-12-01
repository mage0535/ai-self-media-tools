"""Regression tests for d111:
1. Empty weekdays: [] and enabled: False properly defer slots (stopping wechat tietu accidental runs).
2. reserved_topics_by_platform blocks cross-platform same-day topic reuse while allowing same-platform retries.
3. _fit_wechat_title avoids mid-sentence truncation ('...怎么') and build_wechat_title_candidates avoids ASCII splits ('AI' -> 'A').
4. _sync_draft_opening_metadata syncs final title into cover_design, title_candidates, and wechat_image_post_plan, and records humanizer execution.
5. gzh_design._md_to_html renders Markdown pipe tables as inline-CSS <table> and strips stray unmatched '**'.
6. formatters._trim_at_sentence terminates comma-trimmed XHS lines with '。'; format_for_platform('wechat') appends visible verified source URLs and SEO hashtags.
"""
from content_platform.formatters import _inline_wechat_md, _trim_at_sentence, format_for_platform
from content_platform.gzh_design import THEME_COLORS, _fmt, _md_to_html
from content_platform.overnight_batch import _topic_identity, build_due_tasks
from content_platform.pipeline import Pipeline
from content_platform.wechat_toolchain import _fit_wechat_title, _safe_prefix, build_wechat_title_candidates


def test_empty_weekdays_and_disabled_slot_defer():
    slots = [
        {"platform": "wechat", "stage": "tietu", "content_form": "image_text_post", "weekdays": []},
        {"platform": "wechat", "stage": "disabled_slot", "content_form": "long_article", "enabled": False, "weekdays": [0, 1, 2, 3, 4, 5, 6]},
    ]
    res = build_due_tasks(
        slots,
        items=[],
        source_report=[],
        rank_for_platform=lambda p, items, raw: [],
        weekday=1,
    )
    assert len(res["tasks"]) == 2
    assert res["tasks"][0]["state"] == "deferred"
    assert res["tasks"][0]["reason"] == "not scheduled for this weekday"
    assert res["tasks"][1]["state"] == "deferred"
    assert res["tasks"][1]["reason"] == "slot disabled"


def test_reserved_topics_by_platform_blocks_cross_platform_same_day_reuse():
    t1 = {"title": "CRM 与 ERP 数据分散，AI 销售周报怎样做到可核对？", "source": "juejin", "score": 90}
    t2 = {"title": "产线视觉离线模型验收清单：逐件复核怎么落地", "source": "bilibili", "score": 80}
    id1 = _topic_identity(t1)
    slots = [
        {"platform": "zhihu", "content_form": "evidence_answer", "weekdays": [1]},
        {"platform": "wechat", "content_form": "long_article", "weekdays": [1]},
    ]
    # Simulate zhihu already reserved t1 earlier today, so wechat must NOT reuse t1, while zhihu MAY retry t1.
    res = build_due_tasks(
        slots,
        items=[t1, t2],
        source_report=[{"source": "juejin", "status": "ok"}, {"source": "bilibili", "status": "ok"}],
        rank_for_platform=lambda p, items, raw: list(items),
        weekday=1,
        reserved_topics_by_platform={"wechat": {id1}},
    )
    by_plat = {t["platform"]: t for t in res["tasks"]}
    assert by_plat["zhihu"]["topic"] == t1["title"]
    assert by_plat["wechat"]["topic"] == t2["title"]


def test_fit_wechat_title_no_mid_sentence_truncation_and_safe_candidates():
    bad_title = "模型能跑，质检就能签字吗？昇腾310离线验收怎么做"
    fitted = _fit_wechat_title(bad_title)
    assert len(fitted.replace(" ", "")) <= 24
    assert not fitted.endswith("怎么")
    assert "昇腾310" in fitted
    assert fitted == "质检就能签字吗？昇腾310离线验收怎么做"

    # When no short lead-in exists, preserve complete question mark or trim dangling tail cleanly.
    long_q = "工业质检模型离线部署后为什么不能直接放行？三步核对"
    fitted_q = _fit_wechat_title(long_q)
    assert len(fitted_q.replace(" ", "")) <= 24
    assert fitted_q.endswith("？")

    # Never split 'AI' into 'A' in candidate alternatives.
    assert _safe_prefix("以“智”取胜，带你看看AI如何让工业质检更智能", 12) == "以“智”取胜，带你看看"
    cands = build_wechat_title_candidates("以“智”取胜，带你看看AI如何让工业质检更智能！")
    assert cands[0]["selected"] is True
    assert all("带你看看A：" not in c["candidate"] and "带你看看A为什么" not in c["candidate"] for c in cands)


def test_sync_draft_opening_metadata_syncs_cover_and_title_candidates():
    item = {
        "title": "质检就能签字吗？昇腾310离线验收怎么做",
        "body": "（以下为演示设例，非实测记录）模型跑通不等于产线能签字。\n\n## 第一步\n核对标注。",
        "draft_meta": {
            "hook": "stale hook",
            "opening_hook": "stale opening",
            "humanization_plan": {"hook": "stale", "applied_humanizer_patterns": []},
            "cover_design": {"title_text": "以“智”取胜，带你看看AI如何让工业质检更智能！", "visual_subject": "old", "hook": "stale"},
            "title_candidates": [{"candidate": "以“智”取胜，带你看看AI如何让工业质检更智能！", "selected": True}],
            "wechat_image_post_plan": {"source_article_title": "old"},
        },
    }
    Pipeline._sync_draft_opening_metadata(item, applied_patterns=[])
    meta = item["draft_meta"]
    assert meta["cover_design"]["title_text"] == item["title"]
    assert meta["title_candidates"][0]["candidate"] == item["title"]
    assert meta["title_candidates"][0]["selected"] is True
    assert meta["wechat_image_post_plan"]["source_article_title"] == item["title"]
    assert meta["humanization_plan"]["humanizer_executed"] is True
    assert meta["humanization_plan"]["applied_humanizer_patterns"] == ["natural_rhythm_verified_clean"]


def test_gzh_design_renders_markdown_tables_and_strips_stray_asterisks():
    md = (
        "# 昇腾310离线验收清单\n\n"
        "## 核对表\n\n"
        "| 环节 | **核对项** | 责任人 |\n"
        "|---|---|---|\n"
        "| 模型转换 | 检查输入尺寸** | 算法工程师 |\n"
        "| 产线复判 | 逐件记录漏检 | 质检组长 |\n"
    )
    html_out = _md_to_html(md, "昇腾310离线验收清单", THEME_COLORS["摸鱼绿"], "摸鱼绿")
    assert "<table " in html_out
    assert "<thead" in html_out and "<tbody" in html_out
    assert "| 环节 |" not in html_out
    assert "**" not in html_out
    assert "<strong>核对项</strong>" in html_out
    assert _fmt("栏目名**") == "栏目名"
    assert _inline_wechat_md("栏目名**") == "栏目名"


def test_xhs_comma_trim_ends_with_period_and_wechat_html_includes_sources_and_tags():
    text = "先核对目标线速和相机采样频率，再核对边缘有没有盲区，最后检查强反光下是否漏报"
    trimmed = _trim_at_sentence(text, 30)
    assert trimmed.endswith("。")

    job = {
        "title": "质检就能签字吗？昇腾310离线验收怎么做",
        "body": "正文第一段。\n\n## 第一步\n逐件复核。",
        "brief": {"sources": ["https://www.bilibili.com/video/BV1test12345"]},
        "draft_meta": {"hashtags": ["工业AI", "昇腾310", "质检验收"]},
    }
    out = format_for_platform(job, "wechat")
    assert "https://www.bilibili.com/video/BV1test12345" in out["html"]
    assert "#工业AI" in out["html"]
