"""Tests for d98 end-to-end daily batch speedups & OVERNIGHT_RUN_DATE weekday alignment."""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from content_platform import overnight_benchmarks
from content_platform.media import MediaBridge
from content_platform.overnight_batch import MAX_TOPIC_ANALYSES, build_due_tasks


def _write_unique_png(path: Path, seed: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    Image.frombytes("L", (64, 64), bytes(rng.randrange(256) for _ in range(64 * 64))).save(path)


def test_d98_media_generate_image_parallel_speedup_and_order(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_WORKERS", "3")
    bridge = MediaBridge({}, tmp_path)
    job = {"id": "j-par", "title": "RAG实战", "body": "正文", "platforms": ["juejin"]}
    prompts = [
        {"role": "cover", "section": "cover", "prompt": "p0"},
        {"role": "section", "section": "s1", "prompt": "p1"},
        {"role": "section", "section": "s2", "prompt": "p2"},
        {"role": "section", "section": "s3", "prompt": "p3"},
    ]
    active = 0
    max_active = 0
    lock = threading.Lock()

    class SlowProvider:
        def run(self, prompt, output, extra_args=None, env=None):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.08)
                idx = int(prompt[1:])
                _write_unique_png(Path(output), 100 + idx)
                return {"provider": "cloudflare"}
            finally:
                with lock:
                    active -= 1

    with patch.object(bridge.registry, "choose_provider", return_value=SlowProvider()), \
            patch.object(MediaBridge, "_image_prompts", return_value=prompts), \
            patch.object(MediaBridge, "_required_image_count", return_value=4), \
            patch.object(MediaBridge, "_semantic_review", return_value={"score": 0.9, "reason": "ok", "observed_subject": "ok", "topic_relation": "ok", "image_observed": True}), \
            patch.object(MediaBridge, "_compose_wechat_cover", return_value={}), \
            patch.object(MediaBridge, "_bound_section_image_map", return_value=[]), \
            patch.object(MediaBridge, "_persist_asset_provenance", return_value=None):
        t0 = time.monotonic()
        result = bridge._generate_image(job, tmp_path / "out", {"provider": "auto"})
        elapsed = time.monotonic() - t0

    assert max_active >= 2, f"expected concurrent image draws, got max_active={max_active}"
    assert elapsed < 0.28, f"expected parallel speedup over serial 0.32s+, took {elapsed:.2f}s"
    assert [img["section"] for img in result["images"]] == ["cover", "s1", "s2", "s3"]
    assert [Path(img["path"]).name for img in result["images"]] == ["cover.png", "section-01.png", "section-02.png", "section-03.png"]
    for img in result["images"]:
        assert hashlib.sha256(Path(img["path"]).read_bytes()).hexdigest() == img["checksum"]


def test_d98_media_parallel_atomic_duplicate_rejection(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_GEN_WORKERS", "3")
    bridge = MediaBridge({}, tmp_path)
    job = {"id": "j-dup", "title": "测试去重", "body": "正文", "platforms": ["juejin"]}
    prompts = [
        {"role": "cover", "section": "cover", "prompt": "p0"},
        {"role": "section", "section": "s1", "prompt": "p1"},
        {"role": "section", "section": "s2", "prompt": "p2"},
    ]
    call_seq = {}
    lock = threading.Lock()

    class CollidingProvider:
        def run(self, prompt, output, extra_args=None, env=None):
            name = Path(output).name
            with lock:
                n = call_seq.get(name, 0) + 1
                call_seq[name] = n
            # First draw of every image returns the EXACT same pixels; retries return unique pixels
            seed = 999 if n == 1 else (1000 + abs(hash((name, n))) % 50000)
            _write_unique_png(Path(output), seed)
            return {"provider": "cloudflare"}

    with patch.object(bridge.registry, "choose_provider", return_value=CollidingProvider()), \
            patch.object(MediaBridge, "_image_prompts", return_value=prompts), \
            patch.object(MediaBridge, "_required_image_count", return_value=3), \
            patch.object(MediaBridge, "_semantic_review", return_value={"score": 0.88}), \
            patch.object(MediaBridge, "_compose_wechat_cover", return_value={}), \
            patch.object(MediaBridge, "_bound_section_image_map", return_value=[]), \
            patch.object(MediaBridge, "_persist_asset_provenance", return_value=None):
        result = bridge._generate_image(job, tmp_path / "out", {"provider": "auto"})

    checksums = [img["checksum"] for img in result["images"]]
    assert len(set(checksums)) == 3, "parallel image draws must never accept duplicate checksums"


def test_d98_overnight_benchmarks_parallel_collectors(tmp_path, monkeypatch):
    active = 0
    max_active = 0
    lock = threading.Lock()
    calls = []

    def make_collector(name):
        def _collect(items, out):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
                calls.append(name)
            try:
                time.sleep(0.08)
                return [{"title": f"row-{name}"}]
            finally:
                with lock:
                    active -= 1
        return _collect

    monkeypatch.setitem(overnight_benchmarks.COLLECTORS, "juejin", make_collector("juejin"))
    monkeypatch.setitem(overnight_benchmarks.COLLECTORS, "zhihu_mc", make_collector("zhihu_mc"))
    monkeypatch.setitem(overnight_benchmarks.COLLECTORS, "bilibili_ai", make_collector("bilibili_ai"))
    monkeypatch.setitem(overnight_benchmarks.COLLECTORS, "tiktok_ai", make_collector("tiktok_ai"))
    monkeypatch.setitem(overnight_benchmarks.COLLECTORS, "youtube_ai_scenario", make_collector("youtube_ai_scenario"))
    monkeypatch.setattr(
        "content_platform.task_source_inputs._observed_strategy_inputs",
        lambda platform, public: {"viral_breakdown": {"platform": platform}},
    )
    prepared = {
        "tasks": [
            {"platform": "juejin", "state": "ready_for_plan", "brief": {}},
            {"platform": "zhihu", "state": "ready_for_plan", "brief": {}},
            {"platform": "kuaishou", "state": "ready_for_plan", "brief": {"lane": "real_world_ai_implementation"}},
        ]
    }

    overnight_benchmarks.attach_breakdowns(prepared, [], tmp_path)

    assert max_active >= 2, f"expected concurrent benchmark collectors, got max_active={max_active}"
    assert set(calls) == {"juejin", "zhihu_mc", "bilibili_ai", "tiktok_ai", "youtube_ai_scenario"}
    assert len(calls) == 5
    assert prepared["tasks"][0]["brief"]["viral_breakdown"] == {"platform": "juejin"}
    assert prepared["tasks"][1]["brief"]["viral_breakdown"] == {"platform": "zhihu"}
    assert prepared["tasks"][2]["brief"]["viral_breakdown"] == {"platform": "bilibili"}


def test_d98_build_due_tasks_parallel_topic_analysis_preserves_rank_and_cap():
    from content_platform.overnight_topic_analysis import parse_scenario
    from tests.test_overnight_topic_analysis import _scenario

    active = 0
    max_active = 0
    lock = threading.Lock()
    seen = []

    def analyze(platform, candidate, _slot):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
            seen.append((platform, candidate["title"]))
        try:
            time.sleep(0.05)
            # Candidate 0 and 1 are ineligible; candidate 2 and 3 are BOTH eligible -> rank 2 MUST win!
            if candidate["title"].startswith("Promo ad "):
                candidate["ineligible_reason"] = "promo_ad"
                return None
            return parse_scenario(_scenario())
        finally:
            with lock:
                active -= 1

    def rank(platform, _items, _slot):
        return [
            {"title": "Promo ad course 0", "source": platform, "fingerprint": "bad-0"},
            {"title": "Promo ad course 1", "source": platform, "fingerprint": "bad-1"},
            {"title": "AI workflow automation review case 2", "source": platform, "fingerprint": "good-2"},
            {"title": "AI workflow automation review case 3", "source": platform, "fingerprint": "good-3"},
        ]

    source_report = [
        {"source": name, "status": "ok", "collected_at": "2026-11-29T00:00:00+00:00", "count": 5}
        for name in ("juejin", "zhihu", "bilibili", "douyin", "github", "hackernews", "techcrunch", "youtube")
    ]
    prepared = build_due_tasks(
        [{"platform": "juejin"}, {"platform": "zhihu"}],
        items=[],
        source_report=source_report,
        rank_for_platform=rank,
        topic_analyzer=analyze,
        topic_analysis_workers=3,
    )

    assert max_active >= 2
    assert prepared["tasks"][0]["state"] == "ready_for_plan", prepared["tasks"][0].get("reason")
    assert prepared["tasks"][1]["state"] == "ready_for_plan", prepared["tasks"][1].get("reason")
    assert prepared["tasks"][0]["topic"] == "AI workflow automation review case 2"
    assert prepared["tasks"][1]["topic"] == "AI workflow automation review case 3"
    # Verify cap is strictly respected when all candidates are ineligible
    calls_cap = []
    blocked = build_due_tasks(
        [{"platform": "juejin"}],
        items=[],
        source_report=[],
        rank_for_platform=lambda platform, *_: [
            {"title": f"t{i}", "source": platform, "fingerprint": f"t{i}"} for i in range(MAX_TOPIC_ANALYSES + 5)
        ],
        topic_analyzer=lambda p, c, s: calls_cap.append(c["title"]) and None,
        topic_analysis_workers=3,
    )
    assert blocked["tasks"][0]["state"] == "blocked"
    assert len(calls_cap) == MAX_TOPIC_ANALYSES
    assert blocked["tasks"][0]["ineligible_candidates_analysed"] == MAX_TOPIC_ANALYSES


def test_d98_cli_overnight_prepare_derives_weekday_from_env_run_date(tmp_path, monkeypatch):
    from content_platform import cli

    # 2026-11-30 is Monday (weekday=0); ensure weekday=0 slots run and weekday=6 slots defer
    monkeypatch.setenv("OVERNIGHT_RUN_DATE", "2026-11-30")
    slots_path = tmp_path / "slots.json"
    slots_path.write_text(json.dumps([
        {"platform": "kuaishou", "stage": "handoff_video", "action": "schedule_publish", "weekdays": [0]},
        {"platform": "bilibili", "stage": "handoff_video", "weekdays": [6]},
    ]), encoding="utf-8")
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"trends": {}, "profiles": {"default": {}}, "generator": {}}), encoding="utf-8")
    out_path = tmp_path / "prepared.json"

    captured = {}

    def fake_build_due_tasks(slots, **kwargs):
        captured["weekday"] = kwargs.get("weekday")
        captured["topic_analysis_workers"] = kwargs.get("topic_analysis_workers")
        return {"version": "overnight_due_tasks_v1", "tasks": [], "source_report": []}

    with patch("content_platform.cli.TrendCollector.collect_with_report", return_value={"items": [], "sources": [], "summary": {}}), \
            patch("content_platform.overnight_batch.build_due_tasks", side_effect=fake_build_due_tasks), \
            patch("content_platform.overnight_batch.growth_strategy_snapshot_status", return_value={}), \
            patch("content_platform.overnight_benchmarks.attach_breakdowns", side_effect=lambda p, *a: p), \
            patch("content_platform.overnight_benchmarks.attach_account_snapshots", side_effect=lambda p, *a: p):
        rc = cli.main([
            "--db", str(tmp_path / "state.db"),
            "--config", str(cfg_path),
            "overnight-prepare",
            "--slots", str(slots_path),
            "--output", str(out_path),
        ])

    assert rc == 0
    assert captured["weekday"] == 0, f"expected Monday=0 from OVERNIGHT_RUN_DATE=2026-11-30, got {captured}"
    assert captured["topic_analysis_workers"] == 3


def test_d98b_store_acquire_workflow_lock_reaps_dead_pid_owner(tmp_path):
    import os
    from content_platform.store import Store

    store = Store(tmp_path / "state.db")
    # Acquire with a live PID owner (current process) -> another owner must be blocked
    live_owner = f"{os.getpid()}-deadbeef"
    assert store.acquire_workflow_lock(live_owner, "wf_live", ttl_seconds=1800) is True
    assert store.acquire_workflow_lock("99999998-11223344", "wf_other", ttl_seconds=1800) is False
    # Release and acquire with a guaranteed-dead PID -> new owner reaps stale lock immediately
    assert store.release_workflow_lock(live_owner) is True
    assert store.acquire_workflow_lock("99999997-aabbccdd", "wf_dead", ttl_seconds=1800) is True
    assert store.acquire_workflow_lock(f"{os.getpid()}-cafebabe", "wf_new", ttl_seconds=1800) is True
    # Non-PID synthetic owners (e.g. unit tests) are never auto-reaped before TTL
    assert store.release_workflow_lock(f"{os.getpid()}-cafebabe") is True
    assert store.acquire_workflow_lock("worker-a", "wf_synth", ttl_seconds=1800) is True
    assert store.acquire_workflow_lock("worker-b", "wf_synth2", ttl_seconds=1800) is False

