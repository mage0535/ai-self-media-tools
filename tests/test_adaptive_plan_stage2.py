"""Stage 2 offline tests: tiered compliance & risk rewrite + audit_diff,
Remotion fitted()/wrapCjkCaption()/resolveActiveCue() hardening, and visual_qa gates.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from content_platform.compliance import ComplianceChecker
from content_platform.risk import RiskFilter
from content_platform.visual_qa import (
    plan_bgm_chorus_windows,
    run_sample_first_gate,
    run_switch_point_visual_qa,
    validate_audio_mix_levels,
)

ROOT = Path(__file__).resolve().parents[1]


def test_compliance_checker_tiered_risk_medical_rewrite_and_audit_diff():
    checker = ComplianceChecker()
    res = checker.evaluate(
        "这款饮品可以彻底治愈失眠，100%有效，错过后悔一辈子！",
        brief={"sources": ["https://example.org/test"]},
        platforms=["douyin"],
    )
    # Backward-compatible keys preserved
    assert res["level"] == "review"
    assert res["platforms"] == ["douyin"]
    assert isinstance(res["findings"], list) and res["findings"]
    # New tiered fields + automatic rewrite + structured audit_diff
    assert res["risk_tier"] == "high"
    assert "彻底治愈" not in res["rewritten_text"]
    assert "100%有效" not in res["rewritten_text"]
    assert any(d["tier"] == "high" and d["code"] == "medical_efficacy_claim" for d in res["audit_diff"])
    assert any(d["tier"] == "medium" and d["code"] == "absolute_claim" for d in res["audit_diff"])
    assert any(d["tier"] == "low" and d["code"] == "hype_urgency" for d in res["audit_diff"])

    clean = checker.evaluate("今天分享三步整理周报的方法。", brief={"sources": []})
    assert clean["level"] == "pass" and clean["risk_tier"] == "none" and clean["audit_diff"] == []


def test_risk_filter_tiered_hits_and_compliant_rewrite():
    rf = RiskFilter()
    med = rf.evaluate("这款茶能治愈焦虑，全网疯抢")
    assert med["level"] == "review"
    assert med["risk_tier"] == "medium"
    assert "治愈" in med["tiered_hits"]["medium"]
    assert "全网疯抢" in med["tiered_hits"]["low"]
    assert "治愈" not in med["rewritten_text"]
    assert len(med["audit_diff"]) >= 2

    low_only = rf.evaluate("大家闭眼冲这款收纳盒")
    assert low_only["level"] == "pass"
    assert low_only["risk_tier"] == "low"
    assert "闭眼冲" in low_only["tiered_hits"]["low"]
    assert "闭眼冲" not in low_only["rewritten_text"]


def test_visual_qa_switch_point_gate_checks_all_four_dimensions():
    good_points = [
        {
            "at_sec": 0.0,
            "mean_luma": 110.0,
            "luma_std": 28.0,
            "has_visual_hook": True,
            "face_boxes": [{"x": 0.30, "y": 0.18, "w": 0.30, "h": 0.25}],
            "overlay_boxes": [{"name": "subtitle", "x": 0.12, "y": 0.62, "w": 0.66, "h": 0.10}],
        },
        {
            "at_sec": 3.5,
            "mean_luma": 96.0,
            "luma_std": 22.0,
            "face_boxes": [{"x": 0.30, "y": 0.18, "w": 0.30, "h": 0.25}],
            "overlay_boxes": [{"name": "callout", "x": 0.10, "y": 0.50, "w": 0.68, "h": 0.12}],
        },
    ]
    ok = run_switch_point_visual_qa(good_points, platform="douyin")
    assert ok["passed"] is True and ok["checked_points"] == 2

    bad_points = [
        {
            "at_sec": 0.8,  # late first frame
            "is_blank": True,  # blank frame
            "face_boxes": [{"x": 0.30, "y": 0.20, "w": 0.30, "h": 0.25}],
            "overlay_boxes": [
                {"name": "bad_sub", "x": 0.28, "y": 0.22, "w": 0.35, "h": 0.20, "overflows": True},
            ],
        }
    ]
    fail = run_switch_point_visual_qa(bad_points, platform="douyin")
    assert fail["passed"] is False
    assert fail["by_check"]["first_frame"] >= 1
    assert fail["by_check"]["blank_frame"] >= 1
    assert fail["by_check"]["face_occlusion"] >= 1
    assert fail["by_check"]["text_overflow"] >= 1


def test_audio_mix_levels_bgm_chorus_ducking_and_sample_first_gate():
    good_mix = validate_audio_mix_levels({"voice": -4.5, "bgm": -15.0, "sfx": -12.0, "ambient": -19.0})
    assert good_mix["passed"] is True

    bad_mix = validate_audio_mix_levels({"voice": -5.0, "bgm": -8.0, "sfx": -2.0})
    assert bad_mix["passed"] is False
    assert any("bgm_out_of_range" in f for f in bad_mix["failures"])
    assert any("insufficient_voice_bgm_separation" in f for f in bad_mix["failures"])

    plan = plan_bgm_chorus_windows(20.0, [(1.0, 8.0), (10.0, 17.5)], chorus_start_sec=4.0, duck_ratio=0.28)
    assert 0.25 <= plan["duck_ratio"] <= 0.30
    ducked = [w for w in plan["windows"] if w["mode"] == "speech_ducked"]
    lifted = [w for w in plan["windows"] if w["mode"] == "chorus_lift"]
    assert len(ducked) == 2 and all(0.25 <= w["volume_ratio"] <= 0.30 for w in ducked)
    assert len(lifted) >= 2

    blocked = run_sample_first_gate({"sample_verified": True, "visual_qa_passed": False, "audio_mix_passed": True, "compliance_passed": True}, full_batch_count=10)
    assert blocked["passed"] is False and blocked["batch_authorized"] is False and blocked["approved_batch_size"] == 0

    approved = run_sample_first_gate({"sample_verified": True, "visual_qa_passed": True, "audio_mix_passed": True, "compliance_passed": True, "risk_tier": "low"}, full_batch_count=10)
    assert approved["passed"] is True and approved["batch_authorized"] is True and approved["approved_batch_size"] == 10


def test_remotion_hardened_helpers_via_node():
    if not shutil.which("node"):
        pytest.skip("requires node")
    src = (ROOT / "remotion_studio" / "index.jsx").read_text(encoding="utf-8")
    # Extract pure helper functions (fitted, wrapCjkCaption, resolveActiveCue) without JSX/Remotion imports
    m_start = src.index("let context;")
    m_end = src.index("function Subtitle(")
    helpers_js = "const sans = 'Noto Sans CJK SC';\n" + src[m_start:m_end]
    driver = (
        "global.document = {createElement: () => ({getContext: () => ({measureText: s => ({width: Array.from(s).length * 100})})})};\n"
        + helpers_js
        + """
const baseSize = fitted("这是一段测试标题文字", 80, 700, sans, 900);
const scaledSize = fitted("这是一段测试标题文字", 80, 700, sans, 900, {highlightScale: 1.15});
const trackedSize = fitted("这是一段测试标题文字", 80, 700, sans, 900, {letterSpacing: 8});
const wrapped = wrapCjkCaption("今天我们来实测一下这家藏在老城区巷子里的宝藏咖啡小店，看看值不值得排队。", 12, 16);
const lines = wrapped.split("\\n");
const cues = [
  {start: 0.0, end: 2.0, text: "第一句"},
  {start: 2.02, end: 4.0, text: "第二句"},
  {start: 4.1, end: 6.0, text: "跨镜字幕"},
];
const scene1 = {start_s: 0.0, end_s: 4.0};
const gapCue = resolveActiveCue(cues, 2.01, scene1, 12);
const crossCut = resolveActiveCue(cues, 4.15, scene1, 12);
console.log(JSON.stringify({baseSize, scaledSize, trackedSize, lines, gapText: gapCue?.text || null, crossCut: crossCut?.text || null}));
"""
    )
    proc = subprocess.run(["node", "-e", driver], capture_output=True, text=True, check=True, timeout=15)
    out = json.loads(proc.stdout)
    assert out["scaledSize"] < out["baseSize"]
    assert out["trackedSize"] < out["baseSize"]
    assert len(out["lines"]) >= 2
    assert all(not re.match(r"^[，。、！？；：]", ln) for ln in out["lines"])
    assert out["gapText"] in {"第一句", "第二句"}
    assert out["crossCut"] is None
