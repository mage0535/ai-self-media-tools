"""Offline regression tests for docs/ADAPTIVE_TEMPLATE_CONTENT_PLAN.md implementation."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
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
        recipe = build_visual_recipe({"platforms": [platform]}, title=title, script_body=script, platform=platform, adaptive_routing=True)
        assert recipe["adaptive_exemplar"] == chosen[name]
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
    lib = json.loads((ROOT / "config" / "hooks_library.json").read_text(encoding="utf-8"))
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


def _creative_run(i, completion, **extra):
    m = new_performance_manifest(job_id="j", platform_run_id=f"r{i}", platform="douyin_ai", attempt_id="a")
    m["started_at"] -= 60
    finish_manifest(m, final_status="success")
    m["quality"] = {"preserved": True}
    m.update(template_id="pitfall_red_black_split", hook_type="h", asset_mode="p", completion_rate=completion, **extra)
    return m


def _creative_row(rows):
    (row,) = aggregate_performance_manifests(rows)["by_creative_key"].values()
    return row


def test_feedback_weight_needs_five_samples_then_moves_both_ways():
    assert _creative_row([_creative_run(i, 0.9) for i in range(4)])["feedback_weight"] == 1.0
    high = _creative_row([_creative_run(i, 0.55) for i in range(5)])
    assert (high["avg_completion_rate"], high["completion_sample_count"], high["feedback_weight"]) == (0.55, 5, 1.12)
    assert _creative_row([_creative_run(i, 0.05) for i in range(5)])["feedback_weight"] == 0.92


def test_completion_rate_percent_unit_is_converted_and_ambiguous_values_dropped():
    percent = _creative_row([_creative_run(i, 5, completion_rate_unit="percent") for i in range(5)])
    assert percent["avg_completion_rate"] == 0.05 and percent["feedback_weight"] == 0.92
    for bad in ({"completion": 5}, {"completion": 101, "completion_rate_unit": "percent"}, {"completion": 0.5, "completion_rate_unit": "?"}):
        row = _creative_row([_creative_run(i, bad["completion"], **{k: v for k, v in bad.items() if k != "completion"}) for i in range(5)])
        assert row["completion_sample_count"] == 0 and row["feedback_weight"] == 1.0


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


def _capture_overlay_props(monkeypatch, tmp_path, account, recipe=None, **kwargs):
    """Run the real render() up to the Remotion hand-off and return the props it would send."""
    from content_platform.studio import cinema_render, presenter

    class HandOff(Exception):
        pass

    seen = {}

    def overlay(_scratch, data):
        seen.update(data)
        raise HandOff

    for name in ("validate_recipe", "_prepare_motion", "_mix"):
        monkeypatch.setattr(cinema_render, name, lambda *a, **k: None)
    monkeypatch.setattr(cinema_render, "_outro", lambda *a: None)
    monkeypatch.setattr(presenter, "prepare", lambda *a, **k: {})
    monkeypatch.setattr(cinema_render, "_overlay", overlay)
    recipe = {"camera_moves": ["push_in"], "transitions": ["fade"], "accent": "#FFFFFF", **(recipe or {})}
    spec = {"platform": account, "width": 1080, "height": 1920, "language": "zh"}
    with pytest.raises(HandOff):
        cinema_render.render(tmp_path, spec, account, [{"end_s": 2.0}], [], [], None, [], recipe=recipe, **kwargs)
    return seen


def test_cinema_render_forwards_blocks_with_registry_safe_zone(monkeypatch, tmp_path):
    blocks = {"cta": {"text": "留言"}}
    zone = load_effect_module_registry()["platform_safe_zones"]["douyin"]
    props = _capture_overlay_props(monkeypatch, tmp_path, "douyin_ai", adaptive_blocks=blocks)
    assert props["adaptive_blocks"] == blocks and props["safe_zone"] == zone
    props = _capture_overlay_props(monkeypatch, tmp_path, "douyin_ai", recipe={"adaptive_blocks": blocks})
    assert props["adaptive_blocks"] == blocks
    props = _capture_overlay_props(monkeypatch, tmp_path, "bilibili")
    assert "adaptive_blocks" not in props and "safe_zone" not in props


def test_cinema_render_rejects_blocks_without_safe_zone_geometry(monkeypatch, tmp_path):
    from content_platform.studio import cinema_render

    monkeypatch.setattr(cinema_render, "validate_recipe", lambda *a: None)
    with pytest.raises(ValueError, match="adaptive_blocks_unsupported_platform"):
        cinema_render.render(tmp_path, {"platform": "kuaishou"}, "kuaishou", [], [], [], None, [], recipe={}, adaptive_blocks={"landmark": "x"})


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


# --- v1.2.0 audit regressions ---

V111_CORE = {  # computed by v1.1.1 (1c44119) for _recipe() below, with and without assets
    False: "sha256:138d6029b3e70815b4f73906c537b6e804ed02988b355eef597018a8b217a9be",
    True: "sha256:24d1e0e0113e44e38488534f6430e97fd29741345f6b424ec08ce8093b03aa61",
}
STYLE = {"text_layout": "timeline_cards", "motion_density": "calm", "scene_change_interval_sec": 4, "color_mood": "fresh_green"}
PLAN = {"platforms": ["douyin"], "selected_pipeline": "knowledge_card_video", "template_family": "knowledge_card_motion_case", **STYLE}


def _recipe(title, *, assets=False, **extra):
    visual = {"assignments": [{"background_image": "a.png", "purpose": "p"}]} if assets else None
    return build_visual_recipe({**PLAN, **extra}, title=title, visual_assets=visual)


@pytest.mark.parametrize("assets", [False, True])
def test_core_fingerprint_is_unchanged_since_v111(assets):
    assert _recipe("任意标题", assets=assets)["core_fingerprint"] == V111_CORE[assets]


def test_reuse_gate_blocks_v111_history_and_ignores_title_keywords(tmp_path, monkeypatch):
    from scripts import video_toolchain_runner as runner

    old = _recipe("昨天的题目")
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"trusted": True, "coverage_days": 7, "recipes": [{
        "used_at": datetime.now(timezone.utc).isoformat(), "core_fingerprint": V111_CORE[False], "platforms": ["douyin"],
        "template_family": old["template_family"], "modules": old["modules"], "style_variants": old["style_variants"],
    }]}), encoding="utf-8")
    monkeypatch.setattr(runner, "_visual_recipe_registry_path", lambda: path)
    monkeypatch.delenv("VIDEO_TOOLCHAIN_DRY_RUN", raising=False)
    for title in ("今天的题目", "旧版新版多场景实拍分屏切换展示 评论区领取"):
        assert runner._recipe_reuse_gate(_recipe(title), PLAN)["failures"] == ["recent_visual_recipe_duplicate"]


def test_adaptive_routing_is_opt_in_and_never_overrides_an_explicit_family():
    bare = {"platforms": ["douyin"]}
    title = "避坑红黑榜：对错清单"
    default = build_visual_recipe(bare, title=title)
    assert default["template_family"] == "knowledge_card_motion_case"
    assert "adaptive_exemplar" not in default and "split_view_card" not in default["modules"]
    routed = build_visual_recipe({**bare, "adaptive_routing": True}, title=title)
    assert routed["adaptive_exemplar"] == "pitfall_red_black_split" and "split_view_card" in routed["modules"]
    explicit = build_visual_recipe({**bare, "template_family": "chaptered_explainer"}, title=title, adaptive_routing=True)
    assert explicit["template_family"] == "chaptered_explainer" and "adaptive_exemplar" not in explicit


def test_rotation_uses_every_exemplar_then_the_least_recent():
    short_video_count = sum(
        1 for spec in load_effect_module_registry()["adaptive_exemplars"].values()
        if spec.get("modality") == "short_video"
    )
    history = []
    for _ in range(short_video_count * 2 + 2):
        history.append(select_adaptive_exemplar(title="避坑红黑榜：对错清单步骤", platform="douyin", recent_templates=history)["exemplar_id"])
    assert len(set(history[:short_video_count])) == short_video_count
    assert history[short_video_count : short_video_count * 2] == history[:short_video_count]


def test_routing_handles_negation_substrings_and_missing_signals():
    def features(title):
        return select_adaptive_exemplar(title=title, platform="douyin")["feature_scores"]

    assert features("这个工具不是用来对比的")["contrast"] == 0
    assert features("不是玄学，而是对比出来的")["contrast"] > 0
    assert features("AI 写的到底是不是真的吗")["qa"] > 0.45
    assert features("Before you buy: 10 tips")["contrast"] == 0
    assert features("Before/after: my desk")["contrast"] > 0
    assert features("开发环境前后端分离")["contrast"] == 0
    for title in ("今天天气很好", "AI"):
        for platform in ("douyin", "tiktok"):
            assert select_adaptive_exemplar(title=title, platform=platform)["exemplar_id"] == "clean_talking_head"


def test_platform_affinity_changes_the_winner():
    copy = "步骤 对比 是不是 评论区 朋友 场景 " * 4
    winners = {p: select_adaptive_exemplar(script_body=copy, platform=p)["exemplar_id"] for p in ("xiaohongshu", "kuaishou")}
    assert winners == {"xiaohongshu": "generation_contrast_barrage_cta", "kuaishou": "dialogue_value_anchor"}


def test_performance_weights_apply_per_platform_and_in_any_order():
    def score(weights, platform="douyin"):
        rows = select_adaptive_exemplar(title="避坑清单步骤", platform=platform, performance_weights=weights)["candidates"]
        return {r["id"]: r["score"] for r in rows}["pitfall_red_black_split"]

    base = score({})
    rows = {
        "pitfall_red_black_split|a|m|bilibili": {"feedback_weight": 0.9, "completion_sample_count": 50},
        "pitfall_red_black_split|a|m|douyin_ai": {"feedback_weight": 1.3, "completion_sample_count": 15},
        "pitfall_red_black_split|b|m|douyin": {"feedback_weight": 1.1, "completion_sample_count": 5},
    }
    assert score(rows) == score(dict(reversed(rows.items()))) == pytest.approx(base * 1.25, abs=1e-3)
    assert score(rows, "bilibili") == pytest.approx(score({}, "bilibili") * 0.9, abs=1e-3)


@pytest.mark.parametrize("platform", ["kuaishou", "bilibili", "tiktok", "youtube_shorts", "unknown", ""])
def test_safe_zone_fails_closed_without_geometry(platform):
    result = validate_safe_zone(platform, [{"name": "x", "x": 0.2, "y": 0.3, "w": 0.2, "h": 0.2}])
    assert result["passed"] is False and result["collisions"][0]["zone"] == "unsupported_platform"


@pytest.mark.parametrize("platform,x", [("douyin", 0.85), ("xiaohongshu", 0.87), ("shipinhao", 0.85)])
def test_safe_zone_protects_right_side_buttons(platform, x):
    result = validate_safe_zone(platform, [{"name": "x", "x": x, "y": 0.4, "w": 0.1, "h": 0.1}])
    assert [c["zone"] for c in result["collisions"]] == ["right_ui_buttons"]


def test_registry_change_is_visible_on_the_next_call(tmp_path, monkeypatch):
    from content_platform import video_recipe

    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"commercial_fonts": []}), encoding="utf-8")
    monkeypatch.setattr(video_recipe, "DEFAULT_REGISTRY", path)
    assert not validate_commercial_font("New Font")["passed"]
    path.write_text(json.dumps({"commercial_fonts": [{"family": "New Font"}]}), encoding="utf-8")
    assert validate_commercial_font("New Font")["passed"]


HOSTILE = "<script>alert(1)</script>&\"'"


def test_generated_html_and_svg_escape_every_text_field():
    import xml.etree.ElementTree as ET

    deck = render_xhs_carousel(cover_title=HOSTILE, pain_points=[HOSTILE], slides=[{"title": HOSTILE, "body": HOSTILE}], cta_text=HOSTILE)
    assert all("<script" not in page["html"] for page in deck["pages"])
    assert sum(page["html"].count("&lt;script&gt;") for page in deck["pages"]) == 5
    for kind in ("flow", "matrix", "cycle", "before_after"):
        svg = render_whiteboard_infographic(title=HOSTILE, diagram_type=kind, nodes=[{"label": HOSTILE, "detail": HOSTILE}])["svg"]
        texts = [node.text for node in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")]
        assert texts == [HOSTILE] * 3


@pytest.mark.parametrize("field", ["cover", "pain", "body", "cta"])
def test_carousel_overflow_fails_the_safe_zone(field):
    long = "核对原文出处" * 100
    deck = render_xhs_carousel(
        cover_title=long if field == "cover" else "短标题", pain_points=[long if field == "pain" else "短"],
        slides=[{"title": "短", "body": long if field == "body" else "短"}], cta_text=long if field == "cta" else "短",
    )
    page = {"cover": "page_1", "pain": "page_2", "body": "page_3", "cta": "page_4"}[field]
    assert deck["safe_zone"]["passed"] is False
    assert {c["overlay"] for c in deck["safe_zone"]["collisions"]} == {page}


CLAIM = "把核对流程压缩到3步，每步不超过2分钟。"
ROW = {"claim": CLAIM, "verified": True, "source_url": "https://example.org/spec"}


def test_bundle_never_truncates_a_claim():
    pages = derive_cross_format_bundle(title=CLAIM, script_body=CLAIM, claim_ledger=[ROW])["xhs_carousel"]["pages"]
    assert f"<h1>{CLAIM}</h1>" in pages[0]["html"]


@pytest.mark.parametrize("claim", ["某公司全球领先", "营收增长 300%"])
def test_bundle_rejects_verified_rows_without_a_source(claim):
    with pytest.raises(ValueError, match="verified_claim_without_source"):
        derive_cross_format_bundle(title="标题", script_body="正文", claim_ledger=[{"claim": claim, "verified": True}])


def test_bundle_rejects_copy_that_does_not_fit():
    with pytest.raises(ValueError, match="derived_carousel_safe_zone:page_1"):
        derive_cross_format_bundle(title="核对原文出处" * 40, script_body="正文", claim_ledger=[])


@pytest.mark.parametrize("target,error", [("render_xhs_carousel", "derived_carousel_claim_mismatch"), ("build_wechat_prep_article", "derived_article_claim_mismatch")])
def test_bundle_audits_each_derived_format(monkeypatch, target, error):
    """A renderer that introduces an unsourced number must be stopped, whichever format it is."""
    from content_platform import adaptive_packaging

    real = getattr(adaptive_packaging, target)

    def tampered(**kwargs):
        key = "cta_text" if target == "render_xhs_carousel" else "point"
        return real(**{**kwargs, key: "效率提升 300%。"})

    monkeypatch.setattr(adaptive_packaging, target, tampered)
    with pytest.raises(ValueError, match=error):
        derive_cross_format_bundle(title=CLAIM, script_body=CLAIM, claim_ledger=[ROW])


JSX_STUB = """
const React = require("react");
module.exports = {AbsoluteFill: p => React.createElement("div", {style: p.style}, p.children), Composition: () => null,
  registerRoot: () => {}, useCurrentFrame: () => 12, useVideoConfig: () => ({fps: 12, width: 1080, height: 1920})};
"""
JSX_RUN = """
global.document = {createElement: () => ({getContext: () => ({measureText: s => ({width: s.length * 100})})})};
const React = require("react"), {renderToStaticMarkup} = require("react-dom/server"), {Overlay} = require("./bundle.js");
const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(cases.map(props => renderToStaticMarkup(React.createElement(Overlay, props)))));
"""


@pytest.fixture(scope="module")
def render_overlay(tmp_path_factory):
    """Render the real Overlay component to markup. No browser is involved, so this does not check pixels."""
    package = Path(os.environ.get("STUDIO_REMOTION_DIR") or ROOT / "remotion_studio")
    modules, esbuild = package / "node_modules", package / "node_modules/.bin/esbuild"
    if not shutil.which("node") or not esbuild.exists():
        if os.environ.get("REQUIRE_JSX_TESTS"):
            pytest.fail("Remotion packages are required: npm ci --prefix remotion_studio")
        pytest.skip("requires node and npm ci --prefix remotion_studio")
    work = tmp_path_factory.mktemp("jsx")
    source = (ROOT / "remotion_studio" / "index.jsx").read_text(encoding="utf-8")
    (work / "entry.jsx").write_text(source + "\nexport {Overlay};\n", encoding="utf-8")
    (work / "stub.js").write_text(JSX_STUB, encoding="utf-8")
    (work / "run.js").write_text(JSX_RUN, encoding="utf-8")
    env = {**os.environ, "NODE_PATH": str(modules)}
    subprocess.run([str(esbuild), "entry.jsx", "--bundle", "--platform=node", f"--alias:remotion={work / 'stub.js'}",
                    "--outfile=bundle.js", "--log-level=error"], cwd=work, env=env, check=True, timeout=60)

    def run(*blocks, account="douyin_ai", template="tiktok_kinetic_pop"):
        zone = load_effect_module_registry()["platform_safe_zones"]["shipinhao" if account == "shipinhao" else "douyin"]
        scene = {"start_s": 0, "end_s": 10, "duration_s": 10, "headline": "标题", "narration": "口播"}
        base = {"scenes": [scene], "cues": [], "recipe": {"pacing": "steady", "template_id": template, "highlight": "word"},
                "width": 1080, "height": 1920, "account": account, "accent": "#FFFFFF", "brand": "B", "english": False, "safe_zone": zone}
        cases = [base if b is None else {**base, "adaptive_blocks": b} for b in blocks]
        out = subprocess.run(["node", "run.js"], cwd=work, env=env, input=json.dumps(cases), capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr[-1500:]
        return json.loads(out.stdout)

    return run


def test_overlay_mounts_each_block_only_when_supplied(render_overlay):
    blocks = {"poster": {"title": "P-标题"}, "landmark": "L-地标", "bubbles": [{"text": "B-气泡"}], "pip": [{"title": "N-编号"}],
              "split": {"leftText": "S-左"}, "cta": {"text": "C-留言"}}
    plain, full = render_overlay(None, blocks)
    for text in ("P-标题", "L-地标", "B-气泡", "N-编号", "S-左", "C-留言"):
        assert text in full and text not in plain


def test_overlay_survives_malformed_block_props(render_overlay):
    bad = {"zh": "x"}
    plain, *rest = render_overlay(
        None, {"bubbles": [None, "x", {"text": bad}, {"text": "保留"}]}, {"pip": [None, {"title": bad, "detail": "保留"}]},
        {"poster": {"title": bad}}, {"poster": True}, {"landmark": bad}, {"cta": {"text": bad}}, {"cta": "x"}, {"split": {"leftText": bad}},
    )
    assert "保留" in rest[0] and "保留" in rest[1]
    assert rest[2:7] == [plain] * 5


@pytest.mark.parametrize("account", ["douyin_ai", "shipinhao"])
def test_cta_ends_above_two_line_captions_and_the_caption_strip(render_overlay, account):
    from content_platform.studio.cinema_render import caption_band, caption_origin

    (html,) = render_overlay({"cta": {"text": "C-留言"}}, account=account)
    style = re.search(r'style="([^"]*)">C-留言', html).group(1)
    cta_end = 1 - int(re.search(r"bottom:(\d+)%", style).group(1)) / 100
    captions = [(72, 82, 1.34), (73, 83, 1.39), (72, 79, 1.28), (72, 82, 1.47), (70, 88, 1.34)]
    tops = [y / 100 - size * line / 1920 for y, size, line in captions]
    tops.append(caption_origin(1920, 1080, caption_band(1080, 1920)) / 1920)
    assert cta_end <= min(tops)
