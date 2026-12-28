"""CPU-only video pre-screening and scene-text OCR helpers.

Provides non-blocking quality telemetry alongside :mod:`body_visual_gate`
using single-pass OpenCV and RapidOCR (ONNX CPU). All entry points
fail open when optional computer-vision dependencies are not installed.
"""

from __future__ import annotations

import logging
import math
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)
_OCR_LOCK = threading.Lock()
_OCR_ENGINE: Any = None


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return 0x4E00 <= code <= 0x9FFF


def _get_ocr_engine() -> tuple[Any, str | None]:
    global _OCR_ENGINE
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE, None
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE, None
        try:
            try:
                from rapidocr import RapidOCR  # type: ignore[import-not-found]
                modern = True
            except ImportError:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
                modern = False
        except Exception as exc:
            return None, f"rapidocr_unavailable:{type(exc).__name__}"
        try:
            if modern and os.environ.get("STUDIO_OCR_MODEL", "").lower() == "mobile":
                from rapidocr import ModelType, OCRVersion
                params = {
                    f"{stage}.{name}": value
                    for stage in ("Det", "Rec")
                    for name, value in (("model_type", ModelType.MOBILE), ("ocr_version", OCRVersion.PPOCRV5))
                }
                _OCR_ENGINE = RapidOCR(params=params)
            else:
                _OCR_ENGINE = RapidOCR()
            return _OCR_ENGINE, None
        except Exception as exc:  # pragma: no cover - defensive runtime fallback
            return None, f"rapidocr_init_failed:{type(exc).__name__}"


def _read_ocr(ocr: Any, image: Any, min_conf: float) -> tuple[str, list[tuple[str, float]]]:
    """Normalize the v3 object and legacy (rows, timing) without truth-testing numpy arrays."""
    with _OCR_LOCK:
        output = ocr(image)
        if hasattr(output, "txts"):
            engine = "rapidocr"
            boxes, texts, scores = output.boxes, output.txts, output.scores
            rows = [] if boxes is None or texts is None or scores is None else zip(boxes, texts, scores)
        else:
            engine = "rapidocr_onnxruntime"
            rows, _ = output
        accepted = []
        for row in rows if rows is not None else ():
            if not isinstance(row, (tuple, list)) or len(row) < 3:
                continue
            text = str(row[1] or "").strip()
            try:
                conf = float(row[2])
            except (TypeError, ValueError):
                continue
            if text and math.isfinite(conf) and min_conf <= conf <= 1:
                accepted.append((text, conf))
    return engine, accepted


def detect_image_text_signal(image_path: Path | str, *, min_conf: float = 0.5) -> dict[str, Any]:
    """Detect burnt-in or painted text on one image via CPU RapidOCR.

    Never raises when optional OCR dependencies are missing.
    """
    path = Path(image_path)
    if not path.is_file():
        return {"available": False, "reason": "image_missing"}
    ocr, err = _get_ocr_engine()
    if ocr is None:
        return {"available": False, "reason": err or "rapidocr_missing"}

    started = time.perf_counter()
    try:
        engine, rows = _read_ocr(ocr, str(path), min_conf)
    except Exception as exc:
        return {"available": False, "reason": f"ocr_failed:{type(exc).__name__}"}

    boxes = 0
    cjk_chars = 0
    latin_tokens: list[str] = []
    confs: list[float] = []
    samples: list[str] = []
    for text, conf in rows:
        boxes += 1
        confs.append(conf)
        cjk_chars += sum(1 for ch in text if _is_cjk(ch))
        latin_tokens.extend(_latin_tokens(text))
        if len(samples) < 12 and text not in samples:
            samples.append(text[:80])

    avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.0
    has_text_signal = cjk_chars >= 2 or len(latin_tokens) >= 2
    return {
        "available": True,
        "engine": engine,
        "boxes": boxes,
        "cjk_chars": cjk_chars,
        "latin_tokens": len(latin_tokens),
        "avg_conf": avg_conf,
        "has_text_signal": has_text_signal,
        "samples": samples,
        "elapsed_s": round(time.perf_counter() - started, 3),
    }


def _latin_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]{3,}", text)


def _sample_video_metrics(
    cv2_mod: Any,
    path: Path,
    *,
    sample_fps: float,
    max_ocr_frames: int,
) -> tuple[float, int, float, float, int, float, list[Any], str | None]:
    cap = cv2_mod.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return 0.0, 0, 0.0, 0.0, 0, 0.0, [], "video_open_failed"
        native_fps = float(cap.get(cv2_mod.CAP_PROP_FPS) or 0.0)
        if native_fps <= 0 or native_fps > 240:
            native_fps = 25.0
        total_frames = int(cap.get(cv2_mod.CAP_PROP_FRAME_COUNT) or 0)
        duration_s = round(total_frames / native_fps, 3) if total_frames > 0 else 0.0
        step = max(1, int(round(native_fps / max(0.5, sample_fps))))
        dt_s = step / native_fps
        max_samples = 120

        sampled_grays: list[Any] = []
        ocr_pool: list[Any] = []
        frame_idx = 0
        while len(sampled_grays) < max_samples:
            if not cap.grab():
                break
            if frame_idx % step == 0:
                ok_ret, frame = cap.retrieve()
                if not ok_ret or frame is None:
                    break
                small = cv2_mod.resize(frame, (160, 90), interpolation=cv2_mod.INTER_AREA)
                sampled_grays.append(cv2_mod.cvtColor(small, cv2_mod.COLOR_BGR2GRAY))
                ocr_pool.append(frame)
                if len(ocr_pool) > max(1, max_ocr_frames) * 4:
                    ocr_pool = ocr_pool[::2]
            frame_idx += 1

        if duration_s <= 0 and frame_idx > 0:
            duration_s = round(frame_idx / native_fps, 3)
    finally:
        cap.release()

    if not sampled_grays:
        return duration_s, 0, 0.0, 0.0, 0, 0.0, [], "no_decoded_frames"

    black_count = 0
    deltas: list[float] = []
    prev_gray = None
    for gray in sampled_grays:
        if float(gray.mean()) < 18.0 and float(gray.std()) < 10.0:
            black_count += 1
        if prev_gray is not None:
            deltas.append(float(cv2_mod.absdiff(gray, prev_gray).mean()))
        prev_gray = gray

    frozen_pairs = sum(1 for d in deltas if d < 1.2)
    # Single-pass shot-cut detection on sampled frame deltas avoids a second full-video decode
    cut_thresh = max(18.0, (sorted(deltas)[len(deltas) // 2] * 2.5 + 8.0) if deltas else 18.0)
    cut_indices = [i + 1 for i, d in enumerate(deltas) if d >= cut_thresh]
    bounds = [0, *cut_indices, len(sampled_grays)]
    shots_adaptive = max(1, len(bounds) - 1) if duration_s > 0 else 0
    hold_secs = [(b - a) * dt_s for a, b in zip(bounds, bounds[1:]) if b > a]
    max_hold_s = round(min(duration_s, max(hold_secs)) if hold_secs and duration_s > 0 else duration_s, 3)

    total_samples = len(sampled_grays)
    black_ratio = round(black_count / total_samples, 4)
    frozen_ratio = round(frozen_pairs / max(1, len(deltas)), 4) if deltas else 0.0

    if max_ocr_frames <= 0 or not ocr_pool:
        selected_ocr = []
    elif max_ocr_frames == 1:
        selected_ocr = [ocr_pool[len(ocr_pool) // 2]]
    elif len(ocr_pool) <= max_ocr_frames:
        selected_ocr = ocr_pool
    else:
        idxs = [int(i * (len(ocr_pool) - 1) / (max_ocr_frames - 1)) for i in range(max_ocr_frames)]
        selected_ocr = [ocr_pool[i] for i in idxs]
    return duration_s, total_samples, black_ratio, frozen_ratio, shots_adaptive, max_hold_s, selected_ocr, None


def prescreen_video(
    video_path: Path | str,
    *,
    max_ocr_frames: int = 10,
    sample_fps: float = 2.0,
    min_ocr_conf: float = 0.5,
) -> dict[str, Any]:
    """Run single-pass CPU shot cadence, black/frozen ratio, and RapidOCR pre-screen.

    Returns diagnostic telemetry cleanly and fails open when optional CV deps
    are absent.
    """
    path = Path(video_path)
    if not path.is_file():
        return {"available": False, "reason": "video_missing"}

    try:
        import cv2  # type: ignore[import-not-found]
    except Exception as exc:
        return {"available": False, "reason": f"cv2_unavailable:{type(exc).__name__}"}

    started = time.perf_counter()
    warnings: list[str] = []

    duration_s, samples, black_ratio, frozen_ratio, shots_adaptive, max_hold_s, ocr_frames_raw, sample_err = _sample_video_metrics(
        cv2,
        path,
        sample_fps=sample_fps,
        max_ocr_frames=max_ocr_frames,
    )
    if sample_err:
        return {"available": False, "reason": sample_err}

    if black_ratio >= 0.15:
        warnings.append(f"black_frames_ratio:{black_ratio}")
    if frozen_ratio >= 0.45:
        warnings.append(f"high_frozen_ratio:{frozen_ratio}")

    ocr, ocr_err = _get_ocr_engine() if ocr_frames_raw else (None, None)
    ocr_engine, completed = "", 0
    ocr_boxes = 0
    ocr_cjk_chars = 0
    ocr_confs: list[float] = []
    ocr_samples: list[str] = []
    if ocr is None:
        if ocr_err:
            warnings.append(ocr_err)
    else:
        for frame in ocr_frames_raw:
            try:
                ocr_engine, rows = _read_ocr(ocr, frame, min_ocr_conf)
                completed += 1
            except Exception as exc:
                warnings.append(f"ocr_frame_failed:{type(exc).__name__}")
                continue
            for text, conf in rows:
                ocr_boxes += 1
                ocr_confs.append(conf)
                ocr_cjk_chars += sum(1 for ch in text if _is_cjk(ch))
                if len(ocr_samples) < 10 and text not in ocr_samples:
                    ocr_samples.append(text[:80])

    return {
        "available": True,
        "engine": "opencv-singlepass+rapidocr",
        "duration_s": duration_s,
        "samples": samples,
        "shots_adaptive": shots_adaptive,
        "max_hold_s": max_hold_s,
        "black_ratio": black_ratio,
        "frozen_ratio": frozen_ratio,
        "ocr_frames": completed,
        "ocr_engine": ocr_engine,
        "ocr_boxes": ocr_boxes,
        "ocr_cjk_chars": ocr_cjk_chars,
        "ocr_avg_conf": round(sum(ocr_confs) / len(ocr_confs), 4) if ocr_confs else 0.0,
        "ocr_samples": ocr_samples,
        "warnings": warnings,
        "elapsed_s": round(time.perf_counter() - started, 3),
    }
