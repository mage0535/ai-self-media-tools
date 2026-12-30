"""Cross-platform performance aggregation with quality-preserving filtering."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .performance_manifest import validate_performance_manifest


MIN_FEEDBACK_SAMPLES = 5


class InvalidPerformanceAggregate(ValueError):
    pass


def _completion_ratio(manifest: dict) -> float | None:
    """Completion as 0..1. Studio stores 0..100, so such manifests must say completion_rate_unit="percent"."""
    raw = manifest.get("completion_rate")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        return None
    unit = manifest.get("completion_rate_unit", "ratio")
    if unit not in {"ratio", "percent"}:
        return None
    ratio = float(raw) / 100 if unit == "percent" else float(raw)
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
    if target_seconds <= 0:
        raise InvalidPerformanceAggregate("target_seconds must be positive")
    eligible = []
    excluded = []
    for manifest in manifests:
        try:
            validate_performance_manifest(manifest)
            quality = manifest.get("quality", {})
            if manifest.get("final_status") != "success" or quality.get("preserved") is not True:
                excluded.append({"platform_run_id": manifest.get("platform_run_id", ""), "reason": "quality_or_status_not_eligible"})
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