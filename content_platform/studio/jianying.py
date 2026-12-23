"""Pure-Python native JianYing / CapCut multi-track draft exporter (`draft_content.json` + assets)."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

_SRT_TS_RE = re.compile(r"(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)")


def _ts_to_us(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)) * 1000


def parse_srt_cues(srt_text: str) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\r?\n\r?\n", srt_text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 3:
            continue
        m = _SRT_TS_RE.search(lines[1])
        if not m:
            continue
        start_us = _ts_to_us(*m.groups()[:4])
        end_us = _ts_to_us(*m.groups()[4:])
        text = " ".join(lines[2:])
        cues.append({"start_us": start_us, "duration_us": max(200_000, end_us - start_us), "text": text})
    return cues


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
) -> dict[str, Any]:
    """Generate a self-contained JianYing Pro multi-track draft folder ready for OneDrive & 1-min edit."""
    root = Path(draft_dir)
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    video_materials: list[dict[str, Any]] = []
    video_segments: list[dict[str, Any]] = []
    cursor_us = 0
    for idx, (src_path, dur_s) in enumerate(zip(visual_paths, durations_s), 1):
        mat_id = uuid.uuid4().hex.upper()
        copied = assets_dir / f"scene_{idx:02d}{src_path.suffix.lower() or '.png'}"
        if src_path.is_file():
            shutil.copy2(src_path, copied)
        dur_us = int(max(1.0, dur_s) * 1_000_000)
        is_video = copied.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}
        video_materials.append(
            {
                "id": mat_id,
                "type": "video" if is_video else "photo",
                "path": f"./assets/{copied.name}",
                "width": width,
                "height": height,
                "duration": dur_us,
                "material_name": copied.name,
            }
        )
        video_segments.append(
            {
                "id": uuid.uuid4().hex.upper(),
                "material_id": mat_id,
                "target_timerange": {"start": cursor_us, "duration": dur_us},
                "source_timerange": {"start": 0, "duration": dur_us},
                "clip": {"scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": 0.0}},
                "volume": 0.0 if is_video else 1.0,
            }
        )
        cursor_us += dur_us

    total_us = max(1_000_000, cursor_us)
    audio_materials: list[dict[str, Any]] = []
    audio_segments: list[dict[str, Any]] = []
    if audio_path and audio_path.is_file():
        aud_copy = assets_dir / audio_path.name
        shutil.copy2(audio_path, aud_copy)
        aud_id = uuid.uuid4().hex.upper()
        audio_materials.append(
            {
                "id": aud_id,
                "type": "extract_music",
                "path": f"./assets/{aud_copy.name}",
                "duration": total_us,
                "name": aud_copy.name,
            }
        )
        audio_segments.append(
            {
                "id": uuid.uuid4().hex.upper(),
                "material_id": aud_id,
                "target_timerange": {"start": 0, "duration": total_us},
                "source_timerange": {"start": 0, "duration": total_us},
                "volume": 1.0,
            }
        )

    text_materials: list[dict[str, Any]] = []
    text_segments: list[dict[str, Any]] = []
    for cue in parse_srt_cues(srt_text):
        txt_id = uuid.uuid4().hex.upper()
        text_materials.append(
            {
                "id": txt_id,
                "type": "subtitle",
                "content": json.dumps({"text": cue["text"], "styles": [{"fill": {"content": {"solid": {"color": [1.0, 1.0, 1.0]}}}}]}, ensure_ascii=False),
                "font_size": 7.5,
                "alignment": 1,
            }
        )
        text_segments.append(
            {
                "id": uuid.uuid4().hex.upper(),
                "material_id": txt_id,
                "target_timerange": {"start": cue["start_us"], "duration": cue["duration_us"]},
                "clip": {"transform": {"x": 0.0, "y": -0.68}, "scale": {"x": 1.0, "y": 1.0}},
            }
        )

    draft_id = str(uuid.uuid4()).upper()
    draft_content = {
        "id": draft_id,
        "name": draft_name,
        "version": 360000,
        "fps": 30,
        "duration": total_us,
        "canvas_config": {"width": width, "height": height, "ratio": "9:16"},
        "materials": {
            "videos": video_materials,
            "audios": audio_materials,
            "texts": text_materials,
        },
        "tracks": [
            {"id": uuid.uuid4().hex.upper(), "type": "video", "segments": video_segments},
            {"id": uuid.uuid4().hex.upper(), "type": "audio", "segments": audio_segments},
            {"id": uuid.uuid4().hex.upper(), "type": "text", "segments": text_segments},
        ],
    }
    draft_meta = {
        "draft_id": draft_id,
        "draft_name": draft_name,
        "tm_duration": total_us,
        "draft_fold_path": str(root),
        "studio_standard": "GB-45438-2025",
    }
    content_path = root / "draft_content.json"
    meta_path = root / "draft_meta_info.json"
    content_path.write_text(json.dumps(draft_content, ensure_ascii=False, indent=2), encoding="utf-8")
    meta_path.write_text(json.dumps(draft_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "draft_dir": str(root),
        "draft_content_path": str(content_path),
        "draft_meta_path": str(meta_path),
        "video_tracks": len(video_segments),
        "audio_tracks": len(audio_segments),
        "subtitle_cues": len(text_segments),
        "duration_s": round(total_us / 1_000_000, 2),
    }
