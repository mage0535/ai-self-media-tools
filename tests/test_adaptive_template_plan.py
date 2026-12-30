"""Offline regression tests for docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.md implementation."""
from __future__ import annotations

import json
from pathlib import Path
import pytest

from content_platform.adaptive_packaging import (
    CAROUSEL_SKINS,
    build_wechat_prep_article,
    derive_cross_format_bundle,
    render_whiteboard_infographic,
    render_xhs_carousel,
)
from content_platform.performance_aggregate import aggregate_performance_manifests
from content_platform.performance_manifest import finish_manifest, new_performance_manifest
from content_platform.video_recipe import (
    build_visual_recipe,
    load_effect_module_registry,
    plan_micro_sfx,
    select_adaptive_exemplar,
    validate_commercial_font,
    validate_safe_zone,
    validate_visual_recipe,
)

ROOT = Path(__file__).resolve().parents[1]


def test_five_diverse_topics_route_adaptively_without_template_lockin():
    cases = [
        (
            "contrast_cta",
            "数字人 3.0 对比旧方案：为什么别再花冤枉钱",
            "旧方案口型僵硬，新版代际升级多场景切换对比画面，低门槛福利评论区扣1领取清单。",
            "xiaohongshu",
        ),
        (
            "tutorial_pitfall",
            "AI 整理周报避坑红黑榜：3步对错对照清单",
            "第一步先检查原始表格，第二步用对错清单逐项核对步骤，第三步按流程避坑教程输出。",
            "douyin",
        ),
        (
            "fan_qa",
            "粉丝私信提问：AI 写的报告出处到底是不是真的？",
            "很多同学在评论区问这个问题，有人质疑是不是真的？今天用问答体一步步拆解。",
            "douyin",
        ),
        (
            "story_ip",
            "做内容这两年，一个创业老板的真实复盘与思考",
            "那年我也踩过不少坑，今天和朋友聊几句心里真话，分享我复盘总结的核心观点与金句。",
            "shipinhao",
        ),
        (
            "before_after_review",
            "实测复盘：前后效果多场景盲测展示",
            "把旧版和新版放在多场景镜头里实拍分屏对比画面，展示前后反差与关键发现。",
            "bilibili",
        ),
    ]
    chosen = {}
    for name, title, script, platform in cases:
        res = select_adaptive_exemplar(title=title, script_body=script, platform=platform)
        chosen[name] = res["exemplar_id"]
        recipe = build_visual_recipe({"platforms": [platform]}, title=title, script_body=script, platform=platform)
        check = validate_visual_recipe(recipe)
        assert check["passed"], f"{name} recipe invalid: {check['failures']}"
        assert recipe["restraint_guard"]["max_primary_motion_per_3s"] == 1
        assert recipe["restraint_guard"]["max_colors_per_card"] <= 3
        assert recipe["restraint_guard"]["text_separated_from_base_media"] is True

    # Must route across at least 4 distinct exemplars for 5 distinct topics (no single-template lock-in)
    assert len(set(chosen.values())) >= 4, f"Too homogeneous: {chosen}"
    assert chosen["contrast_cta"] == "generation_contrast_barrage_cta"
    assert chosen["tutorial_pitfall"] == "pitfall_red_black_split"
    assert chosen["fan_qa"] == "fan_qa_debunk"


def test_seven_day_anti_repetition_rotates_away_from_recent_template():
    title = "AI 整理周报避坑红黑榜：3步对错对照清单"
    script = "第一步先检查原始表格，第二步用对错清单逐项核对步骤，第三步按流程避坑教程输出。"
    first = select_adaptive_exemplar(title=title, script_body=script, platform="douyin")
    second = select_adaptive_exemplar(
        title=title,
        script_body=script,
        platform="douyin",
        recent_templates=[first["exemplar_id"]],
    )
    assert second["exemplar_id"] != first["exemplar_id"]


def test_elastic_ab_asset_mode_switches_by_copy_and_existing_assets():
    # Pure viewpoint/tutorial without external assets -> pure_programmatic
    pure = select_adaptive_exemplar(
        title="3步核对周报清单",
        script_body="第一步核对标题，第二步核对日期，第三步核对来源。",
        platform="douyin",
    )
    assert pure["asset_mode"] == "pure_programmatic"

    # Multi-scene contrast without external assets -> hybrid_still_to_video
    hybrid = select_adaptive_exemplar(
        title="实测复盘：多场景前后对比画面展示",
        script_body="多场景镜头分屏切换展示前后效果，实拍对比画面盲测反差。",
        platform="bilibili",
    )
    assert hybrid["asset_mode"] == "hybrid_still_to_video"

    # Existing verified assets -> real_broll_first
    real = select_adaptive_exemplar(
        title="实测复盘：多场景前后对比画面展示",
        script_body="多场景镜头分屏切换展示前后效果。",
        platform="bilibili",
        visual_assets={"assignments": [{"scene": 1, "source": "clip_01.mp4"}]},
    )
    assert real["asset_mode"] == "real_broll_first"


def test_three_platform_safe_zones_protect_ui_and_official_ai_badges():
    # Safe centered box passes all 3 platforms
    safe_box = [{"name": "main_card", "x": 0.10, "y": 0.20, "w": 0.70, "h": 0.40}]
    for plat in ("douyin", "xiaohongshu", "shipinhao"):
        assert validate_safe_zone(plat, safe_box)["passed"] is True

    # Douyin bottom-left AI badge collision
    dy_bad = validate_safe_zone("douyin", [{"name": "tag", "x": 0.05, "y": 0.80, "w": 0.20, "h": 0.06}])
    assert not dy_bad["passed"]
    assert any(c["zone"] == "bottom_left_official_ai_badge" for c in dy_bad["collisions"])

    # Xiaohongshu top official AI banner collision
    xhs_bad = validate_safe_zone("xiaohongshu", [{"name": "header", "x": 0.10, "y": 0.02, "w": 0.50, "h": 0.05}])
    assert not xhs_bad["passed"]
    assert any(c["zone"] == "top_official_ai_banner" for c in xhs_bad["collisions"])

    # Shipinhao top-right official AI badge collision
    sph_bad = validate_safe_zone("shipinhao", [{"name": "badge", "x": 0.70, "y": 0.02, "w": 0.20, "h": 0.05}])
    assert not sph_bad["passed"]
    assert any(c["zone"] == "top_right_official_ai_badge" for c in sph_bad["collisions"])


def test_commercial_font_whitelist_and_restrained_micro_sfx():
    for family in ("Noto Sans CJK SC", "Noto Serif CJK SC", "Smiley Sans", "Alibaba PuHuiTi 3.0", "ZCOOL QingKe HuangYou"):
        assert validate_commercial_font(family)["passed"] is True
    assert validate_commercial_font("Microsoft YaHei")["passed"] is False

    sfx = plan_micro_sfx([0.5, 1.2, 2.5, 3.6, 5.0, 7.2], min_interval_sec=3.0, db_level=-14.0)
    assert len(sfx) == 3  # 0.5, 3.6, 7.2 (enforces >=3s spacing)
    assert all(-16.0 <= ev["gain_db"] <= -12.0 and ev["preserves_speech_clock"] for ev in sfx)


def test_hooks_library_has_meta_framework_and_comment_starters():
    lib = json.loads((ROOT / "data" / "hooks_library.json").read_text(encoding="utf-8"))
    assert lib["meta_framework"]["name"] == "Hook-Retain-Reward"
    assert len(lib["psychological_hooks"]) == 5
    assert len(lib["fortune_cookie_endings"]) >= 3
    assert len(lib["comment_starters"]) >= 3


def test_carousel_four_skins_whiteboard_and_claim_ledger_cross_format_bundle():
    for skin in CAROUSEL_SKINS:
        deck = render_xhs_carousel(
            cover_title="三步核对原文",
            pain_points=["避免编造出处", "分清示例与事实"],
            slides=[{"title": "查作者年份", "body": "标题加双引号搜官网"}],
            cta_text="收藏备用，评论区扣1。",
            skin=skin,
        )
        assert 4 <= deck["page_count"] <= 6
        assert deck["color_count"] <= 3
        assert deck["safe_zone"]["passed"] is True
        assert deck["canvas"]["aspect"] == "3:4"

    board = render_whiteboard_infographic(
        title="三步核验流程图",
        diagram_type="flow",
        nodes=[{"label": "1. 查标题", "detail": "加双引号搜索"}, {"label": "2. 查官网", "detail": "核对发布机构"}],
    )
    assert board["color_count"] <= 3 and "<svg" in board["svg"]

    ledger = [
        {"claim": "把核对流程压缩到3步，每步不超过2分钟。", "verified": True, "source_url": "https://example.org/spec", "evidence_path": "evidence/check.json"},
    ]
    bundle = derive_cross_format_bundle(
        title="把核对流程压缩到3步，每步不超过2分钟。",
        script_body="把核对流程压缩到3步，每步不超过2分钟。\n第一步查标题，第二步查官网，第三步核对原句。",
        claim_ledger=ledger,
    )
    assert bundle["claim_audit"]["passed"] is True
    assert bundle["shared_claim_count"] == 1
    assert bundle["xhs_carousel"]["safe_zone"]["passed"] is True
    assert "## 一、核心判断（Point）" in bundle["wechat_article"]["markdown"]

    # Unverified numeric claim must be rejected
    with pytest.raises(ValueError, match="claim_ledger_failed"):
        derive_cross_format_bundle(
            title="实测效率提升 300%",
            script_body="我实测效率提升 300%。",
            claim_ledger=[],
        )


def test_performance_aggregate_records_creative_dimensions_and_feedback_weights():
    m1 = new_performance_manifest(job_id="j1", platform_run_id="r1", platform="douyin", attempt_id="a1")
    m1["started_at"] -= 120
    finish_manifest(m1, final_status="success")
    m1["elapsed_seconds"] = 120.0
    m1["quality"] = {"preserved": True}
    m1.update(template_id="pitfall_red_black_split", hook_type="concrete_result", asset_mode="pure_programmatic", completion_rate=0.55)

    agg = aggregate_performance_manifests([m1])
    key = "pitfall_red_black_split|concrete_result|pure_programmatic|douyin"
    assert key in agg["by_creative_key"]
    assert agg["by_creative_key"][key]["avg_completion_rate"] == 0.55
    assert agg["by_creative_key"][key]["feedback_weight"] > 1.0


def test_remotion_index_contains_modular_blocks_and_safe_zones():
    src = (ROOT / "remotion_studio" / "index.jsx").read_text(encoding="utf-8")
    for symbol in (
        "COMMERCIAL_FONT_STACK",
        "SAFE_ZONES",
        "eyeLockScale",
        "withBreathBuffer",
        "ThreeTierPosterFrame",
        "BubbleBarrage",
        "NumberedPipCompare",
        "SplitViewCard",
        "LandmarkBadge",
        "CommentCtaBar",
        "AdaptiveBlocksLayer",
    ):
        assert symbol in src


def test_hooks_loader_merges_versioned_adaptive_sections_from_config(monkeypatch, tmp_path):
    from content_platform import hooks_loader

    minimal_data = tmp_path / "hooks_library.json"
    minimal_data.write_text(
        json.dumps({
            "title": [{"id": f"T{i}", "template": f"t{i}"} for i in range(1, 11)],
            "opening": [{"id": f"H{i}", "template": f"h{i}"} for i in range(1, 6)],
            "ending": [{"id": "E1", "template": "e1"}],
            "sections": {"title": "t"},
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(hooks_loader, "LIB_JSON", minimal_data)
    monkeypatch.setattr(hooks_loader, "_CACHE", None)
    loaded = hooks_loader.load_hooks()
    assert loaded["meta_framework"]["name"] == "Hook-Retain-Reward"
    assert len(loaded["psychological_hooks"]) == 5
    assert len(loaded["fortune_cookie_endings"]) >= 3
    assert len(loaded["comment_starters"]) >= 3


def test_cinema_render_accepts_optional_adaptive_blocks():
    import inspect
    from content_platform.studio import cinema_render

    sig = inspect.signature(cinema_render.render)
    assert "adaptive_blocks" in sig.parameters
    assert sig.parameters["adaptive_blocks"].default is None


def test_edge_cases_top_safe_zone_oob_nan_and_low_completion_demotion():
    # 1. Top safe zone & out-of-bounds rejection
    top_hit = validate_safe_zone("douyin", [{"name": "top_hdr", "x": 0.1, "y": 0.02, "w": 0.5, "h": 0.05}])
    assert not top_hit["passed"] and any(c["zone"] == "top_safe_zone" for c in top_hit["collisions"])
    oob = validate_safe_zone("douyin", [{"name": "neg", "x": -0.1, "y": 0.2, "w": 0.2, "h": 0.2}])
    assert not oob["passed"] and oob["collisions"][0]["zone"] == "out_of_bounds"

    # 2. NaN / inf / bool sanitization in micro_sfx & performance_weights
    sfx = plan_micro_sfx([float("nan"), float("inf"), True, -1.0, 0.5, 4.0], db_level=float("nan"))
    assert [e["at_sec"] for e in sfx] == [0.5, 4.0]
    assert sfx[0]["gain_db"] == -14.0
    sel = select_adaptive_exemplar(title="避坑", performance_weights={"pitfall_red_black_split": float("nan")})
    assert sel["exemplar_id"]

    # 3. Empty slides still enforce >= 4 carousel pages; whiteboard layouts differ
    car = render_xhs_carousel(cover_title="测试", pain_points=[], slides=[], cta_text="收藏")
    assert car["page_count"] == 4 and car["safe_zone"]["passed"] is True
    wb_flow = render_whiteboard_infographic(title="T", diagram_type="flow", nodes=[{"label": "A"}, {"label": "B"}])
    wb_matrix = render_whiteboard_infographic(title="T", diagram_type="matrix", nodes=[{"label": "A"}, {"label": "B"}])
    wb_cycle = render_whiteboard_infographic(title="T", diagram_type="cycle", nodes=[{"label": "A"}, {"label": "B"}])
    assert wb_flow["svg"] != wb_matrix["svg"] and "stroke-dasharray" in wb_cycle["svg"]

    # 4. Low completion rate mildly demotes feedback_weight below 1.0 (0.90..1.30)
    m = new_performance_manifest(job_id="j2", platform_run_id="r2", platform="douyin", attempt_id="a2")
    m["started_at"] -= 60
    finish_manifest(m, final_status="success")
    m["elapsed_seconds"] = 60.0
    m["quality"] = {"preserved": True}
    m.update(template_id="clean_talking_head", hook_type="curiosity_gap", asset_mode="pure_programmatic", completion_rate=0.05)
    agg = aggregate_performance_manifests([m])
    assert agg["by_creative_key"]["clean_talking_head|curiosity_gap|pure_programmatic|douyin"]["feedback_weight"] < 1.0
