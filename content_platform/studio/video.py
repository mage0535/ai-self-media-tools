"""Pet knowledge & explainer short-video factory with IP anchors, TTS, FFmpeg metadata preservation, and CV QC."""

from __future__ import annotations

import asyncio
import json
import shutil
import struct
import subprocess
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from .cards import _encode_solid_png, inject_png_text_metadata
from .config import StudioConfig, assert_not_in_kmm_dir
from .gates import AIComplianceGate, run_all_gates

DEFAULT_PET_IP_PROFILES: dict[str, dict[str, Any]] = {
    "tuanzi_orange_cat": {
        "id": "tuanzi_orange_cat",
        "name": "橘猫团子",
        "species": "cat",
        "voice": "zh-CN-XiaoyiNeural",
        "visual_anchor": "Fluffy ginger-white tabby cat wearing a tiny navy bandana, warm sunlit apartment floor, consistent 3D stylized illustration, zero real-human face",
        "palette": ["#F59E0B", "#FFFBEB", "#1E293B"],
        "personality": "好奇心旺盛、爱拆家但讲究科学喂养的小管家",
    },
    "doubao_corgi": {
        "id": "doubao_corgi",
        "name": "柯基豆包",
        "species": "dog",
        "voice": "zh-CN-YunxiNeural",
        "visual_anchor": "Cheerful tri-color Pembroke Welsh Corgi wearing miniature aviator goggles on headband, cozy grass park daylight, consistent stylized 3D look, zero real-human face",
        "palette": ["#D97706", "#ECFDF5", "#0F172A"],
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


def _write_silent_wav(path: Path, duration_s: float = 4.0, sample_rate: int = 16000) -> None:
    n_frames = int(max(1.0, duration_s) * sample_rate)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)


def _synthesize_tts(text: str, voice: str, out_audio: Path, *, use_edge_tts: bool = True) -> dict[str, Any]:
    if use_edge_tts:
        try:
            import edge_tts  # type: ignore[import-not-found]

            async def _run() -> None:
                comm = edge_tts.Communicate(text, voice=voice)
                await comm.save(str(out_audio))

            asyncio.run(_run())
            if out_audio.is_file() and out_audio.stat().st_size > 0:
                return {"ok": True, "engine": "edge-tts", "voice": voice, "path": str(out_audio)}
        except Exception as exc:
            err = f"edge_tts_fallback:{type(exc).__name__}"
        else:
            err = "edge_tts_empty_output"
    else:
        err = "offline_stub_requested"

    wav_path = out_audio.with_suffix(".wav")
    _write_silent_wav(wav_path, duration_s=4.5)
    return {"ok": True, "engine": "silent_wav_fallback", "note": err, "path": str(wav_path)}


def _build_srt(scenes: list[dict[str, Any]]) -> str:
    def _fmt(sec: float) -> str:
        ms = int(round(sec * 1000))
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, rem_ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{rem_ms:03d}"

    t = 0.0
    blocks: list[str] = []
    for idx, scene in enumerate(scenes, 1):
        dur = float(scene.get("duration_s") or 3.5)
        narration = str(scene.get("narration") or "").strip()
        blocks.append(f"{idx}\n{_fmt(t)} --> {_fmt(t + dur)}\n{narration}\n")
        t += dur
    return "\n".join(blocks)


def _render_scene_frame(scene: dict[str, Any], out_png: Path, pet_profile: dict[str, Any]) -> str:
    metadata = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Pet-IP": str(pet_profile.get("id") or "default")}
    try:
        from PIL import Image, ImageDraw, ImageFont
        from io import BytesIO

        img = Image.new("RGB", (1080, 1920), color=(24, 30, 38))
        draw = ImageDraw.Draw(img)
        font_path = next(
            (
                p
                for p in (
                    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                )
                if Path(p).is_file()
            ),
            None,
        )
        font_big = ImageFont.truetype(font_path, 54) if font_path else ImageFont.load_default()
        font_sm = ImageFont.truetype(font_path, 34) if font_path else ImageFont.load_default()
        draw.rectangle([72, 160, 1008, 250], fill=(217, 93, 57))
        draw.text((96, 178), f"{pet_profile.get('name', '萌宠科普')} · 第 {scene['scene']} 幕", fill=(255, 255, 255), font=font_sm)
        draw.text((72, 520), str(scene.get("headline") or "")[:20], fill=(248, 250, 252), font=font_big)
        draw.text((72, 640), str(scene.get("narration") or "")[:36], fill=(226, 232, 240), font=font_sm)
        draw.text((72, 1760), "AI 辅助生成科普画面 · 仅供参考", fill=(148, 163, 184), font=font_sm)
        buf = BytesIO()
        img.save(buf, format="PNG")
        out_png.write_bytes(inject_png_text_metadata(buf.getvalue(), metadata))
        return "pillow"
    except Exception:
        colors = ((24, 30, 38), (45, 58, 72), (32, 48, 56))
        rgb = colors[(int(scene.get("scene") or 1) - 1) % len(colors)]
        out_png.write_bytes(_encode_solid_png(1080, 1920, rgb, metadata))
        return "stdlib_png_fallback"


def _assemble_video_ffmpeg(
    frames: list[Path],
    durations: list[float],
    audio_path: Path,
    out_mp4: Path,
    *,
    ai_tag: str,
) -> dict[str, Any]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"rendered": False, "reason": "ffmpeg_missing"}

    concat_file = out_mp4.parent / "concat.txt"
    lines: list[str] = []
    for frame, dur in zip(frames, durations):
        lines.append(f"file '{frame.as_posix()}'")
        lines.append(f"duration {dur:.2f}")
    if frames:
        lines.append(f"file '{frames[-1].as_posix()}'")
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    meta_args = AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag=ai_tag)
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_file),
        "-i",
        str(audio_path),
        "-vf",
        "scale=1080:1920,format=yuv420p",
        "-c:v",
        "libx264",
        "-r",
        "24",
        "-c:a",
        "aac",
        "-shortest",
        *meta_args,
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0 or not out_mp4.is_file():
        return {"rendered": False, "reason": f"ffmpeg_failed:{proc.returncode}", "detail": (proc.stderr or "")[-240:]}
    return {"rendered": True, "path": str(out_mp4), "bytes": out_mp4.stat().st_size}


def build_video_pack(
    config: StudioConfig,
    *,
    topic: str,
    pet_profile_id: str = "tuanzi_orange_cat",
    render_video: bool = True,
    use_edge_tts: bool = True,
    run_qc: bool = True,
) -> dict[str, Any]:
    """Build a 9:16 Pet Knowledge / Explainer short-video pack with safety & compliance QC."""
    config.ensure_workspace()
    profiles = load_pet_ip_profiles(config)
    pet = profiles.get(pet_profile_id) or next(iter(profiles.values()))

    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = "".join(ch if ch.isalnum() or "\u4e00" <= ch <= "\u9fff" else "-" for ch in topic).strip("-")[:32] or "pet-video"
    out_dir = assert_not_in_kmm_dir(config.video_dir / f"{date_str}-{slug}", config)
    out_dir.mkdir(parents=True, exist_ok=True)

    scenes = [
        {
            "scene": 1,
            "duration_s": 2.0,
            "headline": f"{pet['name']}小课堂：{topic[:14]}",
            "narration": f"我是{pet['name']}，今天用30秒讲清「{topic}」里最容易忽略的科学边界。",
            "asset_route": "stock -> cloudflare -> openai-codex",
            "visual_prompt": f"{pet['visual_anchor']}, looking curious near clean infographic placard",
        },
        {
            "scene": 2,
            "duration_s": 2.5,
            "headline": "关键误区与日常红线",
            "narration": "很多家长凭经验操作，其实要对照动物营养与行为安全清单，先排查禁忌物和环境诱因。",
            "asset_route": "pexels / pixabay royalty-free broll + IP card",
            "visual_prompt": f"{pet['visual_anchor']}, pointing paw toward checklist icon, bright minimal background",
        },
        {
            "scene": 3,
            "duration_s": 2.0,
            "headline": "记住这条安全底线",
            "narration": "日常观察饮食、排便和精神状态；如有异常持续超过24小时，第一时间咨询执业兽医。",
            "asset_route": "stock -> cloudflare -> openai-codex",
            "visual_prompt": f"{pet['visual_anchor']}, relaxed calm posture with vet care badge",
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

    srt_path = out_dir / "captions.srt"
    srt_path.write_text(_build_srt(scenes), encoding="utf-8")

    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    frame_paths: list[Path] = []
    frame_backends: list[str] = []
    for scene in scenes:
        fp = frames_dir / f"scene_{scene['scene']:02d}.png"
        frame_backends.append(_render_scene_frame(scene, fp, pet))
        frame_paths.append(fp)

    narration_all = " ".join(s["narration"] for s in scenes)
    tts_res = _synthesize_tts(narration_all, str(pet.get("voice") or "zh-CN-XiaoyiNeural"), out_dir / "voiceover.mp3", use_edge_tts=use_edge_tts)

    video_res: dict[str, Any] = {"rendered": False, "reason": "render_video_disabled"}
    qc_res: dict[str, Any] = {"available": False, "reason": "no_video"}
    metadata_check: dict[str, Any] = {}
    if render_video:
        out_mp4 = out_dir / "short_9x16.mp4"
        video_res = _assemble_video_ffmpeg(
            frame_paths,
            [float(s["duration_s"]) for s in scenes],
            Path(tts_res["path"]),
            out_mp4,
            ai_tag=f"AI-Assisted Pet Video ({pet['id']}, GB 45438-2025)",
        )
        if video_res.get("rendered"):
            metadata_check = AIComplianceGate.verify_media_metadata_preserved(out_mp4)
            if run_qc:
                try:
                    from content_platform.video_qc_prescreen import prescreen_video

                    qc_res = prescreen_video(out_mp4, max_ocr_frames=3, sample_fps=2.0)
                except Exception as exc:
                    qc_res = {"available": False, "reason": f"prescreen_err:{type(exc).__name__}"}

    storyboard_path = out_dir / "storyboard.json"
    manifest = {
        "topic": topic,
        "pet_ip": {"id": pet["id"], "name": pet["name"], "visual_anchor": pet["visual_anchor"]},
        "aspect": "9:16",
        "asset_policy": "royalty_free_stock_and_ai_ip_anchor_no_selfie",
        "scenes": scenes,
        "script_path": str(script_path),
        "captions_path": str(srt_path),
        "frame_paths": [str(p) for p in frame_paths],
        "frame_renderers": sorted(set(frame_backends)),
        "tts": tts_res,
        "video": video_res,
        "metadata_preserved": metadata_check,
        "qc_prescreen": qc_res,
        "gates": gate.to_dict(),
    }
    storyboard_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["storyboard_path"] = str(storyboard_path)
    return manifest
