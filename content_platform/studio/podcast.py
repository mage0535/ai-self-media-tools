"""Stage 3 Dual-Host Chinese Audio Overview / Mini-Podcast generator (NotebookLM-style)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import StudioConfig
from .gates import run_all_gates
from .llm import StudioLLMClient
from .media import synthesize_tts_segments
from .runtime import atomic_write_text, dir_lock, extract_json_object, load_bundle_manifest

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
    resp = llm.complete(system_prompt="你是音频对谈脚本编剧，只输出忠实于原文的 JSON 对象。", user_prompt=prompt, expect_json=True, temperature=0.45)
    data = extract_json_object(resp.text) if resp else None
    if not data:
        return None
    turns = [
        {"speaker": "A" if str(t.get("speaker")).upper() == "A" else "B", "text": str(t.get("text") or "").strip()}
        for t in (data.get("turns") or [])
        if isinstance(t, dict) and str(t.get("text") or "").strip()
    ]
    return turns[:10] if len(turns) >= 4 else None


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
        {"speaker": "A", "text": f"核心问题不是模型不够聪明，而是没有先立好边界。1. 先落实第一条验证要点：{pt1}。"},
        {"speaker": "B", "text": "如果是在企业环境或正式发文里用这套方案，隐私和平台风控怎么用 3 步防住？"},
        {"speaker": "A", "text": f"我们在进入生成和草稿前先跑 3 项确定性检查：{pt2}，并且最终发布始终保留人工核验确认。"},
    ]


def build_podcast_overview(
    config: StudioConfig,
    bundle_or_dir: dict[str, Any] | Path | str,
    *,
    use_edge_tts: bool = True,
    use_llm: bool | None = None,
) -> dict[str, Any]:
    """Generate dual-host dialogue script and normalized MP3 overview for a bundle."""
    bundle, out_dir = load_bundle_manifest(bundle_or_dir, config, enforce_workspace=True)
    topic = str(bundle.get("topic") or out_dir.name)
    master_md = (out_dir / "master_draft.md").read_text(encoding="utf-8") if (out_dir / "master_draft.md").is_file() else topic

    llm = StudioLLMClient(config)
    should_llm = llm.available if use_llm is None else bool(use_llm and llm.available)
    turns = (_extract_turns_llm(llm, topic, master_md) if should_llm else None) or _default_turns(topic, master_md)

    raw_script = "\n\n".join(
        [f"# 双人播客对谈脚本｜{topic}", *(f"**{'主持人A（工程实战）' if t['speaker'] == 'A' else '主持人B（业务提问）'}：** {t['text']}" for t in turns)]
    )
    gate = run_all_gates(
        raw_script, platform="wechat", pillar=str(bundle.get("pillar") or "opensource_automation"),
        blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, min_chars=40,
    )

    with dir_lock(out_dir):
        script_path = atomic_write_text(out_dir / "podcast_script.md", gate.redacted_text)
        segments = [(t["text"], _HOST_A_VOICE if t["speaker"] == "A" else _HOST_B_VOICE, 3.0) for t in turns]
        tts_res, _ = synthesize_tts_segments(
            segments,
            out_dir / "podcast_overview.mp3",
            use_edge_tts=use_edge_tts,
            loudnorm=True,
            ai_tag=f"AI-Assisted Podcast ({topic[:30]}, GB 45438-2025)",
        )
        engine = "edge-tts-dual-host" if tts_res.get("engine") == "edge-tts-concurrent" else str(tts_res.get("engine") or "silent_wav_fallback")
        audio_out = Path(tts_res["path"])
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
