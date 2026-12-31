"""Tests for content-driven + LRU adaptive templates on WeChat and Xiaohongshu."""
from __future__ import annotations

from content_platform import gzh_design
from content_platform.studio.cards import CARD_THEMES, select_card_theme
from content_platform.studio.templates import render_wechat_html, select_wechat_theme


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
    assert len(gzh_design.VALID_THEMES) == 12
    seen = []
    for _ in range(len(gzh_design.VALID_THEMES)):
        chosen = select_wechat_theme("报销核对清单步骤", title="核对清单", recent_themes=seen)
        assert chosen not in seen
        seen.append(chosen)
    assert set(seen) == set(gzh_design.VALID_THEMES)
    # Once all 12 are used, LRU picks the oldest one (seen[0])
    assert select_wechat_theme("报销核对清单步骤", title="核对清单", recent_themes=seen) == seen[0]


def test_render_wechat_html_applies_selected_theme_palette():
    html_red = render_wechat_html("避坑对比翻车误区", title="避坑指南", theme="红白色系")
    html_green = render_wechat_html("避坑对比翻车误区", title="避坑指南", theme="摸鱼绿")
    assert gzh_design.THEME_COLORS["红白色系"]["p"] in html_red
    assert gzh_design.THEME_COLORS["摸鱼绿"]["p"] in html_green
    assert html_red != html_green


def test_xhs_card_theme_adapts_across_all_4_themes_with_lru():
    assert len(CARD_THEMES) == 10
    t_code = select_card_theme("开源插件部署脚本", "终端 Git API 工具自动化")
    t_alert = select_card_theme("避坑红黑榜", "警惕翻车误区别再踩雷")
    assert t_code in CARD_THEMES and t_alert in CARD_THEMES
    assert t_code != t_alert

    seen = []
    for _ in range(len(CARD_THEMES)):
        chosen = select_card_theme("开源工具排查", "步骤核对", pillar="opensource_automation", recent_themes=seen)
        assert chosen not in seen
        seen.append(chosen)
    assert set(seen) == set(CARD_THEMES)
    assert select_card_theme("开源工具排查", "步骤核对", pillar="opensource_automation", recent_themes=seen) == seen[0]
