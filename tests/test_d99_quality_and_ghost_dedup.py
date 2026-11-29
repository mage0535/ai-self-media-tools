"""Regression tests for d99 quality, formatter, Juejin benchmark, and ghost-dedup fixes."""

from __future__ import annotations

from content_platform.formatters import format_for_platform
from content_platform.generator import DraftGenerator
from content_platform.humanize import _sentence_break
from content_platform.juejin_native_article import collect_samples
from content_platform.overnight_batch import BatchEventJournal, build_batch_plan, execute_batch
from content_platform.store import Store


def test_d99_sentence_break_preserves_closing_bold_and_quotes():
    text = "**这一步绝不能跳过。**接着核对参数。“别直接改线上。”下一句继续。"
    broken = _sentence_break(text)
    assert "\n**" not in broken, f"bold marker was split across lines: {broken!r}"
    assert "\n”" not in broken and "\n\u201d" not in broken, f"closing quote split across lines: {broken!r}"
    assert "**这一步绝不能跳过。**\n" in broken


def test_d99_xhs_formatter_promotes_specific_question_over_generic_save_cta():
    job = {
        "title": "机器人分拣验收清单",
        "topic": "Helix 物流分拣验收",
        "body": (
            "## 实操核验清单\n\n"
            "· 来件核对：先核标签再核落位，异常移交人工复核。\n\n"
            "你们产线最容易漏查的是漏拣还是落位偏差？\n\n"
            "建议收藏备用，欢迎在评论区分享你的实践做法。"
        ),
        "draft_meta": {"hashtags": ["AI落地", "物流分拣"]},
    }
    out = format_for_platform(job, "xiaohongshu")
    assert "你们产线最容易漏查的是漏拣还是落位偏差？" in out["text"]
    assert "建议收藏备用，欢迎在评论区分享你的实践做法" not in out["text"]


def test_d99_zhihu_and_juejin_formatters_append_provenance_source_footnote():
    job = {
        "title": "企业知识库拒答实战",
        "topic": "企业知识库拒答",
        "body": "## 场景\n\n正文内容。",
        "brief": {"sources": ["https://juejin.cn/post/7686534839902945320"]},
        "draft_meta": {},
    }
    for plat in ("zhihu", "juejin"):
        out = format_for_platform(job, plat)
        assert "### 参考来源" in out["markdown"]
        assert "仅作业务场景线索参考" in out["markdown"]
        assert "https://juejin.cn/post/7686534839902945320" in out["markdown"]


def test_d99_generator_requirements_mandate_runnable_python_for_juejin_and_inline_demo_label():
    ctx_jj = {"strategy": {"primary_platforms": ["juejin"], "content_form": "article"}}
    req_jj, _ = DraftGenerator._generation_requirements(ctx_jj)
    assert "```python" in req_jj
    assert "演示设例" in req_jj
    assert "human review" in req_jj

    ctx_zh = {"strategy": {"primary_platforms": ["zhihu"], "content_form": "article"}}
    req_zh, _ = DraftGenerator._generation_requirements(ctx_zh)
    assert "演示设例" in req_zh


def test_d99_juejin_collect_samples_prefers_practical_workflow_over_theory_distillation(tmp_path):
    def _page(title: str, body: str) -> bytes:
        return (
            f'<html><head><meta itemprop="headline" content="{title}">'
            f'<meta itemprop="datePublished" content="2026-11-29T00:00:00Z">'
            f'<meta itemprop="name" content="author"></head>'
            f'<body><div class="markdown-body">{body}</article></body></html>'
        ).encode("utf-8")

    pages = {
        "https://juejin.cn/post/1001": _page("大模型模型蒸馏原理详解与参数量对比", "本文讲模型蒸馏原理和预训练参数。"),
        "https://juejin.cn/post/1002": _page("企业知识库 Agent 落地实战与踩坑复盘", "企业知识库落地流程。"),
        "https://juejin.cn/post/1003": _page("AI 代码审查自动化工作流搭建教程", "自动审查工作流搭建。"),
        "https://juejin.cn/post/1004": _page("RAG 客服系统部署与人工接管实践", "RAG 部署实践。"),
    }
    hot = [
        {"url": "https://juejin.cn/post/1001", "title": "大模型模型蒸馏原理详解与参数量对比", "points": 999},
        {"url": "https://juejin.cn/post/1002", "title": "企业知识库 Agent 落地实战与踩坑复盘", "points": 500},
        {"url": "https://juejin.cn/post/1003", "title": "AI 代码审查自动化工作流搭建教程", "points": 400},
        {"url": "https://juejin.cn/post/1004", "title": "RAG 客服系统部署与人工接管实践", "points": 300},
    ]
    rows = collect_samples(hot, tmp_path / "jj", limit=3, fetch=lambda u: pages[u])
    assert len(rows) == 3
    ids = [r["content_id"] for r in rows]
    assert "1001" not in ids
    assert set(ids) == {"1002", "1003", "1004"}


def test_d99_execute_batch_marks_unstarted_created_job_failed_on_lock_exception(tmp_path):
    store = Store(tmp_path / "state.db")

    class _LockFailPipeline:
        def create(self, topic, platforms, brief, profile):
            return store.create_job(topic, platforms, brief, profile)

        def run(self, job_id):
            raise RuntimeError("another ai-self-media-tools workflow is already running")

    plan = build_batch_plan(
        [{"platform": "juejin", "topic": "RAG实战", "brief": {}, "estimate_minutes": 20}],
        deadline_minute=280,
        finalization_minutes=20,
    )
    state = execute_batch(
        _LockFailPipeline(),
        plan,
        state_path=tmp_path / "state.json",
        journal=BatchEventJournal(tmp_path / "events.jsonl"),
        store=store,
    )
    job_id = state["tasks"][0]["job_id"]
    job = store.get_job(job_id)
    assert job["state"] == "failed", f"expected failed instead of lingering created ghost, got {job['state']}"
    assert "already running" in job["last_error"]
    # Failed unstarted ghosts must NOT appear in content_candidates()
    assert not any(c["id"] == job_id for c in store.content_candidates())


def test_d99b_visual_recipe_rotates_when_plan_carries_auto_generated_recipe(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    from content_platform.video_recipe import build_visual_recipe, load_effect_module_registry, validate_visual_recipe
    from scripts import video_toolchain_runner as vtr

    reg_path = tmp_path / "visual_recipe_fingerprints.json"
    monkeypatch.setattr(vtr, "_visual_recipe_registry_path", lambda: reg_path)
    registry = load_effect_module_registry()

    base_plan = {
        "platforms": ["douyin_pet"],
        "selected_pipeline": "knowledge_card_video",
        "template_family": "pet_repost_real_behavior",
        "content_form": "knowledge_card_video",
    }
    auto_recipe = build_visual_recipe(base_plan, script_body="段落一。\n\n段落二。\n\n段落三。", title="狗狗电视", registry=registry)
    assert auto_recipe.get("auto_generated") is True
    # Seed 7-day registry with the exact collision
    reg_path.write_text(json.dumps({
        "trusted": True,
        "coverage_days": 7,
        "recipes": [{
            "used_at": datetime.now(timezone.utc).isoformat(),
            "core_fingerprint": auto_recipe["core_fingerprint"],
            "fingerprint": auto_recipe["fingerprint"],
            "template_family": auto_recipe["template_family"],
            "modules": auto_recipe["modules"],
            "style_variants": auto_recipe["style_variants"],
            "platforms": ["douyin_pet"],
            "terminal_status": "handoff_ready",
        }]
    }), encoding="utf-8")

    # Upstream plan_video_toolchain attaches auto_generated visual_recipe onto plan
    plan_with_auto = {**base_plan, "visual_recipe": auto_recipe}
    gate0 = validate_visual_recipe(auto_recipe, registry)
    reuse0 = vtr._recipe_reuse_gate(auto_recipe, plan_with_auto)
    assert reuse0["passed"] is False

    rot_recipe, rot_gate, rot_reuse = vtr._rotate_visual_recipe_on_duplicate(
        plan_with_auto,
        visual_recipe=auto_recipe,
        recipe_gate=gate0,
        recipe_reuse_gate=reuse0,
        script_body="段落一。\n\n段落二。\n\n段落三。",
        title="狗狗电视",
        cinema_scenes=[],
        shotcraft_plan={},
        visual_assets={},
        registry=registry,
    )
    assert rot_gate["passed"] is True
    assert rot_reuse["passed"] is True
    assert rot_recipe["core_fingerprint"] != auto_recipe["core_fingerprint"]

    # Explicit caller-provided recipe (auto_generated not True) must NOT be overridden
    explicit_recipe = {**auto_recipe, "auto_generated": False}
    plan_explicit = {**base_plan, "visual_recipe": explicit_recipe}
    no_rot, _, no_reuse = vtr._rotate_visual_recipe_on_duplicate(
        plan_explicit,
        visual_recipe=explicit_recipe,
        recipe_gate=gate0,
        recipe_reuse_gate=reuse0,
        script_body="段落一。\n\n段落二。\n\n段落三。",
        title="狗狗电视",
        cinema_scenes=[],
        shotcraft_plan={},
        visual_assets={},
        registry=registry,
    )
    assert no_reuse["passed"] is False
    assert no_rot["core_fingerprint"] == explicit_recipe["core_fingerprint"]


def test_d99b_quality_gates_knowledge_card_passes_heading_str():
    import inspect
    from content_platform import quality_gates

    src = inspect.getsource(quality_gates.render_wechat_knowledge_cards)
    assert "plans.append((str(section.get('section') or ''),paragraphs[:1],background))" in src


def test_d99c_douyin_ai_account_lane_gate_and_video_plan():
    import pytest
    from content_platform.account_lane_gate import AccountLaneGateError, validate_account_lane
    from content_platform.video_toolchain import build_video_toolchain_plan

    for lane in ("real_world_ai_implementation", "real_world_ai_implementation_v1"):
        plan = build_video_toolchain_plan(
            {"primary_platforms": ["douyin_ai"], "content_form": "short_video"},
            {
                "topic": "企业工单自动分流实操",
                "lane": lane,
                "account_key": "douyin_ai",
                "content_line": "enterprise_operations",
            },
        )
        gate = validate_account_lane(plan)
        assert gate["passed"] is True
        assert gate["account_key"] == "douyin_ai"
        assert gate["content_line"] == "enterprise_operations"

    with pytest.raises(AccountLaneGateError, match="lane_mismatch"):
        validate_account_lane({
            "account_key": "douyin_ai",
            "lane": "pet_healing",
            "content_line": "enterprise_operations",
        })
    with pytest.raises(AccountLaneGateError, match="content_line_required"):
        validate_account_lane({
            "account_key": "douyin_ai",
            "lane": "real_world_ai_implementation",
            "content_line": "",
        })


