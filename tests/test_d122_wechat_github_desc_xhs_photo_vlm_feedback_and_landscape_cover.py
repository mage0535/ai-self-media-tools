"""Regression tests for d122:
1. GitHub trend collection emits structured description/summary fields and WeChat enrichment
   prefers described source=='github' repos, enriches bare GitHub URLs from meta tags,
   and reclassifies AI repos before building weekly_github_pair.
2. Xiaohongshu _real_photo_rule permits concrete workplace AI workflows while still rejecting
   abstract digital-only topics and forbidding 'only licensed real photos' in boundaries.
3. _extract_targeted_revision_feedback + _format_targeted_revision_block preserve passing
   drafts when auto passes 100% and VLM native review blocks on visual defects.
4. MediaBridge upgrades wide titled covers (wechat/juejin/zhihu) to 1536x1024 landscape,
   uses distinct section framing guides + single continuous cover framing, and injects
   concise Round-1 VLM directives.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest import mock

from content_platform.generator import DraftGenerator
from content_platform.media import MediaBridge
from content_platform.overnight_batch import _extract_targeted_revision_feedback
from content_platform.overnight_benchmarks import (
    _attach_wechat_observed_inputs,
    _fetch_github_repo_metadata,
)
from content_platform.overnight_topic_analysis import _real_photo_rule
from content_platform.trends import DirectTrendSource


def test_github_collector_emits_description_and_summary():
    collector = DirectTrendSource("github", {"limit": 2, "days": 7})
    payload = {
        "items": [
            {
                "full_name": "acme/build-cache",
                "html_url": "https://github.com/acme/build-cache",
                "description": "Fast incremental C++ build cache daemon for CI workers",
                "stargazers_count": 320,
                "language": "C++",
            }
        ]
    }
    with mock.patch.object(collector, "_request_json", return_value=payload):
        items = collector._github()
    assert len(items) >= 1
    first = items[0]
    assert first["title"] == "acme/build-cache: Fast incremental C++ build cache daemon for CI workers"
    assert first["description"] == "Fast incremental C++ build cache daemon for CI workers"
    assert first["summary"] == "Fast incremental C++ build cache daemon for CI workers"


def test_wechat_observed_inputs_reclassifies_bare_ai_repo_and_picks_described_non_ai():
    html_by_url = {
        "https://github.com/org/heretic": (
            '<html><head>'
            '<meta property="og:image" content="https://opengraph.githubassets.com/1/org/heretic">'
            '<meta name="description" content="Fully automatic LLM evaluation and alignment harness.">'
            "</head></html>"
        ).encode("utf-8"),
        "https://github.com/org/bare-storage": (
            '<html><head>'
            '<meta name="description" content="Lightweight zero-copy key-value storage engine in Zig.">'
            "</head></html>"
        ).encode("utf-8"),
    }

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class FakeOpener:
        def open(self, req, timeout=10):
            return FakeResp(html_by_url[req.full_url])

    with mock.patch("urllib.request.build_opener", return_value=FakeOpener()):
        meta = _fetch_github_repo_metadata("https://github.com/org/heretic")
    assert meta["og_image"] == "https://opengraph.githubassets.com/1/org/heretic"
    assert "LLM" in meta["description"]

    task = {
        "platform": "wechat",
        "brief": {
            "cross_platform_source": "juejin",
            "viral_breakdown": {"samples": [{"title": "sample", "canonical_url": "https://juejin.cn/post/1"}]},
        },
    }
    items = [
        {"source": "hackernews", "title": "Show HN: Heretic", "url": "https://github.com/org/heretic", "points": 90},
        {"source": "hackernews", "title": "Bare storage engine", "url": "https://github.com/org/bare-storage", "points": 45},
        {"source": "github", "title": "acme/ai-playbook: Agent workflow checklist templates", "url": "https://github.com/acme/ai-playbook", "og_image": "https://opengraph.githubassets.com/1/acme/ai-playbook"},
        {"source": "juejin", "title": "t1", "url": "https://juejin.cn/post/1"},
        {"source": "juejin", "title": "t2", "url": "https://juejin.cn/post/2"},
        {"source": "juejin", "title": "t3", "url": "https://juejin.cn/post/3"},
    ]
    with mock.patch(
        "content_platform.overnight_benchmarks._fetch_github_repo_metadata",
        side_effect=lambda u: {
            "https://github.com/org/heretic": {"og_image": "https://opengraph.githubassets.com/1/org/heretic", "description": "Fully automatic LLM uncensoring toolkit"},
            "https://github.com/org/bare-storage": {"og_image": "", "description": "Lightweight zero-copy storage engine in Zig"},
        }.get(u, {"og_image": "", "description": ""}),
    ):
        _attach_wechat_observed_inputs(task, items)

    brief = task["brief"]
    ai_repos = [r["repo"] for r in brief["source_data"]["github_ai_projects"]]
    non_ai_repos = [r["repo"] for r in brief["source_data"]["github_non_ai_projects"]]
    assert "org/heretic" in ai_repos
    assert "org/heretic" not in non_ai_repos
    assert non_ai_repos[0] == "org/bare-storage"
    pair = brief["content_channels"]["weekly_github_pair"]
    assert pair["non_ai_candidate"] == "org/bare-storage"
    assert "Zig" in pair["non_ai_description"]
    assert "Agent workflow checklist templates" in pair["ai_description"]


def test_xhs_real_photo_rule_allows_concrete_workplace_workflows_while_keeping_abstract_ban():
    rule = _real_photo_rule("xiaohongshu")
    assert "only licensed real photos" in rule
    assert "only digital or abstract" in rule
    assert "when the AI work happens only on a screen" not in rule
    assert "Allow concrete workplace or daily-life AI workflows" in rule
    assert _real_photo_rule("zhihu") == ""


def test_vlm_only_targeted_revision_extract_and_preserve_format(tmp_path: Path):
    att = tmp_path / "quality_runtime" / "job_zhihu_1" / "zhihu" / "attempts" / "native-1"
    att.mkdir(parents=True)
    auto_checks = [{"name": f"auto_{i}", "passed": True, "observations": "ok", "failures": []} for i in range(25)]
    vlm_checks = [
        {"name": "layout_diversity", "passed": False, "observations": "section-01 and section-03 share same group angle", "failures": ["段图01与03在构图骨架和信息动作上重复"]},
        {"name": "mobile_readability", "passed": False, "observations": "bottom detail cropped", "failures": ["封面最下方两张对照特写已被源画布底边截掉"]},
        {"name": "visual_hygiene", "passed": True, "observations": "clean", "failures": []},
    ]
    (att / "auto.typed-submission.payload.json").write_text(json.dumps({"checks": auto_checks}, ensure_ascii=False), encoding="utf-8")
    (att / "vlm.typed-submission.payload.json").write_text(json.dumps({"checks": vlm_checks}, ensure_ascii=False), encoding="utf-8")

    class FakeStore:
        def get_job(self, jid):
            return {"id": jid, "title": "视觉 AI SOP 验收", "body": "完整文章内容用于保持结构重绘配图。" * 15}

    fb = _extract_targeted_revision_feedback(FakeStore(), "job_zhihu_1", "zhihu", tmp_path)
    assert fb is not None
    assert fb["passed_count"] == 25 and fb["total_count"] == 25
    assert fb["failed_checks"] == []
    assert fb["vlm_passed_count"] == 1 and fb["vlm_total_count"] == 3
    assert len(fb["visual_failed_checks"]) == 2

    block = DraftGenerator._format_targeted_revision_block({"targeted_revision_feedback": fb})
    assert "TARGETED VISUAL-PRESERVE MODE" in block
    assert "25/25" in block
    assert "1/3" in block
    assert "layout_diversity" in block
    assert "视觉 AI SOP 验收" in block


def test_media_landscape_cover_args_distinct_section_framing_and_vlm_hints():
    base_args = ["--method", "auto", "--provider", "auto", "--size", "1024x1024", "--quality", "low"]
    zhihu_job = {
        "platforms": ["zhihu"],
        "topic": "视觉 AI SOP 验收",
        "title": "视觉 AI SOP 验收：动作认对了，顺序还得核",
        "body": "## 先定人工基准\n先抽取基准视频做人工核对。\n\n## 分工核对动作顺序\n拆解视觉识别与规则判序边界。\n\n## 旁路复核放行\n核对差异记录后再签字放行。",
        "draft_meta": {
            "sections": [
                {"title": "先定人工基准"},
                {"title": "分工核对动作顺序"},
                {"title": "旁路复核放行"},
            ],
            "cover_design": {"hook": "动作对但顺序错", "focal_subjects": ["装配工位", "工装夹具"]},
        },
        "brief": {
            "run_contract": {"contract": "ok"},
            "targeted_revision_feedback": {
                "visual_failed_checks": [
                    {"name": "layout_diversity", "failures": ["段图01与03构图重复"], "observations": ""},
                    {"name": "mobile_readability", "failures": ["封面底边截断对照特写"], "observations": ""},
                ]
            },
        },
    }

    cover_args = MediaBridge._effective_item_args(base_args, zhihu_job, {"role": "cover"})
    assert cover_args[cover_args.index("--size") + 1] == "1536x1024"
    sec_args = MediaBridge._effective_item_args(base_args, zhihu_job, {"role": "section"})
    assert sec_args[sec_args.index("--size") + 1] == "1024x1024"

    xhs_base = ["--method", "auto", "--provider", "auto", "--size", "900x1200", "--quality", "low"]
    xhs_args = MediaBridge._effective_item_args(xhs_base, {"platforms": ["xiaohongshu"]}, {"role": "cover"})
    assert xhs_args[xhs_args.index("--size") + 1] == "900x1200"

    prompts = MediaBridge._image_prompts(zhihu_job, 4)
    assert prompts[0]["role"] == "cover"
    assert "no split-frame panels" in prompts[0]["prompt"]
    assert "generous safe margin from the bottom" in prompts[0]["prompt"]
    assert "VLM revision directive" in prompts[0]["prompt"]
    assert "mobile_readability" in prompts[0]["prompt"]

    section_prompts = [p["prompt"] for p in prompts[1:]]
    assert "Visual composition for section 1" in section_prompts[0]
    assert "Visual composition for section 2" in section_prompts[1]
    assert "Visual composition for section 3" in section_prompts[2]
    assert "layout_diversity" in section_prompts[0]
