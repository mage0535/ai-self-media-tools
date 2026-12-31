"""Editorial evidence selects layouts, structural Panel skins, and director style presets.

Only local whitelisted presets reach the renderer, with 7-day same-platform LRU anti-repetition.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .playbooks import get_playbook
from .runtime import assert_in_workspace

TEMPLATES = {
    "bilibili": "bili_explainer", "douyin_ai": "ai_chat_demo", "douyin_pet": "warm_journal",
    "shipinhao": "light_magazine_split", "kuaishou": "street_bold_sticker",
    "youtube_shorts": "yt_clean_tech", "tiktok": "tiktok_kinetic_pop",
}
_LAYOUTS = {
    "bili_explainer": ("横屏大纲逐章点亮，右侧同步实操", "#66E7FF", ["fade", "wipeleft", "smoothleft", "dissolve"]),
    "ai_chat_demo": ("暗色对话气泡逐条演示改写", "#6FFFE0", ["slideleft", "wipeup", "zoomin", "slideright"]),
    "warm_journal": ("暖光相纸配柔和溶解，给观察留时间", "#F6C698", ["fade", "dissolve", "fadegrays", "fade"]),
    "light_magazine_split": ("米白职场杂志分屏对照误区与做法", "#15685C", ["fade", "smoothleft", "wipeup", "dissolve"]),
    "street_bold_sticker": ("黄黑贴纸逐步讲清生活窍门", "#FFE22E", ["wipeup", "slideleft", "smoothright", "fade"]),
    "yt_clean_tech": ("通透构图配英文关键词高亮和细进度条", "#84FFDF", ["fade", "smoothright", "wipeleft", "dissolve"]),
    "tiktok_kinetic_pop": ("快切配下半屏英文逐词弹跳", "#FF95E5", ["zoomin", "slideright", "wipeup", "slideleft"]),
}

VISUAL_SKINS: dict[str, dict[str, str]] = {
    "editorial_magazine": {
        "label": "杂志社论纸感",
        "caption_theme": "clean_news",
        "summary": "米白纸感底板配顶栏细黑分割线与左侧色条卡片",
    },
    "dark_terminal": {
        "label": "深色终端仪表盘",
        "caption_theme": "code_terminal",
        "summary": "深色终端底板配三点状态栏与高对比暗色步骤卡",
    },
    "minimal_glass": {
        "label": "清爽极简毛玻璃",
        "caption_theme": "frosted_glass",
        "summary": "浅灰白渐变配悬浮圆角白卡与细蓝灰分割",
    },
    "blueprint_grid": {
        "label": "深蓝工程蓝图",
        "caption_theme": "clean_news",
        "summary": "深蓝工程网格配刻度标尺与步骤编号圆章",
    },
    "pop_sticker": {
        "label": "潮酷波普贴纸",
        "caption_theme": "pop_bounce",
        "summary": "高对比波普底板配粗黑描边偏移投影与倾斜贴纸",
    },
    "warm_journal": {
        "label": "暖米横格手账",
        "caption_theme": "warm_paper",
        "summary": "暖米横格手账纸配顶部胶带装饰与柔和暖棕卡片",
    },
}

PLATFORM_SKIN_POOLS: dict[str, tuple[str, ...]] = {
    "bilibili": ("blueprint_grid", "dark_terminal", "editorial_magazine", "minimal_glass"),
    "douyin_ai": ("dark_terminal", "minimal_glass", "blueprint_grid", "pop_sticker"),
    "douyin_pet": ("warm_journal", "minimal_glass", "editorial_magazine"),
    "shipinhao": ("editorial_magazine", "warm_journal", "minimal_glass", "blueprint_grid"),
    "kuaishou": ("pop_sticker", "warm_journal", "editorial_magazine", "minimal_glass"),
    "youtube_shorts": ("minimal_glass", "blueprint_grid", "dark_terminal", "editorial_magazine"),
    "tiktok": ("pop_sticker", "dark_terminal", "minimal_glass", "blueprint_grid"),
}

CAPTION_THEMES: dict[str, dict[str, str]] = {
    "clean_news": {"label": "极简新闻底条", "style": "news_bar"},
    "code_terminal": {"label": "极客终端高亮", "style": "terminal"},
    "frosted_glass": {"label": "毛玻璃渐显条", "style": "glass"},
    "pop_bounce": {"label": "弹跳强调词级字幕", "style": "pop"},
    "high_contrast_beast": {"label": "高反差强节奏大字", "style": "beast"},
    "warm_paper": {"label": "暖纸柔和底条", "style": "warm_paper"},
}

NARRATIVE_ARCS: dict[str, dict[str, str]] = {
    "pain_question": {
        "label": "痛点反问",
        "zh_hint": "痛点反问结构：首句直接点出具体损失或常见疑问，随后逐步给出可核验做法",
        "en_hint": "Pain-question arc: open with a concrete everyday snag or direct question, then verify step by step",
        "tone": "peer_pragmatic",
    },
    "contrast_fix": {
        "label": "翻车对比",
        "zh_hint": "翻车对比结构：先摆出容易看错或漏掉的旧做法，再对照稳妥的核查动作",
        "en_hint": "Contrast-fix arc: contrast the common mistake against the clean verifiable check",
        "tone": "sharp_pitfall",
    },
    "step_checklist": {
        "label": "实操清单",
        "zh_hint": "实操清单结构：按先后顺序拆成清晰步骤，每步给出一眼能核对的判断标准",
        "en_hint": "Step-checklist arc: sequence clear actionable steps with an observable check on each step",
        "tone": "peer_pragmatic",
    },
    "myth_bust": {
        "label": "误区纠偏",
        "zh_hint": "误区纠偏结构：先指出直觉上容易误判的细节，再用具体记录演示正确核对方式",
        "en_hint": "Myth-bust arc: challenge an intuitive assumption and prove the practical check on one example",
        "tone": "sharp_pitfall",
    },
    "deep_breakdown": {
        "label": "原理拆解",
        "zh_hint": "原理拆解结构：把复杂信息拆成输入、条件与结果三层，讲清为什么会漏以及如何复核",
        "en_hint": "Deep-breakdown arc: unpack inputs, conditions, and outcomes clearly on one self-contained case",
        "tone": "calm_analyst",
    },
    "scene_story": {
        "label": "场景观察",
        "zh_hint": "场景观察结构：从真实日常小场景切入，细致呈现可观察细节与安心收尾提示",
        "en_hint": "Scene-story arc: ground the lesson in a calm everyday moment with observable details",
        "tone": "warm_companion",
    },
}

TONE_STYLES: dict[str, dict[str, str]] = {
    "peer_pragmatic": {
        "label": "平实同行实操",
        "zh_hint": "口吻平实干练，像有经验的同事直接给操作动作",
        "en_hint": "Pragmatic peer tone: clear, helpful, grounded in everyday practice",
    },
    "sharp_pitfall": {
        "label": "犀利避坑提醒",
        "zh_hint": "口吻利落直接，先提醒最容易踩的坑再给解法",
        "en_hint": "Crisp pitfall-alert tone: highlight the blind spot early and show the fix",
    },
    "calm_analyst": {
        "label": "冷静拆解分析",
        "zh_hint": "口吻沉稳清晰，重证据与条理核对",
        "en_hint": "Calm analytical tone: methodical, transparent, step-by-step verification",
    },
    "warm_companion": {
        "label": "温和生活陪伴",
        "zh_hint": "口吻温和耐心，留出观察空间与贴心叮嘱",
        "en_hint": "Warm observational tone: gentle, patient, attentive to comfort and safety",
    },
    "punchy_direct": {
        "label": "短促高能直给",
        "zh_hint": "口吻短促有力，少铺垫直奔结果与核对动作",
        "en_hint": "Punchy direct tone: brisk clauses, zero fluff, immediate practical payoff",
    },
}

LIGHTING_MOODS: dict[str, dict[str, str]] = {
    "crisp_workbench": {
        "label": "清透实验台侧光",
        "zh_prompt": "清透均匀的工作台侧光，主体边缘干净",
        "en_prompt": "crisp balanced side light with clean separation",
    },
    "cyan_rim_studio": {
        "label": "冷青轮廓暗调",
        "zh_prompt": "柔和冷调轮廓光配稳重暗底",
        "en_prompt": "soft cool cyan rim light with controlled studio contrast",
    },
    "warm_morning_window": {
        "label": "暖阳晨间窗光",
        "zh_prompt": "柔和温暖的清晨自然窗光",
        "en_prompt": "warm gentle morning window daylight with soft shadows",
    },
    "ivory_editorial_daylight": {
        "label": "米白漫射自然光",
        "zh_prompt": "明亮柔和的室内漫射自然日光",
        "en_prompt": "bright diffused daylight against a clean neutral room",
    },
    "golden_afternoon": {
        "label": "午后暖金日光",
        "zh_prompt": "通透饱满的午后暖金自然光",
        "en_prompt": "warm golden afternoon daylight with natural depth",
    },
    "airy_mint_daylight": {
        "label": "通透冷白日光",
        "zh_prompt": "清爽通透的浅调自然光",
        "en_prompt": "airy clean daylight with soft neutral fill",
    },
}

CAMERA_STYLES: dict[str, dict[str, str]] = {
    "steady_eye_level": {
        "label": "平视稳态中景",
        "zh_prompt": "平视稳定机位，主体居中偏稳，留足留白",
        "en_prompt": "steady eye-level framing with balanced negative space",
    },
    "clean_desk_demo": {
        "label": "桌面实操平视",
        "zh_prompt": "平视桌面实操视角，主体与动作区域清晰无遮挡",
        "en_prompt": "eye-level studio framing with clear foreground workspace",
    },
    "gentle_intimate_35mm": {
        "label": "35mm柔和观察",
        "zh_prompt": "35mm浅景深柔和观察机位，背景安静虚化",
        "en_prompt": "35mm lens with shallow depth of field and calm background separation",
    },
    "crisp_50mm_focus": {
        "label": "50mm聚焦特写",
        "zh_prompt": "50mm自然透视平视镜头，轮廓干净利落",
        "en_prompt": "50mm natural perspective lens at eye level with sharp subject focus",
    },
    "dynamic_wide_candid": {
        "label": "自然生活广角平视",
        "zh_prompt": "自然生活感平视广角构图，空间层次分明",
        "en_prompt": "28mm natural eye-level lifestyle framing with clear room depth",
    },
}

_PLATFORM_DEFAULTS: dict[str, tuple[str, str, str, str, str]] = {
    # (visual_skin, narrative_arc, tone_style, lighting_mood, camera_style)
    "bilibili": ("blueprint_grid", "deep_breakdown", "calm_analyst", "crisp_workbench", "clean_desk_demo"),
    "douyin_ai": ("dark_terminal", "contrast_fix", "sharp_pitfall", "cyan_rim_studio", "crisp_50mm_focus"),
    "douyin_pet": ("warm_journal", "scene_story", "warm_companion", "warm_morning_window", "gentle_intimate_35mm"),
    "shipinhao": ("editorial_magazine", "myth_bust", "calm_analyst", "ivory_editorial_daylight", "steady_eye_level"),
    "kuaishou": ("pop_sticker", "step_checklist", "punchy_direct", "golden_afternoon", "dynamic_wide_candid"),
    "youtube_shorts": ("minimal_glass", "step_checklist", "peer_pragmatic", "airy_mint_daylight", "crisp_50mm_focus"),
    "tiktok": ("pop_sticker", "pain_question", "punchy_direct", "cyan_rim_studio", "dynamic_wide_candid"),
}

_SKIN_SIGNALS: dict[str, re.Pattern[str]] = {
    "dark_terminal": re.compile(r"代码|命令|终端|报错|日志|表格|公式|API|JSON|PDF|Excel|脚本|\b(?:code|cli|json|api|spreadsheet|script|log)\b", re.I),
    "blueprint_grid": re.compile(r"原理|架构|拆解|流程|机制|对比实验|测试|规则|通知|条款|\b(?:system|workflow|test|check|rule|diagram)\b", re.I),
    "editorial_magazine": re.compile(r"职场|邮件|会议|周报|汇报|群消息|沟通|改期|报销|\b(?:meeting|email|office|report|schedule|notes)\b", re.I),
    "minimal_glass": re.compile(r"清单|收纳|整理|行李|设备|线材|设置|桌面|极简|\b(?:pack|packing|cable|gear|clean|minimal|organize|bag)\b", re.I),
    "pop_sticker": re.compile(r"避坑|千万别|买菜|冰箱|晚饭|做菜|省时|秒懂|翻车|窍门|\b(?:grocery|fridge|quick|fast|mistake|hack|aisle|shop)\b", re.I),
    "warm_journal": re.compile(r"猫|狗|宠|幼犬|猫咪|小狗|散步|陪伴|日常|观察|安心|角落|\b(?:cat|dog|pet|puppy|kitten|calm|home|cozy)\b", re.I),
}

_ARC_SIGNALS: dict[str, re.Pattern[str]] = {
    "pain_question": re.compile(r"[？?]|为什么|怎么|到底|总漏|找不到|忘了|\b(?:why|what|how|lost|forgotten|missing)\b", re.I),
    "contrast_fix": re.compile(r"对比|前后|反差|翻车|错误|改前|改后|看错|抢跑|区别|\b(?:vs|versus|instead|wrong|mistake|backtrack)\b", re.I),
    "step_checklist": re.compile(r"[1-9一二三四五]\s*(?:步|个|条|件|项)|清单|步骤|按顺序|逐一|逐条|\b(?:step|list|check|count|first|second|group)\b", re.I),
    "myth_bust": re.compile(r"以为|其实|误区|别急着|先别|算数吗|真能|编造|\b(?:myth|actually|wait|blind spot|odd)\b", re.I),
    "deep_breakdown": re.compile(r"拆解|原理|条件|例外|规则|通知|复核|核实|\b(?:condition|exception|verify|separate|compare)\b", re.I),
    "scene_story": re.compile(r"猫|狗|宠|日常|回家|散步|陪它|角落|厨房|超市|\b(?:cat|dog|pet|kitchen|store|walk|home)\b", re.I),
}


def _energy(signal):
    own = signal.get("performance", {})
    finish, views = own.get("completion_rate"), own.get("views")
    likes, saves = own.get("likes"), own.get("saves")
    if own.get("views_samples") != own.get("posts"):
        views = None
    if own.get("likes_samples") != own.get("posts"):
        likes = None
    if own.get("saves_samples") != own.get("posts"):
        saves = None
    short = signal.get("pacing") == "fast"
    # Treat lower completion as a reason to test a quicker demonstration.
    return (int(short) + int(signal.get("heat", 0) >= 75)
            + 2 * int(finish is not None and finish < 45)
            + int(bool(views and likes and likes / views >= 0.03))
            - int(bool(views and saves and saves / views >= 0.02)))


def _parse_record_timestamp(folder_name: str, payload: dict[str, Any], fallback_mtime: float) -> datetime:
    created = payload.get("created_at")
    if isinstance(created, str) and created.strip():
        try:
            dt = datetime.fromisoformat(created.strip())
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    m = re.match(r"^(\d{4}-\d{2}-\d{2})\b", folder_name)
    if m:
        try:
            return datetime.fromisoformat(m.group(1) + "T12:00:00+08:00")
        except ValueError:
            pass
    return datetime.fromtimestamp(fallback_mtime, tz=timezone.utc)


def load_recent_platform_history(config, platform: str, days: int = 7) -> list[dict[str, Any]]:
    """Read-only scan of deliveries/<platform> within `days` for LRU anti-repetition (fail-open)."""
    if config is None or not getattr(config, "workspace_dir", None) or not platform:
        return []
    try:
        base = assert_in_workspace(Path(config.workspace_dir) / "deliveries" / str(platform), config)
        if not base.is_dir() or base.is_symlink():
            return []
    except Exception:
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    records: list[tuple[datetime, str, dict[str, Any]]] = []
    try:
        subdirs = sorted(p for p in base.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []

    for folder in subdirs:
        payload: dict[str, Any] | None = None
        mtime = 0.0
        for candidate_name in ("receipt.json", "cinema_evidence.json"):
            f = folder / candidate_name
            try:
                if f.is_file() and not f.is_symlink():
                    raw = json.loads(f.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        mtime = os.stat(f).st_mtime
                        if payload is None:
                            payload = dict(raw)
                        else:
                            for k, v in raw.items():
                                payload.setdefault(k, v)
            except (OSError, ValueError, TypeError):
                continue
        if not payload:
            continue
        ts = _parse_record_timestamp(folder.name, payload, mtime)
        if ts.astimezone(timezone.utc) < cutoff:
            continue
        vr = payload.get("visual_recipe") if isinstance(payload.get("visual_recipe"), dict) else {}
        bgm = payload.get("bgm") if isinstance(payload.get("bgm"), dict) else {}
        if not bgm and isinstance(payload.get("qc"), dict) and isinstance(payload["qc"].get("bgm"), dict):
            bgm = payload["qc"]["bgm"]
        moves = vr.get("camera_moves") if isinstance(vr.get("camera_moves"), list) else []
        cuts = vr.get("transitions") if isinstance(vr.get("transitions"), list) else []
        motion_sig = ""
        if moves or cuts:
            motion_sig = ",".join(str(x) for x in moves[:5]) + "|" + ",".join(str(x) for x in cuts[:4])
        entry = {
            "recorded_at": ts.isoformat(),
            "visual_skin": str(vr.get("visual_skin") or "").strip(),
            "narrative_arc": str(vr.get("narrative_arc") or "").strip(),
            "tone_style": str(vr.get("tone_style") or "").strip(),
            "lighting_mood": str(vr.get("lighting_mood") or "").strip(),
            "camera_style": str(vr.get("camera_style") or "").strip(),
            "bgm_id": str(bgm.get("id") or "").strip(),
            "bgm_sha256": str(bgm.get("sha256") or "").strip(),
            "motion_signature": motion_sig,
        }
        if any(entry[k] for k in ("visual_skin", "narrative_arc", "bgm_id", "bgm_sha256", "motion_signature")):
            records.append((ts.astimezone(timezone.utc), folder.name, entry))

    records.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in records]


def _pick_lru_scored(
    candidates: tuple[str, ...] | list[str],
    scores: dict[str, float],
    recent_values: list[str],
    default_choice: str,
    tie_seed: int,
) -> str:
    """Rank unused candidates above used ones; among used ones prefer oldest (LRU)."""
    last_idx: dict[str, int] = {}
    for idx, val in enumerate(recent_values):
        if val:
            last_idx[val] = idx
    ranked = []
    for pos, cid in enumerate(candidates):
        used_rank = last_idx.get(cid, -1)
        sig = scores.get(cid, 0.0) + (0.18 if cid == default_choice else 0.0)
        tie = ((tie_seed + pos * 17) % 97) / 10000.0
        ranked.append((0 if used_rank < 0 else 1, used_rank, -(sig + tie), pos, cid))
    ranked.sort()
    return ranked[0][-1]


def _select_director_bundle(
    platform: str,
    topic: str,
    script_copy: str,
    signal: dict[str, Any],
    energy: int,
    recent: list[dict[str, Any]],
) -> dict[str, Any]:
    default_skin, default_arc, default_tone, default_light, default_cam = _PLATFORM_DEFAULTS[platform]
    combined = "\n".join(part for part in (str(topic or "").strip(), str(script_copy or "").strip()) if part)
    seed = int(hashlib.sha256(f"{platform}|{topic}|{script_copy[:160]}".encode("utf-8")).hexdigest()[:8], 16)

    skin_pool = PLATFORM_SKIN_POOLS[platform]
    skin_scores: dict[str, float] = {}
    for sid in skin_pool:
        pat = _SKIN_SIGNALS.get(sid)
        hits = len(pat.findall(combined)) if (pat and combined) else 0
        skin_scores[sid] = (1.0 - (0.55 ** hits)) if hits else 0.0
    if signal.get("formula") == "contrast" and "dark_terminal" in skin_scores:
        skin_scores["dark_terminal"] += 0.25
    if signal.get("formula") == "steps" and "blueprint_grid" in skin_scores:
        skin_scores["blueprint_grid"] += 0.25

    recent_skins = [str(r.get("visual_skin") or "").strip() for r in recent if r.get("visual_skin") in skin_pool]
    chosen_skin = _pick_lru_scored(skin_pool, skin_scores, recent_skins, default_skin, seed)

    if platform == "douyin_pet":
        arc_pool: tuple[str, ...] = ("scene_story", "pain_question", "step_checklist", "myth_bust")
    else:
        arc_pool = tuple(NARRATIVE_ARCS)
    arc_scores: dict[str, float] = {}
    for aid in arc_pool:
        pat = _ARC_SIGNALS.get(aid)
        hits = len(pat.findall(combined)) if (pat and combined) else 0
        arc_scores[aid] = (1.0 - (0.55 ** hits)) if hits else 0.0
    if signal.get("formula") == "steps":
        arc_scores["step_checklist"] = arc_scores.get("step_checklist", 0.0) + 0.3
    elif signal.get("formula") == "contrast":
        arc_scores["contrast_fix"] = arc_scores.get("contrast_fix", 0.0) + 0.3

    recent_arcs = [str(r.get("narrative_arc") or "").strip() for r in recent if r.get("narrative_arc") in arc_pool]
    chosen_arc = _pick_lru_scored(arc_pool, arc_scores, recent_arcs, default_arc, seed ^ 0x5A5A)

    if platform == "douyin_pet":
        chosen_tone = "warm_companion"
    elif energy >= 2 and platform in ("tiktok", "kuaishou", "douyin_ai"):
        chosen_tone = "punchy_direct" if chosen_arc in ("pain_question", "step_checklist") else NARRATIVE_ARCS[chosen_arc]["tone"]
    else:
        chosen_tone = NARRATIVE_ARCS[chosen_arc]["tone"] if combined else default_tone

    caption_theme = VISUAL_SKINS[chosen_skin]["caption_theme"]
    if platform in ("tiktok", "kuaishou") and energy >= 2 and chosen_skin == "pop_sticker":
        caption_theme = "high_contrast_beast"

    skin_to_light = {
        "editorial_magazine": "ivory_editorial_daylight",
        "dark_terminal": "cyan_rim_studio",
        "minimal_glass": "airy_mint_daylight",
        "blueprint_grid": "crisp_workbench",
        "pop_sticker": "golden_afternoon",
        "warm_journal": "warm_morning_window",
    }
    arc_to_cam = {
        "deep_breakdown": "clean_desk_demo",
        "step_checklist": "clean_desk_demo",
        "contrast_fix": "crisp_50mm_focus",
        "myth_bust": "steady_eye_level",
        "pain_question": "dynamic_wide_candid",
        "scene_story": "gentle_intimate_35mm",
    }
    lighting_mood = default_light if not combined and not recent else skin_to_light.get(chosen_skin, default_light)
    camera_style = (
        "gentle_intimate_35mm"
        if platform == "douyin_pet"
        else (default_cam if not combined and not recent else arc_to_cam.get(chosen_arc, default_cam))
    )

    bgm_avoid: list[str] = []
    for r in recent:
        for key in ("bgm_id", "bgm_sha256"):
            val = str(r.get(key) or "").strip()
            if val:
                if val in bgm_avoid:
                    bgm_avoid.remove(val)
                bgm_avoid.append(val)

    avoided_skins = list(dict.fromkeys(s for s in recent_skins if s != chosen_skin))
    preset_id = f"{platform}:{chosen_skin}:{chosen_arc}"
    return {
        "visual_skin": chosen_skin,
        "caption_theme": caption_theme,
        "narrative_arc": chosen_arc,
        "tone_style": chosen_tone,
        "lighting_mood": lighting_mood,
        "camera_style": camera_style,
        "director_preset_id": preset_id,
        "bgm_avoid_ids": bgm_avoid,
        "avoided_recent_skins": avoided_skins,
    }


def director_guidance_note(recipe: dict[str, Any], *, english: bool = False) -> str:
    """Build a compact, PII/compliance-clean director guidance note from a resolved recipe."""
    arc_id = recipe.get("narrative_arc", "")
    tone_id = recipe.get("tone_style", "")
    light_id = recipe.get("lighting_mood", "")
    cam_id = recipe.get("camera_style", "")
    arc = NARRATIVE_ARCS.get(arc_id)
    tone = TONE_STYLES.get(tone_id)
    light = LIGHTING_MOODS.get(light_id)
    cam = CAMERA_STYLES.get(cam_id)
    parts: list[str] = []
    if english:
        if arc:
            parts.append(arc["en_hint"])
        if tone:
            parts.append(tone["en_hint"])
        if light and cam:
            parts.append(f"Visual mood: {light['en_prompt']}, {cam['en_prompt']}")
        return ". ".join(parts) + ("." if parts else "")
    if arc:
        parts.append(arc["zh_hint"])
    if tone:
        parts.append(tone["zh_hint"])
    if light and cam:
        parts.append(f"画面基调：{light['zh_prompt']}，{cam['zh_prompt']}")
    return "。".join(parts) + ("。" if parts else "")


def make_recipe(platform, topic, accounts, *, script_copy: str = "", recent_history: list[dict[str, Any]] | None = None):
    """Recompute from measured features so edited JSON cannot inject filter expressions."""
    signal = accounts.get(platform, {})
    book = get_playbook(platform)
    if book["kind"] != "video":
        return None
    own = signal.get("performance", {})
    energy = _energy(signal)
    layout = TEMPLATES[platform]
    if layout == "warm_journal":
        pace = "gentle"
    elif platform in ("douyin_ai", "kuaishou", "tiktok") or (energy >= 2 and platform != "bilibili"):
        pace = "fast"
    else:
        pace = "steady"
    highlight = "word" if book["language"] == "en" else "phrase"
    numbered = re.search(r"\d|[一二三四五]个|[一二三四五]步|\b(?:two|three|four|five)\b", f"{topic} {script_copy}", re.I)
    if book["language"] != "en" and layout != "warm_journal" and (numbered or signal.get("formula") == "steps"):
        highlight = "number"
    style, accent, base_transitions = _LAYOUTS[layout]
    base_moves = ["push_in", "pan_right", "pull_out", "pan_left", "drift_up"]
    offset = int(platform in ("kuaishou", "tiktok")) + int(energy > 1) + int(signal.get("formula") == "contrast")

    recent = list(recent_history or [])
    recent_motion_sigs = {str(r.get("motion_signature") or "") for r in recent if r.get("motion_signature")}

    def _build_motion_pair(rot: int) -> tuple[list[str], list[str], str]:
        m_off = rot % len(base_moves)
        m_seq = base_moves[m_off:] + base_moves[:m_off]
        if layout != "warm_journal":
            t_off = rot % len(base_transitions)
            t_seq = list(base_transitions[t_off:] + base_transitions[:t_off])
        else:
            t_seq = list(base_transitions)
            if rot % len(base_transitions):
                # Keep >=3 distinct transitions while varying order on repeat days
                alt_orders = (
                    ["fade", "dissolve", "fadegrays", "fade"],
                    ["dissolve", "fadegrays", "fade", "dissolve"],
                    ["fadegrays", "fade", "dissolve", "fadegrays"],
                    ["fade", "fadegrays", "dissolve", "fade"],
                )
                t_seq = list(alt_orders[rot % len(alt_orders)])
        full_moves = m_seq + m_seq[:1]
        sig = ",".join(full_moves[:5]) + "|" + ",".join(t_seq[:4])
        return full_moves, t_seq, sig

    camera_moves, transitions, _ = _build_motion_pair(offset)
    if recent_motion_sigs:
        for step in range(len(base_moves)):
            cand_moves, cand_cuts, cand_sig = _build_motion_pair(offset + step)
            if cand_sig not in recent_motion_sigs:
                camera_moves, transitions = cand_moves, cand_cuts
                break

    director_bundle = _select_director_bundle(platform, str(topic or ""), str(script_copy or ""), signal, energy, recent)

    mood = book["bgm"]
    posts = own.get("posts", 0)
    finish = own.get("completion_rate")
    history = f"近30天{posts}篇" if posts else "暂无本号样本"
    if finish is not None:
        history += f"，均值完播率{finish:g}%"
    strength = signal.get("heat") or 0
    sample = {"fast": "短节奏样本", "steady": "中长讲解样本"}.get(signal.get("pacing"), "无实测时长")
    skin_label = VISUAL_SKINS[director_bundle["visual_skin"]]["label"]
    arc_label = NARRATIVE_ARCS[director_bundle["narrative_arc"]]["label"]
    light_label = LIGHTING_MOODS[director_bundle["lighting_mood"]]["label"]
    avoid_note = (
        f"7天避重已避开皮肤({','.join(director_bundle['avoided_recent_skins'])})"
        if director_bundle["avoided_recent_skins"]
        else "7天内无撞车记录"
    )
    if director_bundle["bgm_avoid_ids"]:
        avoid_note += f"，BGM避重{len(director_bundle['bgm_avoid_ids'])}首"
    reason = (
        f"{history}，匹配热度{strength:g}，{sample}。{style}。"
        f"导演风格包：{skin_label}（{director_bundle['visual_skin']}）/{arc_label}/{light_label}，{avoid_note}。"
        f"按选题和旁白匹配配乐情绪。"
    )
    return {
        "template_id": layout,
        "pacing": pace,
        "transitions": transitions,
        "camera_moves": camera_moves,
        "highlight": highlight,
        "bgm_mood": mood,
        "accent": accent,
        **director_bundle,
        "reason": reason,
    }


def resolve_recipe(
    config,
    platform,
    topic="",
    *,
    _strategy_snapshot=None,
    script_copy: str = "",
    recent_history: list[dict[str, Any]] | None = None,
):
    """Recompute from the batch's frozen signals, or the current analysis for a single work."""
    data = _strategy_snapshot
    if data is None and config is not None:
        path = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        if path.is_file():
            data = json.loads(path.read_bytes())
    accounts = (data or {}).get("pre_analysis_report", {}).get("accounts", {})
    history = load_recent_platform_history(config, platform, days=7) if recent_history is None else list(recent_history)
    return make_recipe(platform, topic, accounts, script_copy=script_copy, recent_history=history)
