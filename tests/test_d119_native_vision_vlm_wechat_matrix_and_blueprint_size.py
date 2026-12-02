import hashlib
import json
import os
from pathlib import Path

import pytest

from content_platform.content_blueprint import build_content_blueprint, validate_content_blueprint
from content_platform.generator import DraftGenerator
from content_platform.growth_policy import build_wechat_pre_generation_workflow_inputs
from content_platform.media_quality import _platform_source_matrix_gate
from content_platform.overnight_batch import _platform_evidence_matrix, build_due_tasks
from content_platform.quality_review_submission import (
    NATIVE_VISION_TOOL_RESULT_PREFIX,
    SCOPE_VERSION,
    _last_current_visual_observations,
    _vision_endpoint_digest,
    canonical,
    digest,
    verify_current_vision_route_selections,
)
from content_platform.wechat_toolchain import _write_brief


def _private_write(path: Path, data: object) -> dict[str, str]:
    raw = canonical(data)
    path.write_bytes(raw)
    os.chmod(path, 0o600)
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()}


def _visual_messages(*, tool_name: str, tool_content: str, img_path: str = "/tmp/cover.png"):
    raw_args = json.dumps({"image_url": img_path} if tool_name == "vision_analyze" else {"video_url": img_path})
    tool_calls = json.dumps([{"id": "call_vis_1", "function": {"name": tool_name, "arguments": raw_args}}])
    messages = [
        {"id": 1, "role": "user", "content": "review visuals"},
        {"id": 2, "role": "assistant", "tool_calls": tool_calls},
        {"id": 3, "role": "tool", "tool_call_id": "call_vis_1", "tool_name": tool_name, "content": tool_content},
        {"id": 4, "role": "assistant", "tool_calls": json.dumps([{"id": "call_sub_1", "function": {"name": "submit_quality_review", "arguments": "{}"}}])},
    ]
    calls = [
        (messages[1], {"id": "call_vis_1"}, tool_name, json.loads(raw_args), raw_args),
    ]
    return messages, calls, messages[3], {img_path: {"path": img_path, "sha256": "a" * 64}}


def test_last_current_visual_observations_accepts_native_vision_prefix_and_fails_closed():
    native_msg = f"{NATIVE_VISION_TOOL_RESULT_PREFIX} Use your built-in vision to answer the user.\n\nQuestion: inspect cover"
    messages, calls, sub_query, required = _visual_messages(tool_name="vision_analyze", tool_content=native_msg)
    obs = _last_current_visual_observations(messages, calls, sub_query, required)
    assert obs["native_vision_used"] is True
    assert len(obs["selected"]) == 1
    assert obs["selected"][0]["native_vision_attached"] is True
    assert obs["selected"][0]["result_json"] is False
    assert obs["selected"][0]["usable_analysis"] is True

    # Standard auxiliary JSON still works cleanly.
    json_payload = json.dumps({"success": True, "analysis": "cover text crisp and readable"})
    messages_j, calls_j, sub_j, req_j = _visual_messages(tool_name="vision_analyze", tool_content=json_payload)
    obs_j = _last_current_visual_observations(messages_j, calls_j, sub_j, req_j)
    assert obs_j["native_vision_used"] is False
    assert obs_j["selected"][0]["native_vision_attached"] is False

    # Fail closed on non-native plain text or video_analyze returning the image prefix.
    bad_msgs, bad_calls, bad_sub, bad_req = _visual_messages(tool_name="vision_analyze", tool_content="not valid json")
    with pytest.raises(ValueError, match="typed_submission_current_visual_analysis_missing"):
        _last_current_visual_observations(bad_msgs, bad_calls, bad_sub, bad_req)

    vid_msgs, vid_calls, vid_sub, vid_req = _visual_messages(tool_name="video_analyze", tool_content=native_msg)
    with pytest.raises(ValueError, match="typed_submission_current_visual_analysis_missing"):
        _last_current_visual_observations(vid_msgs, vid_calls, vid_sub, vid_req)


def test_verify_current_vision_route_selections_supports_allow_native_vision(tmp_path: Path):
    home = tmp_path / "home"
    (home / "hermes-agent" / "agent").mkdir(parents=True)
    (home / "hermes-agent" / "hermes_cli").mkdir(parents=True)
    aux_file = (home / "hermes-agent" / "agent" / "auxiliary_client.py").resolve()
    rt_file = (home / "hermes-agent" / "hermes_cli" / "runtime_provider.py").resolve()
    aux_file.write_text("# aux\n", encoding="utf-8")
    rt_file.write_text("# runtime\n", encoding="utf-8")

    official_sources = {
        "factory": {"path": str(aux_file), "sha256": hashlib.sha256(aux_file.read_bytes()).hexdigest()},
        "runtime_resolver": {"path": str(rt_file), "sha256": hashlib.sha256(rt_file.read_bytes()).hexdigest()},
    }
    qrs = Path(__import__("content_platform.quality_review_submission").quality_review_submission.__file__).resolve()
    handler_ref = {"path": str(qrs), "sha256": hashlib.sha256(qrs.read_bytes()).hexdigest()}

    route = {"provider": "openai-codex", "model": "gpt-6.2-sol", "api_mode": "codex_responses", "endpoint": "https://chatgpt.com/backend-api/codex"}
    context = {"required_checks": {"vlm": ["cover_readability"]}, "skills": {}}
    work = tmp_path / "run"
    work.mkdir()
    context_pin = _private_write(work / "context.private.json", context)
    scope = {
        "version": SCOPE_VERSION,
        "task_job_id": "job123",
        "channel": "vlm",
        "context_sha256": digest(context),
        "context_ref": context_pin,
        "handler_source_ref": handler_ref,
        "registration_nonce": "0" * 64,
        "current_role_route": route,
    }
    scope_pin = _private_write(work / "vlm.scope.private.json", scope)
    probe_record = {
        "version": "current_role_vision_client_selection_v1",
        "scope_ref": scope_pin,
        "task_job_id": "job123",
        "context_sha256": digest(context),
        "sequence": 1,
        "official_sources": official_sources,
        "guard_source_ref": handler_ref,
        "role_provider": route["provider"],
        "role_model": route["model"],
        "api_mode": route["api_mode"],
        "role_endpoint_sha256": _vision_endpoint_digest(route["endpoint"]),
        "async_mode": False,
        "probe_only": True,
        "client_available": True,
        "selected_provider": "openai-codex",
        "selected_model": route["model"],
        "state": "availability_probe_only",
        "route_verified": False,
    }
    probe_pin = _private_write(work / "vlm.vision-route-selection-000001.private.json", probe_record)

    with pytest.raises(ValueError, match="qc_current_vision_nonprobe_actual_selection_required"):
        verify_current_vision_route_selections([probe_pin], scope_pin, context, route, "openai-codex", home, require_real=True, allow_native_vision=False)

    verified = verify_current_vision_route_selections([probe_pin], scope_pin, context, route, "openai-codex", home, require_real=True, allow_native_vision=True)
    assert verified["native_vision_attached"] is True
    assert verified["availability_probes"] == 1
    assert verified["actual_configured_clients"] == 0

    probe_path = Path(probe_pin["path"])
    probe_path.unlink()
    with pytest.raises(ValueError, match="qc_current_vision_nonprobe_actual_selection_required"):
        verify_current_vision_route_selections([], scope_pin, context, route, "openai-codex", home, require_real=True, allow_native_vision=True)


def test_cross_platform_wechat_matrix_reconciles_across_batch_generator_and_gate():
    report = [
        {"source": "wechat", "status": "degraded", "count": 3, "collected_at": "2026-12-02T00:00:00+00:00"},
        {"source": "bilibili:scenario", "status": "ok", "count": 20, "collected_at": "2026-12-02T00:00:00+00:00"},
        {"source": "zhihu", "status": "ok", "count": 10, "collected_at": "2026-12-02T00:00:00+00:00"},
        {"source": "juejin", "status": "ok", "count": 10, "collected_at": "2026-12-02T00:00:00+00:00"},
        {"source": "github", "status": "ok", "count": 10, "collected_at": "2026-12-02T00:00:00+00:00"},
        {"source": "hackernews", "status": "ok", "count": 10, "collected_at": "2026-12-02T00:00:00+00:00"},
    ]
    candidate = {"source": "bilibili:scenario", "title": "实剪50期AI工作流复盘", "url": "https://www.bilibili.com/video/BV1test", "collected_at": "2026-12-02T00:00:00+00:00"}
    batch_matrix = _platform_evidence_matrix("wechat", candidate, report, {"status": "ok"})
    assert batch_matrix["platform_internal_verified"] is False
    assert batch_matrix["evidence_scope"] == "cross_platform"
    assert batch_matrix["real_platform_collection_verified"] is True
    assert batch_matrix["shared_trend_only"] is False

    gen_matrix = DraftGenerator._platform_source_matrix(
        "wechat",
        ["bilibili:scenario", "zhihu", "juejin", "github", "hackernews"],
        "实剪50期AI工作流复盘",
        {"platform_source_matrix": batch_matrix},
    )
    assert gen_matrix["platform_internal_verified"] is False
    assert gen_matrix["evidence_scope"] == "cross_platform"
    assert gen_matrix["real_platform_collection_verified"] is True
    assert gen_matrix["current_platform_specific_topic"] is True
    assert gen_matrix["shared_trend_only"] is False
    assert gen_matrix["candidate_source"] == "bilibili:scenario"
    assert gen_matrix["trend_evidence"]["source"] == "bilibili:scenario"

    gate = _platform_source_matrix_gate(gen_matrix, "wechat")
    assert gate["passed"] is True

    # Unlabelled non-internal matrix must still fail closed.
    bad_matrix = {**gen_matrix, "evidence_scope": ""}
    assert _platform_source_matrix_gate(bad_matrix, "wechat")["passed"] is False


def test_wechat_pre_generation_workflow_inputs_and_write_brief(tmp_path: Path):
    wc_inputs = build_wechat_pre_generation_workflow_inputs(
        "AI工作流上线前核对清单",
        {"content_channels": {"github_selection": False, "hot_content_generation": True}},
    )
    required = {
        "account_analysis",
        "same_lane_account_analysis",
        "cross_platform_trend_analysis",
        "topic_selection",
        "content_channels",
        "growth_optimization_strategy",
        "content_mix_plan",
        "column_plan",
        "frequency_plan",
        "title_seo_plan",
        "interaction_conversion_plan",
        "post_publish_metric_plan",
    }
    assert required <= set(wc_inputs["content_workflow_inputs"]["source_inputs"])
    assert wc_inputs["interaction_conversion_plan"]["backend_auto_reply_configured"] is False
    assert wc_inputs["interaction_conversion_plan"]["backend_keyword_auto_reply_promised"] is False
    assert wc_inputs["growth_optimization_strategy"]["interaction_conversion"]["backend_auto_reply_configured"] is False
    assert set(wc_inputs) >= {
        "content_channels",
        "growth_optimization_strategy",
        "content_mix_plan",
        "column_plan",
        "frequency_plan",
        "title_seo_plan",
        "interaction_conversion_plan",
        "post_publish_metric_plan",
        "content_workflow_inputs",
    }

    brief_md = tmp_path / "brief.md"
    _write_brief(
        brief_md,
        "AI工作流上线前核对清单",
        {"body": "正文内容"},
        {"brief": {"wechat_workflow_inputs": wc_inputs}},
    )
    rendered = brief_md.read_text(encoding="utf-8")
    assert "Post-publish metric review plan:" in rendered
    assert "Content mix plan:" in rendered
    assert "Bound pre-generation workflow inputs:" in rendered
    assert "post_publish_metric_plan" in rendered
    assert "已核阅的简介摘要未见…" in rendered

    scenario = {
        "actor": {"role": "运营排班复核人员", "context": "电商与后期团队交付"},
        "inputs": [
            {"type": "工程目录", "example_or_schema": "实拍素材与字幕文稿"},
            {"type": "台账样本", "example_or_schema": "发布核对记录"},
        ],
        "process": {
            "steps": [
                {"action": "固化目录命名", "output": "隔离规则库与草稿"},
                {"action": "逐项人工校对", "output": "签字放行清单"},
            ]
        },
        "outputs": "可直接打印的三阶核对清单与人工接管点表",
        "human_handoff": {
            "responsible_role": "值班主编",
            "review_or_action": "核验音频权属与终版",
            "acceptance_or_escalation_rule": "签字确认后方可放行",
        },
        "boundaries": [{"detail": "已核阅的简介摘要未见逐条校对工时对照数据"}],
        "outcome": {"deliverable": "三阶核对清单", "value_or_verification": "减少盲目返工并固定交接标准"},
    }

    def _analyze(_plat, cand, _slot):
        cand["scenario_contract"] = scenario
        return scenario

    report = [
        {"source": s, "status": "ok", "collected_at": "2026-12-02T00:00:00+00:00", "count": 10}
        for s in ("bilibili:scenario", "zhihu", "juejin", "github", "hackernews", "weibo", "wewrite_hotspots", "youtube")
    ]
    prepared = build_due_tasks(
        [{"platform": "wechat", "action": "stage", "content_form": "long_article"}],
        items=[],
        source_report=report,
        rank_for_platform=lambda p, _i, _s: [{"source": "bilibili:scenario", "title": "实剪工作流核对清单", "score": 9.0, "fingerprint": "workflow-check-d119", "url": "https://www.bilibili.com/video/BV1xx411c7mD"}],
        growth_strategy_status={"wechat": {"status": "ok"}},
        strict_trend_evidence=True,
        topic_analyzer=_analyze,
    )
    wc_task = prepared["tasks"][0]
    assert wc_task["state"] == "ready_for_plan"
    assert "post_publish_metric_plan" in wc_task["brief"]
    assert "wechat_workflow_inputs" in wc_task["brief"]
    assert "content_workflow_inputs" in wc_task["brief"]


def test_shipinhao_blueprint_stays_below_16384_utf8_bytes_with_long_chinese_scenario():
    scenario = {
        "actor": "中小微制造与影视后期团队里同时兼顾剪辑质检与排期交付的流程负责人（负责素材分拣、字幕审校与客户终审前核验）",
        "inputs": "实拍原片工程目录、多语种自动转写字幕文件、B站公开创作者流程拆解线索、客户历史返工记录表与每日导出版本快照",
        "process": "先做固定命名目录与规则库隔离再把耗时最长的字幕语义错别字校对、无版权BGM替换与多尺寸封面渲染拆成可逐项签字放行的检查单",
        "outputs": "一页可直接打印贴在工位旁的三阶核对清单、高风险错漏字对照样例与必须人工接管的放行阈值表",
        "human_handoff": "所有涉及客户品牌词读音、授权BGM权属核验、异常返工原因判定及终版发出前确认一律交由人工签字确认，不自动放行",
        "boundaries": "已核阅的简介摘要未见逐条校对耗时对比与单条报错样本明细，不把公开流程经验外推为本人或本工位的实际节省工时数据",
        "outcome": "让团队从频繁返工和盲目追新工具转向可执行、可复查、权属清晰且人工接管点明确的稳健交付节奏",
    }
    bp = build_content_blueprint(
        "shipinhao",
        "实拍工作流怎么从返工17版压到一次过审",
        {
            "platform": "shipinhao",
            "content_form": "knowledge_short_video",
            "scenario_contract": scenario,
            "keywords": ["实拍工作流", "字幕审校"],
            "subtitle_and_pacing_plan": {
                "applicable": True,
                "segments": [
                    {"id": "seg-1", "start": 0.0, "end": 6.0, "subtitle": "先固化目录命名和规则库隔离"},
                    {"id": "seg-2", "start": 6.0, "end": 14.0, "subtitle": "再拆字幕校对与无版权音频核验"},
                ],
            },
        },
        {
            "real_platform_collection_verified": True,
            "evidence_scope": "cross_platform",
            "trend_evidence": {
                "source": "bilibili:scenario",
                "collected_at": "2026-12-02T00:00:00+00:00",
                "samples": [{"title": "实拍工作流怎么从返工17版压到一次过审", "url": "https://www.bilibili.com/video/BV1test"}],
            },
        },
    )
    assert validate_content_blueprint(bp)["passed"] is True
    payload_bytes = len(json.dumps(bp, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    assert payload_bytes < 16384, f"shipinhao blueprint unexpectedly large: {payload_bytes} bytes"
    assert "自查" in bp["cta_plan"]["reader_action"]
    assert "原摘要未披露" not in bp["user_pain"]

    bp_wc = build_content_blueprint(
        "wechat",
        "实拍工作流怎么从返工17版压到一次过审",
        {
            "platform": "wechat",
            "content_form": "long_article",
            "scenario_contract": scenario,
        },
        {
            "real_platform_collection_verified": True,
            "evidence_scope": "cross_platform",
            "trend_evidence": {
                "source": "bilibili:scenario",
                "collected_at": "2026-12-02T00:00:00+00:00",
                "samples": [{"title": "实拍工作流怎么从返工17版压到一次过审", "url": "https://www.bilibili.com/video/BV1test"}],
            },
        },
    )
    assert "评论区" in bp_wc["cta_plan"]["reader_action"]
    assert "已上线" in bp_wc["cta_plan"]["cross_channel_handoff"]
