"""Dynamic Pet & Explainer 9:16 video factory: IP sheets, stock B-roll, single-pass FFmpeg, JianYing draft & CV QC."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import StudioConfig, assert_not_in_kmm_dir, load_env_key_values
from .gates import AIComplianceGate, run_all_gates
from .jianying import export_jianying_draft
from .media import (
    encode_solid_png,
    inject_png_text_metadata,
    load_cjk_font,
    synthesize_tts_segments,
    write_silent_wav,
)
from .runtime import atomic_write_bytes, atomic_write_text, dir_lock, get_logger, http_fetch, slugify

_LOG = get_logger("video")
_write_silent_wav = write_silent_wav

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
        except (OSError, ValueError) as exc:
            _LOG.warning("Failed to load pet profiles %s: %s", config.pet_profiles_file, exc)
    return profiles


def ensure_pet_ip_sheet(config: StudioConfig, pet: dict[str, Any]) -> str:
    """Create and persist a fixed reference character sheet PNG for consistent Pet IP identity."""
    config.ensure_workspace()
    sheet_path = assert_not_in_kmm_dir(config.pet_sheets_dir / f"{pet['id']}_sheet.png", config)
    if sheet_path.is_file() and sheet_path.stat().st_size > 1000:
        return str(sheet_path)

    meta = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Pet-IP": str(pet["id"])}
    try:
        from io import BytesIO
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (1024, 512), color=(250, 247, 242))
        draw = ImageDraw.Draw(img)
        fb, fs = load_cjk_font(38), load_cjk_font(22)
        draw.rectangle([28, 28, 996, 112], fill=(217, 93, 57))
        draw.text((48, 48), f"虚拟萌宠 IP 角色设定卡｜{pet['name']} ({pet['id']})", fill=(255, 255, 255), font=fb)
        draw.text((48, 152), f"性格定位：{pet.get('personality', '')}", fill=(30, 41, 59), font=fs)
        draw.text((48, 210), f"固定视觉锚点：{str(pet.get('visual_anchor', ''))[:58]}", fill=(51, 65, 85), font=fs)
        draw.text((48, 268), f"配音角色：{pet.get('voice', '')} · 配色：{', '.join(pet.get('palette') or [])}", fill=(51, 65, 85), font=fs)
        draw.text((48, 430), "GB 45438-2025 · 一致性角色基准卡（禁止替换真人出镜）", fill=(100, 116, 139), font=fs)
        buf = BytesIO()
        img.save(buf, format="PNG")
        atomic_write_bytes(sheet_path, inject_png_text_metadata(buf.getvalue(), meta))
    except Exception as exc:
        _LOG.warning("Pet sheet Pillow degraded (%s)", type(exc).__name__)
        atomic_write_bytes(sheet_path, encode_solid_png(1024, 512, (250, 247, 242), meta))
    return str(sheet_path)


def _download_stock_clip(clip_url: str, page_url: str, source: str, out_mp4: Path) -> dict[str, Any] | None:
    try:
        raw = http_fetch(clip_url, headers={"User-Agent": "ai-self-media-studio/3.0"}, timeout=30.0, max_bytes=15 * 1024 * 1024, bypass_proxy=False)
        if len(raw) > 10_000:
            atomic_write_bytes(out_mp4, raw)
            return {"ok": True, "source": source, "rights_cleared": True, "url": page_url or clip_url, "path": str(out_mp4)}
    except Exception as exc:
        _LOG.debug("%s stock clip download failed: %s", source, exc)
    out_mp4.unlink(missing_ok=True)
    return None


def _fetch_stock_pet_clip(config: StudioConfig, query: str, out_mp4: Path) -> dict[str, Any]:
    """Fetch one royalty-free vertical Pexels or Pixabay video clip if API keys are configured."""
    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip() or load_env_key_values(config.pexels_env_file).get("PEXELS_API_KEY", "")
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip() or load_env_key_values(config.pixabay_env_file).get("PIXABAY_API_KEY", "")

    if pexels_key:
        try:
            url = f"https://api.pexels.com/videos/search?query={quote(query)}&orientation=portrait&per_page=3"
            data = json.loads(http_fetch(url, headers={"Authorization": pexels_key, "User-Agent": "ai-self-media-studio/3.0"}, timeout=15.0, bypass_proxy=False))
            for vid in data.get("videos") or []:
                files = sorted((f for f in (vid.get("video_files") or []) if f.get("file_type") == "video/mp4"), key=lambda f: int(f.get("width") or 0))
                if files and (res := _download_stock_clip(str(files[0]["link"]), str(vid.get("url") or ""), "pexels", out_mp4)):
                    return res
        except Exception as exc:
            _LOG.debug("Pexels lookup failed: %s", exc)

    if pixabay_key:
        try:
            url = f"https://pixabay.com/api/videos/?key={quote(pixabay_key)}&q={quote(query)}&per_page=3"
            data = json.loads(http_fetch(url, headers={"User-Agent": "ai-self-media-studio/3.0"}, timeout=15.0, bypass_proxy=False))
            for hit in data.get("hits") or []:
                small = (hit.get("videos") or {}).get("small") or (hit.get("videos") or {}).get("tiny") or {}
                if small.get("url") and (res := _download_stock_clip(str(small["url"]), str(hit.get("pageURL") or ""), "pixabay", out_mp4)):
                    return res
        except Exception as exc:
            _LOG.debug("Pixabay lookup failed: %s", exc)

    return {"ok": False, "reason": "no_stock_clip_available"}


def _build_srt_from_cues(cues: list[dict[str, Any]]) -> str:
    def _fmt(sec: float) -> str:
        ms = max(0, int(round(sec * 1000)))
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, rem_ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{rem_ms:03d}"

    return "\n".join(f"{i}\n{_fmt(c['start'])} --> {_fmt(c['end'])}\n{c['text']}\n" for i, c in enumerate(cues, 1))


def _render_scene_frame(scene: dict[str, Any], out_png: Path, pet_profile: dict[str, Any]) -> str:
    metadata = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Pet-IP": str(pet_profile.get("id") or "default")}
    try:
        from io import BytesIO
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (1080, 1920), color=(27, 36, 48))
        draw = ImageDraw.Draw(img)
        fb, fs = load_cjk_font(58), load_cjk_font(36)
        accent = ((217, 93, 57), (15, 118, 110), (180, 83, 9))[(int(scene["scene"]) - 1) % 3]
        for bx in range(40, 1040, 140):
            draw.ellipse([bx, 280 + (bx % 240), bx + 90, 370 + (bx % 240)], outline=(71, 85, 105), width=3)
        draw.rectangle([72, 160, 1008, 256], fill=accent)
        draw.text((96, 182), f"{pet_profile.get('name', '萌宠科普')} · 第 {scene['scene']} 幕", fill=(255, 255, 255), font=fs)
        draw.rectangle([68, 460, 1012, 980], fill=(38, 51, 68), outline=accent, width=4)
        draw.text((96, 510), str(scene.get("headline") or "")[:20], fill=(248, 250, 252), font=fb)
        narr = str(scene.get("narration") or "")
        draw.text((96, 630), narr[:22], fill=(226, 232, 240), font=fs)
        draw.text((96, 700), narr[22:44], fill=(226, 232, 240), font=fs)
        draw.text((72, 1780), "AI 辅助生成动画/科普画面 · 仅供参考", fill=(148, 163, 184), font=fs)
        buf = BytesIO()
        img.save(buf, format="PNG")
        atomic_write_bytes(out_png, inject_png_text_metadata(buf.getvalue(), metadata))
        return "pillow"
    except Exception as exc:
        _LOG.warning("Scene frame Pillow degraded (%s)", type(exc).__name__)
        colors = ((27, 36, 48), (45, 58, 72), (32, 48, 56))
        atomic_write_bytes(out_png, encode_solid_png(1080, 1920, colors[(int(scene.get("scene") or 1) - 1) % 3], metadata))
        return "stdlib_png_fallback"


def _assemble_single_pass_ffmpeg(
    visual_paths: list[Path],
    durations: list[float],
    audio_path: Path,
    srt_path: Path,
    out_mp4: Path,
    *,
    ai_tag: str,
) -> dict[str, Any]:
    """Single-pass filter_complex: Ken Burns + B-roll + subtitles + loudnorm + GB 45438 metadata."""
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not visual_paths:
        return {"rendered": False, "reason": "ffmpeg_missing"}

    fps = 24
    input_args: list[str] = []
    filter_parts: list[str] = []
    for idx, (vis, dur) in enumerate(zip(visual_paths, durations)):
        dur_val = max(1.5, float(dur))
        n_frames = max(24, int(round(dur_val * fps)))
        is_video = vis.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}
        if is_video:
            input_args.extend(["-stream_loop", "-1", "-t", f"{dur_val:.2f}", "-i", str(vis)])
            filter_parts.append(
                f"[{idx}:v]fps={fps},scale=1188:2112:force_original_aspect_ratio=increase,"
                f"crop=1080:1920:'(iw-1080)*min(t/{dur_val:.2f},1)':'(ih-1920)/2',setsar=1,setpts=PTS-STARTPTS[v{idx}]"
            )
        else:
            input_args.extend(["-i", str(vis)])
            z_expr = f"1.0+0.20*on/{n_frames}" if idx % 2 == 0 else f"1.20-0.20*on/{n_frames}"
            x_expr = f"iw/2-(iw/zoom/2)+28*on/{n_frames}" if idx % 2 == 0 else f"iw/2-(iw/zoom/2)-28*on/{n_frames}"
            filter_parts.append(
                f"[{idx}:v]scale=1280:2276,zoompan=z='{z_expr}':x='{x_expr}':y='ih/2-(ih/zoom/2)':"
                f"d={n_frames}:s=1080x1920:fps={fps},setsar=1,setpts=PTS-STARTPTS[v{idx}]"
            )

    audio_idx = len(visual_paths)
    input_args.extend(["-i", str(audio_path)])
    srt_esc = str(srt_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    style = "FontName=Noto Sans CJK SC,FontSize=15,PrimaryColour=&H00FFFFFF,OutlineColour=&H80000000,BackColour=&H60000000,BorderStyle=3,MarginV=120"
    concat_in = "".join(f"[v{i}]" for i in range(audio_idx))
    filter_parts.append(f"{concat_in}concat=n={audio_idx}:v=1:a=0,subtitles='{srt_esc}':force_style='{style}',format=yuv420p[vout]")
    filter_parts.append(f"[{audio_idx}:a]loudnorm=I=-16:TP=-1.5:LRA=11[aout]")

    cmd = [
        ffmpeg, "-y", *input_args,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest",
        *AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag=ai_tag),
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0 or not out_mp4.is_file():
        return {"rendered": False, "reason": f"ffmpeg_failed:{proc.returncode}", "detail": (proc.stderr or "")[-260:]}
    return {"rendered": True, "path": str(out_mp4), "bytes": out_mp4.stat().st_size, "pipeline": "single_pass_filter_complex"}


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
    """Build dynamic 9:16 Pet / Explainer short-video pack + native JianYing draft + single-pass FFmpeg + CV QC."""
    config.ensure_workspace()
    profiles = load_pet_ip_profiles(config)
    pet = profiles.get(pet_profile_id) or next(iter(profiles.values()))
    ip_sheet_path = ensure_pet_ip_sheet(config, pet)

    date_str = datetime.now().strftime("%Y-%m-%d")
    out_dir = assert_not_in_kmm_dir(config.video_dir / f"{date_str}-{slugify(topic, max_len=32)}", config)
    out_dir.mkdir(parents=True, exist_ok=True)

    with dir_lock(out_dir):
        scenes = [
            {
                "scene": 1, "duration_s": 2.5,
                "headline": f"{pet['name']}小课堂：{topic[:14]}",
                "narration": f"我是{pet['name']}，今天用30秒讲清「{topic}」里最容易忽略的科学边界。",
                "asset_route": "stock -> cloudflare -> openai-codex",
                "visual_prompt": f"{pet['visual_anchor']}, curious close-up",
            },
            {
                "scene": 2, "duration_s": 3.0,
                "headline": "关键误区与日常红线",
                "narration": "很多家长凭经验操作，其实要对照动物营养与行为安全清单，先排查禁忌物和环境诱因。",
                "asset_route": "pexels / pixabay royalty-free broll + IP card",
                "visual_prompt": f"{pet['visual_anchor']}, pointing paw toward checklist badge",
            },
            {
                "scene": 3, "duration_s": 2.8,
                "headline": "记住这条安全底线",
                "narration": "日常观察饮食、排便和精神状态；如有异常持续超过24小时，第一时间咨询执业兽医。",
                "asset_route": "stock -> cloudflare -> openai-codex",
                "visual_prompt": f"{pet['visual_anchor']}, calm posture with vet care badge",
            },
        ]
        raw_script = "\n".join(f"[{s['scene']}] {s['headline']}: {s['narration']}" for s in scenes)
        gate = run_all_gates(
            raw_script, platform="douyin_pet", pillar="douyin_pet",
            blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, min_chars=40,
        )
        script_path = atomic_write_text(out_dir / "script.md", gate.redacted_text)

        frames_dir = out_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        stock_info = _fetch_stock_pet_clip(config, str(pet.get("stock_query") or "cute cat"), frames_dir / "stock_broll_02.mp4") if fetch_stock else {"ok": False, "reason": "fetch_stock_disabled"}

        visual_paths: list[Path] = []
        frame_backends: list[str] = []
        for scene in scenes:
            if scene["scene"] == 2 and stock_info.get("ok"):
                visual_paths.append(Path(stock_info["path"]))
                frame_backends.append(stock_info["source"])
            else:
                fp = frames_dir / f"scene_{scene['scene']:02d}.png"
                frame_backends.append(_render_scene_frame(scene, fp, pet))
                visual_paths.append(fp)

        voice = str(pet.get("voice") or "zh-CN-XiaoyiNeural")
        tts_res, cues = synthesize_tts_segments(
            [(str(s["narration"]), voice, float(s["duration_s"])) for s in scenes],
            out_dir / "voiceover.mp3",
            use_edge_tts=use_edge_tts,
        )
        for s, cue in zip(scenes, cues):
            s["duration_s"] = round(float(cue["duration_s"]), 2)
        if tts_res.get("engine") == "edge-tts-concurrent":
            tts_res = {**tts_res, "engine": "edge-tts-synced", "voice": voice}

        srt_text = _build_srt_from_cues(cues)
        srt_path = atomic_write_text(out_dir / "captions.srt", srt_text)
        durations = [float(s["duration_s"]) for s in scenes]

        video_res: dict[str, Any] = {"rendered": False, "reason": "render_video_disabled"}
        qc_res: dict[str, Any] = {"available": False, "reason": "no_video"}
        metadata_check: dict[str, Any] = {}
        if render_video:
            out_mp4 = out_dir / "short_9x16.mp4"
            video_res = _assemble_single_pass_ffmpeg(
                visual_paths, durations, Path(tts_res["path"]), srt_path, out_mp4,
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

        jianying_res = (
            export_jianying_draft(
                out_dir / "jianying_draft",
                draft_name=f"{pet['name']}-{topic[:16]}",
                visual_paths=visual_paths,
                durations_s=durations,
                audio_path=Path(tts_res["path"]),
                srt_text=srt_text,
            )
            if export_jianying
            else {}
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
            "stock_clip": stock_info,
            "tts": tts_res,
            "video": video_res,
            "jianying_draft": jianying_res,
            "metadata_preserved": metadata_check,
            "qc_prescreen": qc_res,
            "gates": gate.to_dict(),
        }
        atomic_write_text(storyboard_path, json.dumps(manifest, ensure_ascii=False, indent=2))
        manifest["storyboard_path"] = str(storyboard_path)
        return manifest
