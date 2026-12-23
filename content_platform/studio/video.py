"""Dynamic Pet & Explainer 9:16 video factory: IP sheets, stock B-roll, Ken Burns, TTS timing, JianYing draft & CV QC."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import struct
import subprocess
import urllib.parse
import urllib.request
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from .cards import _encode_solid_png, inject_png_text_metadata
from .config import StudioConfig, assert_not_in_kmm_dir, load_env_key_values
from .gates import AIComplianceGate, run_all_gates
from .jianying import export_jianying_draft

DEFAULT_PET_IP_PROFILES: dict[str, dict[str, Any]] = {
    "tuanzi_orange_cat": {
        "id": "tuanzi_orange_cat",
        "name": "橘猫团子",
        "species": "cat",
        "voice": "zh-CN-XiaoyiNeural",
        "visual_anchor": "Fluffy ginger-white tabby cat wearing a tiny navy bandana, warm sunlit apartment floor, consistent 3D stylized illustration, zero real-human face",
        "palette": ["#F59E0B", "#FFFBEB", "#1E293B"],
        "stock_query": "orange cat home cute",
        "personality": "好奇心旺盛、讲究科学喂养的小管家",
    },
    "doubao_corgi": {
        "id": "doubao_corgi",
        "name": "柯基豆包",
        "species": "dog",
        "voice": "zh-CN-YunxiNeural",
        "visual_anchor": "Cheerful tri-color Pembroke Welsh Corgi wearing miniature aviator goggles on headband, cozy grass park daylight, consistent stylized 3D look, zero real-human face",
        "palette": ["#D97706", "#ECFDF5", "#0F172A"],
        "stock_query": "corgi dog park cute",
        "personality": "稳重、爱散步、擅长拆解常见养狗误区",
    },
}


def load_pet_ip_profiles(config: StudioConfig) -> dict[str, dict[str, Any]]:
    profiles = dict(DEFAULT_PET_IP_PROFILES)
    if config.pet_profiles_file and config.pet_profiles_file.is_file():
        try:
            loaded = json.loads(config.pet_profiles_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                profiles.update(loaded)
        except (OSError, ValueError):
            pass
    return profiles


def ensure_pet_ip_sheet(config: StudioConfig, pet: dict[str, Any]) -> str:
    """Create and persist a fixed reference character sheet PNG for consistent Pet IP identity."""
    config.ensure_workspace()
    sheet_path = assert_not_in_kmm_dir(config.pet_sheets_dir / f"{pet['id']}_sheet.png", config)
    if sheet_path.is_file() and sheet_path.stat().st_size > 1000:
        return str(sheet_path)

    meta = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Pet-IP": str(pet["id"])}
    try:
        from PIL import Image, ImageDraw, ImageFont
        from io import BytesIO

        img = Image.new("RGB", (1024, 512), color=(250, 247, 242))
        draw = ImageDraw.Draw(img)
        font_path = next(
            (p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc") if Path(p).is_file()),
            None,
        )
        fb = ImageFont.truetype(font_path, 38) if font_path else ImageFont.load_default()
        fs = ImageFont.truetype(font_path, 22) if font_path else ImageFont.load_default()
        draw.rectangle([28, 28, 996, 112], fill=(217, 93, 57))
        draw.text((48, 48), f"虚拟萌宠 IP 角色设定卡｜{pet['name']} ({pet['id']})", fill=(255, 255, 255), font=fb)
        draw.text((48, 152), f"性格定位：{pet.get('personality', '')}", fill=(30, 41, 59), font=fs)
        draw.text((48, 210), f"固定视觉锚点：{str(pet.get('visual_anchor', ''))[:58]}", fill=(51, 65, 85), font=fs)
        draw.text((48, 268), f"配音角色：{pet.get('voice', '')} · 配色：{', '.join(pet.get('palette') or [])}", fill=(51, 65, 85), font=fs)
        draw.text((48, 430), "GB 45438-2025 · 一致性角色基准卡（禁止替换真人出镜）", fill=(100, 116, 139), font=fs)
        buf = BytesIO()
        img.save(buf, format="PNG")
        sheet_path.write_bytes(inject_png_text_metadata(buf.getvalue(), meta))
    except Exception:
        sheet_path.write_bytes(_encode_solid_png(1024, 512, (250, 247, 242), meta))
    return str(sheet_path)


def _fetch_stock_pet_clip(config: StudioConfig, query: str, out_mp4: Path) -> dict[str, Any]:
    """Fetch one royalty-free vertical Pexels or Pixabay video clip if API keys are configured."""
    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip() or load_env_key_values(config.pexels_env_file).get("PEXELS_API_KEY", "")
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip() or load_env_key_values(config.pixabay_env_file).get("PIXABAY_API_KEY", "")

    if pexels_key:
        try:
            url = f"https://api.pexels.com/videos/search?query={urllib.parse.quote(query)}&orientation=portrait&per_page=3"
            req = urllib.request.Request(url, headers={"Authorization": pexels_key, "User-Agent": "ai-self-media-studio/2.3"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for vid in data.get("videos") or []:
                files = [f for f in (vid.get("video_files") or []) if f.get("file_type") == "video/mp4"]
                files.sort(key=lambda f: int(f.get("width") or 0))
                if files:
                    clip_url = str(files[0]["link"])
                    with urllib.request.urlopen(urllib.request.Request(clip_url, headers={"User-Agent": "ai-self-media-studio/2.3"}), timeout=30) as vr:
                        out_mp4.write_bytes(vr.read(15 * 1024 * 1024))
                    if out_mp4.is_file() and out_mp4.stat().st_size > 10_000:
                        return {"ok": True, "source": "pexels", "rights_cleared": True, "url": str(vid.get("url") or clip_url), "path": str(out_mp4)}
                    out_mp4.unlink(missing_ok=True)
        except Exception:
            out_mp4.unlink(missing_ok=True)

    if pixabay_key:
        try:
            url = f"https://pixabay.com/api/videos/?key={urllib.parse.quote(pixabay_key)}&q={urllib.parse.quote(query)}&per_page=3"
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ai-self-media-studio/2.3"}), timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for hit in data.get("hits") or []:
                small = ((hit.get("videos") or {}).get("small") or (hit.get("videos") or {}).get("tiny") or {})
                clip_url = str(small.get("url") or "")
                if clip_url:
                    with urllib.request.urlopen(urllib.request.Request(clip_url, headers={"User-Agent": "ai-self-media-studio/2.3"}), timeout=30) as vr:
                        out_mp4.write_bytes(vr.read(15 * 1024 * 1024))
                    if out_mp4.is_file() and out_mp4.stat().st_size > 10_000:
                        return {"ok": True, "source": "pixabay", "rights_cleared": True, "url": str(hit.get("pageURL") or clip_url), "path": str(out_mp4)}
                    out_mp4.unlink(missing_ok=True)
        except Exception:
            out_mp4.unlink(missing_ok=True)

    return {"ok": False, "reason": "no_stock_clip_available"}


def _write_silent_wav(path: Path, duration_s: float = 4.0, sample_rate: int = 16000) -> None:
    n_frames = int(max(1.0, duration_s) * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)


def _synthesize_tts_with_timing(
    scenes: list[dict[str, Any]],
    voice: str,
    out_audio: Path,
    *,
    use_edge_tts: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Synthesize voiceover with per-scene exact durations via edge-tts, falling back cleanly to WAV."""
    if use_edge_tts:
        segment_files: list[Path] = []
        list_file = out_audio.parent / "_tts_concat.txt"
        try:
            import edge_tts  # type: ignore[import-not-found]

            cues: list[dict[str, Any]] = []
            cursor_s = 0.0

            async def _gen_all() -> None:
                nonlocal cursor_s
                for idx, sc in enumerate(scenes, 1):
                    seg_mp3 = out_audio.parent / f"_tts_seg_{idx:02d}.mp3"
                    segment_files.append(seg_mp3)
                    comm = edge_tts.Communicate(str(sc["narration"]), voice=voice)
                    last_end_s = float(sc.get("duration_s") or 3.0)
                    with seg_mp3.open("wb") as fh:
                        async for chunk in comm.stream():
                            if chunk["type"] == "audio":
                                fh.write(chunk["data"])
                            elif chunk["type"] == "WordBoundary":
                                offset_s = float(chunk.get("offset") or 0) / 10_000_000.0
                                dur_s = float(chunk.get("duration") or 0) / 10_000_000.0
                                last_end_s = max(last_end_s, offset_s + dur_s + 0.18)
                    actual_dur = _probe_duration(seg_mp3) or last_end_s
                    sc["duration_s"] = round(max(2.2, actual_dur), 2)
                    cues.append({"start": cursor_s, "end": cursor_s + sc["duration_s"], "text": str(sc["narration"])})
                    cursor_s += sc["duration_s"]

            asyncio.run(_gen_all())
            ffmpeg = shutil.which("ffmpeg")
            if ffmpeg and segment_files and all(f.is_file() and f.stat().st_size > 0 for f in segment_files):
                list_file.write_text("\n".join(f"file '{f.as_posix()}'" for f in segment_files) + "\n", encoding="utf-8")
                proc = subprocess.run(
                    [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c:a", "libmp3lame", "-q:a", "3", str(out_audio)],
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
                if proc.returncode == 0 and out_audio.is_file():
                    return {"ok": True, "engine": "edge-tts-synced", "voice": voice, "path": str(out_audio)}, cues
        except Exception as exc:
            err = f"edge_tts_fallback:{type(exc).__name__}"
        else:
            err = "edge_tts_concat_failed"
        finally:
            for f in segment_files:
                f.unlink(missing_ok=True)
            list_file.unlink(missing_ok=True)
    else:
        err = "offline_stub_requested"

    cues_fallback: list[dict[str, Any]] = []
    t = 0.0
    for sc in scenes:
        dur = float(sc.get("duration_s") or 3.0)
        cues_fallback.append({"start": t, "end": t + dur, "text": str(sc["narration"])})
        t += dur
    wav_path = out_audio.with_suffix(".wav")
    _write_silent_wav(wav_path, duration_s=max(2.0, t))
    return {"ok": True, "engine": "silent_wav_fallback", "note": err, "path": str(wav_path)}, cues_fallback


def _probe_duration(media_path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not media_path.is_file():
        return 0.0
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(media_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    try:
        return float((proc.stdout or "").strip())
    except ValueError:
        return 0.0


def _build_srt_from_cues(cues: list[dict[str, Any]]) -> str:
    def _fmt(sec: float) -> str:
        ms = max(0, int(round(sec * 1000)))
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, rem_ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{rem_ms:03d}"

    return "\n".join(f"{idx}\n{_fmt(c['start'])} --> {_fmt(c['end'])}\n{c['text']}\n" for idx, c in enumerate(cues, 1))


def _render_scene_frame(scene: dict[str, Any], out_png: Path, pet_profile: dict[str, Any]) -> str:
    metadata = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Pet-IP": str(pet_profile.get("id") or "default")}
    try:
        from PIL import Image, ImageDraw, ImageFont
        from io import BytesIO

        img = Image.new("RGB", (1080, 1920), color=(27, 36, 48))
        draw = ImageDraw.Draw(img)
        font_path = next(
            (p for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc") if Path(p).is_file()),
            None,
        )
        font_big = ImageFont.truetype(font_path, 58) if font_path else ImageFont.load_default()
        font_sm = ImageFont.truetype(font_path, 36) if font_path else ImageFont.load_default()
        accent = (217, 93, 57) if scene["scene"] == 1 else ((15, 118, 110) if scene["scene"] == 2 else (180, 83, 9))
        # Subtle visual pattern blocks so Ken Burns motion yields rich temporal pixel deltas
        for bx in range(40, 1040, 140):
            draw.ellipse([bx, 280 + (bx % 240), bx + 90, 370 + (bx % 240)], outline=(71, 85, 105), width=3)
        draw.rectangle([72, 160, 1008, 256], fill=accent)
        draw.text((96, 182), f"{pet_profile.get('name', '萌宠科普')} · 第 {scene['scene']} 幕", fill=(255, 255, 255), font=font_sm)
        draw.rectangle([68, 460, 1012, 980], fill=(38, 51, 68), outline=accent, width=4)
        draw.text((96, 510), str(scene.get("headline") or "")[:20], fill=(248, 250, 252), font=font_big)
        draw.text((96, 630), str(scene.get("narration") or "")[:22], fill=(226, 232, 240), font=font_sm)
        draw.text((96, 700), str(scene.get("narration") or "")[22:44], fill=(226, 232, 240), font=font_sm)
        draw.text((72, 1780), "AI 辅助生成动画/科普画面 · 仅供参考", fill=(148, 163, 184), font=font_sm)
        buf = BytesIO()
        img.save(buf, format="PNG")
        out_png.write_bytes(inject_png_text_metadata(buf.getvalue(), metadata))
        return "pillow"
    except Exception:
        colors = ((27, 36, 48), (45, 58, 72), (32, 48, 56))
        rgb = colors[(int(scene.get("scene") or 1) - 1) % len(colors)]
        out_png.write_bytes(_encode_solid_png(1080, 1920, rgb, metadata))
        return "stdlib_png_fallback"


def _assemble_dynamic_video_ffmpeg(
    visual_paths: list[Path],
    durations: list[float],
    audio_path: Path,
    srt_path: Path,
    out_mp4: Path,
    *,
    ai_tag: str,
) -> dict[str, Any]:
    """Assemble motion-animated Ken Burns + stock B-roll clips + burned CJK subtitles preserving metadata."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"rendered": False, "reason": "ffmpeg_missing"}

    clip_files: list[Path] = []
    concat_list = out_mp4.parent / "_clips_concat.txt"
    fps = 24
    try:
        for idx, (vis, dur) in enumerate(zip(visual_paths, durations), 1):
            clip_out = out_mp4.parent / f"_clip_{idx:02d}.mp4"
            clip_files.append(clip_out)
            dur_val = max(1.5, float(dur))
            n_frames = max(24, int(round(dur_val * fps)))
            is_video = vis.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}
            if is_video:
                vf = (
                    f"scale=1188:2112:force_original_aspect_ratio=increase,"
                    f"crop=1080:1920:'(iw-1080)*min(t/{dur_val:.2f},1)':'(ih-1920)/2',format=yuv420p"
                )
                cmd = [ffmpeg, "-y", "-stream_loop", "-1", "-i", str(vis), "-t", f"{dur_val:.2f}", "-r", str(fps), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", str(clip_out)]
            else:
                # Continuous linear zoom + horizontal pan across 100% of frames keeps frozen_ratio minimal
                if idx % 2 == 1:
                    zoom_expr = f"1.0+0.20*on/{n_frames}"
                    x_expr = f"iw/2-(iw/zoom/2)+28*on/{n_frames}"
                else:
                    zoom_expr = f"1.20-0.20*on/{n_frames}"
                    x_expr = f"iw/2-(iw/zoom/2)-28*on/{n_frames}"
                vf = (
                    f"scale=1280:2276,"
                    f"zoompan=z='{zoom_expr}':x='{x_expr}':y='ih/2-(ih/zoom/2)':d={n_frames}:s=1080x1920:fps={fps},"
                    "format=yuv420p"
                )
                cmd = [ffmpeg, "-y", "-i", str(vis), "-vf", vf, "-t", f"{dur_val:.2f}", "-c:v", "libx264", "-preset", "veryfast", str(clip_out)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
            if proc.returncode != 0 or not clip_out.is_file():
                return {"rendered": False, "reason": f"clip_{idx}_failed:{proc.returncode}", "detail": (proc.stderr or "")[-220:]}

        concat_list.write_text("\n".join(f"file '{c.as_posix()}'" for c in clip_files) + "\n", encoding="utf-8")

        # Escape srt path cleanly for libass subtitles filter
        srt_escaped = str(srt_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        style = "FontName=Noto Sans CJK SC,FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H80000000,BackColour=&H60000000,BorderStyle=3,MarginV=120"
        meta_args = AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag=ai_tag)

        cmd_final = [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-i",
            str(audio_path),
            "-vf",
            f"subtitles='{srt_escaped}':force_style='{style}'",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-shortest",
            *meta_args,
            str(out_mp4),
        ]
        proc = subprocess.run(cmd_final, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not out_mp4.is_file():
            return {"rendered": False, "reason": f"ffmpeg_final_failed:{proc.returncode}", "detail": (proc.stderr or "")[-240:]}
        return {"rendered": True, "path": str(out_mp4), "bytes": out_mp4.stat().st_size}
    finally:
        for c in clip_files:
            c.unlink(missing_ok=True)
        concat_list.unlink(missing_ok=True)


def build_video_pack(
    config: StudioConfig,
    *,
    topic: str,
    pet_profile_id: str = "tuanzi_orange_cat",
    render_video: bool = True,
    use_edge_tts: bool = True,
    fetch_stock: bool = False,
    export_jianying: bool = True,
    run_qc: bool = True,
) -> dict[str, Any]:
    """Build dynamic 9:16 Pet / Explainer short-video pack + native JianYing draft + CV QC."""
    config.ensure_workspace()
    profiles = load_pet_ip_profiles(config)
    pet = profiles.get(pet_profile_id) or next(iter(profiles.values()))
    ip_sheet_path = ensure_pet_ip_sheet(config, pet)

    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = "".join(ch if ch.isalnum() or "\u4e00" <= ch <= "\u9fff" else "-" for ch in topic).strip("-")[:32] or "pet-video"
    out_dir = assert_not_in_kmm_dir(config.video_dir / f"{date_str}-{slug}", config)
    out_dir.mkdir(parents=True, exist_ok=True)

    scenes = [
        {
            "scene": 1,
            "duration_s": 2.5,
            "headline": f"{pet['name']}小课堂：{topic[:14]}",
            "narration": f"我是{pet['name']}，今天用30秒讲清「{topic}」里最容易忽略的科学边界。",
            "asset_route": "stock -> cloudflare -> openai-codex",
            "visual_prompt": f"{pet['visual_anchor']}, curious close-up",
        },
        {
            "scene": 2,
            "duration_s": 3.0,
            "headline": "关键误区与日常红线",
            "narration": "很多家长凭经验操作，其实要对照动物营养与行为安全清单，先排查禁忌物和环境诱因。",
            "asset_route": "pexels / pixabay royalty-free broll + IP card",
            "visual_prompt": f"{pet['visual_anchor']}, pointing paw toward checklist badge",
        },
        {
            "scene": 3,
            "duration_s": 2.8,
            "headline": "记住这条安全底线",
            "narration": "日常观察饮食、排便和精神状态；如有异常持续超过24小时，第一时间咨询执业兽医。",
            "asset_route": "stock -> cloudflare -> openai-codex",
            "visual_prompt": f"{pet['visual_anchor']}, calm posture with vet care badge",
        },
    ]

    raw_script = "\n".join(f"[{s['scene']}] {s['headline']}: {s['narration']}" for s in scenes)
    gate = run_all_gates(
        raw_script,
        platform="douyin_pet",
        pillar="douyin_pet",
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=True,
        auto_fix_disclosures=True,
        min_chars=40,
    )

    script_path = out_dir / "script.md"
    script_path.write_text(gate.redacted_text, encoding="utf-8")

    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    visual_paths: list[Path] = []
    frame_backends: list[str] = []
    stock_clip_info: dict[str, Any] = {"ok": False, "reason": "fetch_stock_disabled"}
    if fetch_stock:
        stock_clip_info = _fetch_stock_pet_clip(config, str(pet.get("stock_query") or "cute cat"), frames_dir / "stock_broll_02.mp4")

    for scene in scenes:
        if scene["scene"] == 2 and stock_clip_info.get("ok"):
            visual_paths.append(Path(stock_clip_info["path"]))
            frame_backends.append(stock_clip_info["source"])
        else:
            fp = frames_dir / f"scene_{scene['scene']:02d}.png"
            frame_backends.append(_render_scene_frame(scene, fp, pet))
            visual_paths.append(fp)

    tts_res, cues = _synthesize_tts_with_timing(
        scenes,
        str(pet.get("voice") or "zh-CN-XiaoyiNeural"),
        out_dir / "voiceover.mp3",
        use_edge_tts=use_edge_tts,
    )
    srt_text = _build_srt_from_cues(cues)
    srt_path = out_dir / "captions.srt"
    srt_path.write_text(srt_text, encoding="utf-8")

    durations = [float(s["duration_s"]) for s in scenes]
    video_res: dict[str, Any] = {"rendered": False, "reason": "render_video_disabled"}
    qc_res: dict[str, Any] = {"available": False, "reason": "no_video"}
    metadata_check: dict[str, Any] = {}
    if render_video:
        out_mp4 = out_dir / "short_9x16.mp4"
        video_res = _assemble_dynamic_video_ffmpeg(
            visual_paths,
            durations,
            Path(tts_res["path"]),
            srt_path,
            out_mp4,
            ai_tag=f"AI-Assisted Pet Video ({pet['id']}, GB 45438-2025)",
        )
        if video_res.get("rendered"):
            metadata_check = AIComplianceGate.verify_media_metadata_preserved(out_mp4)
            if run_qc:
                try:
                    from content_platform.video_qc_prescreen import prescreen_video

                    qc_res = prescreen_video(out_mp4, max_ocr_frames=4, sample_fps=2.0)
                except Exception as exc:
                    qc_res = {"available": False, "reason": f"prescreen_err:{type(exc).__name__}"}

    jianying_res: dict[str, Any] = {}
    if export_jianying:
        jianying_res = export_jianying_draft(
            out_dir / "jianying_draft",
            draft_name=f"{pet['name']}-{topic[:16]}",
            visual_paths=visual_paths,
            durations_s=durations,
            audio_path=Path(tts_res["path"]),
            srt_text=srt_text,
        )

    storyboard_path = out_dir / "storyboard.json"
    manifest = {
        "topic": topic,
        "pet_ip": {"id": pet["id"], "name": pet["name"], "visual_anchor": pet["visual_anchor"], "ip_sheet_path": ip_sheet_path},
        "aspect": "9:16",
        "asset_policy": "royalty_free_stock_and_ai_ip_anchor_no_selfie",
        "scenes": scenes,
        "script_path": str(script_path),
        "captions_path": str(srt_path),
        "frame_paths": [str(p) for p in visual_paths],
        "frame_renderers": sorted(set(frame_backends)),
        "stock_clip": stock_clip_info,
        "tts": tts_res,
        "video": video_res,
        "jianying_draft": jianying_res,
        "metadata_preserved": metadata_check,
        "qc_prescreen": qc_res,
        "gates": gate.to_dict(),
    }
    storyboard_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["storyboard_path"] = str(storyboard_path)
    return manifest
