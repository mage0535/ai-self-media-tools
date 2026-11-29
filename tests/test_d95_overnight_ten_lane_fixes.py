"""Regression tests for d95: 10-lane overnight completion fixes."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace


def test_d95_ops_run_records_timestamps_and_allows_same_platform_retry(tmp_path: Path):
    from content_platform.ops_run import create_run, record_topic

    manifest = create_run(tmp_path, "20261129", lookback_days=7)
    assert manifest["initialized_at"]

    first = record_topic(
        tmp_path,
        "20261129",
        "zhihu",
        "企业知识库防乱答",
        direction="office_automation_abc123",
        job_id="job001",
        allow_same_platform_retry=True,
    )
    assert first["accepted"] is True
    assert first["record"]["job_id"] == "job001"
    assert first["record"]["recorded_at"]

    retry = record_topic(
        tmp_path,
        "20261129",
        "zhihu",
        "企业知识库防乱答",
        direction="office_automation_abc123",
        job_id="job002",
        allow_same_platform_retry=True,
    )
    assert retry["accepted"] is True
    assert retry["record"]["job_id"] == "job002"

    # Cross-platform same-direction without documented follow-up must still block.
    cross = record_topic(
        tmp_path,
        "20261129",
        "juejin",
        "另一个标题",
        direction="office_automation_abc123",
        job_id="job003",
        allow_same_platform_retry=True,
    )
    assert cross["accepted"] is False
    assert "direction_already_selected" in cross["failed_dimensions"]


def test_d95_gzh_publish_license_ignores_only_same_job_id_registration(tmp_path: Path):
    from content_platform.ops_run import create_run, record_topic
    from scripts import gzh_publish_license

    run_date = "20261129"
    create_run(tmp_path, run_date, lookback_days=7)
    record_topic(
        tmp_path,
        run_date,
        "wechat",
        "AI知识库答复卡拆解",
        direction="office_automation_wx01",
        job_id="wxjob001",
    )

    same_job = gzh_publish_license.check_license(
        "AI知识库答复卡拆解",
        root=tmp_path,
        skip_time=True,
        direction="office_automation_wx01",
        job_id="wxjob001",
    )
    assert same_job["passed"] is True

    other_job = gzh_publish_license.check_license(
        "另一篇标题",
        root=tmp_path,
        skip_time=True,
        direction="office_automation_wx01",
        job_id="wxjob999",
    )
    assert other_job["passed"] is False
    assert any(f.startswith("duplicate_direction:") for f in other_job["failures"])


def test_d95_xhs_trim_never_slices_mid_clause_before_bullet_list():
    from content_platform.formatters import _trim_at_sentence

    text = (
        "电芯检测落地前先建立统一登记台账，把每个环节的工位、型号、适用规范版本可追溯字段逐一补齐后再上产线复核。\n"
        "· 工位：六面视觉工位A\n"
        "· 型号：方壳电芯LFP-280\n"
        "· 复核人：班组质检员"
    )
    trimmed = _trim_at_sentence(text, 78)
    assert "版本可\n" not in trimmed
    assert "· 工位：六面视觉工位A" in trimmed
    # Any prose line kept before `· ` must end with complete clause/sentence punctuation.
    lines = [ln for ln in trimmed.splitlines() if ln.strip()]
    first_bullet = next(i for i, ln in enumerate(lines) if ln.startswith("· "))
    for prose_ln in lines[:first_bullet]:
        assert prose_ln[-1] in "。！？!?；;：:"


def test_d95_real_world_ai_policy_rejects_recruitment_and_org_restructuring():
    from content_platform.real_world_ai_policy import classify_discovery_text

    rec = classify_discovery_text(
        "2026 年，AI 应用落地的就业机会集中在哪些岗位？2027 届秋招应届生如何提前筹备？",
        "AI Agent 办公 落地 案例 招聘岗位盘点与秋招策略",
    )
    assert rec["accepted"] is False

    org = classify_discovery_text(
        "大厂主导AI架构精简，全公司面临大调整，这类扁平化变革落地难点在哪？",
        "AI 办公 组织调整与架构精简落地难点案例",
    )
    assert org["accepted"] is False


def test_d95_mandatory_quality_context_includes_editorial_body_for_xhs_note():
    from content_platform.mandatory_quality_context import _current_copy_components

    content = {"kind": "note", "title": "电芯质检别漏追溯", "text": "公开精简版笔记正文"}
    job = {"title": "电芯 AI 质检长标题", "body": "完整 1600 字独立编辑参考正文"}
    title, body = _current_copy_components(content, job)
    assert title == "电芯质检别漏追溯"
    assert body == "完整 1600 字独立编辑参考正文"


def test_d95_wechat_toolchain_merges_strategy_brief_and_overnight_populates_wechat_g6():
    from content_platform.media_quality import validate_wechat_auto_packet
    from content_platform.overnight_benchmarks import _attach_wechat_observed_inputs
    from content_platform.wechat_toolchain import prepare_wechat_professional_draft

    items = [
        {"source": "github", "title": "acme/ai-agent-ops", "url": "https://github.com/acme/ai-agent-ops", "og_image": "https://opengraph.githubassets.com/1/acme/ai-agent-ops"},
        {"source": "github", "title": "acme/rust-http-router", "url": "https://github.com/acme/rust-http-router"},
        {"source": "juejin", "title": "企业知识库防乱答实战", "url": "https://juejin.cn/post/1001"},
        {"source": "juejin", "title": "财务对账工作流复盘", "url": "https://juejin.cn/post/1002"},
        {"source": "juejin", "title": "销售跟进话术卡落地", "url": "https://juejin.cn/post/1003"},
    ]
    task = {
        "platform": "wechat",
        "brief": {
            "cross_platform_source": "juejin",
            "viral_breakdown": {
                "samples": [
                    {"title": "样本1", "canonical_url": "https://juejin.cn/post/1", "body": "正文1"},
                    {"title": "样本2", "canonical_url": "https://juejin.cn/post/2", "body": "正文2"},
                    {"title": "样本3", "canonical_url": "https://juejin.cn/post/3", "body": "正文3"},
                ]
            },
        },
    }
    _attach_wechat_observed_inputs(task, items)
    br = task["brief"]
    assert br["selected_project"]["repo"] == "acme/ai-agent-ops"
    assert br["selected_project"]["og_image"].startswith("https://")
    assert len(br["source_data"]["github_ai_projects"]) == 1
    assert len(br["source_data"]["github_non_ai_projects"]) == 1
    assert len(br["cross_platform_trend_analysis"]["wechat_same_lane_samples"]) == 3
    assert len(br["cross_platform_trend_analysis"]["external_platform_samples"]) >= 3
    assert br["content_channels"]["github_selection"] is True
    assert br["publishing_plan"]["postcheck"] == "wechat_draft_batchget"


def test_d95_bilibili_evidence_scope_uses_platform_native():
    from content_platform.overnight_batch import _platform_evidence_matrix

    matrix = _platform_evidence_matrix(
        "bilibili",
        {"source": "bilibili", "title": "AI工业质检实测", "url": "https://www.bilibili.com/video/BV1test"},
        [{"source": "bilibili", "status": "ok", "collected_at": "2026-11-29T01:00:00+00:00", "count": 10}],
        {"status": "ok"},
    )
    assert matrix["evidence_scope"] == "platform_native"


def test_d95_cover_text_strips_repost_prefix_and_preserves_reduplicates():
    from scripts.video_toolchain_runner import _cover_text, _split_cover_lines

    clip = lambda text, limit: text[:limit]
    title, sub, hook, layout, tag = _cover_text(
        {"platform": "douyin_pet"},
        "【搬运】给狗狗看的电视：盯着猫狗就是放松吗？",
        "第一段口播",
        clip,
    )
    assert "【搬运】" not in title
    assert "狗\n狗" not in title
    assert layout == "premium_fintech"
    assert _split_cover_lines("给狗狗看的电视") != "给狗\n狗看的电视"


def test_d95_finalize_delivery_manifest_syncs_trusted_run_manifest(tmp_path: Path):
    from scripts.video_toolchain_runner import _finalize_delivery_manifest

    for name, data in [
        ("final.mp4", b"fake-mp4"),
        ("cover.png", b"\x89PNG\r\n\x1a\nfake"),
        ("scene_manifest.json", b"{}"),
        ("segment_motion_evidence.json", b"{}"),
        ("shotcraft_execution_receipt.json", b"{}"),
        ("performance_manifest.json", b'{"ok":true}'),
    ]:
        (tmp_path / name).write_bytes(data)
    (tmp_path / "video_toolchain_runner_manifest.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    (tmp_path / "trusted_run_manifest.json").write_text(
        json.dumps({"state": "HANDOFF_READY", "artifact_set_sha256": "0" * 64}),
        encoding="utf-8",
    )

    delivery = _finalize_delivery_manifest(tmp_path, {"platform": "kuaishou"})
    trusted = json.loads((tmp_path / "trusted_run_manifest.json").read_text(encoding="utf-8"))
    runner = json.loads((tmp_path / "video_toolchain_runner_manifest.json").read_text(encoding="utf-8"))
    assert trusted["artifact_set_sha256"] == delivery["artifact_set_sha256"]
    assert runner["artifact_set_sha256"] == delivery["artifact_set_sha256"]


def test_d95_bounded_hermes_text_passes_task_job_id_env(monkeypatch, tmp_path: Path):
    from content_platform.generator import DraftGenerator
    import content_platform.native_quality_runner as nqr

    task_id = "a" * 32
    home = tmp_path / f"media-{task_id}"
    (home / "hermes-agent").mkdir(parents=True)
    route = {"provider": "openai-codex", "model": "gpt-6.2-sol", "api_mode": "codex_responses", "endpoint": "https://chatgpt.com/backend-api/codex"}
    monkeypatch.setattr(nqr, "current_active_role", lambda timeout: (home, task_id, route))

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["env"] = kwargs.get("env") or {}
        usage_path = Path(cmd[cmd.index(str(route["model"])) if str(route["model"]) in cmd else -2])
        return SimpleNamespace(returncode=0, stdout='{"caption":"Check task ID #AI","cta":"Which step?","hashtags":["#AI"]}', stderr="")

    gen = DraftGenerator({
        "provider": "hermes-cli",
        "hermes_provider": "openai-codex",
        "hermes_model": "gpt-6.2-sol",
        "allow_fallback": False,
        "timeout": 60,
    })
    monkeypatch.setattr(gen, "_reserve_hermes_usage", lambda: (tmp_path / "u.json", "id1"))
    monkeypatch.setattr(gen, "_read_hermes_usage", lambda path, ident: {"native_usage": {"completed": True}})
    import subprocess
    monkeypatch.setattr(subprocess, "run", fake_run)

    out = gen._call_hermes_text("prompt text", {}, bounded_stage="target_caption")
    assert "Check task ID" in out
    assert captured["env"].get("HERMES_TASK_JOB_ID") == task_id
    assert captured["env"].get("HERMES_HOME") == str(home)


def test_d95_video_only_job_with_semantic_requirements_skips_redundant_article_sections():
    from content_platform.media import MediaBridge

    job_with_reqs = {
        "platforms": ["douyin_ai"],
        "body": "x" * 2000,
        "draft_meta": {"video_toolchain_plan": {"required": True, "video_asset_requirements": [{"beat_id": "s01"}]}},
    }
    assert MediaBridge._required_image_count(job_with_reqs, {}) == 1

    job_without_reqs = {
        "platforms": ["douyin_ai"],
        "body": "x" * 2000,
        "draft_meta": {"video_toolchain_plan": {"required": True}},
    }
    assert MediaBridge._required_image_count(job_without_reqs, {}) == 8


def test_d95_photo_first_platforms_include_all_overnight_video_lanes():
    from content_platform.pipeline import Pipeline

    for plat in ("douyin_pet", "kuaishou", "douyin_ai", "bilibili", "shipinhao", "tiktok", "youtube"):
        assert plat in Pipeline.PHOTO_FIRST_PLATFORMS


def test_d95_github_og_image_handles_reversed_meta_and_rejects_non_github(monkeypatch):
    import urllib.request
    from content_platform.overnight_benchmarks import _fetch_github_og_image

    assert _fetch_github_og_image("https://example.com/owner/repo") == ""

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, _n=-1):
            return b'<meta content="https://opengraph.githubassets.com/rev/a/b" property="og:image" />'

    class _Opener:
        def open(self, req, timeout=10):
            return _Resp()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: _Opener())
    assert _fetch_github_og_image("https://github.com/acme/demo") == "https://opengraph.githubassets.com/rev/a/b"


def test_d95_xhs_trim_never_emits_double_colon_before_bullets():
    from content_platform.formatters import _trim_at_sentence

    text = "先把核对项列成一行清单：，再补全下面四项字段\n· 项1：A\n· 项2：B"
    trimmed = _trim_at_sentence(text, 34)
    assert "：：" not in trimmed
    assert "· 项1：A" in trimmed


def test_d95b_narration_writer_feeds_back_script_gate_failures(tmp_path: Path):
    from content_platform.pipeline import Pipeline

    prompts_seen: list[str] = []
    attempt_one = "\n\n".join([
        "电视里一出现猫或狗，你家狗会立刻转头盯着看吗？",
        "第1步先别急着把狗抱到电视正前方，保持正常距离。",
        "第2步把电视音量调低到日常水平，避免突然的响声。",
        "第3步先观察3分钟内它的耳朵和呼吸是否平稳。",
        "如果它原地走动或低吼，说明它并不喜欢这段画面。",
        "让它留在自己选的位置，想离开时随时能走开就行。",
        "整理一份避坑清单：低音量、不强抱、不拿零食硬诱。",
        "建议收藏这份观察步骤，你家狗看电视时是什么反应？",
    ])
    attempt_two = attempt_one.replace("说明它并不喜欢这段画面。", "其实挺让人心疼的，别硬看。")

    class _FakeGen:
        def _call_hermes_text(self, prompt, brief):
            prompts_seen.append(prompt)
            return attempt_one if len(prompts_seen) == 1 else attempt_two

    class _FakeStore:
        def __init__(self):
            self.events = []

        def record_event(self, job_id, name, detail):
            self.events.append((job_id, name, detail))

    pipe = Pipeline.__new__(Pipeline)
    pipe.generator = _FakeGen()
    pipe.store = _FakeStore()
    pipe.PHOTO_FIRST_PLATFORMS = ()
    pipe._write_pet_voice_plan = lambda *a, **kw: None

    draft = {"body": "草稿正文内容", "draft_meta": {"video_toolchain_plan": {"required": True}}}
    pipe._write_pet_narration("j_pet_1", draft, {"douyin_pet": {}}, platform="douyin_pet")

    assert len(prompts_seen) == 2
    assert "情绪词" in prompts_seen[1]
    assert draft["draft_meta"]["pet_narration_audit"]["accepted"] is True
    assert "心疼" in draft["draft_meta"]["video_script"]
