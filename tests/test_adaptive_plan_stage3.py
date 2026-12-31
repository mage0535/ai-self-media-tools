"""Stage 3 offline tests: prompt_compiler (10-Dim schema, 9 lighting mutexes, 5 camera rules,
anti-drift, layered assets), WeChat image post, fact-check highlights, publish kit,
autoclip-mcp stub, and performance_aggregate feedback/AB comparison helpers.
"""

from __future__ import annotations

import json

import pytest

from content_platform.adaptive_packaging import (
    autoclip_mcp_command,
    build_fact_check_highlights,
    export_publish_kit,
    render_wechat_image_post,
)
from content_platform.performance_aggregate import (
    compare_same_account_ab,
    summarize_comment_feedback_to_topics,
)
from content_platform.prompt_compiler import (
    DIRECTOR_VISUAL_DIMENSIONS,
    LIGHTING_MUTUAL_EXCLUSIONS,
    compile_shot_prompts,
    plan_layered_assets,
    validate_camera_anti_waste,
    validate_director_schema,
    validate_lighting_mutex,
)
from content_platform.video_recipe import build_visual_recipe


def _valid_shot(**overrides):
    base = {
        "subject": "barista pouring latte art into ceramic cup",
        "environment": "cozy neighborhood coffee counter with warm wood shelf",
        "composition": "medium close-up, rule of thirds",
        "camera_movement": "slow dolly-in on locked rail",
        "lens_focal": "50mm shallow depth of field",
        "lighting": "soft morning window daylight with gentle warm fill",
        "color_palette": "warm cream, espresso brown, sage accent",
        "texture_material": "matte stoneware ceramic, natural oak grain",
        "atmosphere_motion": "gentle steam rising slowly from cup",
        "negative_constraints": "no baked-in text, no watermarks",
        "duration_sec": 4.0,
    }
    base.update(overrides)
    return base


def test_prompt_compiler_10_dim_schema_9_lighting_mutexes_and_5_camera_rules():
    assert len(DIRECTOR_VISUAL_DIMENSIONS) == 10
    assert len(LIGHTING_MUTUAL_EXCLUSIONS) == 9

    assert validate_director_schema(_valid_shot())["passed"] is True
    missing = validate_director_schema({"subject": "cat"})
    assert missing["passed"] is False and len(missing["missing_dimensions"]) == 9

    assert validate_lighting_mutex("soft morning window daylight with warm fill")["passed"] is True
    conflict = validate_lighting_mutex("harsh noon sun mixed with golden hour sunset and cyberpunk neon")
    assert conflict["passed"] is False and len(conflict["conflicts"]) >= 1

    assert validate_camera_anti_waste(_valid_shot())["passed"] is True
    bad_cam = validate_camera_anti_waste(_valid_shot(
        camera_movement="dolly-in while orbit and whip-pan",
        subject="show Chinese text on screen then cut to next scene",
        duration_sec=10.0,
    ))
    assert bad_cam["passed"] is False
    violated = {v["rule"] for v in bad_cam["violations"]}
    assert violated == {
        "no_compound_camera_moves",
        "no_unmotivated_whip_or_360",
        "no_text_or_ui_in_video_prompt",
        "no_multi_cut_in_single_prompt",
        "duration_and_motion_budget",
    }


def test_per_shot_anti_drift_compiler_and_layered_asset_planner():
    good = compile_shot_prompts(
        [_valid_shot(), _valid_shot(subject="customer smiling while tasting coffee")],
        character_anchor="young barista in olive linen apron",
        style_anchor="documentary 35mm warm film",
    )
    assert good["passed"] is True and good["shot_count"] == 2
    assert all("young barista in olive linen apron" in s["compiled_prompt"] for s in good["shots"])

    drifted = compile_shot_prompts([_valid_shot(), _valid_shot(lighting="same as previous shot")])
    assert drifted["passed"] is False
    assert any("forbids_relative_reference" in f for f in drifted["failures"])

    plan = plan_layered_assets(
        [
            {"text": "storefront"},
            {"text": "price breakdown", "has_data": True},
            {"text": "still beat 1"},
            {"text": "still beat 2"},
            {"text": "still beat 3"},
            {"text": "still beat 4"},
            {"text": "still beat 5"},
            {"text": "still beat 6"},
        ],
        available_footage=[{"source": "store.mp4", "kind": "real_footage"}],
        max_ken_burns_ratio=0.25,
    )
    assert plan["passed"] is True
    assert plan["layers"][0]["base_layer"] == "real_footage"
    assert plan["layers"][1]["base_layer"] == "remotion_diagram"
    assert plan["ken_burns_ratio"] <= 0.25


def test_wechat_image_post_fact_check_publish_kit_and_autoclip_stub(tmp_path):
    post = render_wechat_image_post(
        title="三步核验小绿书",
        slides=[
            {"title": "第一步", "body": "先查原文出处与发布日期"},
            {"title": "第二步", "body": "核对关键数字与单位"},
        ],
        skin="clean_handwritten",
    )
    assert post["format"] == "wechat_image_post"
    assert post["card_count"] == 2 and post["color_count"] <= 3
    assert post["text_separated_from_base_media"] is True

    fc = build_fact_check_highlights(
        "2026年实测把流程压到3步，费用约¥99，研究表明效率提升40%。",
        claim_ledger=[{"claim": "把流程压到3步", "verified": True, "source_url": "https://example.org/doc"}],
    )
    assert fc["total_highlights"] >= 4
    assert fc["unverified_count"] >= 2
    assert any(h["token"] == "3步" and h["verified_in_ledger"] for h in fc["highlights"])

    recipe = build_visual_recipe({"platforms": ["douyin"]}, title="探店实录", adaptive_routing=True)
    kit = export_publish_kit(
        title="同城探店实录：3步看懂门店团购",
        script_body="第一步看门头，第二步算套餐明细，人均68元。",
        platform="douyin",
        recipe=recipe,
        assets=[{"source": "clip.mp4", "kind": "real_footage"}],
        output_dir=tmp_path,
    )
    assert kit["publish_mode"] == "draft_box_semi_auto"
    assert kit["auto_post_enabled"] is False
    assert (tmp_path / "publish_kit.json").is_file()
    saved = json.loads((tmp_path / "publish_kit.json").read_text(encoding="utf-8"))
    assert saved["metadata_4p1"]["cover_main_title"]

    cmd = autoclip_mcp_command("demo.mp4", output_dir="out", preset="highlights")
    assert cmd["hard_dependency"] is False
    assert cmd["argv"][:2] == ["uvx", "autoclip-mcp"]
    with pytest.raises(ValueError, match="video_path_required"):
        autoclip_mcp_command("")


def test_performance_aggregate_comment_feedback_and_same_account_ab():
    comments = [
        {"text": "请问人均多少钱？团购划算吗？", "likes": 18},
        {"text": "这个套餐价格怎么算的，贵不贵？", "likes": 9},
        {"text": "具体怎么操作，有没有详细步骤教程？", "likes": 12},
        {"text": "卡在第二步了，求完整避坑流程", "likes": 5},
    ]
    fb = summarize_comment_feedback_to_topics(comments, min_mentions=2)
    assert fb["total_comments"] == 4
    assert fb["question_ratio"] >= 0.5
    themes = [t["theme_id"] for t in fb["topic_candidates"]]
    assert "pricing_budget" in themes and "workflow_steps" in themes

    ab = compare_same_account_ab(
        viral_items=[
            {"cover_main_title": "3步避坑清单", "publish_title": "为什么3步能省一半时间？", "template_id": "pitfall_red_black_split", "hook_type": "P3", "completion_rate": 0.58},
            {"cover_main_title": "5分钟实测对比", "publish_title": "实测5分钟值不值？", "template_id": "pitfall_red_black_split", "hook_type": "P3", "completion_rate": 0.62},
        ],
        nonviral_items=[
            {"cover_main_title": "今天随便聊聊一个很长很长的日常办公想法记录", "publish_title": "日常办公随笔记录", "template_id": "clean_talking_head", "hook_type": "P1", "completion_rate": 0.19},
            {"cover_main_title": "关于工作流的一些个人碎片化感想与随谈", "publish_title": "一些个人工作流感想", "template_id": "clean_talking_head", "hook_type": "P1", "completion_rate": 0.21},
        ],
    )
    assert ab["deltas"]["cover_chars_delta"] < -2.0
    assert ab["deltas"]["number_cue_rate_delta"] > 0.5
    assert ab["deltas"]["completion_rate_delta"] > 0.3
    assert len(ab["recommendations"]) >= 2


def test_clay_motion_remake_contract_and_opt_in_recipe():
    from content_platform.video_recipe import (
        build_visual_recipe,
        validate_clay_motion_remake_contract,
    )

    valid_spec = {
        "motion_library_id": "clay_intro_handwave_01",
        "reuse_prebaked_motion": True,
        "green_screen_hex": "#00B140",
        "turnaround_sheet": {
            "front": "ip_front.png",
            "side": "ip_side.png",
            "back": "ip_back.png",
        },
        "first_frame_ref": "ip_first_frame_01.png",
        "first_frame_confirmed": True,
        "frame_qa_required": True,
        "scene_json_bound": True,
        "original_audio_copied": False,
        "copyrighted_bgm_copied": False,
        "protected_choreography_copied": False,
        "ai_disclosure_required": True,
        "reentry_remotion_qa": True,
    }
    ok = validate_clay_motion_remake_contract(valid_spec)
    assert ok["passed"] is True
    assert ok["failures"] == []

    # Reject non-reusable white-clay generation, missing back view, unconfirmed first frame, and copyright violations
    bad = validate_clay_motion_remake_contract(
        {
            "motion_library_id": "clay_intro_02",
            "reuse_prebaked_motion": False,
            "turnaround_sheet": {"front": "a.png", "side": "b.png"},
            "first_frame_ref": "ff.png",
            "first_frame_confirmed": False,
            "original_audio_copied": True,
            "copyrighted_bgm_copied": True,
            "protected_choreography_copied": True,
            "ai_disclosure_required": False,
        }
    )
    assert bad["passed"] is False
    for expected in (
        "must_reuse_prebaked_motion_library",
        "turnaround_missing_back",
        "first_frame_confirmation_required",
        "original_audio_copy_forbidden",
        "copyrighted_bgm_copy_forbidden",
        "protected_choreography_copy_forbidden",
        "ai_disclosure_required",
    ):
        assert expected in bad["failures"]

    # Normal recipe without clay_motion_remake stays untouched; opt-in attaches validated contract without breaking core_fingerprint
    base = build_visual_recipe({"selected_pipeline": "knowledge_card_video"}, title="测试选题")
    assert "clay_motion_remake" not in base
    with_clay = build_visual_recipe(
        {"selected_pipeline": "knowledge_card_video", "clay_motion_remake": valid_spec},
        title="测试选题",
    )
    assert with_clay["clay_motion_remake"]["enabled"] is True
    assert with_clay["clay_motion_remake"]["valid"] is True
    assert with_clay["core_fingerprint"] == base["core_fingerprint"]

    # validate_visual_recipe must reject invalid clay_motion_remake (including explicit visual_recipe + path traversal + truthy copy flags)
    from content_platform.video_recipe import validate_visual_recipe

    assert validate_visual_recipe(with_clay)["passed"] is True
    bad_recipe = build_visual_recipe(
        {
            "visual_recipe": base,
            "clay_motion_remake": {
                **valid_spec,
                "first_frame_ref": "../escape.png",
                "original_audio_copied": "yes",
            },
        },
        title="测试选题",
    )
    assert bad_recipe["clay_motion_remake"]["valid"] is False
    v_bad = validate_visual_recipe(bad_recipe)
    assert v_bad["passed"] is False
    assert any("invalid_first_frame_ref" in f for f in v_bad["failures"])
    assert any("original_audio_copy_forbidden" in f for f in v_bad["failures"])
