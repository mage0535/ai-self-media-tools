"""Regression tests for d113:
1. Xiaohongshu body prompt targets 720-860 Chinese chars (fits verbatim inside XHS_TEXT_LIMIT=950 without truncation).
2. formatters._note_blocks_tagged preserves empty table cells as '（待填）' instead of dropping columns.
3. overnight_benchmarks classifies AI skill/prompt/codex repos accurately and records weekly_github_pair + truthful wechat_same_lane_samples_origin.
4. wechat_toolchain records single-primary-CTA truthfulness, batch_slot_scope, author, and editorial_workflow without off-topic GitHub SEO buzzwords.
"""
from pathlib import Path

from content_platform.formatters import _note_blocks_tagged
from content_platform.generator import DraftGenerator
from content_platform.overnight_benchmarks import _attach_wechat_observed_inputs
from content_platform.wechat_toolchain import _build_packet_fields, _write_brief


def test_xhs_prompt_targets_720_860_and_table_preserves_empty_cells():
    spec, _ = DraftGenerator._generation_requirements(
        {"strategy": {"primary_platforms": ["xiaohongshu"], "content_form": "manual_carousel"}}
    )
    assert "720-860" in spec and "950" in spec

    md_table = (
        "| 指标 | 规则视觉 | AI模型 |\n"
        "|---|---|---|\n"
        "| 误检数 |  | ____ |\n"
        "| 漏检数 | ____ |  |\n"
    )
    blocks = _note_blocks_tagged(md_table)
    assert len(blocks) == 1
    lines = blocks[0][0].splitlines()
    assert lines[1] == "· 误检数｜（待填）｜（待填）"
    assert lines[2] == "· 漏检数｜（待填）｜（待填）"


def test_wechat_benchmarks_classifies_skill_repos_and_tags_cross_platform_samples():
    task = {
        "brief": {
            "cross_platform_source": "juejin",
            "viral_breakdown": {"samples": [{"title": "juejin ref", "canonical_url": "https://juejin.cn/post/1"}]},
        }
    }
    items = [
        {"title": "acme/100x-engineer-skill", "url": "https://github.com/acme/100x-engineer-skill", "summary": "coding skill", "og_image": "https://example.com/a.png"},
        {"title": "acme/fast-csv-parser", "url": "https://github.com/acme/fast-csv-parser", "summary": "C++ parser", "og_image": "https://example.com/b.png"},
        {"title": "HN topic 1", "url": "https://news.ycombinator.com/item?id=1"},
        {"title": "HN topic 2", "url": "https://news.ycombinator.com/item?id=2"},
        {"title": "HN topic 3", "url": "https://news.ycombinator.com/item?id=3"},
    ]
    _attach_wechat_observed_inputs(task, items)
    brief = task["brief"]
    ai_repos = [r["repo"] for r in brief["source_data"]["github_ai_projects"]]
    non_ai_repos = [r["repo"] for r in brief["source_data"]["github_non_ai_projects"]]
    assert "acme/100x-engineer-skill" in ai_repos
    assert "acme/fast-csv-parser" in non_ai_repos
    assert brief["content_channels"]["weekly_github_pair"]["ai_candidate"] == "acme/100x-engineer-skill"
    assert brief["content_channels"]["weekly_github_pair"]["non_ai_candidate"] == "acme/fast-csv-parser"
    cpta = brief["cross_platform_trend_analysis"]
    assert cpta["wechat_same_lane_samples_origin"] == "declared_cross_platform_reference"
    assert cpta["wechat_same_lane_reference_platform"] == "juejin"
    assert cpta["wechat_native_hot_scrape_available"] is False


def test_wechat_toolchain_brief_and_packet_provenance(tmp_path: Path):
    brief_path = tmp_path / "brief.md"
    job = {"topic": "工厂AI质检验收", "brief": {"content_form": "long_article"}}
    draft = {"title": "工厂 AI 质检怎么验收？", "body": "## 第一步\n核对标注。\n\n## 第二步\n逐件复核。\n\n## 第三步\n签字放行。", "draft_meta": {"content_form": "long_article"}}
    _write_brief(brief_path, job["topic"], draft, job)
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "NEVER force off-topic generic buzzwords" in brief_text
    assert "无外部链接" in brief_text

    pkt = _build_packet_fields(job, draft, draft["body"], {"tool": "hermes_writer", "status": "used"}, tmp_path)
    assert pkt["author"] == "马吉克AI工作台"
    assert pkt["visual_template_selection"]["batch_slot_scope"].startswith("single_active_wechat_slot_per_day")
    ic = pkt["growth_strategy"]["wechat_growth_playbook"]["interaction_conversion"]
    assert ic["backend_auto_reply_configured"] is False
    assert ic["active_slot_cta_mode"] == "single_primary_comment_and_share_cta_only"
