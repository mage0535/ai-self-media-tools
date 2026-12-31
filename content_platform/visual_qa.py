"""Pre-export Switch-Point Visual QA gate, audio mix validation, BGM chorus ducking, and sample-first gate."""

from __future__ import annotations

from typing import Any

from .video_recipe import finite_number as _finite, load_effect_module_registry, validate_safe_zone


DEFAULT_AUDIO_MIX_TARGETS: dict[str, tuple[float, float]] = {
    "voice": (-6.0, -3.0),
    "bgm": (-18.0, -12.0),
    "sfx": (-15.0, -8.0),
    "ambient": (-22.0, -16.0),
}


def _unit_box(box: Any) -> bool:
    """True for a dict with finite x/y/w/h, positive size, fully inside the normalized 0..1 frame."""
    if not isinstance(box, dict):
        return False
    x, y, w, h = (_finite(box.get(k)) for k in ("x", "y", "w", "h"))
    if None in (x, y, w, h):
        return False
    return w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= 1.0 + 1e-6 and y + h <= 1.0 + 1e-6


def _box_overlap_ratio(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Fraction of box `a` area covered by box `b` (normalized 0..1 coordinates)."""
    try:
        ax, ay, aw, ah = (float(a[k]) for k in ("x", "y", "w", "h"))
        bx, by, bw, bh = (float(b[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError, OverflowError):
        return 1.0
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return 0.0
    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    return inter / (aw * ah)


def run_switch_point_visual_qa(
    switch_points: list[dict[str, Any]],
    *,
    platform: str = "",
    max_face_overlap: float = 0.05,
    min_mean_luma: float = 12.0,
    min_luma_std: float = 3.0,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pre-export visual QA gate checking switch points for face occlusion, text overflow, blank frames, and first-frame hook.

    Every point needs ``at_sec``, ``mean_luma``, ``luma_std``, ``face_boxes`` and ``overlay_boxes`` (empty lists
    mean "measured, none found"). Missing or malformed evidence fails as ``invalid_measurement``.
    """
    failures: list[dict[str, Any]] = []
    by_check: dict[str, int] = {
        "face_occlusion": 0,
        "text_overflow": 0,
        "blank_frame": 0,
        "first_frame": 0,
        "invalid_measurement": 0,
    }

    def invalid(at_sec: float, detail: str) -> None:
        failures.append({"check": "invalid_measurement", "at_sec": at_sec, "detail": detail})
        by_check["invalid_measurement"] += 1

    if any(_finite(v) is None for v in (max_face_overlap, min_mean_luma, min_luma_std)):
        invalid(0.0, "invalid_threshold")
        return {"passed": False, "checked_points": 0, "failures": failures, "by_check": by_check}
    points = switch_points if isinstance(switch_points, (list, tuple)) else []
    valid_points = [p for p in points if isinstance(p, dict)]
    for _ in range(len(points) - len(valid_points)):
        invalid(0.0, "switch_point_not_a_mapping")
    if not valid_points:
        failures.append({"check": "first_frame", "at_sec": 0.0, "detail": "no_switch_points_provided"})
        by_check["first_frame"] += 1
        return {"passed": False, "checked_points": 0, "failures": failures, "by_check": by_check}

    ordered = sorted(valid_points, key=lambda p: _finite(p.get("at_sec")) if _finite(p.get("at_sec")) is not None else 0.0)

    # 1. First-frame check (must have non-blank opening visual <= 0.5s with active hook/headline/subject)
    first = ordered[0]
    first_t = _finite(first.get("at_sec"))
    first_t = first_t if first_t is not None else 0.0
    if first_t > 0.5:
        failures.append({"check": "first_frame", "at_sec": first_t, "detail": "opening_frame_after_0_5s"})
        by_check["first_frame"] += 1
    if first.get("is_blank") is True or not (first.get("has_visual_hook", True) or first.get("overlay_boxes") or first.get("face_boxes")):
        failures.append({"check": "first_frame", "at_sec": first_t, "detail": "first_frame_missing_visual_hook_or_blank"})
        by_check["first_frame"] += 1

    for idx, pt in enumerate(ordered):
        raw_t = _finite(pt.get("at_sec"))
        t = raw_t if raw_t is not None else float(idx)
        if raw_t is None or raw_t < 0:
            invalid(t, "at_sec_missing_or_invalid")
        for flag in ("is_blank", "has_visual_hook"):
            if flag in pt and not isinstance(pt[flag], bool):
                invalid(t, f"{flag}_not_boolean")

        # 2. Blank-frame check
        mean_luma = _finite(pt.get("mean_luma"))
        luma_std = _finite(pt.get("luma_std"))
        for name, value in (("mean_luma", mean_luma), ("luma_std", luma_std)):
            if value is None:
                invalid(t, f"{name}_missing_or_invalid")
        if pt.get("is_blank") is True or (mean_luma is not None and mean_luma < min_mean_luma) or (luma_std is not None and luma_std < min_luma_std):
            failures.append({"check": "blank_frame", "at_sec": t, "detail": "blank_or_flat_frame_detected"})
            by_check["blank_frame"] += 1

        for key in ("face_boxes", "overlay_boxes"):
            if not isinstance(pt.get(key), list):
                invalid(t, f"{key}_missing_or_invalid")
        raw_faces = pt["face_boxes"] if isinstance(pt.get("face_boxes"), list) else []
        raw_overlays = pt["overlay_boxes"] if isinstance(pt.get("overlay_boxes"), list) else []
        face_boxes = [b for b in raw_faces if _unit_box(b)]
        overlay_boxes = [b for b in raw_overlays if isinstance(b, dict)]
        if len(face_boxes) != len(raw_faces):
            invalid(t, "face_box_not_normalized")
        if len(overlay_boxes) != len(raw_overlays):
            invalid(t, "overlay_box_not_a_mapping")

        # 3. Face-occlusion check
        for fbox in face_boxes:
            for obox in overlay_boxes:
                ratio = _box_overlap_ratio(fbox, obox)
                if ratio > max_face_overlap:
                    failures.append({
                        "check": "face_occlusion",
                        "at_sec": t,
                        "detail": f"{obox.get('name', 'overlay')} overlaps face by {round(ratio, 3)}",
                    })
                    by_check["face_occlusion"] += 1

        # 4. Text-overflow & bounds check
        for obox in overlay_boxes:
            if not _unit_box(obox):
                failures.append({"check": "text_overflow", "at_sec": t, "detail": f"{obox.get('name', 'overlay')}_out_of_bounds"})
                by_check["text_overflow"] += 1
            if "overflows" in obox and not isinstance(obox["overflows"], bool):
                invalid(t, "overflows_not_boolean")
            if obox.get("overflows") is True:
                failures.append({"check": "text_overflow", "at_sec": t, "detail": f"{obox.get('name', 'overlay')}_text_clipped"})
                by_check["text_overflow"] += 1

        if platform and overlay_boxes:
            sz = validate_safe_zone(platform, overlay_boxes, registry=registry)
            if not sz["passed"]:
                for col in sz["collisions"]:
                    failures.append({
                        "check": "text_overflow",
                        "at_sec": t,
                        "detail": f"{col['overlay']}_collides_{col['zone']}",
                    })
                    by_check["text_overflow"] += 1

    return {
        "passed": not failures,
        "checked_points": len(ordered),
        "failures": failures,
        "by_check": by_check,
    }


def validate_audio_mix_levels(
    levels_db: dict[str, Any],
    *,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate voice/bgm/sfx/ambient mix levels (dBFS) against registry audio_mix_targets. Voice is required."""
    if not isinstance(levels_db, dict):
        return {"passed": False, "checked_channels": {}, "failures": ["levels_db_not_a_mapping"]}
    reg = registry if isinstance(registry, dict) else load_effect_module_registry()
    raw_targets = reg.get("audio_mix_targets") or DEFAULT_AUDIO_MIX_TARGETS
    targets: dict[str, tuple[float, float]] = {}
    for ch, bounds in raw_targets.items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            targets[str(ch)] = (float(bounds[0]), float(bounds[1]))

    failures: list[str] = []
    checked: dict[str, dict[str, Any]] = {}
    for ch, (lo, hi) in targets.items():
        if ch not in levels_db or levels_db[ch] is None:
            continue
        val = _finite(levels_db[ch])
        if val is None:
            failures.append(f"{ch}_invalid_db")
            continue
        ok = lo <= val <= hi
        checked[ch] = {"db": val, "target_range": [lo, hi], "passed": ok}
        if not ok:
            failures.append(f"{ch}_out_of_range:{val}dB not in [{lo},{hi}]")

    if not checked:
        failures.append("no_audio_channels_provided")

    if levels_db.get("voice") is None:
        failures.append("voice_track_missing")

    voice_db = _finite(levels_db.get("voice"))
    bgm_db = _finite(levels_db.get("bgm"))
    if voice_db is not None and bgm_db is not None and (voice_db - bgm_db) < 6.0:
        failures.append(f"insufficient_voice_bgm_separation:{round(voice_db - bgm_db, 2)}dB")

    return {"passed": not failures, "checked_channels": checked, "failures": failures}


def plan_bgm_chorus_windows(
    duration_sec: float,
    speech_segments: list[Any],
    *,
    chorus_start_sec: float = 0.0,
    duck_ratio: float = 0.28,
) -> dict[str, Any]:
    """Plan BGM chorus alignment and 25%-30% ducked windows under speech."""
    for name, value in (("duration_sec", duration_sec), ("chorus_start_sec", chorus_start_sec), ("duck_ratio", duck_ratio)):
        if _finite(value) is None:
            raise ValueError(f"invalid_{name}")
    total = max(0.5, float(duration_sec))
    clamped_duck = round(max(0.25, min(0.30, float(duck_ratio))), 3)
    norm_speech: list[tuple[float, float]] = []
    for seg in speech_segments or []:
        if isinstance(seg, dict):
            s, e = _finite(seg.get("start")), _finite(seg.get("end"))
        elif isinstance(seg, (list, tuple)) and len(seg) == 2:
            s, e = _finite(seg[0]), _finite(seg[1])
        else:
            continue
        if s is not None and e is not None and e > s:
            s_c, e_c = max(0.0, min(total, s)), max(0.0, min(total, e))
            if e_c > s_c:
                norm_speech.append((round(s_c, 3), round(e_c, 3)))
    norm_speech.sort()

    # Merge overlapping speech windows
    merged: list[list[float]] = []
    for s, e in norm_speech:
        if merged and s <= merged[-1][1] + 0.05:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])

    windows: list[dict[str, Any]] = []
    cursor = 0.0
    for s, e in merged:
        if s > cursor + 0.05:
            windows.append({"start": round(cursor, 3), "end": round(s, 3), "mode": "chorus_lift", "volume_ratio": 0.65})
        windows.append({"start": round(s, 3), "end": round(e, 3), "mode": "speech_ducked", "volume_ratio": clamped_duck})
        cursor = e
    if cursor < total - 0.05:
        windows.append({"start": round(cursor, 3), "end": round(total, 3), "mode": "chorus_lift", "volume_ratio": 0.65})

    return {
        "duration_sec": round(total, 3),
        "chorus_offset_sec": round(max(0.0, float(chorus_start_sec)), 3),
        "duck_ratio": clamped_duck,
        "windows": windows,
    }


def run_sample_first_gate(
    sample_manifest: dict[str, Any],
    *,
    full_batch_count: int = 1,
) -> dict[str, Any]:
    """Require a verified first sample (visual QA + audio mix + compliance) before authorizing batch scaling."""
    failures: list[str] = []
    if not isinstance(sample_manifest, dict) or not sample_manifest:
        return {"passed": False, "batch_authorized": False, "approved_batch_size": 0, "failures": ["sample_manifest_missing"]}

    if sample_manifest.get("sample_verified") is not True:
        failures.append("sample_not_verified")
    if sample_manifest.get("visual_qa_passed") is not True:
        failures.append("visual_qa_not_passed")
    if sample_manifest.get("audio_mix_passed") is not True:
        failures.append("audio_mix_not_passed")
    if sample_manifest.get("compliance_passed") is not True:
        failures.append("compliance_not_passed")
    risk_tier = sample_manifest.get("risk_tier")
    if not isinstance(risk_tier, str) or risk_tier.casefold() not in {"none", "low", "medium", "high"}:
        failures.append("risk_tier_missing_or_invalid")  # padded values such as "HIGH " land here too
    elif risk_tier.casefold() == "high":
        failures.append("high_risk_blocker_present")
    if _finite(full_batch_count) is None:
        failures.append("invalid_full_batch_count")

    passed = not failures
    requested = max(1, int(full_batch_count)) if passed else 0
    return {
        "passed": passed,
        "batch_authorized": passed,
        "approved_batch_size": requested if passed else 0,
        "failures": failures,
    }
