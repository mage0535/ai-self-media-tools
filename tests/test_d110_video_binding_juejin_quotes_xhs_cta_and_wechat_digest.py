from pathlib import Path

from content_platform.formatters import XHS_TEXT_LIMIT, _note_text, _wechat_digest
from content_platform.generator import DraftGenerator
from content_platform.wechat_toolchain import _fit_wechat_title


def test_xhs_note_text_promotes_specific_question_before_wrapup_sentence_over_generic_cta():
    body = (
        "## 规则和模型看同一段料\n"
        "对照验收时，让规则和模型读取同一批完整图像，各自输出判定和坐标。\n\n"
        "## 规则与模型对照验收表\n"
        "| 验收项 | 判法与异常处置 | 并排记录 |\n"
        "| --- | --- | --- |\n"
        "| 漏检率 | 漏报单元÷复核有异物单元 | 规则（待填）；模型（待填） |\n\n"
        "## 别拿复核样本替整线背书\n"
        "若只多挑了报警密集区复核，就把结论限定在这批样本，不直接外推到整卷。\n\n"
        "下次验收可以先问一句：**双方都没报警的那段料，谁复核过，怎么定位回去？**\n"
        "这个问题答不上来，再漂亮的报警截图也不能证明漏检受控。\n\n"
        "建议收藏备用，欢迎在评论区分享你的实践做法。"
    )
    rendered = _note_text("", body)
    assert len(rendered) <= XHS_TEXT_LIMIT
    assert "建议收藏备用，欢迎在评论区分享你的实践做法。" not in rendered
    assert "双方都没报警的那段料，谁复核过，怎么定位回去？" in rendered


def test_generator_suppresses_generic_cta_when_question_exists_near_end_of_body():
    gen = DraftGenerator({"provider": "fallback"})
    body = (
        "## 验收要点\n复核区段里没确认到阳性，写漏检率不可估。\n\n"
        "下次验收可以先问一句：双方都没报警的那段料，谁复核过，怎么定位回去？\n"
        "这个问题答不上来，再漂亮的报警截图也不能证明漏检受控。"
    )
    context = {
        "language": "zh",
        "trend_stage": "hot",
        "trend_angle": "workflow",
        "reference_titles": [],
        "style": {"cta": "Save this", "opening_patterns": []},
        "source_summary": "",
        "source_catalog": [],
        "topic_clusters": [],
        "niche_report": {},
        "viral_score": {},
        "viral_growth_report": {},
        "strategy": {"primary_platforms": ["xiaohongshu"], "content_form": "manual_carousel", "asset_plan": ["cover", "content_images"]},
        "image_prompt": "",
        "video_prompt": "",
        "hashtags": [],
    }
    res = gen._normalize(
        {"title": "用飞书妙记整理启动会纪要，别把「建议」写成「已定」", "body": body, "cta": "Save this"},
        context,
        "hermes-cli",
        topic="极片质检",
        brief={},
    )
    assert "建议收藏备用" not in res["body"]
    assert "「" not in res["title"] and "」" not in res["title"]
    assert "“建议”" in res["title"] and "“已定”" in res["title"]


def test_wechat_digest_skips_kicker_and_never_leaves_unclosed_quote():
    body = (
        "我的 AI 工作台｜AI实践复盘\n\n"
        "周报都写好了，审核人指着一句话问：「这笔算在哪一周？ERP 里是哪张单？CRM 的成交额和财务开票口径到底对不对得上？」"
    )
    digest = _wechat_digest("CRM 和 ERP 怎么对单", body, limit=54)
    assert len(digest) <= 54
    assert "我的 AI 工作台" not in digest
    assert digest.count("「") == digest.count("」")
    assert digest.count("“") == digest.count("”")


def test_native_render_parts_guards_legacy_branch_on_native_metadata_revision():
    src = (Path(__file__).resolve().parents[1] / "content_platform" / "native_render_parts.py").read_text(encoding="utf-8")
    assert "isinstance(job_dm.get('native_metadata_revision'),dict)" in src


def test_wechat_title_fit_respects_24_non_ws_cap():
    fitted = _fit_wechat_title("CRM 和 ERP 怎么对单？AI 销售周报发出前的核对流程")
    assert len("".join(fitted.split())) <= 24
