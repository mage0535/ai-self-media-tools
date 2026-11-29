from __future__ import annotations

import random
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from content_platform.media import MediaBridge


def test_d101_non_article_video_lanes_escalate_past_stock_and_cloudflare_on_semantic_retry(tmp_path):
    """d101: douyin_ai/bilibili/shipinhao/youtube/tiktok must not loop on Pexels 5x when chain is empty."""
    for platform in ("douyin_ai", "bilibili", "shipinhao"):
        bridge = MediaBridge({}, tmp_path / platform)
        job = {"id": f"j-{platform}", "title": "AI 工作流稳定性拆解", "body": "正文", "platforms": [platform]}
        seen_chains: list[str] = []
        seen_excludes: list[str] = []
        providers = iter(["pexels", "cloudflare", "openai-codex"])
        scores = iter([0.32, 0.58, 0.86])

        class Provider:
            def run(self, prompt, output, extra_args=None, env=None):
                seen_chains.append((env or {}).get("IMAGE_PROVIDER_CHAIN", ""))
                seen_excludes.append((env or {}).get("STOCK_EXCLUDE_URLS", ""))
                Path(output).parent.mkdir(parents=True, exist_ok=True)
                Image.frombytes(
                    "L",
                    (64, 64),
                    bytes(random.Random(len(seen_chains)).randrange(256) for _ in range(64 * 64)),
                ).save(output)
                prov = next(providers)
                return {
                    "provider": prov,
                    "source_url": f"https://www.pexels.com/photo/{len(seen_chains)}/" if prov == "pexels" else "",
                }

        with patch.object(bridge.registry, "choose_provider", return_value=Provider()), \
                patch.object(MediaBridge, "_image_prompts", return_value=[{"role": "cover", "prompt": "cover"}]), \
                patch.object(MediaBridge, "_required_image_count", return_value=1), \
                patch.object(MediaBridge, "_semantic_review", side_effect=lambda *a: {"score": next(scores)}), \
                patch.object(MediaBridge, "_compose_wechat_cover", return_value={}), \
                patch.object(MediaBridge, "_bound_section_image_map", return_value=[]), \
                patch.object(MediaBridge, "_persist_asset_provenance", return_value=None):
            result = bridge._generate_image(job, tmp_path / platform / "out", {"provider": "auto"})

        assert seen_chains == [
            "stock,cloudflare,openai-codex",
            "cloudflare,openai-codex",
            "openai-codex",
        ], f"{platform} failed to escalate: {seen_chains}"
        assert seen_excludes[0] == ""
        assert "https://www.pexels.com/photo/1/" in seen_excludes[1]
        assert result["images"][0]["semantic_review"]["score"] == 0.86


def test_d101_twitter_short_post_uses_source_depth_gate_instead_of_long_article_caption_depth():
    """d101: Twitter short_post (<=275 chars) checks source draft depth instead of long-article depth on the caption."""
    from content_platform.pipeline import Pipeline

    class _DummyGate:
        def evaluate(self, *args, **kwargs):
            return {"level": "pass", "findings": [], "hits": []}

    class _DummyStore:
        def content_candidates(self, **kwargs):
            return []

    class _DummyRunner:
        def __init__(self):
            self.blocked = None
            self.succeeded_payload = None

        def block(self, step, code, message, payload, **kwargs):
            self.blocked = (step, code, message, payload)
            raise RuntimeError(message)

        def succeeded(self, step, payload, **kwargs):
            self.succeeded_payload = (step, payload)

    pipe = Pipeline.__new__(Pipeline)
    pipe.compliance = _DummyGate()
    pipe.risk = _DummyGate()
    pipe.store = _DummyStore()
    pipe.content_hygiene_cfg = {"candidate_limit": 50}
    runner = _DummyRunner()

    caption = (
        "A floated date is not a commitment. Test AI agents on a real transcript + blank form: "
        "cite every filled field and flag missing owners. What breaks first in your workflow? #AIWorkflow #AIAgents"
    )
    job = {
        "id": "tw-short-1",
        "topic": "AI workflow audit",
        "platforms": ["twitter"],
        "brief": {
            "content_blueprint": {"content_form": "short_post"},
            "run_contract": {
                "version": "run_contract_v1",
                "platform": "twitter",
                "rulebook": {"path": "config/channel_content_rulebook.json"},
                "channel_rules": {
                    "primary_types": ["short_post", "image_text_post"],
                    "quality_gates": ["concise_hook_under_280", "hashtag_1_to_2"],
                },
            },
        },
    }
    draft = {
        "title": "AI workflow audit",
        "body": "Long verified draft body.",
        "draft_meta": {
            "content_form": "short_post",
            "content_depth_plan": {
                "version": "content_depth_plan_v1",
                "passed": True,
                "knowledge_points": ["a", "b", "c"],
                "action_steps": ["1", "2", "3"],
            },
        },
    }
    target_payload = {
        "caption": caption,
        "caption_sha256": "a" * 64,
        "target_copy_ref": {"path": "/tmp/cap.json", "sha256": "b" * 64},
        "cta": "What breaks first in your workflow?",
        "hashtags": ["#AIWorkflow", "#AIAgents"],
    }

    with patch("content_platform.target_adaptation.read_target_adaptation", return_value=target_payload), \
            patch("content_platform.pipeline.validate_claims", return_value={"passed": True, "failures": [], "findings": []}), \
            patch("content_platform.pipeline.validate_content_depth_plan", return_value={"passed": True, "failures": []}), \
            patch("content_platform.pipeline.audit_topic", return_value={"status": "pass"}):
        pipe._validate_target_publication_copy(
            "tw-short-1", job, job["brief"], draft, {"claims": []}, runner
        )

    assert runner.blocked is None
    assert runner.succeeded_payload is not None
    _, gate = runner.succeeded_payload
    assert gate["passed"] is True
    assert gate["content_depth_gate"]["status"] == "not_applicable_to_short_caption"
    assert gate["content_depth_gate"]["rendered_publication_depth_review_required"] is True

    # Source depth gate MUST still fail-closed when the source draft fails depth!
    runner_fail = _DummyRunner()
    with patch("content_platform.target_adaptation.read_target_adaptation", return_value=target_payload), \
            patch("content_platform.pipeline.validate_claims", return_value={"passed": True, "failures": [], "findings": []}), \
            patch("content_platform.pipeline.validate_content_depth_plan", return_value={"passed": False, "failures": ["knowledge_points_insufficient"]}), \
            patch("content_platform.pipeline.audit_topic", return_value={"status": "pass"}):
        try:
            pipe._validate_target_publication_copy(
                "tw-short-1", job, job["brief"], draft, {"claims": []}, runner_fail
            )
            assert False, "expected source depth failure to block"
        except RuntimeError:
            pass
    assert runner_fail.blocked is not None
    assert "target_content_depth" in runner_fail.blocked[3]["failures"]
