"""Portable, multi-track JianYing projects. Timelines are in microseconds."""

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

STEMS = (("voice_check.wav", "voiceover", "人声"), ("music_check.wav", "music", "配乐"), ("ui.wav", "effects", "音效"))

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
    clean_video: Path | None = None,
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
        if source.is_symlink() or not source.is_file():
            raise ValueError("invalid draft material")
        target = assets / (stem + source.suffix.lower())
        if target.is_symlink():
            raise ValueError("draft assets must not be symbolic links")
        shutil.copyfile(source, target)
        return f"./assets/{target.name}"

    video, text = _track("video", "画面"), _track("text", "字幕")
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

    audio_tracks = []
    stems = [(audio_path, "voiceover", "配音")] if audio_path else []
    if clean_video is not None:
        if audio_path is not None:
            raise ValueError("mixed_audio_with_stems")
        # Keep original, approved photo and Wan sources in a separate manifest.
        # The timeline itself references only the actual, caption-free picture.
        sources = dict(fps=fps, duration=cursor_us, tracks=[video], materials=dict(videos=materials["videos"]))
        atomic_write_text(root / "sources.json", json.dumps(sources, ensure_ascii=False))
        path = copy_asset(clean_video, "picture")
        material_id = _id()
        materials["videos"] = [
            dict(id=material_id, type="video", path=path, width=width, height=height,
                 duration=cursor_us, material_name=Path(path).name, category_name="local",
                 local_material_id="", crop_ratio="free", crop_scale=1.0, check_flag=63487)]
        for seg in video["segments"]:
            seg["material_id"] = material_id
            seg["source_timerange"] = seg["target_timerange"].copy()
        stems = [(clean_video.parent / filename, stem, title) for filename, stem, title in STEMS]
    for source, stem, title in stems:
        audio = _track("audio", title)
        audio_tracks.append(audio)
        path = copy_asset(source, stem)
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
        "materials": materials, "tracks": [video, *audio_tracks, text] if audio_tracks else [video, _track("audio", "配音"), text],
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
        "video_tracks": len(video["segments"]), "audio_tracks": len(audio_tracks),
        "subtitle_cues": len(text["segments"]), "duration_s": cursor_us / 1_000_000,
    }


def verify_timeline(root, draft, scenes, master, srt, *, outro=False):
    """Inspect the actual edit, then re-encode its picture at every scene's keyframes.

    A portable FFmpeg round trip, not a claim that a desktop editor was launched.
    Every cut must map exactly to the same frame of the continuous clean reel.
    """
    import wave

    from .cinema_render import FPS, OUTRO_SECONDS
    from .cinema_review import digest

    tracks = draft["tracks"]
    video, *audio, subtitles = tracks
    if ([track["type"] for track in tracks] != ["video", "audio", "audio", "audio", "text"]
            or any(t["attribute"] != 0 or t["flag"] != 0 for t in tracks)
            or draft["fps"] != FPS or draft["duration"] != round(scenes[-1]["end_s"] * 1e6)):
        raise ValueError("draft_tracks")
    duration = draft["duration"]
    materials = draft["materials"]
    media, = materials["videos"]
    assets = root / "jianying_draft" / "assets"
    picture = assets / "picture.mp4"
    if (picture.is_symlink() or assets.is_symlink() or assets.parent.is_symlink() or Path(media["path"]) != Path("assets/picture.mp4")
            or media["type"] != "video" or media["duration"] != duration
            or any(media[k] != draft["canvas_config"][k] for k in ("width", "height"))
            or digest(picture) != digest(root / "clean.mp4")):
        raise ValueError("draft_picture")
    ends = [round(s["end_s"] * 1e6) for s in scenes]
    if outro:
        ends.insert(-1, duration - round(OUTRO_SECONDS * 1e6))
    cursor = 0
    probes = []
    for seg, end in zip(video["segments"], ends, strict=True):
        target = dict(start=cursor, duration=end-cursor)
        normal = _segment("video", media["id"], cursor, end-cursor)
        if (end <= cursor or seg["source_timerange"] != target or seg["target_timerange"] != target
                or any(seg.get(key) != value for key, value in normal.items()
                       if key not in ("id", "source_timerange"))):
            raise ValueError("draft_video_segment")
        probes.extend(round((cursor + fraction * (end - cursor)) * FPS / 1e6) for fraction in (.25, .72))
        cursor = end
    for track, item, (source, stem, name) in zip(audio, materials["audios"], STEMS, strict=True):
        seg, = track["segments"]
        path = assets / (stem + ".wav")
        normal = _segment("audio", item["id"], 0, duration)
        if (track["name"] != name or Path(item["path"]) != Path("assets") / path.name or path.is_symlink()
                or digest(path) != digest(root / source) or item["duration"] != duration
                or any(seg.get(k) != v for k, v in normal.items() if k != "id")):
            raise ValueError("draft_audio_track")
        with wave.open(str(path), "rb") as wav:
            if (wav.getframerate() != 44100 or wav.getnchannels() not in (1, 2) or wav.getsampwidth() != 2
                    or abs(wav.getnframes() - duration*44100/1e6) > 1 or not any(wav.readframes(wav.getnframes()))):
                raise ValueError("draft_audio_signal")
    cues = parse_srt_cues(srt)
    if not cues:
        raise ValueError("draft_no_captions")
    for seg, item, cue in zip(subtitles["segments"], materials["texts"], cues, strict=True):
        if (seg["material_id"] != item["id"] or not seg["visible"] or item["type"] != "subtitle"
                or json.loads(item["content"])["text"] != cue["text"]
                or seg["target_timerange"] != dict(start=cue["start_us"], duration=cue["duration_us"])):
            raise ValueError("draft_caption")
    return _roundtrip(picture, master, media, probes, FPS, duration, outro)


def _roundtrip(picture, master, media, probes, fps, duration, outro):
    """Re-encode selected frames, then compare the decoded teaching region with the master."""
    import tempfile

    import cv2
    from .cinema_render import caption_band, caption_origin
    from .cinema_review import digest

    width, height = media["width"], media["height"]
    check = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_entries",
         "stream=codec_type,nb_frames,avg_frame_rate,width,height", "-of", "json", str(picture)],
        capture_output=True, timeout=20, check=True)
    stream, = json.loads(check.stdout)["streams"]
    if (stream["codec_type"] != "video" or Fraction(stream["avg_frame_rate"]) != fps
            or (stream["width"], stream["height"]) != (width, height)
            or int(stream["nb_frames"]) != round(duration * fps / 1e6)):
        raise ValueError("draft_picture_geometry")

    band = caption_band(width, height)
    line = caption_origin(height, width, band)
    cuts = "+".join(f"eq(n,{n})" for n in probes)
    with tempfile.TemporaryDirectory(dir=picture.parent.parent.parent) as folder:
        reencoded = Path(folder) / "keyframes.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", "-protocol_whitelist", "file",
             "-i", str(picture), "-an", "-vf", f"select='{cuts}',setpts=N/({fps}*TB)", "-c:v", "libx264",
             "-crf", "17", "-threads", "2", "-preset", "veryfast", str(reencoded)],
            check=True, capture_output=True, timeout=150)
        samples, original = cv2.VideoCapture(str(reencoded)), cv2.VideoCapture(str(master))
        errors, separated = [], 0
        try:
            for i, n in enumerate(probes):
                ok, edit = samples.read()
                original.set(cv2.CAP_PROP_POS_FRAMES, n)
                good, target = original.read()
                if not ok or not good or original.get(cv2.CAP_PROP_POS_FRAMES) != n+1:
                    raise ValueError("draft_frame_seek")
                delta = cv2.absdiff(edit, target)
                is_card = outro and i >= len(probes)-2
                region = delta if is_card else delta[:line]
                error = float(region.mean())
                # Reject a lost card even when the rest of the background is intact.
                if error > 5 or cv2.resize(region, (8, 8), interpolation=cv2.INTER_AREA).mean(axis=2).max() > 15:
                    raise ValueError("draft_frame_mismatch")
                errors.append(round(error, 4))
                if not is_card and float(delta[line:line+band].mean()) > 1.5:
                    separated += 1
        finally:
            samples.release()
            original.release()
    if not separated:
        raise ValueError("draft_caption_not_separate")
    return dict(method="ffmpeg_timeline_keyframes", frames=probes, mean_errors=errors,
                caption_differences=separated, picture=digest(picture), master=digest(master), passed=True)


def export_external_pack(config, pack_root, output):
    """A copy for an outside editor: finished picture, licensed sound and captions, and nothing else.

    The delivery keeps its own draft, `sources.json` and every original. This only reads from it.
    """
    from .cinema_review import digest
    from .gates import DISCLOSURE_STANDARD, AIComplianceGate, EnterprisePIIGate
    from .runtime import assert_in_workspace

    root, output = assert_in_workspace(pack_root, config), assert_in_workspace(output, config)
    if root.is_symlink() or output.exists() or output.is_symlink() or output == root or root in output.parents:
        raise ValueError("external_pack_target")
    assets = root / "jianying_draft/assets"
    record = json.loads((root / "cinema_evidence.json").read_bytes())
    music = record["bgm"]
    if not all(isinstance(music.get(k), str) and music[k].strip() for k in ("source", "license")):
        raise ValueError("external_music_license")
    sound = {name + ".wav": ({k: music[k] for k in ("source", "license")} if name == "music"
                             else dict(source="produced for this film", license="own")) for _, name, _ in STEMS}
    for name in ("picture.mp4", *sound):
        path = assets / name
        # Only bytes that passed the final review may leave.
        if path.is_symlink() or not path.is_file() or digest(path) != record["files"]["jianying_draft/assets/" + name]:
            raise ValueError("external_pack_source")
    privacy = EnterprisePIIGate(config.pii_blocklist_file)
    cues = [dict(cue, text=privacy.redact(cue["text"])) for cue in
            parse_srt_cues((root / "captions.srt").read_text(encoding="utf-8"))]
    if not cues or not privacy.audit("\n".join(c["text"] for c in cues)).passed:
        raise ValueError("external_captions")

    output.mkdir(parents=True)
    try:
        # Write the label again, then read it back from the new file. A copy or re-encode can lose it.
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file", "-i", str(assets / "picture.mp4"),
             "-map", "0:v:0", "-c", "copy",
             *AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag="AI-Assisted visuals (GB 45438-2025)"),
             str(output / "picture.mp4")], check=True, capture_output=True, timeout=120)
        tags = AIComplianceGate.verify_media_metadata_preserved(output / "picture.mp4").get("tags") or {}
        if tags.get("ai_disclosure") != DISCLOSURE_STANDARD or "GB 45438-2025" not in tags.get("comment", ""):
            raise ValueError("external_disclosure_missing")
        for name in sound:
            shutil.copyfile(assets / name, output / name)
        atomic_write_text(output / "captions.json", json.dumps(cues, ensure_ascii=False, indent=2))
        files = {p.name: digest(p) for p in sorted(output.iterdir())}
        atomic_write_text(output / "pack.json", json.dumps(dict(
            schema_version=1, disclosure="GB 45438-2025", files=files, audio=sound), ensure_ascii=False, indent=2))
        if (any(p.is_symlink() or not p.is_file() for p in output.iterdir())
                or {p.name for p in output.iterdir()} != {"picture.mp4", "captions.json", "pack.json", *sound}):
            raise ValueError("external_pack_contents")
    except BaseException:
        shutil.rmtree(output)
        raise
    return dict(path=str(output), files=sorted(files))
