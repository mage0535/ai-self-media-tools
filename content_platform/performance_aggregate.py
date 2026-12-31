"""Cross-platform performance aggregation with quality-preserving filtering."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .performance_manifest import validate_performance_manifest
from .video_recipe import finite_number


MIN_FEEDBACK_SAMPLES = 5


class InvalidPerformanceAggregate(ValueError):
    pass


def _completion_ratio(manifest: dict) -> float | None:
    """Completion as 0..1. Studio stores 0..100, so such manifests must say completion_rate_unit="percent"."""
    raw = manifest.get("completion_rate")
    value = finite_number(raw)
    if value is None:
        return None
    unit = manifest.get("completion_rate_unit", "ratio")
    if unit not in {"ratio", "percent"}:
        return None
    ratio = value / 100 if unit == "percent" else value
    # An unlabelled 5.0 may be 5% or a bad row. Drop it rather than clamp it to the top weight.
    return ratio if 0 <= ratio <= 1 else None


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        raise InvalidPerformanceAggregate("at least one eligible performance sample is required")
    ordered = sorted(float(value) for value in values)
    rank = (len(ordered) - 1) * percentile
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return round(ordered[lower], 6)
    weight = rank - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * weight, 6)


def aggregate_performance_manifests(manifests: list[dict], *, target_seconds: float = 1800.0) -> dict:
    if finite_number(target_seconds) is None or target_seconds <= 0:
        raise InvalidPerformanceAggregate("target_seconds must be positive")
    eligible = []
    excluded = []
    for manifest in manifests:
        if not isinstance(manifest, dict):
            excluded.append({"platform_run_id": "", "reason": "manifest_not_a_mapping"})
            continue
        try:
            validate_performance_manifest(manifest)
            quality = manifest.get("quality", {})
            if manifest.get("final_status") != "success" or quality.get("preserved") is not True:
                excluded.append({"platform_run_id": manifest.get("platform_run_id", ""), "reason": "quality_or_status_not_eligible"})
                continue
            if finite_number(manifest.get("elapsed_seconds")) is None:
                excluded.append({"platform_run_id": manifest.get("platform_run_id", ""), "reason": "elapsed_seconds_not_finite"})
                continue
            eligible.append(manifest)
        except Exception as exc:
            excluded.append({"platform_run_id": manifest.get("platform_run_id", ""), "reason": str(exc)})
    durations = [float(item["elapsed_seconds"]) for item in eligible]
    by_creative: dict[str, dict] = {}
    for item in eligible:
        tid = str(item.get("template_id") or item.get("adaptive_exemplar") or "")
        ht, am = str(item.get("hook_type") or ""), str(item.get("asset_mode") or "")
        if not (tid or ht or am):
            continue
        plat = str(item.get("platform") or "unknown")
        key = f"{tid or 'default'}|{ht or 'default'}|{am or 'default'}|{plat}"
        b = by_creative.setdefault(key, {"template_id": tid or "default", "hook_type": ht or "default", "asset_mode": am or "default", "platform": plat, "n": 0, "el": 0.0, "cs": 0.0, "cn": 0})
        b["n"] += 1
        b["el"] += float(item["elapsed_seconds"])
        comp = _completion_ratio(item)
        if comp is not None:
            b["cs"] += comp
            b["cn"] += 1
    creative_summary = {}
    for key, b in sorted(by_creative.items()):
        avg_comp = round(b["cs"] / b["cn"], 4) if b["cn"] else None
        # Bounded feedback weight (0.90..1.30): <0.25 mildly demoted, >=0.25 mildly boosted. Neutral on thin data.
        weight = round(0.90 + avg_comp * 0.40, 3) if b["cn"] >= MIN_FEEDBACK_SAMPLES else 1.0
        creative_summary[key] = {
            "template_id": b["template_id"], "hook_type": b["hook_type"], "asset_mode": b["asset_mode"], "platform": b["platform"],
            "sample_count": b["n"], "completion_sample_count": b["cn"], "avg_elapsed_seconds": round(b["el"] / b["n"], 3), "avg_completion_rate": avg_comp, "feedback_weight": weight,
        }
    return {
        "version": "performance_aggregate_v1",
        "sample_count": len(eligible),
        "excluded_count": len(excluded),
        "excluded": excluded,
        "eligible_platforms": sorted({str(item["platform"]) for item in eligible}),
        "p50_seconds": _percentile(durations, 0.50) if durations else None,
        "p80_seconds": _percentile(durations, 0.80) if durations else None,
        "target_seconds": float(target_seconds),
        "by_creative_key": creative_summary,
        "slo": {
            "passed": bool(durations) and all(value <= target_seconds for value in durations),
            "quality_preserved": bool(durations),
        },
    }


def load_and_aggregate_performance(directory: Path, *, target_seconds: float = 1800.0) -> dict:
    manifests = []
    for path in sorted(Path(directory).rglob("performance_manifest.json")):
        try:
            manifests.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            manifests.append({"platform_run_id": str(path), "final_status": "invalid"})
    return aggregate_performance_manifests(manifests, target_seconds=target_seconds)

_COMMENT_THEME_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("pricing_budget", "价格与性价比拆解", re.compile(r"多少钱|价格|预算|团购|划算|贵不贵|人均|费用|成本", re.I)),
    ("workflow_steps", "实操步骤与避坑清单", re.compile(r"怎么做|步骤|教程|流程|怎么用|避坑|卡住|翻车|实操", re.I)),
    ("tools_and_setup", "工具选型与配置对照", re.compile(r"工具|软件|模型|插件|配置|参数|字体|设备|模板", re.I)),
    ("location_and_hours", "探店地址与排队实测", re.compile(r"在哪|地址|位置|排队|营业时间|预约|停车|门店|分店", re.I)),
    ("verification_proof", "出处核验与真实效果", re.compile(r"真的吗|靠谱|来源|出处|实测|对比|效果|翻车", re.I)),
)


def summarize_comment_feedback_to_topics(
    comments: list[dict | str],
    *,
    min_mentions: int = 2,
    max_topics: int = 5,
) -> dict:
    """Summarize viewer comments into prioritized next-topic briefs (offline deterministic feedback loop)."""
    normalized: list[dict] = []
    for raw in comments or []:
        if isinstance(raw, dict):
            txt = str(raw.get("text") or raw.get("comment") or "").strip()
            likes = int(finite_number(raw.get("likes")) or 0)
        else:
            txt, likes = str(raw or "").strip(), 0
        if txt:
            normalized.append({"text": txt, "likes": max(0, likes)})

    if not normalized:
        return {"total_comments": 0, "question_ratio": 0.0, "topic_candidates": []}

    question_count = sum(1 for c in normalized if re.search(r"[？?]|怎么|多少|在哪|求|能不能|请问", c["text"]))
    buckets: dict[str, dict] = {}
    for item in normalized:
        matched_any = False
        for key, label, pattern in _COMMENT_THEME_PATTERNS:
            if pattern.search(item["text"]):
                b = buckets.setdefault(key, {"theme_id": key, "label": label, "mentions": 0, "likes": 0, "sample_comments": []})
                b["mentions"] += 1
                b["likes"] += item["likes"]
                if len(b["sample_comments"]) < 3:
                    b["sample_comments"].append(item["text"])
                matched_any = True
        if not matched_any:
            b = buckets.setdefault("general_feedback", {"theme_id": "general_feedback", "label": "高频观众反馈延伸", "mentions": 0, "likes": 0, "sample_comments": []})
            b["mentions"] += 1
            b["likes"] += item["likes"]
            if len(b["sample_comments"]) < 3:
                b["sample_comments"].append(item["text"])

    threshold = max(1, int(min_mentions))
    candidates = [
        {
            **b,
            "priority_score": round(b["mentions"] * 2.0 + math.log1p(b["likes"]), 3),
            "suggested_angle": f"回应评论区高频追问：{b['label']}（{b['mentions']}条提及）",
        }
        for b in buckets.values()
        if b["mentions"] >= threshold
    ]
    candidates.sort(key=lambda r: (-r["priority_score"], -r["mentions"], r["theme_id"]))
    return {
        "total_comments": len(normalized),
        "question_ratio": round(question_count / len(normalized), 3),
        "topic_candidates": candidates[: max(1, int(max_topics))],
    }


def _group_ab_stats(items: list[dict]) -> dict:
    clean = [it for it in (items or []) if isinstance(it, dict)]
    if not clean:
        return {
            "count": 0,
            "avg_cover_chars": 0.0,
            "avg_title_chars": 0.0,
            "number_cue_rate": 0.0,
            "question_cue_rate": 0.0,
            "avg_completion_rate": None,
            "top_templates": [],
            "top_hooks": [],
        }
    cover_lens = [len(str(it.get("cover_main_title") or it.get("cover_title") or it.get("title") or "").strip()) for it in clean]
    title_lens = [len(str(it.get("publish_title") or it.get("title") or "").strip()) for it in clean]
    num_hits = sum(1 for it in clean if re.search(r"\d", str(it.get("cover_main_title") or it.get("title") or "")))
    q_hits = sum(1 for it in clean if re.search(r"[？?]|为什么|怎么|值不值", str(it.get("publish_title") or it.get("title") or "")))
    comps = [c for c in (_completion_ratio(it) for it in clean) if c is not None]
    tpl_counts: dict[str, int] = {}
    hook_counts: dict[str, int] = {}
    for it in clean:
        t = str(it.get("template_id") or it.get("adaptive_exemplar") or "").strip()
        h = str(it.get("hook_type") or "").strip()
        if t:
            tpl_counts[t] = tpl_counts.get(t, 0) + 1
        if h:
            hook_counts[h] = hook_counts.get(h, 0) + 1
    return {
        "count": len(clean),
        "avg_cover_chars": round(sum(cover_lens) / len(clean), 2),
        "avg_title_chars": round(sum(title_lens) / len(clean), 2),
        "number_cue_rate": round(num_hits / len(clean), 3),
        "question_cue_rate": round(q_hits / len(clean), 3),
        "avg_completion_rate": round(sum(comps) / len(comps), 4) if comps else None,
        "top_templates": [k for k, _ in sorted(tpl_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]],
        "top_hooks": [k for k, _ in sorted(hook_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]],
    }


def compare_same_account_ab(
    viral_items: list[dict],
    nonviral_items: list[dict],
) -> dict:
    """Compare same-account viral vs non-viral cover & copy traits to extract actionable A/B deltas."""
    v = _group_ab_stats(viral_items)
    n = _group_ab_stats(nonviral_items)
    deltas = {
        "cover_chars_delta": round(v["avg_cover_chars"] - n["avg_cover_chars"], 2),
        "title_chars_delta": round(v["avg_title_chars"] - n["avg_title_chars"], 2),
        "number_cue_rate_delta": round(v["number_cue_rate"] - n["number_cue_rate"], 3),
        "question_cue_rate_delta": round(v["question_cue_rate"] - n["question_cue_rate"], 3),
        "completion_rate_delta": (
            round(v["avg_completion_rate"] - n["avg_completion_rate"], 4)
            if v["avg_completion_rate"] is not None and n["avg_completion_rate"] is not None
            else None
        ),
    }
    recommendations: list[str] = []
    if v["count"] and n["count"]:
        if deltas["cover_chars_delta"] <= -2.0:
            recommendations.append(f"Keep cover titles tighter (~{round(v['avg_cover_chars'])} chars vs {round(n['avg_cover_chars'])} in non-viral).")
        if deltas["number_cue_rate_delta"] >= 0.15:
            recommendations.append("Viral covers use concrete numbers more frequently; anchor hooks with verifiable figures.")
        if deltas["question_cue_rate_delta"] >= 0.15:
            recommendations.append("Question-led publish titles outperform flat statements on this account.")
        if v["top_templates"] and v["top_templates"] != n["top_templates"]:
            recommendations.append(f"Prioritize winning exemplar/template structures ({', '.join(v['top_templates'][:2])}) while respecting 7-day rotation.")
    if not recommendations:
        recommendations.append("Collect more paired same-account samples before shifting cover/copy defaults.")
    return {
        "viral": v,
        "nonviral": n,
        "deltas": deltas,
        "recommendations": recommendations,
    }
