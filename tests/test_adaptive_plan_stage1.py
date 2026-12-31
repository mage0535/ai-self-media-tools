"""Stage 1 offline tests: RIA-TV++ catalog, local-store exemplars & hooks, 4+1 metadata,
material process tagging, 3D variants, portable style/caption validators, editorial_v2,
4-way parallel attribution, and positive/negative routing fixture.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from content_platform import hooks_loader
from content_platform.editorial_v2 import salvage_json, score_hook, verify_closure
from content_platform.video_recipe import (
    build_four_plus_one_metadata,
    build_visual_recipe,
    derive_3d_variants,
    load_effect_module_registry,
    select_adaptive_exemplar,
    tag_material_processes,
    validate_caption_spec,
    validate_style_document,
)
from content_platform.viral_breakdown import (
    build_parallel_attribution_template,
    extract_parallel_attribution,
)

ROOT = Path(__file__).resolve().parents[1]


def test_registry_has_ria_tv_fields_local_store_exemplars_and_audio_mix_targets():
    reg = load_effect_module_registry()
    exemplars = reg["adaptive_exemplars"]
    for eid in ("store_discovery", "store_visit_log", "signature_experience", "local_group_buy"):
        assert eid in exemplars
        assert exemplars[eid]["domain"] == "local_store"
    for eid, spec in exemplars.items():
        assert isinstance(spec.get("stop_conditions"), list) and len(spec["stop_conditions"]) >= 2, eid
        assert isinstance(spec.get("failure_modes"), list) and len(spec["failure_modes"]) >= 2, eid
    assert reg["audio_mix_targets"] == {
        "voice": [-6, -3],
        "bgm": [-18, -12],
        "sfx": [-15, -8],
        "ambient": [-22, -16],
    }


def test_hooks_library_and_loader_merge_local_store_and_parallel_attribution(monkeypatch, tmp_path):
    legacy = tmp_path / "hooks_library.json"
    legacy.write_text(
        json.dumps({
            "title": [{"id": f"T{i}", "template": f"t{i}"} for i in range(1, 11)],
            "opening": [{"id": f"H{i}", "template": f"h{i}"} for i in range(1, 6)],
            "ending": [{"id": "E1", "template": "e1"}],
            "sections": {"title": "标题"},
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(hooks_loader, "LIB_JSON", legacy)
    monkeypatch.setattr(hooks_loader, "_CACHE", None)
    loaded = hooks_loader.load_hooks()
    assert len(loaded["local_store_hooks"]) == 4
    assert {h["exemplar"] for h in loaded["local_store_hooks"]} == {
        "store_discovery", "store_visit_log", "signature_experience", "local_group_buy"
    }
    pa = loaded["parallel_attribution_structures"]
    assert any(item["key"] == "not_because_but_because" and item["pair_count"] == 4 for item in pa)


def test_four_plus_one_metadata_defaults_and_per_field_overrides():
    meta = build_four_plus_one_metadata(
        title="AI 整理周报避坑指南：3步把40分钟压到5分钟",
        script_body="第一步先核对原始表格，第二步逐项校验数据来源。",
        platform="xiaohongshu",
        topic="效率工具",
    )
    assert meta["platform"] == "xiaohongshu"
    assert meta["cover_main_title"]
    assert meta["cover_subtitle"]
    assert meta["publish_title"]
    assert len(meta["search_hashtags"]) >= 2
    assert all(tag.startswith("#") for tag in meta["search_hashtags"])
    assert meta["comment_starter"]
    assert meta["overridden_fields"] == []

    overridden = build_four_plus_one_metadata(
        title="原标题",
        platform="douyin",
        overrides={
            "cover_main_title": "自定义主标",
            "search_hashtags": ["探店实录", "#同城美食"],
            "comment_starter": "你在哪个区？留言我下期去测。",
        },
        cover_subtitle="自定义副标",
    )
    assert overridden["cover_main_title"] == "自定义主标"
    assert overridden["cover_subtitle"] == "自定义副标"
    assert overridden["search_hashtags"] == ["#探店实录", "#同城美食"]
    assert overridden["comment_starter"] == "你在哪个区？留言我下期去测。"
    assert set(overridden["overridden_fields"]) == {
        "cover_main_title", "cover_subtitle", "search_hashtags", "comment_starter"
    }


def test_tag_material_processes_and_3d_variants_with_distinct_fingerprints():
    tagged = tag_material_processes([
        {"source": "store_front.mp4", "kind": "real_footage"},
        {"source": "chart.svg", "kind": "remotion"},
        {"source": "shot_01_i2v.mp4", "kind": "still_to_video"},
        {"source": "voice_zh.wav", "kind": "tts"},
    ])
    assert tagged["total"] == 4
    assert tagged["counts"]["real_footage"] == 1
    assert tagged["counts"]["programmatic_diagram"] == 1
    assert tagged["counts"]["still_to_video"] == 1
    assert tagged["counts"]["voiceover_track"] == 1
    assert tagged["requires_ai_disclosure"] is True
    assert all(item["text_baked_forbidden"] is True for item in tagged["items"])

    base = build_visual_recipe({"platforms": ["douyin"]}, title="探店拆解", adaptive_routing=True)
    variants = derive_3d_variants(
        base,
        hooks=["反常识开场", "数字结果开场"],
        voices=["沉稳男声", "清亮女声"],
        camera_skins=["warm_journal", "clean_tech"],
        max_variants=6,
    )
    assert len(variants) == 6
    fps = [v["variant_fingerprint"] for v in variants]
    assert len(set(fps)) == 6
    assert "camera_skin" not in base["style_variants"]


def test_portable_style_document_and_caption_spec_validators():
    good_style = {
        "schema_version": "1.0",
        "palette": ["#FAFAF9", "#1C1917", "#B45309"],
        "fonts": ["Noto Sans CJK SC", "Smiley Sans"],
        "typography": {"body_px": 24, "headline_px": 56},
        "text_separated_from_base_media": True,
    }
    assert validate_style_document(good_style)["passed"] is True

    bad_style = {
        "schema_version": "1.0",
        "palette": ["#111", "#222", "#333", "#444"],
        "fonts": ["Microsoft YaHei"],
        "typography": {"body_px": 12, "headline_px": 10},
        "text_separated_from_base_media": False,
    }
    res_style = validate_style_document(bad_style)
    assert res_style["passed"] is False
    assert "palette_exceeds_3_colors" in res_style["failures"]
    assert "text_baked_into_base_media_forbidden" in res_style["failures"]

    good_cap = {
        "schema_version": "1.0",
        "font": "Noto Sans CJK SC",
        "max_chars_per_line": 14,
        "highlight_scale": 1.15,
        "cues": [
            {"start": 0.0, "end": 2.0, "text": "第一步先核对原始表格"},
            {"start": 2.0, "end": 4.2, "text": "第二步再看关键数据来源"},
        ],
    }
    assert validate_caption_spec(good_cap)["passed"] is True

    bad_cap = {
        "schema_version": "1.0",
        "font": "UnknownFont",
        "max_chars_per_line": 30,
        "highlight_scale": 2.0,
        "cues": [
            {"start": 0.0, "end": 2.5, "text": "第一行\n，孤立标点"},
            {"start": 2.0, "end": 3.0, "text": "重叠字幕"},
        ],
    }
    res_cap = validate_caption_spec(bad_cap)
    assert res_cap["passed"] is False
    assert any("orphan_leading_punctuation" in f for f in res_cap["failures"])
    assert any("overlapping_previous" in f for f in res_cap["failures"])


def test_editorial_v2_score_hook_verify_closure_and_salvage_json():
    strong = score_hook("把40分钟周报压到3步，打工人为什么还在返工？", platform="douyin")
    weak = score_hook("哈喽大家好今天给大家分享一个日常想法", platform="douyin")
    assert strong["score"] >= 80 and strong["grade"] == "A"
    assert weak["score"] < strong["score"] and "filler_opener_detected" in weak["warnings"]

    closed = verify_closure(
        "为什么你按教程做周报还是返工？",
        "很多人忽略了原始表格核对，其实按这3步核对流程就能避免返工。",
        "记住这个核对结论，收藏照着做就行。",
    )
    assert closed["passed"] is True and closed["closure_score"] >= 0.55

    unclosed = verify_closure("为什么量化模型延迟突然暴涨？", "今天天气不错去公园散步了。", "")
    assert unclosed["passed"] is False

    salvaged = salvage_json('Here is the output:\n```json\n{"title": "测试", "items": [1, 2,],}\n```\nThanks!')
    assert salvaged["ok"] is True and salvaged["repaired"] is True
    assert salvaged["data"] == {"title": "测试", "items": [1, 2]}
    assert salvage_json("not json at all", default={"fallback": True})["ok"] is False


def test_viral_breakdown_four_way_parallel_attribution():
    tpl = build_parallel_attribution_template("这条探店视频为什么高完播")
    assert tpl["structure_key"] == "not_because_but_because"
    assert tpl["pair_count"] == 4
    extracted = extract_parallel_attribution(tpl["rendered_text"])
    assert extracted["is_four_way_complete"] is True
    assert extracted["pair_count"] == 4


def test_positive_and_negative_routing_fixture_covers_diverse_topics():
    fixture = json.loads((ROOT / "tests" / "fixtures" / "routing_prompts.json").read_text(encoding="utf-8"))
    pos_cases = fixture["should_trigger"]
    assert len(pos_cases) >= 5
    routed_ids = set()
    for case in pos_cases:
        res = select_adaptive_exemplar(
            title=case["title"],
            script_body=case["script_body"],
            prompt=case.get("prompt", ""),
            platform=case["platform"],
        )
        routed_ids.add(res["exemplar_id"])
        assert res["exemplar_id"] == case["expected_exemplar"], f"{case['id']} routed to {res['exemplar_id']}"
    assert len(routed_ids) >= 6

    for case in fixture["should_not_trigger"]:
        res = select_adaptive_exemplar(
            title=case["title"],
            script_body=case["script_body"],
            prompt=case.get("prompt", ""),
            platform=case["platform"],
        )
        assert res["exemplar_id"] not in case["forbidden_exemplars"], f"{case['id']} misfired to {res['exemplar_id']}"
        if "expected_fallback" in case:
            assert res["exemplar_id"] == case["expected_fallback"]
