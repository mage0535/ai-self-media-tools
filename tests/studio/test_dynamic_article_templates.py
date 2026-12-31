"""Tests for content-driven + LRU adaptive templates on WeChat and Xiaohongshu."""
from __future__ import annotations

from content_platform import gzh_design
from content_platform.studio.cards import CARD_THEMES, OPT_IN_CARD_THEMES, select_card_theme
from content_platform.studio.templates import render_wechat_html, select_wechat_theme
from content_platform.video_recipe import (
    select_caption_theme,
    select_wan_cinematography_preset,
    validate_commercial_font,
)


def test_wechat_theme_adapts_by_content_not_hardcoded():
    t_pitfall = select_wechat_theme("避坑红黑榜：前后对比常见翻车误区与纠错", title="避坑对比")
    t_code = select_wechat_theme("开源脚本架构与 CLI 插件部署指南，附 Git 终端命令", title="开源插件部署")
    t_bill = select_wechat_theme("报销表格核对清单：明细公式与统计预算步骤", title="报销核对清单")
    assert t_pitfall in gzh_design.VALID_THEMES
    assert t_code in gzh_design.VALID_THEMES
    assert t_bill in gzh_design.VALID_THEMES
    assert len({t_pitfall, t_code, t_bill}) >= 2
    assert not all(t == "留白禅意风" for t in (t_pitfall, t_code, t_bill))


def test_wechat_theme_lru_rotation_avoids_repeats_and_cycles_all():
    assert len(gzh_design.VALID_THEMES) == 18
    seen = []
    for _ in range(len(gzh_design.VALID_THEMES)):
        chosen = select_wechat_theme("报销核对清单步骤", title="核对清单", recent_themes=seen)
        assert chosen not in seen
        seen.append(chosen)
    assert set(seen) == set(gzh_design.VALID_THEMES)
    # Once all 18 are used, LRU picks the oldest one (seen[0])
    assert select_wechat_theme("报销核对清单步骤", title="核对清单", recent_themes=seen) == seen[0]


def test_render_wechat_html_applies_selected_theme_palette():
    html_red = render_wechat_html("避坑对比翻车误区", title="避坑指南", theme="红白色系")
    html_green = render_wechat_html("避坑对比翻车误区", title="避坑指南", theme="摸鱼绿")
    html_news = render_wechat_html("本周行业新闻盘点", title="复古周报", theme="复古报纸风")
    assert gzh_design.THEME_COLORS["红白色系"]["p"] in html_red
    assert gzh_design.THEME_COLORS["摸鱼绿"]["p"] in html_green
    assert gzh_design.THEME_COLORS["复古报纸风"]["p"] in html_news
    assert len({html_red, html_green, html_news}) == 3


def test_xhs_card_theme_adapts_across_all_skins_with_lru():
    assert len(CARD_THEMES) == 17
    t_code = select_card_theme("开源插件部署脚本", "终端 Git API 工具自动化")
    t_alert = select_card_theme("避坑红黑榜", "警惕翻车误区别再踩雷")
    assert t_code in CARD_THEMES and t_alert in CARD_THEMES
    assert t_code != t_alert

    seen = []
    standard = set(CARD_THEMES) - OPT_IN_CARD_THEMES
    assert len(standard) == 16
    for _ in standard:
        chosen = select_card_theme("开源工具排查", "步骤核对", pillar="opensource_automation", recent_themes=seen)
        assert chosen not in seen
        seen.append(chosen)
    assert set(seen) == standard
    assert select_card_theme("开源工具排查", "步骤核对", pillar="opensource_automation", recent_themes=seen) == seen[0]


def test_caption_theme_selection_respects_commercial_fonts_and_lru():
    c_code = select_caption_theme("开源 CLI 终端调试脚本", "Git API 命令排查", platform="bilibili")
    c_alert = select_caption_theme("避坑红黑榜千万别踩雷", "警惕翻车误区必看", platform="douyin")
    assert c_code["theme_id"] == "code_terminal"
    assert c_alert["theme_id"] == "high_contrast_beast"
    assert validate_commercial_font(c_code["font"])["passed"] is True
    assert validate_commercial_font(c_alert["font"])["passed"] is True

    seen = []
    for _ in range(6):
        picked = select_caption_theme("日常复盘方法", "一步步整理", platform="douyin", recent_themes=seen)
        assert picked["theme_id"] not in seen
        assert validate_commercial_font(picked["font"])["passed"] is True
        seen.append(picked["theme_id"])
    assert len(set(seen)) == 6


def test_wan_cinematography_preset_supports_t2v_and_i2v_with_lru():
    pet_i2v = select_wan_cinematography_preset("雪天遛狗回来怎么检查爪子", platform="douyin_pet", i2v=True)
    tech_t2v = select_wan_cinematography_preset("开源代码插件终端对比", platform="douyin_ai", i2v=False)
    assert pet_i2v["preset_id"] == "pet_warm_daylight"
    assert pet_i2v["i2v"] is True
    assert "locked" in pet_i2v["prompt_fragment"].casefold()
    assert tech_t2v["preset_id"] == "tech_desk_macro"
    assert "Camera:" in tech_t2v["prompt_fragment"] and "Lighting:" in tech_t2v["prompt_fragment"]

    seen = []
    for _ in range(8):
        picked = select_wan_cinematography_preset("通用场景镜头", platform="shipinhao", recent_presets=seen)
        assert picked["preset_id"] not in seen
        seen.append(picked["preset_id"])
    assert len(set(seen)) == 8
