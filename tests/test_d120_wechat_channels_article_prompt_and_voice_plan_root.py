import hashlib
from pathlib import Path

import pytest

from content_platform.growth_policy import build_wechat_pre_generation_workflow_inputs
from content_platform.intelligence import prepare_generation_strategy_inputs
from content_platform.native_render_parts import _file, _sha


def test_build_wechat_pre_generation_workflow_inputs_does_not_clobber_github_channel():
    # Without pre-existing content_channels or GitHub dual data, leave content_channels unset
    # so overnight_benchmarks.setdefault can populate the real dual-channel flags.
    plain = build_wechat_pre_generation_workflow_inputs("AI排产清单", {})
    assert "content_channels" not in plain
    brief = dict(plain)
    brief.setdefault("content_channels", {"github_selection": True, "hot_content_generation": True})
    assert brief["content_channels"]["github_selection"] is True

    # With existing content_channels, preserve it verbatim.
    existing = build_wechat_pre_generation_workflow_inputs(
        "AI排产清单",
        {"content_channels": {"github_selection": True, "hot_content_generation": True, "active_slot_channel": "hot_content_generation"}},
    )
    assert existing["content_channels"]["github_selection"] is True
    assert existing["content_channels"]["hot_content_generation"] is True

    # With dual GitHub source data present, mark github_selection=True automatically.
    dual = build_wechat_pre_generation_workflow_inputs(
        "AI排产清单",
        {
            "selected_project": {"repo": "org/ai-tool"},
            "source_data": {
                "github_ai_projects": [{"repo": "org/ai-tool"}],
                "github_non_ai_projects": [{"repo": "org/ops-tool"}],
            },
        },
    )
    assert dual["content_channels"]["github_selection"] is True
    assert dual["content_channels"]["hot_content_generation"] is True


def test_prepare_generation_strategy_inputs_separates_article_vs_video_prompt_bundle():
    art = prepare_generation_strategy_inputs(
        "AI排产冲突怎么按工序优先级错开",
        {"platform": "juejin", "platforms": ["juejin"], "content_form": "article"},
    )
    bundle_art = art["prompt_bundle"]
    prompts_art = bundle_art["prompts"]
    assert "20-60秒" not in prompts_art["topic"]
    assert "20-60秒" not in prompts_art["copy"]
    assert "完播" not in prompts_art["copy"]
    assert "阅读" in prompts_art["copy"] and "收藏" in prompts_art["copy"]

    vid = prepare_generation_strategy_inputs(
        "模具换模时间怎么拆成3步核对",
        {"platform": "shipinhao", "platforms": ["shipinhao"], "content_form": "short_video"},
    )
    prompts_vid = vid["prompt_bundle"]["prompts"]
    assert "20-60秒" in prompts_vid["video"]
    assert "完播" in prompts_vid["copy"]


def test_native_render_voice_plan_preflight_root_validation_and_fail_closed(tmp_path: Path):
    base = tmp_path / "data"
    job_id = "job_sph_123"
    artifacts_root = (base / "artifacts" / job_id)
    artifacts_root.mkdir(parents=True)
    artifacts_root = artifacts_root.resolve(strict=True)
    preflight_candidate = base / "jobs" / job_id / "video-preflight"
    preflight_candidate.mkdir(parents=True)
    preflight_root = preflight_candidate.resolve(strict=True)

    plan_file = preflight_candidate / "pet-voice-plan-abcdef0123456789.json"
    plan_file.write_text('{"version":"pet_voice_plan_v1","voice_plan":[]}', encoding="utf-8")
    expected_sha = hashlib.sha256(plan_file.read_bytes()).hexdigest()

    # Outside artifacts_root raises, then resolves inside preflight_root for the SAME job_id.
    with pytest.raises(ValueError, match="native_render_part_missing_or_outside_job"):
        _file(plan_file, artifacts_root)
    checked = _file(plan_file, preflight_root)
    assert _sha(checked) == expected_sha

    # A file belonging to another job_id must STILL fail closed.
    other_preflight = base / "jobs" / "other_job_999" / "video-preflight"
    other_preflight.mkdir(parents=True)
    other_plan = other_preflight / "pet-voice-plan-0000000000000000.json"
    other_plan.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="native_render_part_missing_or_outside_job"):
        _file(other_plan, preflight_root)

    # Symlinked plan must fail closed.
    sym_plan = preflight_candidate / "sym-plan.json"
    sym_plan.symlink_to(plan_file)
    with pytest.raises(ValueError, match="native_render_part_symlink_or_relative_path"):
        _file(sym_plan, preflight_root)
