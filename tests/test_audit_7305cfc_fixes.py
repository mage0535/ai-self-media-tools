"""Regressions for the 7305cfc audit. Each case breaks exactly one rule of an otherwise valid input."""

from __future__ import annotations

import base64
import time
from types import SimpleNamespace

import pytest

from content_platform.adaptive_packaging import export_publish_kit, render_diptych_editorial_cover
from content_platform.compliance import ComplianceChecker
from content_platform.editorial_v2 import salvage_json
from content_platform.performance_aggregate import aggregate_performance_manifests, summarize_comment_feedback_to_topics
from content_platform.pipeline import Pipeline
from content_platform.prompt_compiler import (
    MODEL_ACTING_PROFILES,
    OVERACTING_RESULT_WORDS,
    audit_acting_prompt,
    build_micro_acting_timeline,
    validate_camera_anti_waste,
    validate_camera_v11_guardrails,
)
from content_platform.risk import RiskFilter
from content_platform.studio.cards import CARD_THEMES, _CARD_THEME_SIGNALS, select_card_theme
from content_platform.video_recipe import (
    build_visual_recipe,
    plan_micro_sfx,
    tag_material_processes,
    validate_caption_spec,
    validate_clay_motion_remake_contract,
    validate_safe_zone,
    validate_visual_recipe,
)
from content_platform.visual_qa import (
    plan_bgm_chorus_windows,
    run_sample_first_gate,
    run_switch_point_visual_qa,
    validate_audio_mix_levels,
)

NAN, INF, HUGE = float("nan"), float("inf"), 10**400


def _rules(result):
    return [row["rule"] for row in result["violations"]]


# --- RiskFilter positional order (found while fixing M5) ---------------------------------------


def test_pipeline_builds_a_working_risk_filter(tmp_path):
    risk = Pipeline(SimpleNamespace(path=tmp_path / "jobs.db"), {"risk": {"timeout": 7}}).risk
    assert (risk.legacy_script, risk.timeout) == ("", 7)
    assert risk.evaluate("三步整理周报")["level"] == "pass"


# --- H1 ----------------------------------------------------------------------------------------


def test_h1_default_rotation_never_picks_the_opt_in_skin():
    recent = [name for name in CARD_THEMES if name != "crt_phosphor"]
    assert select_card_theme("SSH 终端命令行", "Shell CLI 极客") != "crt_phosphor"
    assert select_card_theme("SSH 终端命令行", "Shell CLI 极客", recent_themes=recent) == recent[0]


def test_h1_opt_in_skin_is_available_on_request():
    assert select_card_theme("SSH 终端命令行", "Shell CLI 极客", include_opt_in=True) == "crt_phosphor"


@pytest.mark.parametrize("text", ["GitHub", "digital", "click", "client", "Nutshell"])
def test_h1_ascii_signals_ignore_longer_words(text):
    assert not _CARD_THEME_SIGNALS["crt_phosphor"].search(text)


@pytest.mark.parametrize("text", ["Git", "用Git提交", "CLI工具", "ssh 登录"])
def test_h1_ascii_signals_match_whole_words_next_to_chinese(text):
    assert _CARD_THEME_SIGNALS["crt_phosphor"].search(text)


def test_h1_white_on_accent_meets_wcag_aa():
    def luminance(color):
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    assert 1.05 / (luminance(CARD_THEMES["crt_phosphor"]["accent"]) + 0.05) >= 4.5


# --- H2, L1, L2, L4 ----------------------------------------------------------------------------

CLAY = {
    "motion_library_id": "clay_wave_01",
    "reuse_prebaked_motion": True,
    "green_screen_hex": "#00B140",
    "turnaround_sheet": {"front": "f.png", "side": "s.png", "back": "b.png"},
    "first_frame_ref": "ff.png",
    "first_frame_confirmed": True,
    "frame_qa_required": True,
    "original_audio_copied": False,
    "copyrighted_bgm_copied": False,
    "protected_choreography_copied": False,
    "ai_disclosure_required": True,
}


def _recipe(clay=None):
    plan = {"selected_pipeline": "knowledge_card_video"}
    return build_visual_recipe({**plan, "clay_motion_remake": clay} if clay is not None else plan, title="t")


def _gate(**changes):
    recipe = _recipe(CLAY)
    block = {**recipe["clay_motion_remake"], **changes}
    recipe["clay_motion_remake"] = {k: v for k, v in block.items() if v is not ...}
    return validate_visual_recipe(recipe)


def test_h2_complete_contract_passes():
    assert validate_clay_motion_remake_contract(CLAY)["failures"] == []
    assert _gate()["passed"] is True


@pytest.mark.parametrize("field,failure", [
    ("original_audio_copied", "original_audio_copied_attestation_required"),
    ("copyrighted_bgm_copied", "copyrighted_bgm_copied_attestation_required"),
    ("protected_choreography_copied", "protected_choreography_copied_attestation_required"),
    ("frame_qa_required", "frame_qa_gate_required"),
    ("ai_disclosure_required", "ai_disclosure_required"),
])
def test_h2_omitted_attestation_fails(field, failure):
    spec = {k: v for k, v in CLAY.items() if k != field}
    assert validate_clay_motion_remake_contract(spec)["failures"] == [failure]


@pytest.mark.parametrize("field,failure", [
    ("original_audio_copied", "original_audio_copy_forbidden"),
    ("copyrighted_bgm_copied", "copyrighted_bgm_copy_forbidden"),
    ("protected_choreography_copied", "protected_choreography_copy_forbidden"),
])
def test_h2_copy_evidence_survives_a_forged_verdict(field, failure):
    recipe = _recipe({**CLAY, field: True})
    assert recipe["clay_motion_remake"]["contract"][field] is True
    recipe["clay_motion_remake"].update(valid=True, failures=[])
    assert validate_visual_recipe(recipe)["failures"] == [f"clay_motion_remake:{failure}"]


@pytest.mark.parametrize("changes,failure", [
    ({"valid": False}, "not_marked_valid"),
    ({"valid": "true"}, "not_marked_valid"),
    ({"valid": ...}, "not_marked_valid"),
    ({"failures": ["original_audio_copy_forbidden"]}, "original_audio_copy_forbidden"),
    ({"failures": 5}, "invalid_failures_list"),
    ({"failures": ...}, "invalid_failures_list"),
    ({"original_audio_copied": True}, "unexpected_outer_field:original_audio_copied"),
    ({"contract": "x"}, "clay_motion_remake_missing"),
])
def test_h2_gate_fails_closed_on_one_bad_block_field(changes, failure):
    assert _gate(**changes)["failures"] == [f"clay_motion_remake:{failure}"]


@pytest.mark.parametrize("ref", [
    "%2e%2e%2fpasswd", "../x.png", "a..b", "C:evil.png", "$(id)", "a\u202egnp.exe", "a\x7fb", "-rf", ".hidden", "a b", "a" * 129,
])
def test_l1_unsafe_asset_ref_fails(ref):
    assert validate_clay_motion_remake_contract({**CLAY, "first_frame_ref": ref})["failures"] == ["invalid_first_frame_ref"]


@pytest.mark.parametrize("ref", ["ip_front-01.v2.png", "A", "0"])
def test_l1_plain_asset_ref_passes(ref):
    assert validate_clay_motion_remake_contract({**CLAY, "first_frame_ref": ref})["passed"] is True


@pytest.mark.parametrize("color", [123, "#FF0000", "#FFFFFF", "#0F0", "", "#808A80"])
def test_l2_non_green_key_fails(color):
    assert validate_clay_motion_remake_contract({**CLAY, "green_screen_hex": color})["failures"] == ["invalid_green_screen_hex"]


@pytest.mark.parametrize("color", ["#00B140", "#00ff00", None])
def test_l2_green_key_or_default_passes(color):
    assert validate_clay_motion_remake_contract({**CLAY, "green_screen_hex": color})["passed"] is True


def test_l4_clay_moves_only_the_instance_fingerprint():
    plain, one, two = _recipe(), _recipe(CLAY), _recipe({**CLAY, "motion_library_id": "clay_wave_02"})
    assert len({plain["fingerprint"], one["fingerprint"], two["fingerprint"]}) == 3
    assert plain["core_fingerprint"] == one["core_fingerprint"] == two["core_fingerprint"]


# --- H3 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("material,tag", [
    ({"kind": "ai_video", "source": "a.mp4"}, "ai_generated_video"),
    ({"kind": "t2v", "source": "a.mp4"}, "ai_generated_video"),
    ({"kind": "v2v", "source": "a.mp4"}, "ai_generated_video"),
    ({"source": "sora_out.mp4"}, "ai_generated_video"),
    ({"source": "kling2_take.mp4"}, "ai_generated_video"),
    ({"source": "jimeng-01.mov"}, "ai_generated_video"),
    ({"source": "wan2.2_clip.mp4"}, "ai_generated_video"),
    ({"source": "flux.png"}, "ai_image_still"),
    ({"source": "midjourney_v7.webp"}, "ai_image_still"),
    ({"kind": "real_footage", "source": "a.mp4", "origin": "ai_generated"}, "ai_generated_video"),
    ({"kind": "real", "source": "kling_out.mp4"}, "ai_generated_video"),
    ({"kind": "hologram", "source": "a.mp4"}, "unknown_media"),
    ({"source": "clip.mp4"}, "unknown_media"),
    ({}, "unknown_media"),
])
def test_h3_ai_or_unknown_media_requires_disclosure(material, tag):
    result = tag_material_processes([material])
    assert result["items"][0]["process_tag"] == tag
    assert result["items"][0]["requires_ai_disclosure"] is result["requires_ai_disclosure"] is True


@pytest.mark.parametrize("material,tag", [
    ({"kind": "real_footage", "source": "taiwan_street.mp4"}, "real_footage"),
    ({"kind": "stock", "source": "wander.jpg"}, "licensed_stock"),
    ({"kind": "screen", "source": "demo.mp4"}, "screen_recording"),
    ({"source": "chart.svg"}, "programmatic_diagram"),
])
def test_h3_declared_non_ai_media_needs_no_disclosure(material, tag):
    item = tag_material_processes([material])["items"][0]
    assert (item["process_tag"], item["requires_ai_disclosure"]) == (tag, False)


# --- M1 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,silent,rule", [
    ("她微笑，情绪绝不收回", False, "missing_settle_phase"),
    ("保持静止，随后愤怒", False, "missing_settle_phase"),
    ("她微笑，0.2秒收回", False, "settle_too_short"),
    ("她微笑，半秒收回", False, "settle_too_short"),
    ("她微笑，1秒内收回", False, "settle_too_short"),
    ("她微笑，收回", False, "settle_too_short"),
    ("她难过后愤怒，收回情绪静止1秒", False, "too_many_emotional_turns"),
    ("她泪流 满面，收回情绪静止1秒", False, "overacting_result_words"),
    ("胸口和锁骨一起起伏", False, "breathing_cue_stacked"),
    ("她看向窗外", True, "missing_silent_mouth_lock"),
    ("她不是不说话", True, "missing_silent_mouth_lock"),
    ("嘴唇闭着，她大声说台词", True, "dialogue_in_silent_shot"),
    ("She sobs, then settles for 2 seconds", False, "unsupported_language"),
])
def test_m1_single_acting_violation(text, silent, rule):
    result = audit_acting_prompt(text, silent=silent)
    assert result["passed"] is False
    assert rule in _rules(result)
    assert set(_rules(result)) <= {rule, "dialogue_in_silent_shot"}


@pytest.mark.parametrize("text,silent", [
    ("她不紧张也不生气，平静看镜头", False),
    ("她微笑，收回情绪静止1秒，镜头缓慢后退", False),
    ("她微笑，收回情绪，停留两秒", False),
    ("她不说话，嘴唇闭着，没有台词", True),
])
def test_m1_valid_acting_prompt_passes(text, silent):
    assert _rules(audit_acting_prompt(text, silent=silent)) == []


@pytest.mark.parametrize("text", ["她特别开心", "她忍不住微笑", "她无奈地微笑", "她不停地微笑"])
def test_m1_lookalike_words_are_not_negation(text):
    assert audit_acting_prompt(text)["emotion_clusters"] == ["joy"]


@pytest.mark.parametrize("word", OVERACTING_RESULT_WORDS)
def test_m1_every_suggested_replacement_passes_alone(word):
    assert _rules(audit_acting_prompt(OVERACTING_RESULT_WORDS[word])) == []


# --- M2 ----------------------------------------------------------------------------------------

BEATS = {"rise": "她看向桌面", "turn": "视线抬起停顿半拍", "release": "下巴轻轻皱起", "settle": "收回情绪，静止"}


def test_m2_each_model_compiles_a_different_prompt_that_passes_its_own_audit():
    built = {model: build_micro_acting_timeline(**BEATS, model=model) for model in MODEL_ACTING_PROFILES}
    assert {"jimeng", "kling", "wan", "h3"} == set(built)
    assert all(row["passed"] for row in built.values())
    assert len({row["prompt"] for row in built.values()}) == len(built)
    for model, row in built.items():
        assert _rules(audit_acting_prompt(row["prompt"], silent=True, model=model)) == []


@pytest.mark.parametrize("model,passed", [("jimeng", False), ("wan", False), ("kling", True), ("h3", True)])
def test_m2_two_signals_respect_each_profile(model, passed):
    result = build_micro_acting_timeline(**{**BEATS, "release": "下巴轻轻皱起、鼻翼微张"}, model=model)
    assert result["passed"] is passed
    assert result["failures"] == ([] if passed else ["audit:too_many_signals"])


def test_m2_three_signals_exceed_kling():
    result = build_micro_acting_timeline(**{**BEATS, "release": "下巴轻皱、鼻翼微张、手指轻攥"}, model="kling")
    assert result["failures"] == ["audit:too_many_signals"] and result["prompt"] == ""


@pytest.mark.parametrize("model,passed", [("h3", False), ("wan", False), ("jimeng", True), ("kling", True)])
def test_m2_named_part_is_required_only_where_the_profile_says_so(model, passed):
    result = build_micro_acting_timeline(**{**BEATS, "release": "神情轻轻一动"}, model=model)
    assert result["failures"] == ([] if passed else ["audit:missing_part_or_second"])


def test_m2_settle_beat_needs_a_settle_cue():
    assert build_micro_acting_timeline(**{**BEATS, "settle": "继续看窗外"})["failures"] == ["settle_beat_without_settle_cue"]


def test_m2_silent_builder_rejects_dialogue():
    beats = {**BEATS, "turn": "她说：你好"}
    assert build_micro_acting_timeline(**beats)["failures"] == ["audit:dialogue_in_silent_shot"]
    assert build_micro_acting_timeline(**beats, silent=False)["passed"] is True


# --- M3 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("move,rule", [
    ("推进 dolly-in", "bilingual_duplicate_camera_move"),
    ("拉远 zoom-out", "bilingual_duplicate_camera_move"),
    ("dolly-in then dolly-out", "conflicting_camera_directions"),
    ("camera pushes in then pulls back", "conflicting_camera_directions"),
    ("推近后再拉开", "conflicting_camera_directions"),
    ("orbiting shot", "orbit_missing_center_subject"),
    ("orbit around the", "orbit_missing_center_subject"),
    ("360 degree spin", "orbit_missing_center_subject"),
    ("缓慢环绕一圈", "orbit_missing_center_subject"),
    ("以3秒为圆心环绕", "orbit_missing_center_subject"),
])
def test_m3_single_camera_violation(move, rule):
    assert _rules(validate_camera_v11_guardrails({"camera_movement": move})) == [rule]


@pytest.mark.parametrize("move", [
    "环绕主角一圈", "环绕着主播缓慢移动", "以主角为圆心环绕", "orbit the presenter slowly", "orbiting around 主角",
    "不要推进，只拉远", "do not push in, pull back slowly", "slow dolly-in",
])
def test_m3_valid_camera_move_passes(move):
    assert _rules(validate_camera_v11_guardrails({"camera_movement": move})) == []


@pytest.mark.parametrize("shot,rule", [
    ({"foo": 1}, "empty_shot_text"),
    ({"camera_movement": "  "}, "empty_shot_text"),
    ({"camera_movement": 5}, "invalid_field_type"),
    ({"camera_movement": ["推进"]}, "invalid_field_type"),
    ({}, "invalid_shot"),
])
def test_m3_unusable_shot_fails(shot, rule):
    assert _rules(validate_camera_v11_guardrails(shot)) == [rule]


# --- M4 ----------------------------------------------------------------------------------------

POINT = {
    "at_sec": 0.0, "mean_luma": 110.0, "luma_std": 28.0, "is_blank": False, "has_visual_hook": True,
    "face_boxes": [{"x": 0.3, "y": 0.1, "w": 0.3, "h": 0.2}],
    "overlay_boxes": [{"name": "sub", "x": 0.1, "y": 0.6, "w": 0.6, "h": 0.1}],
}


def _qa(point, **kwargs):
    return [row["detail"] for row in run_switch_point_visual_qa([point], **kwargs)["failures"]]


def test_m4_fully_measured_point_passes():
    assert _qa(POINT) == [] and _qa({**POINT, "face_boxes": [], "overlay_boxes": []}) == []


@pytest.mark.parametrize("field", ["at_sec", "mean_luma", "luma_std", "face_boxes", "overlay_boxes"])
def test_m4_each_missing_measurement_fails(field):
    assert _qa({k: v for k, v in POINT.items() if k != field}) == [f"{field}_missing_or_invalid"]


@pytest.mark.parametrize("field,value,detail", [
    ("mean_luma", NAN, "mean_luma_missing_or_invalid"),
    ("luma_std", INF, "luma_std_missing_or_invalid"),
    ("at_sec", HUGE, "at_sec_missing_or_invalid"),
    ("is_blank", "true", "is_blank_not_boolean"),
    ("has_visual_hook", 1, "has_visual_hook_not_boolean"),
    ("face_boxes", [{"x": NAN, "y": 0.1, "w": 0.3, "h": 0.2}], "face_box_not_normalized"),
    ("face_boxes", [{"x": 300, "y": 100, "w": 300, "h": 200}], "face_box_not_normalized"),
    ("face_boxes", ["x"], "face_box_not_normalized"),
    ("overlay_boxes", ["x"], "overlay_box_not_a_mapping"),
    ("overlay_boxes", [{**POINT["overlay_boxes"][0], "overflows": "true"}], "overflows_not_boolean"),
])
def test_m4_malformed_measurement_fails(field, value, detail):
    assert _qa({**POINT, field: value}) == [detail]


def test_m4_non_mapping_point_and_nan_threshold_fail():
    assert run_switch_point_visual_qa([POINT, None])["passed"] is False
    assert _qa(POINT, max_face_overlap=NAN) == ["invalid_threshold"]


def test_m4_audio_mix_needs_a_voice_track():
    assert validate_audio_mix_levels({"sfx": -10})["failures"] == ["voice_track_missing"]
    assert validate_audio_mix_levels({"voice": -4.5, "sfx": -10})["passed"] is True


SAMPLE = {"sample_verified": True, "visual_qa_passed": True, "audio_mix_passed": True, "compliance_passed": True}


@pytest.mark.parametrize("tier,failures", [
    ("low", []),
    ("HIGH", ["high_risk_blocker_present"]),
    ("HIGH ", ["risk_tier_missing_or_invalid"]),
    (" low", ["risk_tier_missing_or_invalid"]),
    (None, ["risk_tier_missing_or_invalid"]),
    ("unknown", ["risk_tier_missing_or_invalid"]),
])
def test_m4_sample_gate_risk_tier(tier, failures):
    assert run_sample_first_gate({**SAMPLE, "risk_tier": tier})["failures"] == failures


# --- M5 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,tier", [
    ("１００％有效", "medium"), ("100 % 有 效", "medium"), ("包 治 百 病", "high"), ("包治\u200b百病", "high"), ("包　治百病", "high"),
])
def test_m5_compliance_sees_through_obfuscation(text, tier):
    result = ComplianceChecker().evaluate(f"本品{text}，放心。")
    assert (result["level"], result["risk_tier"]) == ("review", tier)
    assert result["audit_diff"][0]["original"] == text
    assert result["rewritten_text"].startswith("本品") and result["rewritten_text"].endswith("，放心。")
    assert text not in result["rewritten_text"]


def test_m5_risk_filter_sees_through_obfuscation():
    assert RiskFilter().evaluate("制 作\u200b炸 弹")["level"] == "block"
    assert RiskFilter().evaluate("保 证 收 益")["hits"] == ["保证收益"]


def test_m5_spacing_never_joins_separate_lines():
    assert RiskFilter().evaluate("内幕\n消息")["level"] == "pass"


@pytest.mark.parametrize("suffix", "步条点个次")
def test_m5_ordinals_are_never_rewritten(suffix):
    result = RiskFilter().evaluate(f"第一{suffix}先核对出处")
    assert result["rewritten_text"] == f"第一{suffix}先核对出处" and result["audit_diff"] == []
    assert result["level"] == "review"  # detection is unchanged


def test_m5_real_ranking_claim_is_still_rewritten():
    assert "第一" not in RiskFilter().evaluate("销量第一，放心买")["rewritten_text"]


def test_m5_clean_full_width_text_and_keys_are_untouched():
    text = "ＡＢＣ，三步整理周报：①②③"
    risk, compliance = RiskFilter().evaluate(text), ComplianceChecker().evaluate(text)
    assert risk["rewritten_text"] == compliance["rewritten_text"] == text
    assert set(risk) == {"level", "risk_tier", "hits", "tiered_hits", "rewritten_text", "audit_diff", "legacy"}
    assert set(compliance) == {"level", "risk_tier", "findings", "platforms", "rewritten_text", "audit_diff"}


# --- M6 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("raw,data", [
    ('{"a": "他说“你好”",}', {"a": "他说“你好”"}),
    ('```json\n{"a": "x,]"}\n```', {"a": "x,]"}),
    ('{"a": "x,]", "b": [1, 2,],}', {"a": "x,]", "b": [1, 2]}),
    ('结果：{"a": "q\\",}"} 完', {"a": 'q",}'}),
    ('{“a”: “b”,}', {"a": "b"}),
])
def test_m6_repairs_preserve_string_contents(raw, data):
    result = salvage_json(raw)
    assert result["ok"] is True and result["data"] == data


def test_m6_input_size_is_capped():
    assert salvage_json("[" + "1," * 100_000 + "1]")["error"] == "input_too_large"


@pytest.mark.parametrize("raw", ["{" * 200_000, "[" * 200_000, '\\"' * 100_000, '{"' * 100_000])
def test_m6_hostile_input_fails_quickly(raw):
    started = time.perf_counter()
    assert salvage_json(raw)["ok"] is False
    assert time.perf_counter() - started < 5


# --- L3 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("value", [HUGE, NAN, INF, True, "4"])
def test_l3_acting_duration_must_be_a_finite_number(value):
    assert _rules(audit_acting_prompt("她看向窗外", duration_sec=value)) == ["invalid_duration_sec"]


def test_l3_huge_integers_never_raise():
    assert _rules(validate_camera_anti_waste({"duration_sec": HUGE})) == ["duration_and_motion_budget"]
    spec = {"schema_version": 1, "font": "Smiley Sans", "max_chars_per_line": HUGE, "cues": []}
    assert validate_caption_spec(spec)["failures"] == ["max_chars_per_line_out_of_range_8_20"]
    assert validate_safe_zone("douyin", [{"x": HUGE, "y": 0, "w": 1, "h": 1}])["passed"] is False
    assert plan_micro_sfx([1.0, HUGE], db_level=HUGE)[0]["gain_db"] == -14.0


@pytest.mark.parametrize("value", [HUGE, NAN, INF])
def test_l3_bgm_duration_must_be_finite(value):
    with pytest.raises(ValueError, match="invalid_duration_sec"):
        plan_bgm_chorus_windows(value, [])


def test_l3_sample_batch_count_must_be_finite():
    assert run_sample_first_gate({**SAMPLE, "risk_tier": "low"}, full_batch_count=NAN)["failures"] == ["invalid_full_batch_count"]


@pytest.mark.parametrize("manifest", [None, 5, "x", []])
def test_l3_non_mapping_manifest_is_excluded(manifest):
    result = aggregate_performance_manifests([manifest])
    assert result["excluded"] == [{"platform_run_id": "", "reason": "manifest_not_a_mapping"}]


@pytest.mark.parametrize("likes", [NAN, INF, HUGE])
def test_l3_bad_like_counts_are_ignored(likes):
    result = summarize_comment_feedback_to_topics([{"text": "多少钱", "likes": likes}], min_mentions=1)
    assert result["topic_candidates"][0]["likes"] == 0


# --- L5, L6 ------------------------------------------------------------------------------------

PNG_URI = "data:image/png;base64," + base64.b64encode(b"png").decode()


def test_l5_embedded_image_is_used():
    assert f"url('{PNG_URI}')" in render_diptych_editorial_cover(title="t", image_data_uri=PNG_URI)["html"]


@pytest.mark.parametrize("uri", [
    "https://example.org/a.png", PNG_URI + "\n", PNG_URI + "');}*{display:none}", "data:image/svg+xml;base64,AAAA", "data:text/html;base64,AAAA",
])
def test_l5_other_image_sources_are_rejected(uri):
    with pytest.raises(ValueError, match="invalid_image_data_uri"):
        render_diptych_editorial_cover(title="t", image_data_uri=uri)


@pytest.mark.parametrize("boxes,done", [
    ([{"name": "ok", "x": 0.1, "y": 0.4, "w": 0.5, "h": 0.1}], True),
    ([{"name": "under_buttons", "x": 0.5, "y": 0.4, "w": 0.5, "h": 0.1}], False),
    (["x"], False),
    ([], False),
    (None, False),
])
def test_l6_safe_zone_item_needs_a_real_passing_check(boxes, done):
    kit = export_publish_kit(title="t", script_body="b", recipe={"modules": ["platform_safe_zone"]}, overlay_boxes=boxes)
    (item,) = [row for row in kit["checklist"] if row["item"] == "platform_safe_zone_checked"]
    assert item["done"] is done
