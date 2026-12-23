"""Stage 3 Dual-Host Chinese Audio Overview / Mini-Podcast generator (NotebookLM-style)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import StudioConfig, assert_not_in_kmm_dir
from .gates import AIComplianceGate, run_all_gates
from .llm import StudioLLMClient
from .video import _write_silent_wav

_HOST_A_VOICE = "zh-CN-YunxiNeural"
_HOST_B_VOICE = "zh-CN-XiaoyiNeural"


def _extract_turns_llm(llm: StudioLLMClient, topic: str, source_md: str) -> list[dict[str, str]] | None:
    prompt = (
        f"请根据以下文章母稿，创作一段 6 轮、总计约 450-650 字的双人中文科普对谈脚本。\n"
        f"角色：A（一线工程实战派，沉稳给出数据/边界）与 B（企业业务或行政提问者，追问常见误区和落地成本）。\n"
        f"严格禁止 AI 套话、禁止虚构数字、禁止绝对化用语。\n"
        f"请只返回 JSON：{{\"turns\": [{{\"speaker\": \"A\", \"text\": \"...\"}}, {{\"speaker\": \"B\", \"text\": \"...\"}}]}}\n\n"
        f"主题：{topic}\n正文：\n{source_md[:4500]}"
    )
    resp = llm.complete(
        system_prompt="你是音频对谈脚本编剧，只输出忠实于原文的 JSON 对象。",
        user_prompt=prompt,
        expect_json=True,
        temperature=0.45,
    )
    if not resp:
        return None
    try:
        raw = resp.text.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```\s*$", "", raw)
        data = json.loads(raw)
        turns = [
            {"speaker": "A" if str(t.get("speaker")).upper() == "A" else "B", "text": str(t.get("text") or "").strip()}
            for t in (data.get("turns") or [])
            if isinstance(t, dict) and str(t.get("text") or "").strip()
        ]
        return turns[:10] if len(turns) >= 4 else None
    except ValueError:
        return None


def _default_turns(topic: str, source_md: str) -> list[dict[str, str]]:
    bullets = [
        ln.strip(" -*>\t")
        for ln in source_md.splitlines()
        if ln.strip().startswith(("-", "*", "1.", "2.", "3.")) and "http" not in ln and len(ln.strip()) > 10
    ]
    pt1 = bullets[0][:80] if bullets else f"围绕「{topic}」的事实边界与真实验证步骤"
    pt2 = bullets[1][:80] if len(bullets) > 1 else "做好企业脱敏、去 AI 味和留痕回溯后再扩大自动化范围"
    return [
        {"speaker": "B", "text": f"今天聊聊「{topic[:24]}」，很多团队一上手就想全自动，为什么往往很快卡住？"},
        {"speaker": "A", "text": f"核心问题不是模型不够聪明，而是没有先立好边界。先看第一条要点：{pt1}。"},
        {"speaker": "B", "text": "如果是在企业环境或正式发文里用这套方案，隐私和平台风控怎么防住？"},
        {"speaker": "A", "text": f"我们在进入生成和草稿前先跑三道检查：{pt2}，并且最终发布始终保留人工核验确认。"},
    ]


def build_podcast_overview(
    config: StudioConfig,
    bundle_or_dir: dict[str, Any] | Path | str,
    *,
    use_edge_tts: bool = True,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """Generate dual-host dialogue script and normalized MP3 overview for a bundle."""
    if isinstance(bundle_or_dir, (str, Path)):
        base = Path(bundle_or_dir)
        meta_path = base / "bundle.json" if base.is_dir() else base
        bundle = json.loads(meta_path.read_text(encoding="utf-8"))
        bundle_dir = meta_path.parent
    else:
        bundle = dict(bundle_or_dir)
        bundle_dir = Path(str(bundle.get("bundle_dir") or config.drafts_dir))

    topic = str(bundle.get("topic") or bundle_dir.name)
    master_md = (bundle_dir / "master_draft.md").read_text(encoding="utf-8") if (bundle_dir / "master_draft.md").is_file() else topic

    llm = StudioLLMClient(config)
    should_llm = llm.available if use_llm is None else bool(use_llm and llm.available)
    turns = _extract_turns_llm(llm, topic, master_md) if should_llm else None
    if not turns:
        turns = _default_turns(topic, master_md)

    script_lines = [f"# 双人播客对谈脚本｜{topic}", ""]
    for t in turns:
        role = "主持人A（工程实战）" if t["speaker"] == "A" else "主持人B（业务提问）"
        script_lines.append(f"**{role}：** {t['text']}")
    raw_script = "\n\n".join(script_lines)
    gate = run_all_gates(
        raw_script,
        platform="wechat",
        pillar=str(bundle.get("pillar") or "opensource_automation"),
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=True,
        auto_fix_disclosures=True,
        min_chars=40,
    )

    out_dir = assert_not_in_kmm_dir(bundle_dir, config)
    script_path = out_dir / "podcast_script.md"
    script_path.write_text(gate.redacted_text, encoding="utf-8")

    audio_out = out_dir / "podcast_overview.mp3"
    engine = "silent_wav_fallback"
    ffmpeg = shutil.which("ffmpeg")
    if use_edge_tts and ffmpeg:
        try:
            import edge_tts  # type: ignore[import-not-found]

            seg_paths: list[Path] = []

            async def _synth_turns() -> None:
                for idx, turn in enumerate(turns, 1):
                    voice = _HOST_A_VOICE if turn["speaker"] == "A" else _HOST_B_VOICE
                    seg = out_dir / f"_pod_turn_{idx:02d}.mp3"
                    await edge_tts.Communicate(turn["text"], voice=voice).save(str(seg))
                    if seg.is_file() and seg.stat().st_size > 0:
                        seg_paths.append(seg)

            asyncio.run(_synth_turns())
            if seg_paths:
                concat_txt = out_dir / "_pod_concat.txt"
                concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_paths) + "\n", encoding="utf-8")
                meta_args = AIComplianceGate.preserve_metadata_ffmpeg_args(ai_tag=f"AI-Assisted Podcast ({topic[:30]}, GB 45438-2025)")
                proc = subprocess.run(
                    [
                        ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                        "-c:a", "libmp3lame", "-q:a", "3", *meta_args, str(audio_out),
                    ],
                    capture_output=True,
                    timeout=90,
                    check=False,
                )
                for p in seg_paths:
                    p.unlink(missing_ok=True)
                concat_txt.unlink(missing_ok=True)
                if proc.returncode == 0 and audio_out.is_file():
                    engine = "edge-tts-dual-host"
        except Exception:
            pass

    if engine != "edge-tts-dual-host":
        audio_out = out_dir / "podcast_overview.wav"
        _write_silent_wav(audio_out, duration_s=4.0)

    return {
        "ok": True,
        "topic": topic,
        "turns": len(turns),
        "engine": engine,
        "script_path": str(script_path),
        "audio_path": str(audio_out),
        "audio_bytes": audio_out.stat().st_size if audio_out.is_file() else 0,
        "gate_passed": gate.passed,
    }
