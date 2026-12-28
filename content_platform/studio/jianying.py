"""Portable, three-track JianYing projects. Timelines are in microseconds."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Any

from .runtime import atomic_write_text

_SRT_TS_RE = re.compile(r"(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)")


def _ts_to_us(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)) * 1000


def parse_srt_cues(srt_text: str) -> list[dict[str, Any]]:
    cues = []
    for block in re.split(r"\r?\n\r?\n", srt_text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) >= 3 and (m := _SRT_TS_RE.search(lines[1])):
            start, end = _ts_to_us(*m.groups()[:4]), _ts_to_us(*m.groups()[4:])
            if end <= start:
                raise ValueError("subtitle has non-positive duration")
            cues.append({"start_us": start, "duration_us": end - start, "text": "\n".join(lines[2:])})
    return cues


def _id() -> str:
    return uuid.uuid4().hex.upper()


def _track(kind: str, name: str) -> dict[str, Any]:
    return {"id": _id(), "type": kind, "name": name, "is_default_name": False, "attribute": 0, "flag": 0, "segments": []}


def _segment(kind: str, material_id: str, start: int, duration: int) -> dict[str, Any]:
    level = {"video": 0, "audio": 0, "text": 15000}[kind]
    seg: dict[str, Any] = {
        "id": _id(), "material_id": material_id,
        "target_timerange": {"start": start, "duration": duration},
        "source_timerange": None if kind == "text" else {"start": 0, "duration": duration},
        "render_index": level, "track_render_index": level, "track_attribute": 0,
        "visible": True, "speed": 1.0, "volume": 1.0 if kind == "audio" else 0.0,
        "common_keyframes": [], "keyframe_refs": [], "extra_material_refs": [],
        "reverse": False, "is_tone_modify": False,
    }
    if kind != "audio":
        seg["clip"] = {
            "scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": -0.60 if kind == "text" else 0.0},
            "rotation": 0.0, "alpha": 1.0, "flip": {"horizontal": False, "vertical": False},
        }
        seg["uniform_scale"] = {"on": True, "value": 1.0}
    return seg


def export_jianying_draft(
    draft_dir: Path | str,
    *,
    draft_name: str,
    visual_paths: list[Path],
    durations_s: list[float],
    audio_path: Path | None,
    srt_text: str,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
) -> dict[str, Any]:
    """Export movable media references and fields used by pyJianYingDraft 0.3.1's template reader."""
    if not visual_paths or len(visual_paths) != len(durations_s):
        raise ValueError("every visual needs one duration")
    if min(width, height, fps) <= 0 or any(not math.isfinite(d) or d <= 0 for d in durations_s):
        raise ValueError("invalid draft timeline")
    if any(not p.is_file() or not p.stat().st_size for p in visual_paths + ([audio_path] if audio_path is not None else [])):
        raise ValueError("missing draft material")

    root = Path(draft_dir)
    assets = root / "assets"
    if root.is_symlink() or assets.is_symlink():
        raise ValueError("draft directories must not be symbolic links")
    assets.mkdir(parents=True, exist_ok=True)

    def copy_asset(source: Path, stem: str) -> str:
        target = assets / (stem + source.suffix.lower())
        if target.is_symlink():
            raise ValueError("draft assets must not be symbolic links")
        shutil.copyfile(source, target)
        return f"./assets/{target.name}"

    video, audio, text = _track("video", "画面"), _track("audio", "配音"), _track("text", "字幕")
    materials: dict[str, list[dict[str, Any]]] = {
        kind: [] for kind in ("videos", "audios", "texts", "speeds", "transitions", "canvases", "audio_fades",
                              "material_animations", "effects", "stickers", "filters", "video_effects", "masks")
    }
    cursor_us, elapsed = 0, 0.0
    for idx, (src, seconds) in enumerate(zip(visual_paths, durations_s), 1):
        material_id = _id()
        path = copy_asset(src, f"scene_{idx:02d}")
        elapsed += seconds
        end = round(elapsed * 1_000_000)
        duration = end - cursor_us
        kind = "video" if src.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"} else "photo"
        available = duration
        if kind == "video":
            # The editable source includes the outgoing cut handle. The track only
            # uses its spoken interval, so the handle never extends the timeline.
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,duration,avg_frame_rate,nb_frames", "-of", "json", str(root / path)],
                capture_output=True, timeout=20, check=True)
            stream, = json.loads(probe.stdout)["streams"]
            available = round(float(stream["duration"]) * 1_000_000)
            if (available + 1 < duration or (stream["width"], stream["height"]) != (width, height)
                    or Fraction(stream["avg_frame_rate"]) != fps
                    or abs(int(stream["nb_frames"]) * 1_000_000 / fps - available) > 1):
                raise ValueError("incompatible draft video")
        materials["videos"].append({
            "id": material_id, "type": kind, "path": path, "width": width, "height": height,
            "duration": available, "material_name": Path(path).name, "category_name": "local",
            "local_material_id": "", "crop_ratio": "free", "crop_scale": 1.0, "check_flag": 63487,
        })
        video["segments"].append(_segment("video", material_id, cursor_us, duration))
        cursor_us = end

    if audio_path is not None:
        path = copy_asset(audio_path, "voiceover")
        material_id = _id()
        materials["audios"].append({
            "id": material_id, "type": "extract_music", "path": path, "name": Path(path).name,
            "duration": cursor_us, "category_name": "local", "local_material_id": "", "wave_points": [],
        })
        audio["segments"].append(_segment("audio", material_id, 0, cursor_us))

    last_end = 0
    for cue in parse_srt_cues(srt_text):
        start, duration, title = cue["start_us"], cue["duration_us"], cue["text"]
        if start < last_end or start + duration > cursor_us + 1_000:
            raise ValueError("subtitle overlaps or extends past the video")
        last_end = min(start + duration, cursor_us)
        material_id = _id()
        style = {
            "range": [0, len(title)], "size": 7.5,
            "fill": {"alpha": 1.0, "content": {"solid": {"color": [1.0, 1.0, 1.0]}}},
            "strokes": [{"width": 0.07, "alpha": 1.0, "content": {"solid": {"color": [0.0, 0.0, 0.0]}}}],
        }
        materials["texts"].append({
            "id": material_id, "type": "subtitle", "alignment": 1, "font_size": 7.5,
            "line_max_width": 0.86, "force_apply_line_max_width": True, "global_alpha": 1.0,
            "content": json.dumps({"text": title, "styles": [style]}, ensure_ascii=False),
        })
        text["segments"].append(_segment("text", material_id, start, last_end - start))

    draft_id = str(uuid.uuid4()).upper()
    draft = {
        "id": draft_id, "name": draft_name, "version": 360000, "new_version": "110.0.0",
        "fps": fps, "duration": cursor_us, "config": {"maintrack_adsorb": True, "video_mute": False},
        "canvas_config": {"width": width, "height": height, "ratio": "16:9" if width > height else "9:16"},
        "keyframes": {k: [] for k in ("videos", "audios", "texts", "adjusts", "effects", "filters", "handwrites", "stickers")},
        "keyframe_graph_list": [], "relationships": [], "render_index_track_mode_on": True,
        "materials": materials, "tracks": [video, audio, text],
    }
    meta = {
        "draft_id": draft_id, "draft_name": draft_name, "tm_duration": cursor_us,
        "draft_fold_path": ".", "draft_root_path": "..", "draft_cover": "", "draft_new_version": "",
        "draft_materials": [{"type": n, "value": []} for n in (0, 1, 2, 3, 6, 7, 8)],
        "studio_standard": "GB-45438-2025",
    }
    content_path = atomic_write_text(root / "draft_content.json", json.dumps(draft, ensure_ascii=False, indent=2))
    meta_path = atomic_write_text(root / "draft_meta_info.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return {
        "draft_dir": str(root), "draft_content_path": str(content_path), "draft_meta_path": str(meta_path),
        "video_tracks": len(video["segments"]), "audio_tracks": len(audio["segments"]),
        "subtitle_cues": len(text["segments"]), "duration_s": cursor_us / 1_000_000,
    }
