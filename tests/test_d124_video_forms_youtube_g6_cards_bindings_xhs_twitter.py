"""Regression tests for d124 Wave A/B deterministic fixes."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from content_platform.formatters import XHS_TEXT_LIMIT, _note_text
from content_platform.generator import DraftGenerator
from content_platform.mandatory_quality_context import _compile_applicability
from content_platform.media import MediaBridge
from content_platform.media_quality import _valid_knowledge_card
from content_platform.overnight_batch import _interleave_platform_candidates
from content_platform.pipeline import Pipeline
from content_platform.quality_gates import (
    _clean_section_card_summary,
    _knowledge_card_html,
    render_wechat_local_article,
)
from content_platform.video_generation_contract import (
    InvalidGenerationContract,
    compile_generation_contract,
)
from content_platform.video_platform_profile import (
    AmbiguousVideoPlatform,
    resolve_video_platform_id,
    resolve_video_platform_profile,
)


def _pin(name: str = "x") -> dict[str, str]:
    return {"path": f"/tmp/{name}", "sha256": "a" * 64}


def test_mandatory_quality_context_accepts_handoff_and_knowledge_short_video():
    parts = {
        role: [_pin(role)]
        for role in (
            "publication_copy",
            "title",
            "body",
            "video",
            "narration",
            "subtitles",
            "backgrounds",
            "covers",
            "source_script",
            "rights",
        )
    }
    entry = {"lane": "real_world_ai_implementation", "quality_gates": ["full_ops_workflow"]}
    for form in ("handoff_video", "knowledge_short_video"):
        required, check_parts, na = _compile_applicability(form, parts, {"global_hard_gates": {}}, entry, "b" * 64)
        assert "duration" in required["auto"]
        assert "audio_subtitle_sync" in required["auto"]
        assert "complete_playback" in required["watch"]
        assert "scene_semantic_match" in required["vlm"]
        assert "duration" in check_parts
        assert not na


def test_youtube_profile_resolution_preserves_strict_guard_and_resolves_slot_forms(tmp_path: Path):
    with pytest.raises(AmbiguousVideoPlatform, match="youtube_shorts or youtube_long_form"):
        resolve_video_platform_profile("youtube")

    assert resolve_video_platform_id("youtube", content_form="handoff_video") == "youtube_long_form"
    assert resolve_video_platform_id("youtube", content_form="youtube_shorts") == "youtube_shorts"
    assert resolve_video_platform_id("youtube", aspect_ratio="9:16") == "youtube_shorts"
    assert resolve_video_platform_id("youtube") == "youtube"

    script_file = tmp_path / "script.txt"
    script_file.write_text("Step 1 check inputs. Step 2 human signoff.", encoding="utf-8")
    base_plan = {
        "run_id": "yt-check-001",
        "revision": 1,
        "platforms": ["youtube"],
        "lane": "real_world_ai_implementation",
        "content_type": "workflow",
        "evidence_shapes": ["document", "annotations"],
        "viewer_job": "follow a workflow",
        "canonical_output_name": "youtube.mp4",
        "audio_plan": {
            "route": "embedded_licensed_bgm",
            "route_reason": "licensed bed supports the narrated workflow",
            "source_audio_action": "replace",
            "fallback_route": "sfx_only",
            "license": "Pixabay Content License",
            "source_url": "https://pixabay.com/music/workflow-bed",
            "fingerprint": "sha256:workflow-bed",
            "rights_scope": "worldwide_social_video",
        },
        "hot_viral_samples": [
            {
                "platform": "youtube_long_form",
                "lane": "real_world_ai_implementation",
                "source": "youtube_public_work",
                "signal_type": "ranked_content_candidate",
                "canonical_url": "https://www.youtube.com/watch?v=abc123",
                "content_id": "abc123",
                "author": "creator",
                "published_at": "2026-12-01T08:00:00+00:00",
                "observed_at": "2026-12-01T09:00:00+00:00",
                "metrics": {"views": 12000, "likes": 800},
                "content_evidence": {"frames": ["frame-1"], "transcript": "evidence"},
                "breakdown": {
                    "copy": "result first",
                    "hook": "show duplicate invoice",
                    "writing_style": "direct",
                    "illustration": "annotated documents",
                    "cover": "inputs to states",
                    "video_structure": "conflict-input-match-review",
                    "motion": "local reveal",
                    "transition": "match cuts",
                    "CTA": "which step first",
                },
            }
        ],
        "hot_viral_source_statuses": {"youtube_public_work": "ready"},
        "visual_contract": [
            {
                "beat_id": f"s{idx:02d}",
                "content_job": f"step {idx}",
                "visual_hook": f"hook {idx}",
                "visual_mode": "annotation_callout",
                "template_id": f"tpl_{idx}",
                "evidence_asset": f"ev_{idx}.png",
                "group_motion": ["callout_draw"],
                "platform_reason": "YouTube evidence",
                "reading_hold_seconds": 2.0,
            }
            for idx in range(1, 9)
        ],
    }
    # Bare ambiguous youtube plan with no content_form/video_platform_profile_id MUST still fail closed.
    with pytest.raises(InvalidGenerationContract, match="youtube_shorts or youtube_long_form"):
        compile_generation_contract(base_plan, output_dir=tmp_path / "out_ambig", input_paths={"script": script_file})

    resolved_plan = {
        **base_plan,
        "content_form": "handoff_video",
        "hot_viral_samples": [
            {**base_plan["hot_viral_samples"][0], "platform": "youtube_long_form"},
        ],
    }
    contract = compile_generation_contract(resolved_plan, output_dir=tmp_path / "out_ok", input_paths={"script": script_file})
    assert contract["platform_profile"]["id"] == "youtube_long_form"


def test_article_sections_always_pads_to_5_and_non_wechat_cards_honest():
    body_3h2 = (
        "开篇痛点总结。\n\n"
        "## 一、先对输入字段\n检查原始输入，不跳过字段核对。\n\n"
        "## 二、再查流程分支\n先跑基准样例，再人工抽检异常。\n\n"
        "## 三、留存复核签收\n单工位试测不替代整线放行。\n\n"
        "日常复盘关键要点总结。"
    )
    sections = DraftGenerator._article_sections(body_3h2, "工位核对")
    assert len(sections) == 5
    assert [s["title"] for s in sections[:3]] == ["一、先对输入字段", "二、再查流程分支", "三、留存复核签收"]

    gen = DraftGenerator({"generation": {"provider": "mock"}})
    for plat, expected_layout, expected_rendered in (
        ("zhihu", "text_free_scene_illustration", False),
        ("juejin", "text_free_scene_illustration", False),
        ("wechat", "split_comparison", None),
    ):
        meta = {"strategy": {"primary_platforms": [plat]}, "content_form": "long_article"}
        gen._attach_article_packet_evidence("工位核对", {"platforms": [plat]}, body_3h2, {"trend_stage": "", "trend_angle": ""}, meta)
        cards = meta["embedded_knowledge_cards"]
        assert len(cards) == 3
        assert all(_valid_knowledge_card(c) for c in cards)
        assert cards[0]["layout"] == expected_layout
        if expected_rendered is False:
            assert all(c.get("rendered") is False for c in cards)
        else:
            assert [c["layout"] for c in cards] == ["split_comparison", "step_checklist", "decision_matrix"]


def test_manifest_syncs_section_to_visual_binding_and_fallback_attempts(tmp_path: Path):
    img_paths = []
    rows_provenance = []
    store_artifacts = []
    section_map = []
    rendered_titles = ["第一步：先看输入", "第二步：对照偏差", "第三步：人工签收"]
    for idx, sec_title in enumerate(rendered_titles, start=1):
        p = tmp_path / "artifacts" / "job1" / f"section-0{idx}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        raw = f"img-{idx}".encode()
        p.write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        img_paths.append(p)
        store_artifacts.append({"kind": "image", "path": str(p), "checksum": sha})
        section_map.append({"section": sec_title, "image": str(p), "purpose": f"illustrate {sec_title}", "semantic_match": True, "semantic_match_score": 0.86})
        rows_provenance.append({
            "scene_id": sec_title if idx > 1 else "cover",
            "path": str(p),
            "origin": "ai_generated",
            "source_url": "generated:openai-codex",
            "license": "generated",
            "semantic_match_score": 0.86,
            "match_reason": "aligned",
            "candidate_attempts": [
                {"provider": "stock", "origin": "real_photo", "source_url": "", "score": None, "reason": "ImageProviderError: empty result", "kept": False},
                {"provider": "openai-codex", "origin": "ai_generated", "source_url": "", "score": 0.86, "reason": "aligned", "kept": True},
            ],
        })
    art_dir = tmp_path / "artifacts" / "job1"
    (art_dir / "section_image_map.json").write_text(json.dumps(section_map, ensure_ascii=False), encoding="utf-8")
    (art_dir / "asset_provenance.json").write_text(json.dumps({"assets": rows_provenance}, ensure_ascii=False), encoding="utf-8")

    fake_pipe = SimpleNamespace(
        data_dir=tmp_path,
        store=SimpleNamespace(artifacts=lambda _jid: store_artifacts),
        _rendered_background=Pipeline._rendered_background,
        _rendered_asset_mix=Pipeline._rendered_asset_mix,
        _register_auxiliary_artifact=lambda *a, **k: None,
    )
    draft = {
        "title": "工位复核",
        "body": "## 第一步\n...",
        "draft_meta": {
            "strategy": {"primary_platforms": ["juejin"]},
            "article_recipe": {
                "first_screen_contract": {"title": "old"},
                "section_to_visual_binding": [{"section": "stale_heading", "visual": "real_scene_1", "match_reason": "stale"}],
            },
            "knowledge_card_plan": {},
        },
    }
    Pipeline._write_article_artifact_manifest(fake_pipe, "job1", draft)
    bindings = draft["draft_meta"]["article_recipe"]["section_to_visual_binding"]
    assert [b["section"] for b in bindings] == rendered_titles
    assert [b["visual"] for b in bindings] == [str(p) for p in img_paths]

    fb_records = MediaBridge._fallback_error_attempt_records({
        "fallback_errors": [
            "stock: ImageProviderError: all stock providers failed",
            "cloudflare: ImageProviderError: HTTP 429 quota exhausted",
        ]
    })
    assert [r["provider"] for r in fb_records] == ["stock", "cloudflare"]
    assert fb_records[0]["origin"] == "real_photo"
    assert fb_records[1]["origin"] == "ai_generated"
    assert all(r["kept"] is False and r["score"] is None for r in fb_records)

    mix = Pipeline._rendered_asset_mix(rows_provenance, draft)
    assert "stock(real_photo:status=failed:" in mix["real_material_retrieval"]
    assert "openai-codex(ai_generated:score=0.86,kept=True)" in mix["real_material_retrieval"]


def test_wechat_knowledge_cards_strip_markdown_distinct_layouts_and_section_end(tmp_path: Path):
    bg = tmp_path / "artifacts" / "wc1" / "section-01.png"
    bg.parent.mkdir(parents=True, exist_ok=True)
    bg.write_bytes(b"PNG")
    dummy_renderer = SimpleNamespace(
        CARD_W=1080,
        CARD_H=1440,
        PALETTES=[{"accent": "#38bdf8"}, {"accent": "#f59e0b"}, {"accent": "#4ade80"}],
        render_card_html=lambda card, idx, pal, layout, uri, total: "<html><head></head><body></body></html>",
    )
    digest = _clean_section_card_summary(
        "- 先检查 `Skill.md` 和 **事项、负责人、期限** 字段。\n"
        "- 参考 [操作指南](https://example.com) 做人工复核。\n"
        "- 异常样本单独登记后交由负责人签字。"
    )
    assert "`" not in digest and "**" not in digest and "https://" not in digest

    html0 = _knowledge_card_html(dummy_renderer, "先检查 `Skill.md` 边界", [digest], bg, 0)
    html1 = _knowledge_card_html(dummy_renderer, "触发与接管步骤", [digest], bg, 1)
    html2 = _knowledge_card_html(dummy_renderer, "**事项、负责人、期限** 核对表", [digest], bg, 2)
    for h in (html0, html1, html2):
        assert "`" not in h and "**" not in h
        assert "Skill.md" in h
        assert "background:url('file://" in h
    assert "要点卡 01 · 场景对照" in html0 and "photo-window" in html0
    assert "要点卡 02 · 步骤清单" in html1 and "checklist-box" in html1
    assert "要点卡 03 · 复核矩阵" in html2 and "matrix-grid" in html2

    # Verify section-end card placement in render_wechat_local_article
    art_dir = tmp_path / "artifacts" / "wc2"
    (art_dir / "knowledge_cards").mkdir(parents=True, exist_ok=True)
    sec_imgs = []
    cards = []
    headings = ["一、先对输入", "二、再看流程", "三、最后复核"]
    store_rows = []
    map_rows = []
    for i, h in enumerate(headings, 1):
        sp = art_dir / f"section-0{i}.png"
        sp.write_bytes(f"sec{i}".encode())
        ssha = hashlib.sha256(sp.read_bytes()).hexdigest()
        sec_imgs.append(sp)
        cp = art_dir / "knowledge_cards" / f"card_{i}.png"
        cp.write_bytes(f"card{i}".encode())
        csha = hashlib.sha256(cp.read_bytes()).hexdigest()
        cards.append({"section": h, "sha256": csha, "path": str(cp)})
        store_rows.extend([
            {"kind": "image", "path": str(sp), "checksum": ssha},
            {"kind": "knowledge_card", "path": str(cp), "checksum": csha},
        ])
        map_rows.append({"section": h, "adjacent_to_text": h, "asset_hash": ssha})
    (art_dir / "section_image_map.json").write_text(json.dumps(map_rows, ensure_ascii=False), encoding="utf-8")

    captured = {}

    def _fake_format(*, markdown, theme, title, output_path):
        captured["md"] = markdown
        rendered = re.sub(r"!\[\]\(([^)]+)\)", lambda m: f'<img src="file://{m.group(1)}">', markdown)
        Path(output_path).write_text(f"<html><body>{rendered}</body></html>", encoding="utf-8")
        return {"ok": True, "html_path": output_path}

    store = SimpleNamespace(artifacts=lambda _jid: store_rows, add_artifact=lambda *a, **k: None)
    draft = {
        "title": "标题",
        "body": (
            "## 一、先对输入\n\n第一段文字。\n\n"
            "## 二、再看流程\n\n第二段文字。\n\n"
            "## 三、最后复核\n\n第三段文字。"
        ),
        "draft_meta": {"rendered_knowledge_cards": cards},
    }
    with (
        mock.patch("content_platform.gzh_design.format_for_wechat", side_effect=_fake_format),
        mock.patch("content_platform.gzh_design.validate_html", return_value={"ok": True}),
        mock.patch("content_platform.theme_registry.select_theme", return_value={"selected": "t"}),
        mock.patch("content_platform.theme_registry.resolve_wechat_theme", return_value="default"),
    ):
        render_wechat_local_article(store, tmp_path, "wc2", draft, {})

    md = captured["md"]
    p_sec1 = md.index("section-01.png")
    p_txt1 = md.index("第一段文字")
    p_card1 = md.index("card_1.png")
    p_h2 = md.index("## 二、再看流程")
    assert p_sec1 < p_txt1 < p_card1 < p_h2


def test_xhs_note_text_preserves_trailing_handoff_retest_section():
    body = (
        "## 一、先看现场装机痛点\n\n"
        + "装机现场需要核对相机视野与照明是否稳定，不能只看首帧结果或表面截图，务必把每个批次与工位编号登记清楚再进入验证。" * 3
        + "\n\n## 二、三类样本验收表\n\n"
        + "- 正样本达标门槛：先明确最低有效样本数，任何一类未达最低样本即不予签收。\n"
        + "- 异常与超限拒收：误报率、漏报率、未出结果率或不可裁定试次超限均不得签收。\n"
        + "- 边界说明：单工位试测不替代整线验收。\n\n"
        + "## 三、工程师排查与独立复测\n\n"
        + "遇异常停机后先由工程师排查相机取景、传感器触发时序与阈值配置，改完必须更换独立未参训样本复测，同时保留原始调整前记录以便追溯。\n\n"
        + "你的工位上最先卡住的是取景、触发还是复测记录？"
    )
    rendered = _note_text("装机测试复检表别漏这3步", body)
    assert len(rendered) <= XHS_TEXT_LIMIT
    assert "工程师排查与独立复测" in rendered
    assert "保留原始调整前记录" in rendered or "留" in rendered
    assert "独立" in rendered and "复测" in rendered


def test_twitter_candidate_interleaving_keeps_en_case_tiers_ahead():
    items = [
        {"title": "AI智能体制造业落地趋势与白皮书", "source": "searxng:zh"},
        {"title": "Workflow agent case reduces invoice review rework in finance", "source": "github"},
        {"title": "General LLM benchmark roundup 2026", "source": "searxng:en"},
        {"title": "Warehouse scanner case cut mislabeled boxes after QC handoff", "source": "hackernews"},
        {"title": "客服工单自动分流并保留人工复核清单实战", "source": "bilibili"},
    ]
    ordered = _interleave_platform_candidates("twitter", items)
    titles = [row["title"] for row in ordered]
    assert titles.index("Workflow agent case reduces invoice review rework in finance") < titles.index("General LLM benchmark roundup 2026")
    assert titles.index("Warehouse scanner case cut mislabeled boxes after QC handoff") < titles.index("AI智能体制造业落地趋势与白皮书")
    assert titles.index("General LLM benchmark roundup 2026") < titles.index("客服工单自动分流并保留人工复核清单实战")
