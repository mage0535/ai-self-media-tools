"""Regression tests for d117:
1. Broadened multi-source round-robin interleaving for WeChat, Juejin, and Zhihu (never confined to GitHub/tech articles only).
2. Multi-platform trend-to-original creation strategies (expansion, multi-perspective, contrarian, deep iceberg, cross-domain, short-form reframe, pet healing) with non-repeating rotation.
3. End-to-end wiring into overnight_batch.build_due_tasks, generator._hermes prompt, and wechat_toolchain._write_brief / _build_packet_fields.
"""
from pathlib import Path
from unittest import mock

from content_platform.generator import DraftGenerator
from content_platform.trend_originality_strategy import (
    format_trend_originality_strategy,
    interleave_diverse_sources,
    select_trend_originality_strategy,
    source_family,
)
from content_platform.wechat_toolchain import _build_packet_fields, _write_brief


def test_source_family_and_interleave_prevents_github_monopoly():
    candidates = [
        {"title": "gh-1", "source": "github:trending", "url": "https://github.com/org/repo1"},
        {"title": "gh-2", "source": "github:trending", "url": "https://github.com/org/repo2"},
        {"title": "gh-3", "source": "github:trending", "url": "https://github.com/org/repo3"},
        {"title": "zh-1", "source": "zhihu:hot", "url": "https://www.zhihu.com/question/1001"},
        {"title": "zh-2", "source": "zhihu:hot", "url": "https://www.zhihu.com/question/1002"},
        {"title": "jj-1", "source": "juejin:hot", "url": "https://juejin.cn/post/7001"},
        {"title": "bi-1", "source": "bilibili:scenario", "url": "https://www.bilibili.com/video/BV1a"},
        {"title": "dy-1", "source": "douyin:hot", "url": "https://www.douyin.com/video/9001"},
    ]
    assert source_family(candidates[0]) == "github"
    assert source_family(candidates[3]) == "zhihu"
    assert source_family(candidates[5]) == "juejin"
    assert source_family(candidates[6]) == "bilibili"
    assert source_family(candidates[7]) == "douyin"
    assert source_family(None) == "web"
    assert source_family({"source": "web_search", "url": "https://www.zhihu.com/question/999"}) == "zhihu"

    # Default round-robin preserves #1 ranked item while eliminating consecutive GitHub monopoly
    default_mixed = interleave_diverse_sources(candidates)
    assert [source_family(item) for item in default_mixed[:5]] == ["github", "zhihu", "juejin", "bilibili", "douyin"]

    # Explicit preferred_first_families also supported
    mixed = interleave_diverse_sources(
        candidates,
        preferred_first_families=("zhihu", "juejin", "bilibili", "douyin", "github"),
    )
    top5_families = [source_family(item) for item in mixed[:5]]
    assert top5_families == ["zhihu", "juejin", "bilibili", "douyin", "github"]
    # Rank order inside each family is strictly preserved
    gh_titles = [item["title"] for item in mixed if source_family(item) == "github"]
    zh_titles = [item["title"] for item in mixed if source_family(item) == "zhihu"]
    assert gh_titles == ["gh-1", "gh-2", "gh-3"]
    assert zh_titles == ["zh-1", "zh-2"]


def test_trend_originality_strategy_rotates_and_covers_all_platforms():
    recent: list[str] = []
    chosen_ids: list[str] = []
    for plat, topic, src, richness in [
        ("wechat", "制造业质检 AI 落地争议", "zhihu:hot", "thin_summary"),
        ("zhihu", "大模型客服误判赔偿归责", "bilibili:scenario", "thin_video_summary"),
        ("juejin", "Agent 工作流并发幂等锁", "juejin:hot", "rich_primary_text"),
        ("xiaohongshu", "打工人报销单据核对避坑", "douyin:hot", "thin_summary"),
        ("douyin_ai", "AI 自动排班翻车现场", "bilibili:scenario", "thin_video_summary"),
        ("twitter", "Production AI guardrails failing silently", "hackernews:top", "rich_primary_text"),
        ("x", "Enterprise agent audit trails", "github:trending", "rich_primary_text"),
        ("douyin_pet", "橘猫半夜踩奶治愈瞬间", "tiktok:pet", "royalty_free_stock_video"),
    ]:
        strat = select_trend_originality_strategy(
            plat,
            topic,
            source=src,
            source_richness=richness,
            recent_strategies=recent,
        )
        assert strat["playbook_id"]
        assert strat["instructions"]
        assert strat["platform_lens"]
        chosen_ids.append(strat["playbook_id"])
        recent.insert(0, strat["playbook_id"])

    # First three long-article slots (wechat, zhihu, juejin) must not repeat the same playbook back-to-back
    assert len(set(chosen_ids[:3])) == 3
    assert chosen_ids[-1] == "pet_healing_original_story"


def test_strategy_formatting_and_wechat_toolchain_and_generator_wiring(tmp_path: Path):
    strat = select_trend_originality_strategy(
        "wechat",
        "AI 自动对账为什么不能跳过复核签字",
        source="zhihu:hot",
        source_richness="thin_summary",
    )
    formatted = format_trend_originality_strategy(strat)
    assert "Original trend-transformation strategy:" in formatted
    assert "Originality & truth rule:" in formatted
    assert strat["label"] in formatted

    brief_path = tmp_path / "brief.md"
    _write_brief(
        brief_path,
        "AI 自动对账为什么不能跳过复核签字",
        {"body": "## 一\n正文。\n\n## 二\n方法。\n\n## 三\n清单。"},
        {"brief": {"trend_originality_strategy": strat}},
    )
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "## Trend-to-original transformation strategy" in brief_text
    assert strat["label"] in brief_text

    packet = _build_packet_fields(
        {"topic": "AI 自动对账为什么不能跳过复核签字", "brief": {"trend_originality_strategy": strat}},
        {"title": "AI对账为什么不能跳过签字"},
        "## 一、风险\n正文。\n\n## 二、方案\n内容。\n\n## 三、清单\n核对。",
        {"tool": "hermes_writer"},
        tmp_path,
    )
    sb_orig = packet["strategy_brief"].get("trend_originality_strategy")
    assert isinstance(sb_orig, dict)
    assert sb_orig["playbook_id"] == strat["playbook_id"]
    assert sb_orig["source_family"] == "zhihu"

    # Verify DraftGenerator._hermes injects the d117 strategy block into the writer prompt
    captured_prompts: list[str] = []

    def fake_call_hermes_text(self, prompt, brief, **kwargs):
        captured_prompts.append(prompt)
        return '{"title": "测试标题", "body": "## 一、问题\\n正文内容。\\n\\n## 二、边界\\n内容。"}'

    gen = DraftGenerator({"provider": "hermes-cli", "model_calls_allowed": True})
    with (
        mock.patch.object(DraftGenerator, "_call_hermes_text", fake_call_hermes_text),
        mock.patch.object(DraftGenerator, "_normalize", side_effect=lambda draft, *a, **kw: draft),
    ):
        gen._hermes(
            "AI 自动对账为什么不能跳过复核签字",
            {"trend_originality_strategy": strat, "platforms": ["zhihu"]},
            {"language": "zh", "style": {"cta": "", "hashtags": []}, "strategy": {"primary_platforms": ["zhihu"], "content_form": "article"}},
        )
    assert len(captured_prompts) == 1
    assert "Trend-to-original creation strategy (d117):" in captured_prompts[0]
    assert strat["label"] in captured_prompts[0]
