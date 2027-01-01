"""Read evidence from the encoded master, never infer delivery success from the render command."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

from .accounts import VIDEO, is_pet
from .gates import AIComplianceGate, DISCLOSURE_STANDARD, EnterprisePIIGate, PetSafetyGate, PlatformComplianceGate
from .playbooks import CJK, ENGLISH
from .runtime import atomic_write_bytes


def disclosure_text(platform):
    mark = "AI-assisted visuals and narration" if platform in ENGLISH else "AI 辅助画面与配音"
    return f"{mark} ({DISCLOSURE_STANDARD})"


def comment_starter(platform, title):
    """A neutral first comment that asks about the viewer's own case. No reward, no off-platform call."""
    if platform in ENGLISH:
        return f'Which part of "{title}" would you check first?'
    if is_pet(platform):
        return "你家的小家伙也有过类似表现吗？欢迎说说当时周围的环境。"
    return f"关于「{title}」，你遇到过哪种情况？欢迎说说当时是怎么核对的。"


def paste_card(platform, paste):
    """The exact handoff text. Packs made before the first comment existed keep their old card."""
    card = f"# {paste['title']}\n\n{paste['body']}\n\n{' '.join(paste['tags'])}\n"
    if paste.get("comment"):
        card += f"\n## {'First comment' if platform in ENGLISH else '首评'}\n\n{paste['comment']}\n"
    return card


def _metadata_ok(report):
    tags = report.get("tags") or {}
    return (report.get("ok") is True and tags.get("ai_disclosure") == DISCLOSURE_STANDARD
            and tags.get("comment") == f"AI-Assisted visuals and narration ({DISCLOSURE_STANDARD})")


def _copy_ok(config, pack, script, card):
    """Recheck the actual handoff text, including fields added after storyboard approval."""
    platform = pack["platform"]
    paste = pack["paste_summary"]
    title, body = paste["title"], paste["body"]
    disclosure = disclosure_text(platform)
    if (pack.get("disclosure") != disclosure or disclosure not in body.splitlines()
            or script != f"# {title}\n\n{pack['script']}\n\n{disclosure}\n"
            or card != paste_card(platform, paste)):
        return False
    text = script + "\n" + card
    if (not EnterprisePIIGate(config.pii_blocklist_file).audit(text).passed
            or not PlatformComplianceGate().audit(text, platform=platform).passed):
        return False
    if is_pet(platform):
        return ("持续异常请咨询执业兽医" in body and PetSafetyGate().audit(text).passed)
    return platform not in ENGLISH or not CJK.search(text)


def _qc_ok(platform, checks):
    required = {"dimensions", "audio_stream", "duration", "loudness", "ducking", "ai_metadata",
                "motion", "subtitles", "prescreen", "cinema", "body_visual", "verdict", "three_tracks"}
    if platform in ENGLISH:
        required.add("english_ocr")
    return required.issubset(checks) and all(x is True for x in checks.values())


def digest(path):
    with Path(path).open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def probe_video(path):
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
                           capture_output=True, timeout=20, check=True)
    streams = json.loads(probe.stdout)["streams"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    video = [s for s in streams if s["codec_type"] == "video"]
    if len(audio) != 1 or len(video) != 1:
        raise ValueError("invalid_stream_count")
    v, a = video[0], audio[0]
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-threads", "1", "-i", str(path), "-vn",
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json", "-f", "null", "-"],
        capture_output=True, timeout=90, check=True,
    )
    match = re.search(rb'\{\s*"input_i".*?\}', result.stderr, re.S)
    if not match:
        raise ValueError("loudness_unavailable")
    levels = json.loads(match[0])
    loudness, peak = float(levels["input_i"]), float(levels["input_tp"])
    if not all(math.isfinite(v) for v in (loudness, peak)):
        raise ValueError("invalid_loudness")
    return dict(width=v["width"], height=v["height"], duration_seconds=float(v["duration"]),
                audio_duration=float(a["duration"]), audio_streams=len(audio),
                sample_rate=int(a["sample_rate"]), channels=int(a["channels"]),
                loudness_lufs=loudness, true_peak_dbtp=peak, sha256=digest(path))


def _action_sample(capture, scene, body):
    """Sample the first coded frame showing native source mid-action, clear of fade handles."""
    import cv2
    from .cinema_render import FPS, _ACTION_FRAMES, _ACTION_TAIL

    window = scene["motion_window"]
    offset = window["start_frame"]
    if (type(offset) is not int or offset < 0 or window["fps"] != FPS or window["frames"] != _ACTION_FRAMES
            or window["tail_frame"] != offset + _ACTION_TAIL or offset + _ACTION_FRAMES > round(body * FPS)
            or capture.get(cv2.CAP_PROP_FPS) != FPS):
        raise ValueError("motion_sample_window")
    frame_no = round(scene["start_s"] * FPS) + offset + _ACTION_TAIL // 2
    if not capture.set(cv2.CAP_PROP_POS_FRAMES, frame_no):
        raise ValueError("motion_sample_seek")
    ok, sample = capture.read()
    if not ok or capture.get(cv2.CAP_PROP_POS_FRAMES) != frame_no + 1:
        raise ValueError("motion_sample_seek")
    return sample


def _motion(path, scenes, transitions):
    import cv2

    folder = path.parent / "evidence"
    folder.mkdir(exist_ok=True)
    capture = cv2.VideoCapture(str(path))
    differences, cuts, previous, samples = [], [], None, []
    try:
        for i, scene in enumerate(scenes):
            crops = []
            for fraction in (0.25, 0.72):
                body = scene["duration_s"] - scene.get("outro_duration_s", 0)
                at = scene["start_s"] + body * fraction
                capture.set(cv2.CAP_PROP_POS_MSEC, at*1000)
                success, frame = capture.read()
                if not success:
                    raise ValueError("frame_decode_failed")
                # Measure the subject, excluding the header and subtitles.
                h, w = frame.shape[:2]
                crop = frame[round(h*.36):round(h*.63), round(w*.1):round(w*.9)]
                crops.append(cv2.resize(crop, (240, 120), interpolation=cv2.INTER_AREA))
                if len(crops) == 1:
                    # Keep the historic delta probes intact. Only the board VLM sees
                    # the exact action sample instead of a possibly stationary lead.
                    if scene.get("board") and scene.get("i2v"):
                        frame = _action_sample(capture, scene, body)
                    target = folder / f"shot_{i+1:02d}.png"
                    success, encoded = cv2.imencode(".png", frame)
                    if not success:
                        raise ValueError("frame_export_failed")
                    atomic_write_bytes(target, encoded.tobytes())
                    samples.append(str(target.relative_to(path.parent)))
            differences.append(round(float(cv2.absdiff(*crops).mean()), 3))
            if previous is not None:
                cuts.append(round(float(cv2.absdiff(previous, crops[0]).mean()), 3))
            previous = crops[-1]
    finally:
        capture.release()
    passed = len(set(transitions)) >= 3 and min(differences) >= 1.2 and min(cuts) >= 4
    return dict(passed=passed, frame_delta=differences, shot_delta=cuts, samples=samples,
                transitions=transitions, camera=[s["movement"] for s in scenes])


def _english_ocr_passed(report):
    """Require affirmative OCR evidence on the encoded master, independently of the source SRT."""
    return (isinstance(report, dict) and report.get("available") is True and report.get("warnings") == []
            and all(type(report.get(k)) is int for k in ("ocr_frames", "ocr_boxes", "ocr_cjk_chars"))
            and report["ocr_frames"] >= 5 and report["ocr_boxes"] > 0 and report["ocr_cjk_chars"] == 0)


def _action_evidence(scene, index):
    # Only portable filenames and reviewed measurements go to the handoff.
    return [{**{k: v for k, v in proof.items() if k != "feedback"},
             "strip": f"evidence/shot_{index+1:02d}_{j+1:02d}.triptych.png"}
            for j, proof in enumerate(scene["motion_reviews"])]


def _visible_tail(master, source, scene, account):
    """Check the last Wan frame against the finished master after grading, transitions and graphics."""
    import io
    from fractions import Fraction
    from PIL import Image, ImageChops, ImageStat
    from .cinema_render import FPS, _ACTION_FRAMES, _ACTION_TAIL, _GRADES, _fit_action
    from .comfy_client import WAN_FRAMES

    window = scene["motion_window"]
    start = window["start_frame"]
    body = round((scene["duration_s"] - scene.get("outro_duration_s", 0)) * FPS)
    if (type(start) is not int or start < 0 or window["fps"] != FPS or window["frames"] != _ACTION_FRAMES
            or window["tail_frame"] != start + _ACTION_TAIL or start + _ACTION_FRAMES > body):
        raise ValueError("master_tail_timing")
    index = round(scene["start_s"] * FPS) + start + _ACTION_TAIL
    # Regions inside each template's subject aperture, clear of caption and title bars.
    left, top, right, bottom = {
        "bilibili": (.37, .22, .90, .68), "douyin_pet": (.14, .22, .86, .56),
        "shipinhao": (.13, .29, .87, .45), "douyin_ai": (.12, .45, .88, .59),
        "youtube_shorts": (.12, .32, .88, .52),
    }.get(account, (.12, .35, .88, .56))
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=avg_frame_rate,r_frame_rate,width,height", "-of", "json", str(master)],
                           capture_output=True, timeout=20, check=True)
    info, = json.loads(probe.stdout)["streams"]
    if Fraction(info["avg_frame_rate"]) != FPS or Fraction(info["r_frame_rate"]) != FPS:
        raise ValueError("master_tail_timing")
    width, height = info["width"], info["height"]
    roi = (round(width*left), round(height*top), round(width*right), round(height*bottom))

    def crop(path, frame, filters=""):
        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "2", "-protocol_whitelist", "file",
             "-f", "mov", "-i", str(path), "-filter_threads", "1",
             "-vf", f"trim=start_frame={frame}:end_frame={frame+1},setpts=PTS-STARTPTS{filters}",
             "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
            check=True, capture_output=True, timeout=60)
        with Image.open(io.BytesIO(decoded.stdout), formats=("PNG",)) as image:
            if image.size != (width, height):
                raise ValueError("master_tail_decode")
            return image.crop(roi).convert("RGB")

    filters = f",{_fit_action(width, height)},format=yuv444p,{_GRADES[account]},format=yuv420p"
    expected = crop(source, WAN_FRAMES - 1, filters)
    displayed = crop(master, index)
    error = sum(ImageStat.Stat(ImageChops.difference(expected, displayed)).mean) / 3
    if error > 12 or ImageStat.Stat(displayed.convert("L")).stddev[0] < 4:
        raise ValueError("master_tail_not_visible")
    return dict(source_frame=WAN_FRAMES-1, master_frame=index, mean_error=round(error, 3), visible=True)


def _verified_board_track(scenes, shots, indices, draft, files, outro):
    """Bind a board timeline to the same ordered, approved editable assets."""
    from .cinema_render import FPS, OUTRO_SECONDS
    try:
        materials = draft["materials"]["videos"]
        segments, = [track["segments"] for track in draft["tracks"] if track["type"] == "video"]
        count = len(scenes) + int(outro)
        if (draft["fps"] != FPS or len(shots) != len(scenes)
                or not abs(draft["duration"] - scenes[-1]["end_s"] * 1e6) <= 1
                or len(segments) != count or len(materials) != count
                or len({m["id"] for m in materials}) != count):
            return False
        cursor = 0
        for i, (media, segment) in enumerate(zip(materials, segments)):
            if i == len(scenes):
                end = draft["duration"]
                sha = files["evidence/shot_outro.png"]
            else:
                end = round((scenes[i]["end_s"] - (OUTRO_SECONDS if outro and i == len(scenes)-1 else 0)) * 1e6)
                sha = shots[i]["asset"]["sha256"]
                if not abs(cursor - scenes[i]["start_s"] * 1e6) <= 1:
                    return False
            length = end - cursor
            video = i in indices
            ref = Path("assets") / f"scene_{i+1:02d}.{'mp4' if video else 'png'}"
            if (not sha or length <= 0 or Path(media["path"]) != ref
                    or files["jianying_draft/" + ref.as_posix()] != sha
                    or media["type"] != ("video" if video else "photo")
                    or segment["material_id"] != media["id"] or segment["speed"] != 1
                    or segment["visible"] is not True or segment["reverse"] is not False
                    or segment["clip"]["alpha"] != 1
                    or segment["source_timerange"] != {"start": 0, "duration": length}
                    or segment["target_timerange"] != {"start": cursor, "duration": length}
                    or (not video and media["duration"] != length)):
                return False
            cursor = end
        return cursor == draft["duration"]
    except (AttributeError, TypeError, KeyError, IndexError, ValueError, OverflowError):
        return False


def _verify_action_clips(root, pack, record, draft):
    """Bind accepted sources, their contact sheets, and the edited JianYing assets to the master."""
    from .cinema_render import FPS, motion_seconds, motion_window
    from .motion_review import approved_clips, motion_indices

    platform = pack["platform"]
    scenes = pack["scenes"]
    mode = pack.get("motion_mode", "acceptance")
    indices = motion_indices(platform, scenes, mode=mode)
    from . import scene_media, visual_sync
    demo = record.get("render_backend") == visual_sync.DEMO
    # Supplied footage also moves. It has its own proof and is never counted as a Wan shot.
    moving = indices | scene_media.framed(scenes)
    if demo or any("board" in s for s in scenes):
        from .jianying import verify_timeline
        result = verify_timeline(root, draft, scenes, pack["video"]["path"],
                                 (root / "captions.srt").read_text(encoding="utf-8"), outro=platform=="shipinhao")
        if result != record["draft_roundtrip"] or result != pack["jianying_draft"]["roundtrip"]:
            return False
        # Preserve the old proof chain for each approved original as well.
        draft = json.loads((root / "jianying_draft/sources.json").read_bytes())
        if not _verified_board_track(scenes, record["scene_manifest"]["scenes"], moving, draft,
                                     record["files"], platform == "shipinhao"):
            return False
        if (record["files"] != pack["visual_inventory"] or record["presenter"] != pack["video"]["presenter"]
                or not visual_sync.verified(platform, record) or not visual_sync.verified(platform, pack)
                or record["visual_sync"] != pack["visual_sync"] or record["retention"] != pack["retention"]
                or any(record.get(k) != pack.get(k) for k in ("schema_version", "scene_media"))
                or demo and not visual_sync.demo_metrics(platform, pack)):
            return False
    if (record.get("motion_mode", "acceptance") != mode
            or ("motion_mode" in pack and ((not indices and not demo) or len(indices) != pack.get("i2v_shots_count")))):
        return False
    shots = record["scene_manifest"]["scenes"]
    materials = draft["materials"]["videos"]
    segments = next(t["segments"] for t in draft["tracks"] if t["type"] == "video")
    if ({i for i, shot in enumerate(shots) if shot["motion"].get("clips")} != indices
            or {i for i, m in enumerate(materials) if m["type"] == "video"} != moving):
        return False
    expected = len(scenes) + int(platform == "shipinhao")
    if not indices:
        return not demo or (len(segments) == len(materials) == expected and len(shots) == len(scenes))
    if (len(shots) != len(scenes) or len(segments) != expected or len(materials) != expected
            or draft["fps"] != FPS or abs(draft["duration"] - scenes[-1]["end_s"] * 1e6) > 1):
        return False
    used = set()
    for i in indices:
        scene, shot, media, segment = scenes[i], shots[i], materials[i], segments[i]
        keyframe = Path(pack["frame_paths"][i])
        if (scene.get("start_pose_verified") is not True or keyframe.parent != root / "keyframes"
                or keyframe.resolve() != keyframe or not keyframe.is_file()
                or digest(keyframe) != scene.get("start_frame_sha256")):
            return False
        sources = approved_clips(root, scene, VIDEO[platform].landscape)
        duration = motion_seconds(scenes, record["visual_recipe"], i)
        if (len(sources) != 1 or shot["narration"] != scene["narration"]
                or scene["motion_window"] != motion_window(scene, record["visual_recipe"], i)
                or shot["motion"]["window"] != scene["motion_window"]
                or shot["motion"]["tail"] != _visible_tail(pack["video"]["path"], sources[0], scene, platform)
                or shot["motion"]["clips"] != _action_evidence(scene, i)):
            return False
        for clip in shot["motion"]["clips"]:
            if clip["sha256"] in used or record["files"].get(clip["strip"]) != clip["strip_sha256"]:
                return False
            used.add(clip["sha256"])
        edit = root / "motion" / f"edit_{i+1:02d}.mp4"
        ref = Path(media["path"])
        if (edit != Path(scene["motion_edit"]) or edit.resolve() != edit
                or digest(edit) != shot["asset"]["sha256"]
                or ref != Path(f"assets/scene_{i+1:02d}.mp4")
                or record["files"].get("jianying_draft/" + ref.as_posix()) != shot["asset"]["sha256"]
                or segment["material_id"] != media["id"] or segment["speed"] != 1
                or segment["source_timerange"] != {"start": 0, "duration": segment["target_timerange"]["duration"]}
                or abs(segment["target_timerange"]["start"] - scene["start_s"] * 1e6) > 1
                or abs(segment["target_timerange"]["duration"] - scene["duration_s"] * 1e6) > 1
                or abs(media["duration"] - duration * 1e6) > 1):
            return False
    return True


def review(platform, spec, scenes, visuals, movie, bgm, title):
    from ..body_visual_gate import delivery_verdict, evaluate_body_visual
    from ..cinema_delivery import validate_cinema_delivery
    from ..scene_manifest import build_scene_manifest, update_audio_timing
    from ..video_qc_prescreen import prescreen_video

    platform_name = "youtube" if platform == "youtube_shorts" else platform
    visuals = [Path(s.get("motion_edit") or s.get("media_edit") or p)
               for s, p in zip(scenes, visuals, strict=True)]
    shots = [dict(tts=s["narration"], txt=s["headline"], visual_asset=src.name) for src, s in zip(visuals, scenes)]
    visual_recipe = {"scene_asset_match": [dict(visual_source=p.name, match_reason=s["prompt"]) for p,s in zip(visuals, scenes)]}
    manifest = build_scene_manifest(shots, visual_recipe, {"platform": platform_name}, title)
    update_audio_timing(manifest, [s["duration_s"] for s in scenes])
    for i, (row, shot, path) in enumerate(zip(manifest["scenes"], scenes, visuals)):
        row["motion"].update(background=shot["movement"], subject=shot["movement"],
                             transition=movie["transitions"][i-1] if i else "opening")
        row["asset"].update(sha256=digest(path), provider=shot["source"])
        if shot.get("media_edit"):
            row["asset"]["kind"] = "video"
        if shot.get("motion_edit"):
            from .motion_review import approved_clips
            source, = approved_clips(Path(movie["path"]).parent, shot, VIDEO[platform].landscape)
            tail = _visible_tail(movie["path"], source, shot, platform)
            row["motion"].update(subject="wan22_action", clips=_action_evidence(shot, i),
                                 window=shot["motion_window"], tail=tail)
            row["asset"].update(provider="digital_24g_wan22", kind="video")
        row["audio"].update(start_seconds=shot["speech_start"], end_seconds=shot["speech_end"],
                            duration_seconds=shot["speech_end"] - shot["speech_start"])
    path = Path(movie["path"])
    probe = probe_video(path)
    motion = _motion(path, scenes, movie["transitions"])
    body = evaluate_body_visual(path, platform=platform_name)
    readability = body.get("subtitle_readability") or {}
    prescreen = prescreen_video(path, max_ocr_frames=5, sample_fps=2)
    subtitles = dict(passed=bool(readability.get("detected", 0) >= 3 and not readability.get("unreadable")
                                 and prescreen.get("ocr_boxes") and prescreen.get("ocr_frames")),
                     readability=readability)
    cinema = validate_cinema_delivery(manifest, probe, bgm, motion, subtitles, video_path=path)
    verdict = delivery_verdict(technical_passed=cinema.get("passed") is True, body_visual=body, manifest=manifest)
    metadata = AIComplianceGate.verify_media_metadata_preserved(path)
    checks = {
        "dimensions": (probe["width"], probe["height"]) == (spec["width"], spec["height"]),
        "audio_stream": probe["sample_rate"] == 44100 and probe["channels"] == 2,
        "duration": spec["min_seconds"] <= probe["duration_seconds"] <= spec["max_seconds"]
                    and abs(probe["duration_seconds"] - probe["audio_duration"]) <= .05
                    and abs(probe["duration_seconds"] - movie["duration_s"]) <= .05,
        "loudness": abs(probe["loudness_lufs"] + 14) <= 1.5 and probe["true_peak_dbtp"] <= 0,
        "ducking": movie["audio"].get("sidechaincompress") is True,
        "ai_metadata": _metadata_ok(metadata),
        "motion": motion["passed"], "subtitles": subtitles["passed"],
        "prescreen": bool(prescreen.get("available") and not prescreen.get("warnings")),
        "cinema": cinema["passed"], "body_visual": body["passed"], "verdict": verdict["passed"],
    }
    if spec["language"] == "en":
        checks["english_ocr"] = _english_ocr_passed(prescreen)
    return dict(probe=probe, cinema=cinema, body_visual=body, scene_manifest=manifest,
                qc_prescreen=prescreen, qc=checks, metadata_preserved=metadata, evidence=motion["samples"])


def capture_outro(movie):
    """Extract a still from the deliverable, not the pre-encode graphics."""
    import cv2

    path = Path(movie["path"])
    info = movie["outro"]
    capture = cv2.VideoCapture(str(path))
    try:
        capture.set(cv2.CAP_PROP_POS_MSEC, (info["start"] + movie["duration_s"]) * 500)
        ok, frame = capture.read()
        if not ok:
            raise ValueError("outro_not_decoded")
        ok, png = cv2.imencode(".png", frame)
        if not ok:
            raise ValueError("outro_not_encoded")
    finally:
        capture.release()
    folder = path.parent / "evidence"
    if folder.is_symlink():
        raise ValueError("unsafe_media_folder")
    folder.mkdir(exist_ok=True)
    atomic_write_bytes(folder / "shot_outro.png", png.tobytes())
    side = info["side"]
    return dict(outro_qr_embedded=bool(side), outro_qr_size=[side, side],
                outro_duration_s=round(movie["duration_s"]-info["start"], 6),
                outro_evidence="evidence/shot_outro.png")


def _verify_outro(config, pack, record, root, end_us):
    """Require the actual official square in the encoded video, not just a receipt flag."""
    from PIL import Image, ImageChops, ImageStat
    from .cinema_render import OUTRO_SECONDS, QR_SIDE, official_qr
    from .draft_media import official_target, _qr_target
    import cv2

    qr_file = config.wechat_mp_qr_file
    has_qr = bool(qr_file and qr_file.is_file())
    expected = dict(outro_qr_embedded=has_qr, outro_qr_size=[QR_SIDE, QR_SIDE] if has_qr else [0, 0],
                    outro_duration_s=OUTRO_SECONDS, outro_evidence="evidence/shot_outro.png")
    if any(pack.get(k) != v or record.get(k) != v for k, v in expected.items()):
        return False
    source = Path(pack["video"]["path"])
    start = record["probe"]["duration_seconds"] - OUTRO_SECONDS
    if end_us > start * 1e6 or expected["outro_evidence"] not in record["files"]:
        return False
    with Image.open(root / expected["outro_evidence"]) as still:
        evidence = still.convert("RGB")
    try:
        target = official_target(config)
        original = official_qr(qr_file)
    except (OSError, ValueError):
        return False
    capture = cv2.VideoCapture(str(source))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            return False
        previous = -1
        for offset in (.12, OUTRO_SECONDS/2, OUTRO_SECONDS - .12):
            index = round((start + offset) * fps)
            if index <= previous or not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                return False
            ok, frame = capture.read()
            # The decoder reports the next frame index after read(). A failed
            # seek must not turn three time points into adjacent frames.
            if not ok or capture.get(cv2.CAP_PROP_POS_FRAMES) != index + 1:
                return False
            previous = index
            image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            if max(ImageStat.Stat(ImageChops.difference(image, evidence)).mean) > 3:
                return False
            left, top = (image.width - QR_SIDE)//2, (image.height - QR_SIDE)//2
            square = image.crop((left, top, left + QR_SIDE, top + QR_SIDE))
            if max(ImageStat.Stat(ImageChops.difference(square, original)).mean) > 12:
                return False
            try:
                if _qr_target(square) != target:
                    return False
            except ValueError:
                return False
    finally:
        capture.release()
    return True


def inventory(root: Path, movie: Path) -> dict[str, str]:
    """Keep the digest table portable. Include every editable source, not the mutable receipt."""
    files = [movie, *(root / name for name in ("cover.png", "cover.review.json", "script.md",
                                              "captions.srt", "发布粘贴卡.md"))]
    for folder, pattern in (("evidence", "shot_*.png"), ("jianying_draft", "*")):
        if (root/folder).is_symlink():
            raise ValueError("unsafe_media_folder")
        for item in sorted((root/folder).rglob(pattern)):
            if item.is_symlink():
                raise ValueError("unsafe_media_file")
            if item.is_file():
                files.append(item)
    if any(p.is_symlink() or not p.is_file() or not p.stat().st_size for p in files):
        raise ValueError("missing_media_file")
    return {str(p.relative_to(root)): digest(p) for p in files}


def _script_ok(pack, lines):
    """Revalidate the prepared claim basis. Never reclassify a lost component as an example."""
    from .playbooks import validate_script

    scenes = pack["scenes"]
    for scene in scenes:
        item = scene.get("component")
        if (not isinstance(item, dict) or item.get("basis") not in ("demo", "fact", "example")
                or not item.items() <= scene.get("board", {}).items()):
            return False
    summary = pack["paste_summary"]
    title, subtitle = summary["title"], summary["body"].split("\n", 1)[0]
    if not title.strip() or not subtitle.strip():
        return False
    return validate_script(pack["platform"], pack["topic"], lines, scenes=scenes,
                           title=title, subtitle=subtitle).get("passed") is True


def final_video_check(config, pack):
    """Re-open the exact files destined for manual archiving. Missing or changed proof blocks handoff."""
    from .cinema_render import remotion_complete, validate_recipe
    from .jianying import parse_srt_cues
    from .music import validate_match
    from .playbooks import get_playbook
    from .runtime import assert_in_workspace

    failures = []
    try:
        platform = pack["platform"]
        spec = get_playbook(platform)
        if pack.get("offline_only") or not pack.get("ok") or not pack.get("gate_passed"):
            return {"passed": False, "failures": ["unqualified_pack"]}
        if not remotion_complete(pack["video"]):
            return {"passed": False, "failures": ["remotion_preview_only"]}
        root = assert_in_workspace(pack["pack_dir"], config)
        if root.is_symlink() or root.parent != (config.video_dir / platform).resolve():
            raise ValueError("invalid_pack_directory")
        target = root / ("feature_16x9.mp4" if VIDEO[platform].landscape else "short_9x16.mp4")
        evidence_path = root/"cinema_evidence.json"
        if evidence_path.is_symlink() or digest(evidence_path) != pack["evidence_sha256"]:
            raise ValueError("invalid_evidence")
        record = json.loads(evidence_path.read_text(encoding="utf-8"))
        from . import director, gpu_worker
        if gpu_worker.telemetry(record) != gpu_worker.telemetry(pack):
            failures.append("render_metrics_mismatch")
        if any(k in record or k in pack for k in ("bible", "director_digest")):
            director.validate(pack, platform)
            if record.get("director_digest") != pack["director_digest"] or record.get("bible") != pack["bible"]:
                failures.append("director_evidence_mismatch")
        if not remotion_complete(record):
            failures.append("remotion_preview_only")
        if record["files"] != inventory(root, target):
            failures.append("media_digest_mismatch")
        for key, expected in ((pack["video"]["path"], target), (pack["captions_path"], root/"captions.srt"),
                              (pack["cover_path"], root/"cover.png"), (pack["script_path"], root/"script.md"),
                              (pack["jianying_draft"]["draft_dir"], root/"jianying_draft"),
                              (pack["paste_card_path"], root/"发布粘贴卡.md")):
            if Path(key) != expected:
                failures.append("media_path_mismatch")
                break
        for k in ("cinema", "body_visual", "transitions", "visual_recipe", "renderer", "voice", "bgm", "platform", "qc", "probe"):
            if record[k] != pack[k]:
                failures.append(k + "_mismatch")
        if not _qc_ok(platform, record["qc"]):
            failures.append("failed_video_qc")
        if not all(record[k].get("passed") is True for k in ("cinema", "body_visual")):
            failures.append("cinema_gate_failed")
        probe = probe_video(target)
        if probe != record["probe"] or record["cinema"]["video_probe"] != probe:
            failures.append("video_changed")
        if (probe["width"], probe["height"]) != (spec["width"], spec["height"]):
            failures.append("invalid_dimensions")
        if not spec["min_seconds"] <= probe["duration_seconds"] <= spec["max_seconds"]:
            failures.append("invalid_duration")
        if (probe["sample_rate"], probe["channels"]) != (44100, 2) or abs(probe["loudness_lufs"] + 14) > 1.5:
            failures.append("audio_out_of_spec")
        if (record["audio"].get("sidechaincompress") is not True or record["bgm"]["category"] != spec["bgm"]
                or not all(record["bgm"].get(k) for k in ("license", "sha256", "source", "fit_reason", "id"))):
            failures.append("invalid_music")
        shots = record["scene_manifest"]["scenes"]
        recipe = record["visual_recipe"]
        try:
            validate_recipe(recipe, spec)
        except ValueError:
            failures.append("invalid_visual_recipe")
        else:
            cuts, moves = recipe["transitions"], recipe["camera_moves"]
            if (recipe != pack["video"]["visual_recipe"] or recipe["bgm_mood"] != record["bgm"]["category"]
                    or record["transitions"] != [cuts[i % len(cuts)] for i in range(len(shots) - 1)]
                    or [s["motion"]["background"] for s in shots] != [moves[i % len(moves)] for i in range(len(shots))]):
                failures.append("visual_recipe_mismatch")
        lines = [s["narration"] for s in shots]
        if (not validate_match(record["bgm"], pack["topic"], "\n".join(lines))
                or record["bgm"]["bgm_match_reason"] != pack.get("bgm_match_reason")):
            failures.append("music_mood_mismatch")
        if not _script_ok(pack, lines):
            failures.append("script_contract")
        if not all(len(record["audio"][key]) == len(lines)
                   and all(type(db) in (float, int) and math.isfinite(db) and db >= floor for db in record["audio"][key])
                   for key, floor in (("voice_check", -40), ("music_check", -65))):
            failures.append("missing_audio_evidence")
        if not record["cinema"]["motion_evidence"]["passed"] or len(set(record["transitions"])) < 3 or (
            len(record["transitions"]) != len(shots)-1 or len(record["evidence"]) != len(shots)
        ):
            failures.append("missing_motion_evidence")
        if not record["cinema"]["subtitle_evidence"]["passed"]:
            failures.append("subtitle_unreadable")
        draft = json.loads((root/"jianying_draft/draft_content.json").read_text(encoding="utf-8"))
        if not _verify_action_clips(root, pack, record, draft):
            failures.append("motion_evidence_mismatch")
        canvas = draft["canvas_config"]
        if (canvas["width"], canvas["height"]) != (probe["width"], probe["height"]):
            failures.append("draft_canvas_mismatch")
        if {t["type"] for t in draft["tracks"] if t["segments"]} != {"video", "audio", "text"}:
            failures.append("draft_incomplete")
        for group in ("videos", "audios"):
            for media in draft["materials"][group]:
                ref = Path(media["path"])
                if ref.is_absolute() or ".." in ref.parts or "jianying_draft/" + ref.as_posix() not in record["files"]:
                    failures.append("draft_asset_missing")
        script = (root/"script.md").read_text(encoding="utf-8")
        card = (root/"发布粘贴卡.md").read_text(encoding="utf-8")
        if not _copy_ok(config, pack, script, card):
            failures.append("handoff_copy_invalid")
        srt = (root/"captions.srt").read_text(encoding="utf-8")
        cues = parse_srt_cues(srt)
        if not cues or cues[-1]["start_us"] + cues[-1]["duration_us"] > probe["duration_seconds"] * 1e6:
            failures.append("caption_timing")
        elif platform == "shipinhao" and not _verify_outro(
                config, pack, record, root, cues[-1]["start_us"] + cues[-1]["duration_us"]):
            failures.append("outro_not_verified")
        spoken = "\n".join(lines)
        if (spoken != pack["script"] or spoken not in script or
                "".join(spoken.split()) != "".join("".join(c["text"] for c in cues).split())):
            failures.append("script_caption_mismatch")
        from .voice import verified_take
        if not verified_take(config, spec, pack, record):
            failures.append("voice_mismatch")
        if spec["language"] == "en":
            if CJK.search(script + srt):
                failures.append("non_english_media")
            if not _english_ocr_passed(pack.get("qc_prescreen")):
                failures.append("english_ocr_failed")
        if platform == "bilibili" and not all(t in spoken for t in ("弹幕", "三连")):
            failures.append("cta_missing")
        if pack["mode"] != "manual-handoff" or not _metadata_ok(AIComplianceGate.verify_media_metadata_preserved(target)):
            failures.append("invalid_delivery")
    except Exception as exc:
        failures.append(f"media_evidence_invalid:{type(exc).__name__}")
    return {"passed": not failures, "failures": failures}
