"""Offline unit tests for surreal functional-metaphor background preset and OCR-safe card accents."""
from __future__ import annotations

import pytest

from content_platform.prompt_compiler import (
    SURREAL_METAPHOR_MINIATURE_PRESET,
    SURREAL_METAPHOR_MOTIFS,
    compile_surreal_metaphor_background,
)
from content_platform.studio.cards import (
    CARD_TITLE_ACCENTS,
    _card_html,
    select_title_accent,
)


@pytest.mark.parametrize("motif", tuple(SURREAL_METAPHOR_MOTIFS.keys()))
def test_surreal_metaphor_motifs_pass_director_schema_and_lighting_mutex(motif: str):
    res = compile_surreal_metaphor_background(
        "AI 周报复盘与任务提效",
        platform="wechat",
        motif=motif,
    )
    assert res["preset_id"] == "surreal_metaphor_miniature"
    assert res["passed"] is True
    assert res["schema_check"]["passed"] is True
    assert res["lighting_check"]["passed"] is True
    assert res["text_separated_from_base_media"] is True
    assert "Never print words, letters, signs, or typography" in res["prompt"]
    assert "no text" in res["negative_prompt"]
    assert "left 55%" in res["shot"]["composition"]


@pytest.mark.parametrize("platform,expected_space", [
    ("wechat", "left 55%"),
    ("zhihu", "left 50%"),
    ("xiaohongshu", "upper 38%"),
    ("douyin_ai", "upper 42%"),
])
def test_surreal_metaphor_reserves_platform_specific_negative_space(platform: str, expected_space: str):
    res = compile_surreal_metaphor_background("信息溯源三步法", platform=platform, motif="fountain_pen")
    assert res["passed"] is True
    assert expected_space in res["shot"]["composition"]


def test_surreal_metaphor_series_anchor_preserves_grammar_while_varying_motif_and_color():
    ep1 = compile_surreal_metaphor_background(
        "用荧光笔标出重点", platform="xiaohongshu", motif="highlighter",
        accent_color="neon citrus yellow", series_anchor="Office Miniature Series S1",
    )
    ep2 = compile_surreal_metaphor_background(
        "用印章定下复盘标准", platform="xiaohongshu", motif="stamp",
        accent_color="vermilion red", series_anchor="Office Miniature Series S1",
    )
    assert ep1["passed"] and ep2["passed"]
    assert ep1["series_anchor"] == ep2["series_anchor"] == "Office Miniature Series S1"
    assert ep1["shot"]["lighting"] == ep2["shot"]["lighting"]
    assert ep1["prompt"] != ep2["prompt"]


@pytest.mark.parametrize("accent,marker", [
    ("none", 'class="pill"'),
    ("highlighter", 'class="hl-highlighter"'),
    ("stamp", 'class="pill pill-stamp"'),
    ("tape", 'class="body card-tape"'),
])
def test_cards_title_accents_render_cleanly_without_altering_headline_text(accent: str, marker: str):
    card = {"index": 1, "kind": "cover", "kicker": "视觉升级", "headline": "三步核对 AI 引用出处", "highlights": ["步骤一"]}
    rendered = _card_html(card, 4, theme_name="butter_notebook", title_accent=accent)
    assert marker in rendered
    assert "三步核对 AI 引用出处" in rendered
    assert accent in CARD_TITLE_ACCENTS


def test_select_title_accent_only_applies_to_cover_cards():
    assert select_title_accent("butter_notebook", "cover") == "highlighter"
    assert select_title_accent("amber_receipt", "cover") == "stamp"
    assert select_title_accent("forest_journal", "cover") == "tape"
    assert select_title_accent("tech_blueprint", "cover") == "none"
    assert select_title_accent("butter_notebook", "steps") == "none"
