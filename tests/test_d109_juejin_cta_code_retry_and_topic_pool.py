from content_platform.generator import DraftGenerator
from content_platform.overnight_batch import build_due_tasks


def test_generator_does_not_append_duplicate_chinese_cta_when_body_ends_with_question():
    gen = DraftGenerator({"provider": "fallback"})
    body = (
        "## 问题背景\n客服接管率虚高时，先核对人工介入记录。\n\n"
        "## 核验步骤\n先抽查未转人工但二次进线的会话，再核对升级队列。\n\n"
        "你们团队现在是怎么区分有效接管和漏转人工的？"
    )
    context = {
        "language": "zh",
        "trend_stage": "hot",
        "trend_angle": "workflow",
        "reference_titles": [],
        "style": {"cta": "欢迎留言补充你的复核口径，也可以收藏本文备用。", "opening_patterns": []},
        "source_summary": "",
        "source_catalog": [],
        "topic_clusters": [],
        "niche_report": {},
        "viral_score": {},
        "viral_growth_report": {},
        "strategy": {"primary_platforms": ["juejin"], "content_form": "technical_article", "asset_plan": ["cover", "content_images"]},
        "image_prompt": "",
        "video_prompt": "",
        "hashtags": [],
    }
    res = gen._normalize(
        {
            "title": "电商 AI 客服接管率怎么查",
            "body": body,
            "cta": "欢迎在评论区聊聊你们怎么查漏转人工？",
        },
        context,
        "hermes-cli",
        topic="电商 AI 客服接管率",
        brief={},
    )
    assert "欢迎在评论区聊聊你们怎么查漏转人工" not in res["body"]
    assert res["body"].count("？") == 1


def test_juejin_code_retry_helper_detects_missing_fence():
    ctx_juejin = {"strategy": {"primary_platforms": ["juejin"]}}
    ctx_zhihu = {"strategy": {"primary_platforms": ["zhihu"]}}
    assert DraftGenerator._juejin_draft_needs_code_retry({"body": "纯文字没有代码块"}, ctx_juejin) is True
    assert DraftGenerator._juejin_draft_needs_code_retry({"body": "示例：\n```python\nprint(1)\n```"}, ctx_juejin) is False
    assert DraftGenerator._juejin_draft_needs_code_retry({"body": "纯文字没有代码块"}, ctx_zhihu) is False


def test_overnight_batch_reserved_directions_by_platform_allows_same_day_same_platform_retry():
    slots = [
        {"platform": "wechat", "content_form": "long_article", "estimate_minutes": 20},
        {"platform": "kuaishou", "estimate_minutes": 30},
    ]
    cands = [
        {"title": "客服知识库工单分流规范", "direction": "office_automation_wx1", "source": "wechat", "score": 10},
        {"title": "销售报价审批自动对账流程", "direction": "office_automation_ks2", "source": "kuaishou", "score": 9},
    ]
    prepared = build_due_tasks(
        slots,
        items=cands,
        source_report=[{"source": "wechat", "status": "ok"}, {"source": "kuaishou", "status": "ok"}],
        rank_for_platform=lambda p, items, slot: list(cands),
        growth_strategy_status={"wechat": {"status": "ok"}, "kuaishou": {"status": "ok"}},
        strict_trend_evidence=False,
        trend_evidence_mode="off",
        reserved_directions=set(),
        reserved_directions_by_platform={
            "wechat": {"office_automation_ks2"},
            "kuaishou": {"office_automation_wx1"},
        },
    )
    by_plat = {t["platform"]: t for t in prepared["tasks"]}
    assert by_plat["wechat"]["topic"] == "客服知识库工单分流规范"
    assert by_plat["kuaishou"]["topic"] == "销售报价审批自动对账流程"


def test_overnight_batch_caches_ineligible_reason_across_lanes():
    slots = [
        {"platform": "juejin", "estimate_minutes": 20},
        {"platform": "wechat", "estimate_minutes": 20},
    ]
    cands = [
        {"title": "无场景标题党", "source": "juejin", "score": 5},
    ]

    def analyzer(platform, cand, slot):
        cand["ineligible_reason"] = "仅介绍概念，无具体岗位任务"
        return None

    prepared = build_due_tasks(
        slots,
        items=cands,
        source_report=[{"source": "juejin", "status": "ok"}],
        rank_for_platform=lambda p, items, slot: [dict(c) for c in cands],
        growth_strategy_status={"juejin": {"status": "ok"}, "wechat": {"status": "ok"}},
        strict_trend_evidence=False,
        trend_evidence_mode="off",
        topic_analyzer=analyzer,
        topic_analysis_workers=2,
    )
    by_plat = {t["platform"]: t for t in prepared["tasks"]}
    assert by_plat["juejin"]["ineligible_reasons"] == ["仅介绍概念，无具体岗位任务"]
    assert by_plat["wechat"]["ineligible_reasons"] == ["仅介绍概念，无具体岗位任务"]
