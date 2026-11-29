"""Regression tests for d102: WeChat/multi-lane account_lane binding, VLM fallback schema validation,
image escalation fallback preservation, and Xiaohongshu title/factual-boundary prompt guidance."""

from __future__ import annotations

import json
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from content_platform import asset_semantic_review as asr
from content_platform.generator import DraftGenerator
from content_platform.media import MediaBridge
from content_platform.pipeline import Pipeline
from content_platform.store import Store
from content_platform.video_asset_semantics import digest as semantic_digest, validate_requirement


def test_d102_pipeline_create_binds_account_lane_for_wechat_and_douyin_ai_without_selector_account(tmp_path: Path):
    store = Store(tmp_path / "state.db")
    store.init()
    pipeline = Pipeline(
        store,
        {
            "data_dir": str(tmp_path),
            "generator": {"allow_fallback": True, "api_key_env": "__TEST_MISSING_KEY__"},
            "publishers": {
                "default": {"type": "file"},
                "platforms": {
                    "wechat": {"type": "wechat-draft", "adapter_command": "/tmp/relay.py"},
                    "douyin_ai": {"type": "manual-handoff"},
                    "twitter": {"type": "manual-handoff"},
                },
            },
            "notifications": {"log_path": str(tmp_path / "notifications.jsonl")},
        },
    )

    for platform, expected_lane in (
        ("wechat", "real_world_ai_implementation_v1"),
        ("douyin_ai", "real_world_ai_implementation_v1"),
    ):
        job = pipeline.create("AI 知识库落地拆解", [platform], {"lane": "real_world_ai_implementation"})
        assert job["brief"]["account_id"] == "main"
        assert job["brief"]["account_lane"] == expected_lane
        assert job["brief"]["lane"] == "real_world_ai_implementation"
        assert job["brief"]["account_context"]["publisher_account"] == "main"
        assert job["brief"]["account_context"]["account_lane"] == expected_lane


def test_d102_semantic_review_fallback_omitting_requirement_match_retries_primary(tmp_path: Path, monkeypatch):
    img = tmp_path / "beat.png"
    Image.new("RGB", (64, 64), (40, 80, 120)).save(img, format="PNG")
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "generator": {
                    "hermes_command": "/usr/bin/true",
                    "hermes_provider": "openai-codex",
                    "hermes_model": "gpt-6.2-sol",
                    "vision_provider": "openai-codex",
                    "vision_model": "gpt-6.2-sol",
                    "vision_fallback_provider": "media-vision-fallback",
                    "vision_fallback_model": "@cf/mistralai/mistral-small-3.1-24b-instruct",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CONTENT_PLATFORM_CONFIG", str(cfg_path))
    monkeypatch.setattr(asr, "_PRIMARY_DOWN_UNTIL", {"gpt-6.2-sol": 9e12})

    calls = []

    def fake_invoke(cmd, *, input, capture_output, text, timeout, check, env):
        model = cmd[cmd.index("--model") + 1]
        calls.append((model, timeout, input))
        if model == "@cf/mistralai/mistral-small-3.1-24b-instruct":
            payload = {
                "score": 0.95,
                "reason": "Person checking off financial form.",
                "observed_subject": "person with pen and form",
                "topic_relation": "financial reconciliation",
                "image_observed": True,
            }
            sid = "sess_fallback_01"
        else:
            payload = {
                "score": 0.88,
                "reason": "Office reconciliation check clearly visible.",
                "observed_subject": "person checking financial form",
                "topic_relation": "reconciliation step",
                "image_observed": True,
                "requirement_match": True,
            }
            sid = "sess_primary_01"
        stdout = "\n".join(
            [
                json.dumps({"type": "system", "subtype": "init", "model": model, "session_id": sid}),
                json.dumps({"type": "result", "exit_code": 0, "text": json.dumps(payload)}),
            ]
        )
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    intent = {
        "beat_id": "s01",
        "claim": "手握笔对着财务表单核对账单",
        "semantic_subject": "手握笔对着财务表单核对账单",
        "asset_role": "illustration",
        "content_match_reason": "illustrate this exact reviewed beat without claiming operational success",
        "visual_mode": "before_after_split",
        "template_id": "tpl_reconcile",
        "group_motion": "push_in",
    }
    req = validate_requirement({"intent": intent, "sha256": semantic_digest(intent)})
    with patch.object(asr, "session_database", return_value=tmp_path / "state.db"), patch.object(
        asr, "verify_session", return_value={"session_id": "sess_primary_01"}
    ):
        audit = asr.review_asset(
            img,
            "财务对账",
            "s01",
            invoke=fake_invoke,
            check_native=lambda route: "native",
            semantic_requirement=req,
        )

    assert audit["status"] == "evaluated", audit
    assert audit["score"] == 0.88
    assert audit["requirement_match"] is True
    assert audit["route"]["model"] == "gpt-6.2-sol"
    assert len(calls) == 2
    assert calls[0][0] == "@cf/mistralai/mistral-small-3.1-24b-instruct"
    assert calls[1][0] == "gpt-6.2-sol"
    assert calls[0][1] == 120
    assert "requirement_match (boolean)" in calls[0][2]


def test_d102_media_image_escalation_keeps_cloudflare_backup_after_codex_failure(tmp_path: Path):
    bridge = MediaBridge({}, tmp_path)
    chains_seen = []

    class Provider:
        def run(self, prompt, output, extra_args=None, env=None):
            chains_seen.append((env or {}).get("IMAGE_PROVIDER_CHAIN", ""))
            if len(chains_seen) <= 2:
                raise RuntimeError("transient provider failure")
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Image.frombytes(
                "L",
                (64, 64),
                bytes(random.Random(len(chains_seen)).randrange(256) for _ in range(64 * 64)),
            ).save(output)
            return {"ok": True, "provider": "cloudflare", "path": str(output), "origin": "ai_generated"}

    job = {"id": "a" * 16, "title": "宠物观察", "body": "正文", "platforms": ["douyin_pet"], "brief": {}, "draft_meta": {}}
    with patch.object(bridge.registry, "choose_provider", return_value=Provider()), patch.object(
        MediaBridge, "_image_prompts", return_value=[{"role": "cover", "section": "cover", "prompt": "Dog in living room"}]
    ), patch.object(MediaBridge, "_required_image_count", return_value=1), patch.object(
        MediaBridge, "_semantic_review", return_value={"status": "evaluated", "score": 0.9, "image_observed": True}
    ), patch.object(MediaBridge, "_compose_wechat_cover", return_value={}), patch.object(
        MediaBridge, "_bound_section_image_map", return_value=[]
    ), patch.object(MediaBridge, "_persist_asset_provenance", return_value=None):
        result = bridge._generate_image(
            job, tmp_path / "out", {"provider": "auto", "provider_chain": "stock,cloudflare,openai-codex"}
        )

    assert len(result["images"]) == 1
    assert chains_seen == [
        "stock,cloudflare,openai-codex",
        "cloudflare,openai-codex",
        "openai-codex,cloudflare",
    ], chains_seen


def test_d102_xiaohongshu_prompt_requires_checklist_title_and_explicit_proposed_boundary():
    guidance, _ = DraftGenerator._generation_requirements(
        {"strategy": {"content_form": "manual_carousel", "primary_platforms": ["xiaohongshu"]}}
    )
    assert "never a bare topic label or a bare question without a concrete result" in guidance
    assert "假设情境/拟议方案（待现场验证）" in guidance
