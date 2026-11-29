"""Regression tests for d96: video final_quality_evidence deadlock, douyin_ai cinema route, Twitter depth format, WeChat non-AI GitHub repos, Chinese CTA localization, and Zhihu promo-ad filtering."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch


def test_d96_video_quality_evidence_defers_to_native_mandatory_quality(tmp_path: Path):
    from content_platform.media import MediaBridge

    bridge = MediaBridge({"video": {"enabled": True, "script": str(tmp_path / "dummy.py")}}, tmp_path)
    out = tmp_path / "artifacts" / "v1"
    out.mkdir(parents=True)
    final_mp4 = out / "final.mp4"
    final_mp4.write_bytes(b"real-mp4-bytes")

    class _FakeProvider:
        def run(self, script_body, title, env=None):
            (out / "video_toolchain_runner_manifest.json").write_text(
                json.dumps({"ok": True, "status": "rendered", "output": str(final_mp4)}), encoding="utf-8"
            )
            (out / "packet.json").write_text(json.dumps({"description": title}), encoding="utf-8")

    with patch.object(MediaBridge, "compile_video_script", return_value={"script": "第一段完整口播内容测试。", "segments": ["第一段完整口播内容测试。"]}), \
         patch.object(MediaBridge, "_choose_video_provider", return_value=_FakeProvider()), \
         patch.object(MediaBridge, "_prepare_video_visual_assets", return_value={}), \
         patch.object(MediaBridge, "_verified_video_audio", return_value={"verified": True}), \
         patch.object(MediaBridge, "_verified_video_semantics", return_value={"verified": True}):
        # Standalone caller with quality_evidence_required=True and no native deferral still raises.
        job_strict = {"id": "v1", "topic": "t", "title": "t", "body": "第一段完整口播内容测试。", "platforms": ["douyin_pet"], "quality_evidence_required": True}
        try:
            bridge._generate_video(job_strict, out)
            raised = False
        except RuntimeError as exc:
            raised = "final_quality_evidence.json" in str(exc)
        assert raised is True

        # Pipeline run with native_mandatory_quality deferral hands off cleanly to run_native_mandatory_quality.
        job_deferred = {**job_strict, "final_quality_evidence_stage": "native_mandatory_quality"}
        art = bridge._generate_video(job_deferred, out)
        assert art["kind"] == "video"
        assert Path(art["path"]) == final_mp4


def test_d96_douyin_ai_with_bound_semantic_requirements_skips_legacy_cinema_script(tmp_path: Path):
    from content_platform.media import MediaBridge

    out = tmp_path / "artifacts" / "dai1"
    out.mkdir(parents=True)
    final_mp4 = out / "final.mp4"
    final_mp4.write_bytes(b"real-mp4-bytes")
    bridge = MediaBridge({"video": {"enabled": True, "script": str(tmp_path / "runner.py")}}, tmp_path)

    class _FakeProvider:
        def run(self, script_body, title, env=None):
            (out / "video_toolchain_runner_manifest.json").write_text(
                json.dumps({"ok": True, "status": "rendered", "output": str(final_mp4)}), encoding="utf-8"
            )
            (out / "packet.json").write_text(json.dumps({"description": title}), encoding="utf-8")

    job = {
        "id": "dai1",
        "topic": "AI对账",
        "title": "AI对账",
        "body": "正文内容",
        "platforms": ["douyin_ai"],
        "visual_route": {"auto": True, "route_order": ["cinema-video"]},
        "draft_meta": {"video_toolchain_plan": {"video_asset_requirements": [{"beat_id": "s01"}]}},
    }
    with patch.object(MediaBridge, "compile_video_script", return_value={"script": "第一段完整口播内容测试。", "segments": ["第一段完整口播内容测试。"]}), \
         patch.object(MediaBridge, "_choose_video_provider", return_value=_FakeProvider()), \
         patch.object(MediaBridge, "_prepare_video_visual_assets", return_value={}), \
         patch.object(MediaBridge, "_verified_video_audio", return_value={"verified": True}), \
         patch.object(MediaBridge, "_verified_video_semantics", return_value={"verified": True}):
        art = bridge._generate_video(job, out)
    assert art["kind"] == "video"
    assert "auto_route" not in art


def test_d96_github_trend_source_includes_both_ai_and_general_non_ai_repos():
    from content_platform.trends import DirectTrendSource

    def fake_request(url):
        if "stars%3A%3E50" in url or "stars:>50" in url:
            return {"items": [
                {"full_name": "acme/ai-ops", "description": "AI workflow", "html_url": "https://github.com/acme/ai-ops", "stargazers_count": 100},
                {"full_name": "acme/fast-sqlite-viewer", "description": "Lightweight desktop SQLite inspector", "html_url": "https://github.com/acme/fast-sqlite-viewer", "stargazers_count": 320},
            ]}
        return {"items": [
            {"full_name": "acme/ai-ops", "description": "AI workflow", "html_url": "https://github.com/acme/ai-ops", "stargazers_count": 100},
        ]}

    with patch.object(DirectTrendSource, "_request_json", side_effect=fake_request):
        items = DirectTrendSource("github", {"limit": 10}).collect()

    urls = [item["url"] for item in items]
    assert "https://github.com/acme/ai-ops" in urls
    assert "https://github.com/acme/fast-sqlite-viewer" in urls
    assert len(urls) == len(set(urls))


def test_d96_chinese_cta_never_leaks_english_save_this():
    from content_platform.intelligence import analyze_reference_posts
    from content_platform.humanize import naturalize_copy

    zh_style = analyze_reference_posts([{"title": "企业知识库防乱答", "body": "先定制度边界，再做拒答回退。"}])
    assert zh_style["cta"] != "Save this"
    assert not zh_style["cta"].isascii()

    en_style = analyze_reference_posts([{"title": "Workflow check", "body": "Verify step 1 and step 2."}])
    assert en_style["cta"] == "Save this"

    res = naturalize_copy(
        "企业知识库防乱答要先定边界，不要让模型编造未说明的报销条款。你平时怎么查证？",
        {"style": {"opening_patterns": [], "cta": "Save this"}, "strategy": {"content_form": "article"}},
    )
    assert "Save this" not in res["body"]


def test_d96_mediacrawler_filters_course_promo_ads_and_deduplicates_templates(monkeypatch):
    from content_platform import mediacrawler_collector as mc

    monkeypatch.setattr("content_platform.real_world_ai_policy.classify_discovery_text", lambda *a: {"accepted": True})
    base = {
        "user_nickname": "u1",
        "comment_count": 10,
        "created_time": 1793585071,
        "content_type": "article",
        "raw_response_path": "/x.json",
        "raw_response_hash": "h",
    }
    rows = [
        {**base, "content_id": "ad1", "content_url": "https://zhuanlan.zhihu.com/p/ad1", "title": "AI Agent 课程推荐", "content_text": "免费领取全套资料，点击下方卡片报名训练营。" + "实操案例" * 100, "voteup_count": 2900},
        {**base, "content_id": "dup1", "content_url": "https://zhuanlan.zhihu.com/p/dup1", "title": "知识库复盘1", "content_text": "我们在财务报销知识库里遇到多版本冲突，最终靠元数据版本号、生效日期和拒答分支解决了误答问题，完整记录一下排查过程与验证步骤。" + "细节" * 150, "voteup_count": 500},
        {**base, "content_id": "dup2", "content_url": "https://zhuanlan.zhihu.com/p/dup2", "title": "知识库复盘2", "content_text": "我们在财务报销知识库里遇到多版本冲突，最终靠元数据版本号、生效日期和拒答分支解决了误答问题，完整记录一下排查过程与验证步骤。" + "细节" * 150, "voteup_count": 400},
        {**base, "content_id": "real2", "content_url": "https://zhuanlan.zhihu.com/p/real2", "title": "客服工单分流实操", "content_text": "客服团队接入自动分流后，我们把退换货、开发票和异常申诉拆成三条路由，每个出口都保留人工接管条件并记录核对字段。" + "验证" * 150, "voteup_count": 300},
    ]
    samples = mc.zhihu_samples(rows, limit=3)
    ids = [s["content_id"] for s in samples]
    assert "ad1" not in ids
    assert ids == ["dup1", "real2"]


def test_d96_zhihu_formatter_appends_visible_source_footnote():
    from content_platform.formatters import format_for_platform

    job = {
        "id": "z1",
        "title": "企业知识库防乱答",
        "body": "## 核心步骤\n\n先做资料外拒答配置。",
        "topic": "知识库",
        "profile": "default",
        "brief": {"sources": ["https://juejin.cn/post/12345", "https://juejin.cn/post/12345"]},
        "draft_meta": {},
        "artifacts": [],
    }
    zhihu = format_for_platform(job, "zhihu")
    assert "### 参考来源" in zhihu["markdown"]
    assert zhihu["markdown"].count("https://juejin.cn/post/12345") == 1


def test_d96_twitter_4_line_caption_clears_content_depth_gate():
    from content_platform.content_depth import build_content_depth_plan, validate_content_depth_plan

    caption = "\n".join([
        "A sales call is not a green light for onboarding.",
        "1) Draft intake from the transcript and cite each field.",
        "2) Flag missing scope or pricing for lead sign-off.",
        "Which check do you run first: scope or timing? #AIWorkflows",
    ])
    assert len(caption) <= 275
    plan = build_content_depth_plan("Sales intake", caption, evidence=["https://example.com/1"], platform="twitter")
    res = validate_content_depth_plan(plan)
    assert res["passed"] is True, res


def test_d96_visual_recipe_rotates_unused_variant_on_recent_duplicate(tmp_path: Path, monkeypatch):
    from content_platform.video_recipe import build_visual_recipe, load_effect_module_registry, validate_visual_recipe
    from scripts import video_toolchain_runner as runner

    reg_path = tmp_path / "visual_recipe_fingerprints.json"
    monkeypatch.setenv("VISUAL_RECIPE_FINGERPRINT_REGISTRY", str(reg_path))
    monkeypatch.delenv("VIDEO_TOOLCHAIN_DRY_RUN", raising=False)
    registry = load_effect_module_registry()
    plan = {
        "platforms": ["kuaishou"],
        "selected_pipeline": "cinema_multishot_video",
        "content_form": "cinema_multishot_video",
        "template_family": "chaptered_explainer",
        "work_id": "video-kuaishou-test",
    }
    initial = build_visual_recipe(plan, script_body="第一幕\n第二幕\n第三幕", title="AI实测", registry=registry)
    reg_path.write_text(
        json.dumps(
            {
                "trusted": True,
                "coverage_days": 7,
                "recipes": [
                    {
                        "used_at": "2099-01-01T00:00:00+00:00",
                        "core_fingerprint": initial["core_fingerprint"],
                        "fingerprint": initial["fingerprint"],
                        "template_family": initial["template_family"],
                        "modules": initial["modules"],
                        "style_variants": initial["style_variants"],
                        "platforms": ["kuaishou"],
                        "terminal_status": "handoff_ready",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    gate = validate_visual_recipe(initial, registry)
    reuse = runner._recipe_reuse_gate(initial, plan)
    assert reuse["passed"] is False
    assert reuse["failures"] == ["recent_visual_recipe_duplicate"]

    rotated, rotated_gate, rotated_reuse = runner._rotate_visual_recipe_on_duplicate(
        plan,
        visual_recipe=initial,
        recipe_gate=gate,
        recipe_reuse_gate=reuse,
        script_body="第一幕\n第二幕\n第三幕",
        title="AI实测",
        cinema_scenes=[],
        shotcraft_plan={},
        visual_assets={},
        registry=registry,
    )
    assert rotated_gate["passed"] is True
    assert rotated_reuse["passed"] is True
    assert rotated["core_fingerprint"] != initial["core_fingerprint"]
    assert rotated["variant_rotation_step"] == 1

    # Explicit caller style overrides are NOT silently overridden.
    locked_plan = {**plan, "text_layout": initial["style_variants"]["text_layout"]}
    kept, _, kept_reuse = runner._rotate_visual_recipe_on_duplicate(
        locked_plan,
        visual_recipe=initial,
        recipe_gate=gate,
        recipe_reuse_gate=reuse,
        script_body="第一幕\n第二幕\n第三幕",
        title="AI实测",
        cinema_scenes=[],
        shotcraft_plan={},
        visual_assets={},
        registry=registry,
    )
    assert kept_reuse["passed"] is False
    assert kept["core_fingerprint"] == initial["core_fingerprint"]


def test_d96_kuaishou_schedule_time_keeps_1830_overnight_and_advances_late_manual_runs():
    from datetime import datetime, timezone
    from content_platform.kuaishou_schedule import schedule_time

    # Overnight window (00:30 CST) keeps default 18:30 CST.
    assert schedule_time(datetime(2026, 11, 28, 16, 30, tzinfo=timezone.utc)) == "2026-11-29 18:30"
    # Afternoon run with >=2h15m lead (16:00 CST) keeps 18:30 CST.
    assert schedule_time(datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)) == "2026-11-29 18:30"
    # Late manual run at 17:45 CST advances to next >=2h15m 30-min slot (20:00 CST).
    assert schedule_time(datetime(2026, 11, 29, 9, 45, tzinfo=timezone.utc)) == "2026-11-29 20:00"
    # Past 18:30 CST (18:35 CST -> earliest 20:50 -> 21:00 CST).
    assert schedule_time(datetime(2026, 11, 29, 10, 35, tzinfo=timezone.utc)) == "2026-11-29 21:00"


def test_d96_bilibili_semantic_beat_escalates_stock_chain_and_avoids_screen_ban(tmp_path: Path):
    from PIL import Image
    from content_platform.media import MediaBridge
    from content_platform.video_asset_semantics import build_requirements

    bridge = MediaBridge(
        {
            "image": {"enabled": True, "provider": "auto", "script": str(tmp_path / "img.py")},
            "video": {"enabled": True, "image_provider_chain": "stock,cloudflare,openai-codex"},
        },
        tmp_path,
    )
    reqs = build_requirements(
        "\n".join(
            ["第1步敲键盘核对采样频率，再用只读权限拉取历史遥测。"]
            + [f"第{i}步核对工业传感器数据与现场记录。" for i in range(2, 9)]
        ),
        [
            {"beat_id": f"s0{i}", "visual_mode": "prompt_typewriter", "template_id": "prompt_typewriter_v1", "group_motion": ["callout_draw"]}
            for i in range(1, 9)
        ],
    )[:1]
    calls = []

    class _FakeImgProvider:
        def run(self, prompt, output, extra_args=None, **kwargs):
            chain = (kwargs.get("env") or {}).get("IMAGE_PROVIDER_CHAIN", "")
            calls.append((chain, prompt))
            idx = len(calls)
            img = Image.new("RGB", (64, 64), (20, 20, 20))
            for y in range(64):
                for x in range(64):
                    if ((x // (4 * idx)) + (y // 8)) % 2 == 0:
                        img.putpixel((x, y), (220, 180, 140))
            img.save(output)
            first_provider = (chain.split(",")[0] if chain else "stock").strip()
            return {"provider": first_provider, "source_url": f"https://example.com/{idx}"}

    reviews = iter([
        {"status": "evaluated", "score": 0.0, "requirement_match": False, "image_observed": True, "observed_subject": "耳饰", "reason": "未见键盘或操作界面"},
        {"status": "evaluated", "score": 0.42, "requirement_match": False, "image_observed": True, "observed_subject": "电脑", "reason": "画面未显示采样频率核对操作界面"},
        {"status": "evaluated", "score": 0.88, "requirement_match": True, "image_observed": True, "observed_subject": "键盘与遥测曲线界面", "reason": "清晰匹配"},
    ])
    out = tmp_path / "vsa"
    out.mkdir()
    job = {"id": "bili1", "topic": "ThingsBoard 遥测", "title": "ThingsBoard 遥测", "body": "正文", "platforms": ["bilibili"]}
    with patch.object(bridge.registry, "choose_provider", return_value=_FakeImgProvider()), \
         patch.object(bridge, "_semantic_review", side_effect=lambda *a, **k: next(reviews)), \
         patch("content_platform.video_asset_semantics.admit_review", return_value="asset-requirement:ok"):
        bridge._generate_image(job, out, bridge._video_image_cfg(), semantic_requirements=reqs)

    chains = [c[0] for c in calls]
    assert chains == ["stock,cloudflare,openai-codex", "cloudflare,openai-codex", "openai-codex"]
    for _, prompt in calls[1:]:
        assert "Remove ALL computer monitors" not in prompt
        assert "STRICTLY NO computer/phone/tablet screens" not in prompt


def test_d96b_wechat_publisher_uses_relay_only_when_decision_and_review_env_bound(tmp_path: Path, monkeypatch):
    from content_platform.publishers import HermesWechatAdapter, ManualHandoffPublisher, _build_publisher_adapter

    cfg = {
        "publishers": {
            "platforms": {
                "wechat": {
                    "type": "wechat-draft",
                    "adapter_command": str(tmp_path / "relay.py"),
                    "env_file": str(tmp_path / "wechat.env"),
                }
            }
        }
    }
    monkeypatch.delenv("HERMES_WECHAT_DECISION_JOB_ID", raising=False)
    monkeypatch.delenv("HERMES_WECHAT_REVIEW_VERSION", raising=False)
    assert isinstance(_build_publisher_adapter("wechat", cfg, tmp_path), ManualHandoffPublisher)

    monkeypatch.setenv("HERMES_WECHAT_DECISION_JOB_ID", "0" * 32)
    monkeypatch.setenv("HERMES_WECHAT_REVIEW_VERSION", "a" * 64)
    assert isinstance(_build_publisher_adapter("wechat", cfg, tmp_path), HermesWechatAdapter)


def test_d96d_generator_normalize_uses_module_re_without_unbound_local():
    from content_platform.generator import DraftGenerator

    gen = DraftGenerator({})
    context = {
        "language": "zh",
        "trend_stage": "rising",
        "trend_angle": "实操",
        "reference_titles": [],
        "style": {"opening_patterns": [], "cta": "Save this"},
        "source_summary": {},
        "source_catalog": [],
        "niche_report": {},
        "viral_score": {},
        "strategy": {"content_form": "article", "asset_plan": [], "primary_platforms": ["zhihu"]},
        "image_prompt": "",
        "video_prompt": "",
        "hashtags": [],
        "prompt_bundle": {},
        "prompt_bundle_gate": {"passed": True, "errors": [], "warnings": []},
    }
    res = gen._normalize(
        {"title": "企业知识库防乱答", "body": "## 核心边界\n\n未收录制度直接拒答，不编造口径。你平时怎么核查？"},
        context,
        "hermes-cli",
        topic="企业知识库",
        brief={"platforms": ["zhihu"]},
    )
    assert "Save this" not in res["body"]
    assert res["draft_meta"]["cta"] == ""


def test_d97_video_sample_collector_observes_in_parallel_preserving_order_and_limit(tmp_path: Path):
    import threading
    import time
    from content_platform import video_sample_collector as videos

    active = 0
    peak = 0
    lock = threading.Lock()
    seen_calls = []

    def observe(candidate, out_dir):
        nonlocal active, peak
        with lock:
            seen_calls.append(candidate["id"])
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        if candidate["id"] == "v2":
            raise ValueError("download_failed")
        return {"content_id": candidate["id"]}

    rows = videos.collect_samples(
        [{"id": "v1"}, {"id": "v2"}, {"id": "v3"}, {"id": "v4"}, {"id": "v5"}],
        tmp_path,
        limit=3,
        observe=observe,
        max_workers=3,
    )
    assert [r["content_id"] for r in rows] == ["v1", "v3", "v4"]
    assert peak >= 2
    assert "v5" not in seen_calls
    assert "download_failed" in (tmp_path / "skipped-v2.txt").read_text(encoding="utf-8")


def test_d97b_transcribe_serializes_whisper_cpu_via_asr_lock(tmp_path: Path):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from content_platform import video_sample_collector as videos

    active_asr = 0
    peak_asr = 0
    guard = threading.Lock()

    def fake_run(cmd, **kwargs):
        nonlocal active_asr, peak_asr
        if cmd and cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"RIFFfakewav")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        with guard:
            active_asr += 1
            peak_asr = max(peak_asr, active_asr)
        time.sleep(0.05)
        with guard:
            active_asr -= 1
        return SimpleNamespace(returncode=0, stdout='{"language":"zh","segments":[{"start":0,"end":1,"text":"测试"}]}', stderr="")

    def worker(idx: int):
        w = tmp_path / f"w{idx}"
        w.mkdir()
        clip = w / "clip.mp4"
        clip.write_bytes(b"mp4")
        return videos._transcribe("bilibili", clip, w, fake_run)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(worker, [1, 2, 3]))
    assert len(results) == 3
    assert peak_asr == 1
