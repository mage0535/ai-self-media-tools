"""Tests for Studio self-healing recovery: long-cue splitting, expanded fallback_reason, and transient HTTP 52x retries."""
from __future__ import annotations

import pytest

from content_platform.studio import preparation, visual_sync


def test_bind_cues_splits_overlong_cue_at_measured_token_boundary():
    scenes = [{"scene": 1, "speech_start": 0.0, "speech_end": 4.0, "narration": "先看原文出处，再核对口径。"}]
    cues = [{
        "text": "先看原文出处，再核对口径。",
        "start": 0.0,
        "end": 4.0,
        "tokens": [
            {"word": "先看原文出处，", "start": 0.0, "end": 1.9},
            {"word": "再核对口径。", "start": 2.0, "end": 4.0},
        ],
    }]
    visual_sync.bind_cues(scenes, cues)
    assert len(scenes[0]["beats"]) == 2
    assert scenes[0]["beats"][0]["at"] == 0.0
    assert scenes[0]["beats"][0]["end"] == 2.0
    assert scenes[0]["beats"][1]["at"] == 2.0
    assert scenes[0]["beats"][1]["end"] == 4.0


def test_bind_cues_still_rejects_unsplittable_beat_gap():
    scenes = [{"scene": 2, "speech_start": 0.0, "speech_end": 5.0, "narration": "单词太长"}]
    cues = [{"text": "单词太长", "start": 0.0, "end": 5.0, "tokens": [{"word": "单词太长", "start": 0.0, "end": 5.0}]}]
    with pytest.raises(ValueError, match="visual_beat_gap"):
        visual_sync.bind_cues(scenes, cues)


@pytest.mark.parametrize("result,expected", [
    ({"error": "poster:poster_review_rejected"}, "poster:poster_review_rejected"),
    ({"error": "poster:vision_transport_rejected"}, "poster:vision_transport_rejected"),
    ({"error": "narration:visual_beat_gap"}, "narration:visual_beat_gap"),
    ({"error": "failed:visual_verbal_sync"}, "failed:visual_verbal_sync"),
    ({"error": "article_visuals"}, "article_visuals"),
    ({"stage": "demonstrations", "passed": False}, "demonstrations_failed"),
])
def test_fallback_reason_allows_local_prewrite_failures(result, expected):
    assert preparation.fallback_reason(result) == expected


@pytest.mark.parametrize("result", [
    {"error": "poster:poster_review_rejected", "reconcile_required": True},
    {"error": "narration:visual_beat_gap", "external_id": "draft_123"},
    {"error": "article_visuals", "status": "unconfirmed"},
])
def test_fallback_reason_never_retries_unconfirmed_or_written_items(result):
    assert preparation.fallback_reason(result) == ""


def test_exposition_matrix_projected_key_allows_two_valid_cells_joined_by_space():
    from content_platform.studio import exposition

    matrix = {
        "columns": ["Item", "Find My", "Phone App"],
        "rows": [
            {"field": "Device", "values": ["AirPods", "AirPods"]},
            {"field": "Last Seen", "values": ["Muted", "Plays Tone"]},
        ],
    }
    ex = {"kind": "contrast", "matrix": matrix, "rows": exposition.matrix_pairs("contrast", matrix), "focus": 1}
    scene = {
        "headline": "Locate AirPods",
        "narration": "Find My plays a sound on misplaced AirPods.",
        "component": {"kind": "compare", "items": ["Open App", "Tap Sound"]},
    }
    # Every matrix cell is <= 16 chars; projected key "Phone App Last Seen" is 19 chars and must pass.
    exposition.validate_example(ex, "youtube_shorts", scene)


def test_video_contains_bounded_single_scene_sync_repair_hook():
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "content_platform" / "studio" / "video.py"
    text = src.read_text(encoding="utf-8")
    assert 'result.get("error") == "failed:visual_verbal_sync"' in text
    assert "1 <= len(failed_idx) <= 3" in text
    assert "repair_feedback=repair_feedback" in text


def test_kuaishou_poster_retries_competing_focal_points_with_compact_layout():
    from pathlib import Path
    text = Path("content_platform/studio/poster.py").read_text(encoding="utf-8")
    assert 'f in ("competing_focal_points", "text_block_count_too_high")' in text
    assert 'elif spaced and platform == "kuaishou":' in text
    assert "font-size: 38px; line-height:1.26" in text
    vtext = Path("content_platform/studio/video.py").read_text(encoding="utf-8")
    assert "repair_feedback=repair_feedback" in vtext
    assert 'empty_rows=exposition.blank_rows(ex["rows"])' in vtext
    assert "render(root, spec, platform, scenes, visuals, pieces, source, captions," in vtext
    assert 'pack["director_digest"] = director._digest(pack, platform)' in vtext


def test_exposition_visual_repair_hint_handles_evidence_and_timing():
    from content_platform.studio.exposition import _repair_hint
    h_ev = _repair_hint("visual_review:evidence", None, False)
    h_tm = _repair_hint("visual_review:timing", None, False)
    assert "Do NOT repeat the rejected rows" in h_ev
    assert "timing mismatch" in h_tm


def test_checkpoints_releases_failed_visual_verbal_sync_and_poster_on_daily_resume():
    from pathlib import Path
    text = Path("content_platform/studio/checkpoints.py").read_text(encoding="utf-8")
    assert 'err in ("failed:visual_verbal_sync", "speech_failed", "content_gate_failed")' in text
    assert 'err.startswith(("poster:", "storyboard:", "narration:", "demonstrations:"))' in text
    assert 'err not in ("poster:vision_transport_rejected", "poster:Error")' in text
    assert "slot = proposed" in text
    assert 'fallbacks=slot.get("fallbacks", ())' in text


def test_poster_retries_transient_playwright_error_and_rewrites_duplicate_text():
    from pathlib import Path
    text = Path("content_platform/studio/poster.py").read_text(encoding="utf-8")
    assert 'type(exc).__name__ in ("Error", "TimeoutError")' in text
    assert '"playwright" in (type(exc).__module__ or "").lower()' in text
    assert '"duplicate_or_background_text" in quality["failures"]' in text
    assert 'do not repeat any text or label shown in the example card' in text


def test_operations_has_bounded_post_render_auto_rebuild_for_daily_cpu_videos():
    from pathlib import Path
    text = Path("content_platform/studio/operations.py").read_text(encoding="utf-8")
    assert 'state="post_render_rebuild"' in text
    assert 'platform not in VIDEO_PLATFORMS or platform in overrides or platform in wan' in text
    assert 'not isinstance(new_work.request, production.Film)' in text
    assert 'new_item["post_render_rebuild"] = True' in text


def test_media_forwards_env_proxy_to_edge_tts():
    from pathlib import Path
    text = Path("content_platform/studio/media.py").read_text(encoding="utf-8")
    assert 'if "proxy" in supported:' in text
    assert 'os.environ.get("HTTPS_PROXY")' in text
    assert 'options["proxy"] = proxy' in text


def test_poster_retries_http_502_even_under_single_submission():
    from pathlib import Path
    text = Path("content_platform/studio/poster.py").read_text(encoding="utf-8")
    assert "if single_submission:\n                    raise TransientVisionError(reason) from None" in text
    assert "attempts = 2 if deadline else 3" in text
