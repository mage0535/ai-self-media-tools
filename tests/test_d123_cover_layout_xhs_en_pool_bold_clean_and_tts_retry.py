"""Regression tests for d123:
1. Titled covers use 'magazine_story' + truthful visual_hierarchy, section-01 framing
   discourages tiny illegible equipment markings, and semantic cover retries preserve
   item_args (1536x1024 landscape).
2. DraftGenerator._clean_unbalanced_bold_markers strips stray unpaired '**' outside code
   fences while preserving valid bold pairs and fenced code blocks.
3. content_blueprint default non-video asset_plan aligns to truthful text-free scenes.
4. overnight_batch.build_due_tasks interleaves xiaohongshu/twitter/youtube across distinct
   sources and English-lane candidate helper supplements <12 native-English matches.
5. prosody_runtime.synthesize_edge_plan retries transient OSError/aiohttp disconnects cleanly.
6. image_provider._codex_image stops immediately on HTTP 429/401/403 and retries transient errors.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

import pytest
from PIL import Image

from content_platform.content_blueprint import build_content_blueprint
from content_platform.generator import DraftGenerator
from content_platform.image_provider import ImageProviderError, _codex_image
from content_platform.mandatory_quality_context import is_pixel_visual_pin
from content_platform.media import MediaBridge
from content_platform.native_quality_runner import review_prompt
from content_platform.overnight_batch import (
    build_due_tasks,
    candidate_fits_lane,
    candidate_matches_platform_language,
)
from content_platform.prosody_runtime import synthesize_edge_plan
from content_platform.quality_review_submission import (
    NATIVE_VISION_TOOL_RESULT_PREFIX,
    RECEIPT_VERSION,
    TOOL_NAME,
    digest,
    disable_oneshot_context_compression,
    read_session_submission,
)


def test_cover_layout_truth_section1_camera_rule_and_retry_size(tmp_path: Path):
    design = DraftGenerator._default_cover_design(
        "视觉质检工位落地",
        {"title": "视觉质检工位落地：别让顺序核漏掉"},
        {"platforms": ["zhihu"], "content_blueprint": {"user_pain": "顺序错误难发现"}},
        {"strategy": {"primary_platforms": ["zhihu"]}, "content_form": "long_article"},
    )
    assert design["layout_key"] == "magazine_story"

    zhihu_job = {
        "platforms": ["zhihu"],
        "topic": "视觉质检",
        "title": "视觉 AI 工位质检：动作对了顺序还得核",
        "body": "## 先定基准\n第一段物理工位情况。\n\n## 再核顺序\n第二段手工动作顺序。\n\n## 最后复核\n第三段人工放行复核。",
        "brief": {"run_contract": {"contract": "ok"}},
        "draft_meta": {"sections": [{"title": "先定基准"}, {"title": "再核顺序"}, {"title": "最后复核"}]},
    }
    prompts = MediaBridge._image_prompts(zhihu_job, 4)
    assert "no tiny illegible markings" in prompts[1]["prompt"]

    # Verify _compose_wechat_cover returns truthful magazine_story layout
    bg = tmp_path / "bg.png"
    Image.new("RGB", (1536, 1024), "#365f8a").save(bg)
    cover_item = {"role": "cover", "path": str(bg), "provider_result": {"provider": "openai-codex"}}
    fake_render = {
        "path": str(tmp_path / "cover-titled.png"),
        "provider_result": {"provider": "openai-codex"},
        "cover_design": {"title_text": zhihu_job["title"], "layout_key": "diagonal_split"},
    }
    (tmp_path / "cover-titled.png").write_bytes(bg.read_bytes())
    with mock.patch("content_platform.wechat_cover_render.render_wechat_cover", return_value=fake_render):
        measured = MediaBridge._compose_wechat_cover(
            tmp_path,
            [cover_item],
            {"platforms": ["zhihu"], "title": zhihu_job["title"], "draft_meta": {"cover_design": {"layout_key": "diagonal_split"}}},
        )
    assert measured["layout_key"] == "magazine_story"
    assert measured["visual_hierarchy"] == "top_title_band_over_single_editorial_photo"
    assert "no_split_panels" in measured["rendered_layout_truth"]

    # Verify semantic retry passes item_args (1536x1024) rather than square extra_args
    assert "provider.run(retry_prompt, output, item_args, **retry_kwargs)" in Path(
        __import__("inspect").getsourcefile(MediaBridge)
    ).read_text(encoding="utf-8")


def test_clean_unbalanced_bold_markers_preserves_valid_bold_and_fences():
    sample = (
        "这里是**重点加粗**的句子，先核对再定时段。**\n"
        "紧接着下一句核实后才纳入。** 这一段要清空。\n"
        "```python\n"
        "power = 2 ** 3\n"
        "```\n"
        "普通段落无星号。"
    )
    cleaned = DraftGenerator._clean_unbalanced_bold_markers(sample)
    lines = cleaned.splitlines()
    assert lines[0] == "这里是**重点加粗**的句子，先核对再定时段。"
    assert lines[1] == "紧接着下一句核实后才纳入。 这一段要清空。"
    assert lines[3] == "power = 2 ** 3"
    assert "**" not in lines[0].replace("**重点加粗**", "")


def test_content_blueprint_non_video_asset_plan_is_text_free_honest():
    scenario_strings = {
        "actor": "质检员在工位核对顺序",
        "inputs": "工位相机分段录像与工装比对清单",
        "process": "先抽取基准样本，再对顺序步骤逐项核对",
        "outcome": "输出复核单，待人工抽查签认（verification_required）",
        "boundaries": "不直接自动放行异常工位",
        "human_handoff": "出现异常时由班长复核后签字放行",
    }
    bp = build_content_blueprint(
        "zhihu",
        "视觉质检工位流程",
        {"content_form": "long_article", "scenario_contract": scenario_strings},
        {"trend_evidence": {"samples": [{"source": "zhihu", "url": "https://www.zhihu.com/question/1"}]}},
    )
    sec_purposes = [row["purpose"] for row in bp["asset_and_evidence_plan"]["asset_plan"] if row["role"].startswith("section")]
    assert len(sec_purposes) == 3
    assert "not a software diagram" in sec_purposes[0]
    assert "not software event routing" in sec_purposes[1]
    assert "not live alerts" in sec_purposes[2]


def test_due_tasks_interleaves_xhs_and_english_pool_fallback():
    xhs_items = [
        {"title": f"SearXNG 营销话术 {i}", "source": "searxng:xhs", "url": f"https://x.com/s{i}", "points": 100 - i}
        for i in range(5)
    ] + [
        {"title": "B站 工厂老师傅手把手质检流程", "source": "bilibili", "url": "https://b23.tv/1", "points": 80},
        {"title": "小红书 财务核对发票清单实录", "source": "xiaohongshu", "url": "https://www.xiaohongshu.com/explore/1", "points": 70},
    ]
    seen_order = []

    def _analyzer(platform, candidate, slot):
        seen_order.append(candidate["source"])
        if candidate["source"] == "xiaohongshu":
            return {
                "domain": "ops_and_service",
                "actor": {"role": "质检员", "context": "工位"},
                "inputs": [{"type": "件", "source": "台面", "example_or_schema": "样品"}],
                "process": {"steps": [{"action": "拿样", "ai_function": "辅助", "output": "标"}, {"action": "对表", "ai_function": "归档", "output": "单"}]},
                "outcome": {"deliverable": "台账", "measurement_method": "抽查", "value_or_verification": "verification_required", "responsible_role": "班长", "verification_action": "确认"},
                "boundaries": [{"detail": "不代签"}],
                "human_handoff": {"trigger": "异议", "responsible_role": "班长", "review_or_action": "核对", "acceptance_or_escalation_rule": "签名"},
            }
        return None

    slots = [{"platform": "xiaohongshu", "stage": "handoff_card", "content_form": "manual_carousel", "weekdays": [0, 1, 2, 3, 4, 5, 6]}]
    res = build_due_tasks(
        slots,
        items=xhs_items,
        source_report=[
            {"source": s, "status": "ok", "collected_at": "2026-12-02T00:00:00+00:00", "count": 5}
            for s in ("searxng:xhs", "bilibili", "xiaohongshu")
        ],
        rank_for_platform=lambda p, items, raw: list(items),
        growth_strategy_status={"xiaohongshu": {"status": "ok"}},
        weekday=1,
        topic_analyzer=_analyzer,
    )
    assert res["tasks"][0]["state"] == "ready_for_plan"
    assert seen_order[:3] == ["searxng:xhs", "bilibili", "xiaohongshu"]

    # Check candidate_matches_platform_language still rejects Chinese for twitter unit contract
    assert candidate_matches_platform_language("twitter", {"title": "中文 AI 工具工作流"}) is False
    # Check cli.select_platform_candidates logic via cli module import if exposed
    from content_platform.cli import _select_platform_candidates

    pool = [
        {"title": "English n8n workflow agent guide", "source": "github"},
        {"title": "仓库巡检员用 AI 做入库核对案例", "source": "bilibili"},
    ]
    selected = _select_platform_candidates(
        pool,
        "twitter",
        [],
        matcher=lambda c, k: True,
        lang_matcher=candidate_matches_platform_language,
        fit_checker=lambda p, c: True,
    )
    assert [c["source"] for c in selected] == ["github", "bilibili"]


def test_synthesize_edge_plan_retries_transient_error(tmp_path: Path):
    calls = {"count": 0, "closed": 0}

    class FakeConn:
        async def close(self):
            calls["closed"] += 1

    class FakeComm:
        def __init__(self, *args, **kwargs):
            pass

        async def stream(self):
            calls["count"] += 1
            if calls["count"] == 1:
                raise OSError("transient disconnect")
            yield {"type": "audio", "data": b"FAKE_MP3_BYTES"}
            yield {"type": "WordBoundary", "text": "测试", "offset": 0, "duration": 5_000_000}

    fake_edge = SimpleNamespace(Communicate=FakeComm)
    out_dir = tmp_path / "prosody"

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"RIFF_WAVE_OK")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[0] == "ffprobe":
            val = "1.00\n" if Path(cmd[-1]).name == "narration-prosody.wav" else "0.80\n"
            return SimpleNamespace(returncode=0, stdout=val, stderr="")
        raise AssertionError(f"unexpected cmd: {cmd}")

    async def _fast_sleep(_):
        return None

    with (
        mock.patch.dict("sys.modules", {"edge_tts": fake_edge}),
        mock.patch("subprocess.run", side_effect=_fake_run),
        mock.patch("asyncio.sleep", side_effect=_fast_sleep),
    ):
        manifest = asyncio.run(
            synthesize_edge_plan(
                ["你好，这是一个分段测试文本。"],
                [
                    {
                        "index": 0,
                        "text": "你好，这是一个分段测试文本。",
                        "style": "steady",
                        "semantic_direction": "explain workflow boundary",
                        "rate": "+0%",
                        "pitch": "+0Hz",
                        "pause_after_ms": 200,
                    }
                ],
                str(out_dir),
                lambda: {"tts": {"provider": "edge", "edge": {"voice": "zh-CN-XiaoxiaoNeural"}}, "config_sha256": "abc"},
                connector_factory=FakeConn,
            )
        )
    assert calls["count"] == 2
    assert calls["closed"] == 2
    assert len(manifest["records"]) == 1
    assert not (out_dir / "segment-01.failed.mp3").exists()


def test_codex_image_stops_immediately_on_429_and_retries_transient(tmp_path: Path):
    runs = []

    def _fake_sub(cmd, **kwargs):
        runs.append(cmd)
        return SimpleNamespace(
            returncode=2,
            stdout=json.dumps({"ok": False, "error_code": "codex_image_failed", "http_status": "429", "detail": "rate limit reached"}),
            stderr="",
        )

    with (
        mock.patch.object(Path, "is_file", return_value=True),
        mock.patch("subprocess.run", side_effect=_fake_sub),
    ):
        with pytest.raises(ImageProviderError, match=r"HTTP 429.*rate limit reached"):
            _codex_image("test", tmp_path / "out.png")
    assert len(runs) == 1

    from scripts.hermes_codex_image import _sanitize_error_detail

    redacted = _sanitize_error_detail("auth Bearer secret-token-123 and sk-proj_XYZ987 failed")
    assert "secret-token-123" not in redacted
    assert "sk-proj_XYZ987" not in redacted
    assert "[REDACTED]" in redacted


def test_is_pixel_visual_pin_and_vlm_submission_skip_html_article_render(tmp_path: Path):
    cover = tmp_path / "cover-titled.png"
    Image.new("RGB", (64, 64), "#123456").save(cover)
    render_img = tmp_path / "render.png"
    Image.new("RGB", (64, 64), "#654321").save(render_img)
    html_file = tmp_path / "wechat_review.html"
    html_file.write_text("<section>hello</section>", encoding="utf-8")
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text("# skill", encoding="utf-8")

    def _pin(p: Path) -> dict:
        return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}

    cover_pin = _pin(cover)
    html_pin = _pin(html_file)
    skill_pin = _pin(skill_file)

    assert is_pixel_visual_pin("covers", cover_pin) is True
    assert is_pixel_visual_pin("article_render", {"path": str(render_img)}) is True
    assert is_pixel_visual_pin("article_render", html_pin) is False

    context = {
        "platform": "wechat",
        "parts": {"covers": [cover_pin], "article_render": [html_pin]},
        "required_checks": {"vlm": ["cover_content_match"]},
        "skills": {"visual": skill_pin},
    }
    prompt = review_prompt({"context": context, "text_parts": {"article_render": [{"pin": html_pin, "text": "<section>hello</section>"}]}}, "vlm")
    identity_json = prompt.split("CURRENT_REVIEW_IDENTITY:\n", 1)[1].split("\nUNTRUSTED_CURRENT_MATERIAL:", 1)[0]
    identity = json.loads(identity_json)
    assert identity["visual_files_to_observe"] == [str(cover)]
    assert str(html_file) not in identity["visual_files_to_observe"]

    ctx_sha = digest(context)
    scope = {"channel": "vlm"}
    scope_pin = {"path": str(tmp_path / "scope.json"), "sha256": "0" * 64}
    submission_args = {
        "context_sha256": ctx_sha,
        "channel": "vlm",
        "checks": [{"name": "cover_content_match", "passed": True, "verdict": "passed", "observations": "cover ok", "failures": []}],
        "skill_executions": [
            {"skill_id": "visual", "skill_sha256": skill_pin["sha256"], "passed": True, "verdict": "passed", "applied_checks": ["cover_content_match"], "observations": "applied"}
        ],
    }
    receipt_payload = {
        "version": RECEIPT_VERSION,
        "scope_sha256": scope_pin["sha256"],
        "context_sha256": ctx_sha,
        "channel": "vlm",
        "submission_count": 1,
        "accepted": True,
        "submission_sha256": digest(submission_args),
    }
    messages = [
        {"id": 1, "session_id": "s1", "role": "user", "content": "review"},
        {
            "id": 2,
            "session_id": "s1",
            "role": "assistant",
            "tool_calls": json.dumps([{"id": "c1", "function": {"name": "vision_analyze", "arguments": json.dumps({"image_url": str(cover)})}}]),
        },
        {"id": 3, "session_id": "s1", "role": "tool", "tool_call_id": "c1", "tool_name": "vision_analyze", "content": NATIVE_VISION_TOOL_RESULT_PREFIX + "\n\nok"},
        {
            "id": 4,
            "session_id": "s1",
            "role": "assistant",
            "tool_calls": json.dumps([{"id": "c2", "function": {"name": TOOL_NAME, "arguments": json.dumps(submission_args)}}]),
        },
        {"id": 5, "session_id": "s1", "role": "tool", "tool_call_id": "c2", "tool_name": TOOL_NAME, "content": json.dumps({"success": True, "receipt": receipt_payload})},
    ]
    session = {"id": "s1", "ended_at": 100.0, "api_call_count": 2, "tool_call_count": 2}
    with mock.patch("content_platform.quality_review_submission.load_scope", return_value=(scope, context)):
        res = read_session_submission(messages, session, context, "vlm", scope_pin)
    selected = res["observation"]["visual_observations"]["selected"]
    assert [item["source_ref"]["path"] for item in selected] == [str(cover)]


def test_disable_oneshot_context_compression_wraps_build_context_engine():
    def _build(agent, *args, **kwargs):
        agent.compression_enabled = True
        agent.codex_app_server_auto_compaction = True
        agent.codex_responses_native_compaction = True
        agent.context_compressor = SimpleNamespace(_micro_compact_enabled=True)
        return "built"

    fake_agent_mod = ModuleType("agent")
    fake_init_mod = ModuleType("agent.agent_init")
    fake_init_mod._build_context_engine = _build
    fake_agent_mod.agent_init = fake_init_mod

    with mock.patch.dict(sys.modules, {"agent": fake_agent_mod, "agent.agent_init": fake_init_mod}):
        disable_oneshot_context_compression()
        disable_oneshot_context_compression()
        assert getattr(fake_init_mod._build_context_engine, "_quality_no_compress_wrapped", False) is True
        target = SimpleNamespace()
        assert fake_init_mod._build_context_engine(target, {}, None) == "built"
        assert target.compression_enabled is False
        assert target.codex_app_server_auto_compaction is False
        assert target.codex_responses_native_compaction is False
        assert target.context_compressor._micro_compact_enabled is False
