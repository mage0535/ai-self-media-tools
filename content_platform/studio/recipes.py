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

from .accounts import VIDEO, is_pet
from .framing import FRAMED, FRAMINGS
from .playbooks import get_playbook
from .runtime import assert_in_workspace

TEMPLATES = {name: account.template for name, account in VIDEO.items()}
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

PLATFORM_SKIN_POOLS: dict[str, tuple[str, ...]] = {name: account.skins for name, account in VIDEO.items()}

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

# Spatial compositions of the reviewed board. Every skin can carry every composition, so both can rotate.
SPATIAL_LAYOUTS: dict[str, str] = {
    "editorial_sheet": "社论版面",
    "chat_thread": "对话气泡",
    "evidence_hero": "证据主视觉",
    "split_compare": "左右对照",
    "vertical_timeline": "纵向时间轴",
    "telemetry_ab": "遥测双栏对照",
    "spotlight_hud": "焦点演示舞台",
    "workbench_flow": "固定工作台流",
    "swiss_grid": "极简知识格栅",
}

MOTION_STYLES: dict[str, dict[str, str]] = {
    "modular_assembly": {"label": "装配式分帧弹入", "summary": "底板先落位，标题与卡片错峰弹入，告别默认淡入淡出"},
    "word_spotlight": {"label": "随词高亮聚焦", "summary": "关键证据随口播触发下划线与聚焦框"},
    "in_place_swap": {"label": "原位状态刷新", "summary": "外框容器固定，旧态灰化、新态原位高亮替换"},
    "node_flow": {"label": "节点连线脉冲", "summary": "SVG 路径连线流动脉冲，串联步骤与因果依赖"},
    "eased_punch": {"label": "缓动变速推拉", "summary": "缓起快落定稳再出结论，强化节奏呼吸感"},
    "calm_settled": {"label": "静稳克制读表", "summary": "高密度数据与表格停稳零晃动，保障手机端清晰可读"},
}

VISUAL_MEDIUMS: dict[str, str] = {
    "screen_capture": "真实操作录屏舞台",
    "real_video": "真实实拍/授权视频画面",
    "pose_reference": "姿态与穿搭参考视觉",
    "presenter_cutaway": "人物口播与证据切镜",
    "remotion_diagram": "原生动态图解与工作台",
}

BACKDROP_MODES: dict[str, str] = {
    "solid_atmosphere": "纯净动态光影画布（高密度数据与表格清晰首选）",
    "photo_scrim": "高清实景/AI底图+定向压暗景深罩（有氛围且文字高对比）",
    "motion_broll": "真实实拍/录屏动态B-roll底板（强现场信任感与钩子）",
    "gpu_wan22_hero": "算力池高仿真动态视频镜头（精准用于关键钩子/情绪镜）",
}

COVER_ARCHETYPES: dict[str, str] = {
    "hud_telemetry_cover": "科技暗调遥测双数对比封面",
    "editorial_magazine_cover": "杂志社论留白排版封面",
    "swiss_typo_poster": "瑞士极简大字海报封面",
    "lookbook_portrait_cover": "人像/穿搭满屏实景时尚封面",
    "split_before_after_cover": "左右/上下翻车对比冲击封面",
}

ILLUSTRATION_STYLES: dict[str, str] = {
    "annotated_ui_card": "实拍界面标注说明插图",
    "metric_comparison_infographic": "同口径指标对比信息图",
    "editorial_scene_callout": "实景氛围底图+重点摘录插图",
    "swiss_checklist_sheet": "瑞士格栅步骤清单插图",
    "lookbook_spec_sheet": "穿搭/商品卖点规格卡插图",
}

_COVER_SIGNALS: dict[str, re.Pattern[str]] = {
    "hud_telemetry_cover": re.compile(r"参数|延迟|帧率|实测|基准|终端|代码|AI|\b(?:benchmark|latency|fps|cli|code|telemetry)\b", re.I),
    "editorial_magazine_cover": re.compile(r"深度|复盘|指南|职场|汇报|规则|分析|\b(?:editorial|review|guide|office|analysis)\b", re.I),
    "swiss_typo_poster": re.compile(r"清单|规则|条|招|盘点|要点|总结|\b(?:checklist|rules|tips|summary|poster)\b", re.I),
    "lookbook_portrait_cover": re.compile(r"穿搭|女装|换装|姿态|模特|上身|人像|宠物|\b(?:outfit|fashion|pose|portrait|lookbook|pet)\b", re.I),
    "split_before_after_cover": re.compile(r"对比|翻车|改前|改后|避坑|误区|差距|\b(?:vs|compare|before|after|mistake|pitfall)\b", re.I),
}

_ILLUSTRATION_SIGNALS: dict[str, re.Pattern[str]] = {
    "annotated_ui_card": re.compile(r"界面|录屏|工具|开源|按钮|安装|插件|控制台|\b(?:ui|screen|tool|install|console|plugin)\b", re.I),
    "metric_comparison_infographic": re.compile(r"参数|耗时|对比|倍率|单价|算式|数据|\b(?:metric|compare|ratio|formula|data)\b", re.I),
    "editorial_scene_callout": re.compile(r"职场|办公|故事|日常|场景|门店|复盘|\b(?:office|story|daily|scene|store|review)\b", re.I),
    "swiss_checklist_sheet": re.compile(r"清单|步骤|规则|核对|要点|防翻车|\b(?:checklist|steps|rules|verify)\b", re.I),
    "lookbook_spec_sheet": re.compile(r"穿搭|女装|外套|面料|尺码|价格|上新|\b(?:outfit|coat|fabric|size|price|lookbook)\b", re.I),
}

_BACKDROP_SIGNALS: dict[str, re.Pattern[str]] = {
    "solid_atmosphere": re.compile(r"算式|公式|参数|表格|条款|代码|延迟|基准|口径|\b(?:formula|spec|table|code|benchmark|latency)\b", re.I),
    "photo_scrim": re.compile(r"职场|办公|工位|穿搭|换装|避坑|指南|复盘|效率|日常|门店|\b(?:office|desk|outfit|guide|review|workflow|store)\b", re.I),
    "motion_broll": re.compile(r"录屏|实拍|现场|开箱|宠物|猫|狗|居家|做菜|散步|演示|\b(?:screen|real|footage|unbox|pet|cat|dog|home|demo)\b", re.I),
    "gpu_wan22_hero": re.compile(r"高仿真|电影感|大片|动态|3秒|震撼|光影|拟真|\b(?:cinematic|photoreal|hero|dynamic|film)\b", re.I),
}

_MEDIUM_SIGNALS: dict[str, re.Pattern[str]] = {
    "screen_capture": re.compile(r"录屏|软件|界面|按钮|网页|安装|插件|工具|开源|CLI|GitHub|Excel|\b(?:screen|ui|app|tool|browser|repo|install|cli)\b", re.I),
    "real_video": re.compile(r"实拍|宠物|猫|狗|日常|现场|门店|实物|开箱|居家|做菜|散步|\b(?:footage|pet|cat|dog|real|live|shop|daily|home)\b", re.I),
    "pose_reference": re.compile(r"穿搭|姿态|姿势|女装|换装|模特|构图|机位|三视图|\b(?:pose|outfit|apparel|fashion|model|angle)\b", re.I),
    "presenter_cutaway": re.compile(r"口播|大实话|故事|避坑|老板|分享|问答|提问|评论|\b(?:talk|story|qa|question|comment|host|presenter)\b", re.I),
    "remotion_diagram": re.compile(r"算式|推导|单价|参数|倍率|流程|节点|架构|对比|清单|原理|\b(?:formula|metric|ratio|flow|node|diagram|table|compare)\b", re.I),
}


def choose_scene_mediums(scenes: list[dict[str, Any]], topic: str = "", platform: str = "",
                         available_assets: set[str] | None = None) -> list[str]:
    """Select the best visual medium per scene so one film can mix media naturally."""
    avail = set(available_assets) if available_assets is not None else set(VISUAL_MEDIUMS)
    pool = tuple(m for m in VISUAL_MEDIUMS if m in avail) or ("remotion_diagram",)
    result: list[str] = []
    for idx, sc in enumerate(scenes):
        text = " ".join(str(sc.get(k) or "") for k in ("headline", "narration", "anchor"))
        if idx == 0 and topic:
            text = f"{topic} {text}"
        scores = _signal_scores(pool, _MEDIUM_SIGNALS, text)
        # Mild diversity penalty if previous two scenes used the exact same medium
        if len(result) >= 2 and result[-1] == result[-2] and len(pool) > 1:
            scores[result[-1]] -= 0.45
        best = max(pool, key=lambda m: (scores[m], -pool.index(m)))
        result.append(best)
    return result


def score_combo_weights(metrics_history: list[dict[str, Any]], *, explore_ratio: float = 0.2) -> dict[str, float]:
    """80/20 explore-exploit weighting from imported platform metrics (fail-open)."""
    if not metrics_history:
        return {}
    totals: dict[str, list[float]] = {}
    for row in metrics_history:
        key = str(row.get("combo_key") or "").strip()
        val = row.get("score")
        if key and isinstance(val, (int, float)):
            totals.setdefault(key, []).append(float(val))
    if not totals:
        return {}
    exploit = max(0.0, min(1.0, 1.0 - float(explore_ratio)))
    return {k: round((sum(vs) / len(vs)) * exploit + float(explore_ratio) * 50.0, 2) for k, vs in totals.items()}

_SPATIAL_SIGNALS: dict[str, re.Pattern[str]] = {
    "editorial_sheet": re.compile(r"规则|条款|通知|长文|合同|\b(?:rules?|terms|policy|article)\b", re.I),
    "chat_thread": re.compile(r"群聊|群消息|消息|对话|回复|答复|提问|追问|\b(?:chat|messages?|reply|replies|ask|prompts?)\b", re.I),
    "evidence_hero": re.compile(r"数字|金额|证据|核对|查到|找到|\b(?:numbers?|proof|evidence|check|find)\b", re.I),
    "split_compare": re.compile(r"对比|对照|错误|翻车|改前|改后|区别|\b(?:vs|versus|compare|mistake|wrong|instead|difference)\b", re.I),
    "vertical_timeline": re.compile(r"步骤|顺序|时间|先.{1,12}再|几点|流程|\b(?:steps?|order|timeline|schedule|first|then|before)\b", re.I),
    "telemetry_ab": re.compile(r"参数|指标|实测|倍率|帧率|精度|延迟|功耗|良率|产能|基准|\b(?:benchmark|metric|latency|fps|ratio|spec|throughput|yield)\b", re.I),
    "spotlight_hud": re.compile(r"演示|录屏|界面|工具|项目|开源|安装|插件|按钮|CLI|GitHub|\b(?:demo|ui|tool|repo|install|screen|plugin|open.?source)\b", re.I),
    "workbench_flow": re.compile(r"订单|账单|单价|算式|推导|节点|连线|工作流|复算|条件|\b(?:order|bill|formula|node|workflow|pipeline|recalculate)\b", re.I),
    "swiss_grid": re.compile(r"清单|技巧|要点|总结|盘点|[一二三四五六七八九十\d]+[种个条招]|\b(?:checklist|tips|rules|methods|grid|summary|essentials)\b", re.I),
}

_MOTION_SIGNALS: dict[str, re.Pattern[str]] = {
    "modular_assembly": re.compile(r"清单|步骤|技巧|盘点|拆解|组件|\b(?:checklist|steps?|tips|modular|parts?)\b", re.I),
    "word_spotlight": re.compile(r"演示|录屏|工具|开源|证据|关键词|界面|\b(?:demo|tool|repo|evidence|highlight|ui)\b", re.I),
    "in_place_swap": re.compile(r"改前|改后|替换|修正|翻车|对比|错误|改色|\b(?:replace|fix|before|after|compare|mistake|swap)\b", re.I),
    "node_flow": re.compile(r"流程|节点|连线|依赖|工作流|订单|推导|因果|\b(?:flow|node|pipeline|dependency|order|causal)\b", re.I),
    "eased_punch": re.compile(r"反转|悬念|为什么|真相|实测|揭秘|\b(?:reveal|why|truth|twist|benchmark)\b", re.I),
    "calm_settled": re.compile(r"参数|指标|价格|金额|条款|表格|口径|\b(?:price|amount|terms|table|spec|metric)\b", re.I),
}

_LIGHTING_SIGNALS: dict[str, re.Pattern[str]] = {
    "cyan_rim_studio": re.compile(r"代码|终端|实测|基准|延迟|帧率|硬件|AI|开源|黑屏|夜|\b(?:code|cli|benchmark|latency|fps|studio|dark|tech)\b", re.I),
    "crisp_workbench": re.compile(r"拆解|原理|工作流|订单|算式|核验|清单|架构|流程|\b(?:workbench|workflow|formula|verify|audit|architecture)\b", re.I),
    "ivory_editorial_daylight": re.compile(r"复盘|规则|条款|报告|职场|会议|汇报|社论|深度|\b(?:editorial|report|policy|office|review|analysis)\b", re.I),
    "warm_morning_window": re.compile(r"日常|宠物|猫|狗|居家|陪伴|温暖|治愈|清晨|故事|\b(?:pet|cat|dog|home|morning|cozy|story|daily)\b", re.I),
    "golden_afternoon": re.compile(r"穿搭|换装|门店|探店|下午|生活|好物|避坑|窍门|\b(?:outfit|fashion|shop|lifestyle|hack|golden|afternoon)\b", re.I),
    "airy_mint_daylight": re.compile(r"极简|收纳|整理|效率|插件|工具|清爽|界面|设置|\b(?:minimal|clean|organize|plugin|ui|setup|fresh)\b", re.I),
}

_CAMERA_SIGNALS: dict[str, re.Pattern[str]] = {
    "clean_desk_demo": re.compile(r"演示|录屏|实操|步骤|算式|表格|界面|安装|工具|\b(?:demo|screen|steps?|formula|table|ui|install|desk)\b", re.I),
    "crisp_50mm_focus": re.compile(r"细节|对比|参数|差距|翻车|改前|改后|核对|穿搭|\b(?:detail|compare|metric|mistake|verify|outfit|close)\b", re.I),
    "steady_eye_level": re.compile(r"规则|条款|结论|复盘|真相|误区|大实话|口播|\b(?:rules?|terms|truth|myth|review|talk|steady)\b", re.I),
    "gentle_intimate_35mm": re.compile(r"日常|陪伴|故事|宠物|猫|狗|居家|观察|感受|\b(?:daily|story|pet|cat|dog|home|gentle|calm)\b", re.I),
    "dynamic_wide_candid": re.compile(r"现场|探店|开箱|场景|为什么|怎么|避坑|全局|\b(?:scene|shop|unbox|why|how|wide|candid)\b", re.I),
}

# The approved archetype decides the story. These arcs phrase that same story, so the storyboard
# brief never receives two unrelated structures.
_ARCHETYPE_ARCS: dict[str, tuple[str, ...]] = {
    "contrarian": ("myth_bust", "contrast_fix"),
    "postmortem": ("contrast_fix", "deep_breakdown", "pain_question"),
    "walkthrough": ("step_checklist", "scene_story"),
    "comparison": ("contrast_fix", "deep_breakdown"),
    "mystery": ("pain_question", "deep_breakdown"),
    "reversal": ("myth_bust", "scene_story", "pain_question"),
}

# How each story shape is staged: preferred compositions, then the camera move it opens on.
_ARC_STAGING: dict[str, tuple[tuple[str, ...], str]] = {
    "pain_question": (("spotlight_hud", "chat_thread", "evidence_hero"), "push_in"),
    "contrast_fix": (("telemetry_ab", "split_compare", "evidence_hero"), "pan_right"),
    "step_checklist": (("swiss_grid", "vertical_timeline", "editorial_sheet"), "drift_up"),
    "myth_bust": (("telemetry_ab", "evidence_hero", "split_compare"), "pull_out"),
    "deep_breakdown": (("workbench_flow", "evidence_hero", "vertical_timeline"), "push_in"),
    "scene_story": (("editorial_sheet", "swiss_grid", "vertical_timeline"), "pan_left"),
}

# (visual_skin, narrative_arc, tone_style, lighting_mood, camera_style)
_PLATFORM_DEFAULTS = {name: account.defaults for name, account in VIDEO.items()}

# Pure copy-genre and communication-intent signals. Never bind any skin to a niche, species, or account.
_SKIN_SIGNALS: dict[str, re.Pattern[str]] = {
    "dark_terminal": re.compile(r"代码|命令|终端|报错|日志|公式|API|JSON|PDF|Excel|脚本|快捷键|调试|\b(?:code|cli|json|api|spreadsheet|script|log|debug|shortcut)\b", re.I),
    "blueprint_grid": re.compile(r"原理|架构|拆解|流程|机制|对比实验|测试|规则|通知|条款|核对标准|结构|\b(?:system|workflow|test|check|rule|diagram|structure|criteria)\b", re.I),
    "editorial_magazine": re.compile(r"深度|分析|观察|趋势|观点|复盘|报道|案例|真相|指南|汇总|沟通|汇报|会议|邮件|周报|\b(?:analysis|report|guide|case|review|summary|meeting|email|notes|editorial)\b", re.I),
    "minimal_glass": re.compile(r"清单|用品|必买|收纳|整理|准备|设置|极简|实用|逐项|打勾|步骤|\b(?:checklist|list|pack|packing|gear|clean|minimal|organize|setup|essentials|steps?)\b", re.I),
    "pop_sticker": re.compile(r"避坑|千万别|误区|翻车|窍门|省时|秒懂|别急着|先别|实用技巧|\b(?:quick|fast|mistake|hack|pitfall|avoid|warning|trick)\b", re.I),
    "warm_journal": re.compile(r"陪伴|故事|暖心|安心|温柔|慢下来|心情|感受|相处|随笔|治愈|留白|\b(?:story|calm|cozy|warm|gentle|comfort|journal|companion|quiet)\b", re.I),
}

_ARC_SIGNALS: dict[str, re.Pattern[str]] = {
    "pain_question": re.compile(r"[？?]|为什么|怎么|到底|总漏|找不到|忘了|\b(?:why|what|how|lost|forgotten|missing)\b", re.I),
    "contrast_fix": re.compile(r"对比|前后|反差|翻车|错误|改前|改后|看错|抢跑|区别|\b(?:vs|versus|instead|wrong|mistake|backtrack)\b", re.I),
    "step_checklist": re.compile(r"[1-9一二三四五]\s*(?:步|个|条|件|项)|清单|步骤|按顺序|逐一|逐条|\b(?:step|list|check|count|first|second|group)\b", re.I),
    "myth_bust": re.compile(r"以为|其实|误区|别急着|先别|算数吗|真能|编造|\b(?:myth|actually|wait|blind spot|odd)\b", re.I),
    "deep_breakdown": re.compile(r"拆解|原理|条件|例外|规则|通知|复核|核实|\b(?:condition|exception|verify|separate|compare)\b", re.I),
    "scene_story": re.compile(r"日常|回家|散步|陪伴|相处|角落|现场|真实经历|故事|\b(?:story|home|walk|scene|moment|daily|experience)\b", re.I),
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


def _editorial_copy(text: str) -> str:
    """Signals come from the story, never from source URLs or the instructions wrapped around them."""
    text = re.sub(r"https?://\S+", " ", str(text or ""))
    text = re.sub(r"Approved references, do not invent claims or display URLs:", " ", text)
    # Our own note to the writer describes the pictures, not the story.
    return re.sub(r"Scene \d shows this real picture: |A scene that only lists items or amounts shows its own table instead\.", " ", text).strip()


def _signal_scores(pool, signals, text) -> dict[str, float]:
    hits = {name: len(signals[name].findall(text)) if text else 0 for name in pool}
    return {name: 1.0 - 0.55 ** count if count else 0.0 for name, count in hits.items()}


def _shown_layout(payload: dict[str, Any], recipe: dict[str, Any]) -> str:
    """The composition the audience really saw. A filmed story has no panel at all."""
    qc = payload.get("qc") if isinstance(payload.get("qc"), dict) else {}
    if "digital_24g_wan22" in (payload.get("render_backend"), qc.get("render_backend")):
        return ""
    host = payload.get("presenter") if isinstance(payload.get("presenter"), dict) else {}
    if "verified" in (host.get("state"), qc.get("presenter_state")) or not recipe.get("spatial_layout"):
        return "editorial_sheet" if recipe.get("visual_skin") else ""
    return str(recipe["spatial_layout"]).strip()


def _shown_opening(payload: dict[str, Any]) -> str:
    """How the first scene showed its supplied picture. Empty when it opened on a native board."""
    rows = payload.get("scene_media")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    name = first.get("framing", FRAMED) if first.get("source_sha256") else ""
    return name if name in FRAMINGS else ""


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

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max(1, int(days)))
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
        try:
            ts = _parse_record_timestamp(folder.name, payload, mtime).astimezone(timezone.utc)
        except (OverflowError, OSError, ValueError):
            continue
        # A clock error in the future would otherwise stay the most recent film forever.
        if not cutoff <= ts <= now + timedelta(days=1):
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
            "spatial_layout": _shown_layout(payload, vr),
            "motion_style": str(vr.get("motion_style") or "").strip(),
            "primary_medium": str(vr.get("primary_medium") or "").strip(),
            "backdrop_mode": str(vr.get("backdrop_mode") or "").strip(),
            "cover_archetype": str(vr.get("cover_archetype") or "").strip(),
            "illustration_style": str(vr.get("illustration_style") or "").strip(),
            "narrative_arc": str(vr.get("narrative_arc") or "").strip(),
            "tone_style": str(vr.get("tone_style") or "").strip(),
            "lighting_mood": str(vr.get("lighting_mood") or "").strip(),
            "camera_style": str(vr.get("camera_style") or "").strip(),
            "bgm_id": str(bgm.get("id") or "").strip(),
            "bgm_sha256": str(bgm.get("sha256") or "").strip(),
            "motion_signature": motion_sig,
            "opening_framing": _shown_opening(payload),
        }
        if any(entry[k] for k in ("visual_skin", "narrative_arc", "bgm_id", "bgm_sha256", "motion_signature")):
            records.append((ts, folder.name, entry))

    records.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in records]


def _pick_lru_scored(
    candidates: tuple[str, ...] | list[str],
    scores: dict[str, float],
    recent_values: list[str],
    default_choice: str,
    tie_seed: int,
    *,
    fit_first: bool = False,
) -> str:
    """Rank unused candidates above used ones (LRU); when fit_first=True, keep physically fitting media ahead of unfit ones."""
    last_idx: dict[str, int] = {}
    for idx, val in enumerate(recent_values):
        if val:
            last_idx[val] = idx
    max_sig = max((scores.get(cid, 0.0) for cid in candidates), default=0.0)
    has_signal = max_sig > 0.0
    if fit_first and not has_signal and default_choice in candidates:
        return default_choice
    fit_floor = max_sig * 0.45 if (fit_first and max_sig >= 0.45) else 0.0
    ranked = []
    for pos, cid in enumerate(candidates):
        used_rank = last_idx.get(cid, -1)
        sig = scores.get(cid, 0.0) + (0.01 if not has_signal and cid == default_choice else 0.0)
        fit_tier = 0 if (fit_floor == 0.0 or scores.get(cid, 0.0) >= fit_floor) else 1
        tie = ((tie_seed + pos * 17) % 97) / 10000.0
        ranked.append((fit_tier, 0 if used_rank < 0 else 1, used_rank, -(sig + tie), pos, cid))
    ranked.sort()
    return ranked[0][-1]


def _select_director_bundle(
    platform: str,
    topic: str,
    script_copy: str,
    signal: dict[str, Any],
    energy: int,
    recent: list[dict[str, Any]],
    archetype: str = "",
) -> dict[str, Any]:
    default_skin, default_arc, default_tone, default_light, default_cam = _PLATFORM_DEFAULTS[platform]
    combined = "\n".join(part for part in (str(topic or "").strip(), str(script_copy or "").strip()) if part)
    seed = int(hashlib.sha256(f"{platform}|{topic}|{script_copy[:160]}".encode("utf-8")).hexdigest()[:8], 16)

    skin_pool = PLATFORM_SKIN_POOLS[platform]
    skin_scores = _signal_scores(skin_pool, _SKIN_SIGNALS, combined)
    if signal.get("formula") == "contrast" and "dark_terminal" in skin_scores:
        skin_scores["dark_terminal"] += 0.25
    if signal.get("formula") == "steps" and "blueprint_grid" in skin_scores:
        skin_scores["blueprint_grid"] += 0.25

    recent_skins = [str(r.get("visual_skin") or "").strip() for r in recent if r.get("visual_skin") in skin_pool]
    chosen_skin = _pick_lru_scored(skin_pool, skin_scores, recent_skins, default_skin, seed)

    arc_pool = tuple(NARRATIVE_ARCS)
    fitting = tuple(a for a in _ARCHETYPE_ARCS.get(archetype, ()) if a in arc_pool)
    if len(fitting) == 1 and fitting[0] != "scene_story":
        fitting += ("scene_story",)  # A plain observation suits any story, so two films in a row never share an arc.
    arc_pool = fitting or arc_pool
    arc_scores = _signal_scores(arc_pool, _ARC_SIGNALS, combined)
    if signal.get("formula") == "steps":
        arc_scores["step_checklist"] = arc_scores.get("step_checklist", 0.0) + 0.3
    elif signal.get("formula") == "contrast":
        arc_scores["contrast_fix"] = arc_scores.get("contrast_fix", 0.0) + 0.3

    recent_arcs = [str(r.get("narrative_arc") or "").strip() for r in recent if r.get("narrative_arc") in arc_pool]
    chosen_arc = _pick_lru_scored(arc_pool, arc_scores, recent_arcs, default_arc, seed ^ 0x5A5A)

    layout_pool = VIDEO[platform].layouts
    recent_layouts = [str(r.get("spatial_layout") or "") for r in recent if r.get("spatial_layout") in layout_pool]
    # The story shape leads and the topic's own words refine it, so layout and script move as one set.
    layout_scores = _signal_scores(layout_pool, _SPATIAL_SIGNALS, combined)
    for rank, name in enumerate(_ARC_STAGING[chosen_arc][0]):
        if name in layout_scores:
            layout_scores[name] += 0.5 - 0.2 * rank
    chosen_layout = _pick_lru_scored(layout_pool, layout_scores, recent_layouts, layout_pool[0], seed ^ 0x33CC)
    # A second composition carries scenes 2 and 4, so one film is not five copies of the same screen.
    others = [name for name in layout_pool if name != chosen_layout]
    partner = max(others, key=lambda name: (layout_scores[name], -others.index(name)))

    motion_pool = tuple(MOTION_STYLES.keys())
    recent_motions = [str(r.get("motion_style") or "") for r in recent if r.get("motion_style") in motion_pool]
    motion_scores = _signal_scores(motion_pool, _MOTION_SIGNALS, combined)
    if VIDEO[platform].fast_cuts and energy >= 1:
        motion_scores["eased_punch"] += 0.15
        motion_scores["word_spotlight"] += 0.12
    elif not VIDEO[platform].fast_cuts:
        motion_scores["calm_settled"] += 0.15
        motion_scores["node_flow"] += 0.12
    chosen_motion_style = _pick_lru_scored(motion_pool, motion_scores, recent_motions, "modular_assembly", seed ^ 0x71E3)

    medium_pool = tuple(VISUAL_MEDIUMS.keys())
    recent_mediums = [str(r.get("primary_medium") or "") for r in recent if r.get("primary_medium") in medium_pool]
    medium_scores = _signal_scores(medium_pool, _MEDIUM_SIGNALS, combined)
    chosen_medium = _pick_lru_scored(medium_pool, medium_scores, recent_mediums, "remotion_diagram", seed ^ 0x4B2D, fit_first=True)

    backdrop_pool = tuple(BACKDROP_MODES.keys())
    recent_backdrops = [str(r.get("backdrop_mode") or "") for r in recent if r.get("backdrop_mode") in backdrop_pool]
    backdrop_scores = _signal_scores(backdrop_pool, _BACKDROP_SIGNALS, combined)
    if max(backdrop_scores.values(), default=0.0) == 0.0:
        chosen_backdrop = "solid_atmosphere"
    else:
        if VIDEO[platform].fast_cuts and energy >= 1:
            backdrop_scores["solid_atmosphere"] += 0.14
            backdrop_scores["photo_scrim"] += 0.10
        else:
            backdrop_scores["solid_atmosphere"] += 0.14
        chosen_backdrop = _pick_lru_scored(backdrop_pool, backdrop_scores, recent_backdrops, "solid_atmosphere", seed ^ 0x83C1, fit_first=True)

    cover_pool = tuple(COVER_ARCHETYPES.keys())
    recent_covers = [str(r.get("cover_archetype") or "") for r in recent if r.get("cover_archetype") in cover_pool]
    cover_scores = _signal_scores(cover_pool, _COVER_SIGNALS, combined)
    chosen_cover = _pick_lru_scored(cover_pool, cover_scores, recent_covers, "editorial_magazine_cover", seed ^ 0x51F3)

    illus_pool = tuple(ILLUSTRATION_STYLES.keys())
    recent_illus = [str(r.get("illustration_style") or "") for r in recent if r.get("illustration_style") in illus_pool]
    illus_scores = _signal_scores(illus_pool, _ILLUSTRATION_SIGNALS, combined)
    chosen_illus = _pick_lru_scored(illus_pool, illus_scores, recent_illus, "editorial_scene_callout", seed ^ 0x29E7)

    # Lighting & camera are driven by platform + topic + copy signals + 7-day LRU (never 1-to-1 locked to skin/arc).
    skin_light_affinity = {
        "editorial_magazine": "ivory_editorial_daylight",
        "dark_terminal": "cyan_rim_studio",
        "minimal_glass": "airy_mint_daylight",
        "blueprint_grid": "crisp_workbench",
        "pop_sticker": "golden_afternoon",
        "warm_journal": "warm_morning_window",
    }
    arc_cam_affinity = {
        "deep_breakdown": "clean_desk_demo",
        "step_checklist": "clean_desk_demo",
        "contrast_fix": "crisp_50mm_focus",
        "myth_bust": "steady_eye_level",
        "pain_question": "dynamic_wide_candid",
        "scene_story": "gentle_intimate_35mm",
    }
    light_pool = tuple(LIGHTING_MOODS.keys())
    recent_lights = [str(r.get("lighting_mood") or "") for r in recent if r.get("lighting_mood") in light_pool]
    light_scores = _signal_scores(light_pool, _LIGHTING_SIGNALS, combined)
    if skin_light_affinity.get(chosen_skin) in light_scores:
        light_scores[skin_light_affinity[chosen_skin]] += 0.15
    if default_light in light_scores and not VIDEO[platform].fast_cuts:
        light_scores[default_light] += 0.10
    lighting_mood = _pick_lru_scored(light_pool, light_scores, recent_lights, default_light, seed ^ 0x62A9)

    cam_pool = tuple(CAMERA_STYLES.keys())
    recent_cams = [str(r.get("camera_style") or "") for r in recent if r.get("camera_style") in cam_pool]
    cam_scores = _signal_scores(cam_pool, _CAMERA_SIGNALS, combined)
    if arc_cam_affinity.get(chosen_arc) in cam_scores:
        cam_scores[arc_cam_affinity[chosen_arc]] += 0.15
    if VIDEO[platform].fast_cuts and energy >= 1:
        cam_scores["crisp_50mm_focus"] += 0.10
    camera_style = _pick_lru_scored(cam_pool, cam_scores, recent_cams, default_cam, seed ^ 0x91D7)

    # Cross-film 7-dimension diversity guard: ensure consecutive films differ on >=5 dimensions when pools allow.
    if recent:
        last = recent[-1]
        same_dims = sum([
            chosen_skin == str(last.get("visual_skin") or ""),
            chosen_layout == str(last.get("spatial_layout") or ""),
            chosen_arc == str(last.get("narrative_arc") or ""),
            chosen_motion_style == str(last.get("motion_style") or ""),
            chosen_medium == str(last.get("primary_medium") or ""),
            chosen_backdrop == str(last.get("backdrop_mode") or ""),
            lighting_mood == str(last.get("lighting_mood") or ""),
            camera_style == str(last.get("camera_style") or ""),
        ])
        if same_dims > 1:
            alt_motions = [m for m in motion_pool if m != str(last.get("motion_style") or "")]
            if alt_motions and chosen_motion_style == str(last.get("motion_style") or ""):
                chosen_motion_style = max(alt_motions, key=lambda m: (motion_scores[m], -alt_motions.index(m)))
            if max(backdrop_scores.values(), default=0.0) > 0.0:
                alt_backdrops = [b for b in backdrop_pool if b != str(last.get("backdrop_mode") or "")]
                if alt_backdrops and chosen_backdrop == str(last.get("backdrop_mode") or ""):
                    chosen_backdrop = max(alt_backdrops, key=lambda b: (backdrop_scores[b], -alt_backdrops.index(b)))
            alt_lights = [lt for lt in light_pool if lt != str(last.get("lighting_mood") or "")]
            if alt_lights and lighting_mood == str(last.get("lighting_mood") or ""):
                lighting_mood = max(alt_lights, key=lambda lt: (light_scores[lt], -alt_lights.index(lt)))
            alt_cams = [cm for cm in cam_pool if cm != str(last.get("camera_style") or "")]
            if alt_cams and camera_style == str(last.get("camera_style") or ""):
                camera_style = max(alt_cams, key=lambda cm: (cam_scores[cm], -alt_cams.index(cm)))
            alt_layouts = [l for l in layout_pool if l != str(last.get("spatial_layout") or "")]
            if alt_layouts and chosen_layout == str(last.get("spatial_layout") or ""):
                chosen_layout = max(alt_layouts, key=lambda l: (layout_scores[l], -alt_layouts.index(l)))
                others = [name for name in layout_pool if name != chosen_layout]
                partner = max(others, key=lambda name: (layout_scores[name], -others.index(name)))

    if energy >= 2 and VIDEO[platform].fast_cuts:
        chosen_tone = "punchy_direct" if chosen_arc in ("pain_question", "step_checklist") else NARRATIVE_ARCS[chosen_arc]["tone"]
    else:
        chosen_tone = NARRATIVE_ARCS[chosen_arc]["tone"] if combined else default_tone

    caption_theme = VISUAL_SKINS[chosen_skin]["caption_theme"]
    if chosen_skin == "pop_sticker" and energy >= 2:
        caption_theme = "high_contrast_beast"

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
        "spatial_layout": chosen_layout,
        "partner_layout": partner,
        "motion_style": chosen_motion_style,
        "primary_medium": chosen_medium,
        "backdrop_mode": chosen_backdrop,
        "cover_archetype": chosen_cover,
        "illustration_style": chosen_illus,
        "caption_theme": caption_theme,
        "narrative_arc": chosen_arc,
        "tone_style": chosen_tone,
        "lighting_mood": lighting_mood,
        "camera_style": camera_style,
        "director_preset_id": preset_id,
        "bgm_avoid_ids": bgm_avoid,
        "avoided_recent_skins": avoided_skins,
        # Oldest first. The opening scene avoids these pairs of framing and skin.
        "recent_openings": [f"{r['opening_framing']}:{r['visual_skin']}" for r in recent
                            if r.get("opening_framing") and r.get("visual_skin")],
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


def make_recipe(platform, topic, accounts, *, script_copy: str = "", archetype: str = "",
                recent_history: list[dict[str, Any]] | None = None):
    """Recompute from measured features so edited JSON cannot inject filter expressions."""
    script_copy = _editorial_copy(script_copy)
    signal = accounts.get(platform, {})
    book = get_playbook(platform)
    if book["kind"] != "video":
        return None
    own = signal.get("performance", {})
    energy = _energy(signal)
    layout = TEMPLATES[platform]
    if layout == "warm_journal":
        pace = "gentle"
    elif VIDEO[platform].fast_cuts or (energy >= 2 and platform != "bilibili"):
        pace = "fast"
    else:
        pace = "steady"
    highlight = "word" if book["language"] == "en" else "phrase"
    numbered = re.search(r"\d|[一二三四五]个|[一二三四五]步|\b(?:two|three|four|five)\b", str(topic or ""), re.I)
    if book["language"] != "en" and layout != "warm_journal" and (numbered or signal.get("formula") == "steps"):
        highlight = "number"
    style, accent, base_transitions = _LAYOUTS[layout]
    base_moves = ["push_in", "pan_right", "pull_out", "pan_left", "drift_up"]
    offset = int(VIDEO[platform].skins[0] == "pop_sticker") + int(energy > 1) + int(signal.get("formula") == "contrast")

    recent = list(recent_history or [])
    director_bundle = _select_director_bundle(platform, str(topic or ""), script_copy, signal, energy, recent, archetype)
    offset += base_moves.index(_ARC_STAGING[director_bundle["narrative_arc"]][1])
    recent_motion_sigs = [str(r["motion_signature"]) for r in recent if r.get("motion_signature")]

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
        # Five moves and four cut orders are coprime, so one walk visits all 20 pairs. Once a busy
        # account has shown every pair, take the one shown longest ago.
        pairs = [_build_motion_pair(offset + step) for step in range(len(base_moves) * len(base_transitions))]
        last_seen = {sig: index for index, sig in enumerate(recent_motion_sigs)}
        camera_moves, transitions, _ = min(pairs, key=lambda pair: last_seen.get(pair[2], -1))

    mood = book["bgm"]
    posts = own.get("posts", 0)
    finish = own.get("completion_rate")
    history = f"近30天{posts}篇" if posts else "暂无本号样本"
    if finish is not None:
        history += f"，均值完播率{finish:g}%"
    strength = signal.get("heat") or 0
    sample = {"fast": "短节奏样本", "steady": "中长讲解样本"}.get(signal.get("pacing"), "无实测时长")
    skin_label = VISUAL_SKINS[director_bundle["visual_skin"]]["label"]
    layout_label = SPATIAL_LAYOUTS[director_bundle["spatial_layout"]]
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
        f"导演风格包：{skin_label}（{director_bundle['visual_skin']}）/{layout_label}/{arc_label}/{light_label}，{avoid_note}。"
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
    archetype: str = "",
    recent_history: list[dict[str, Any]] | None = None,
):
    """Recompute from the batch's frozen signals, or the current analysis for a single work."""
    data = _strategy_snapshot
    if data is None and config is not None:
        path = assert_in_workspace(config.workspace_dir / "weekly_strategy.json", config)
        if path.is_file():
            data = json.loads(path.read_bytes())
    accounts = (data or {}).get("pre_analysis_report", {}).get("accounts", {})
    if (data or {}).get("trend_intelligence", {}).get("heat_scope") != "lane_feeds":
        # Saved before site-wide lists were blocked. Keep the account's own results, drop the borrowed heat.
        accounts = {name: {**row, "heat": 0} for name, row in accounts.items()}
    history = load_recent_platform_history(config, platform, days=7) if recent_history is None else list(recent_history)
    return make_recipe(platform, topic, accounts, script_copy=script_copy, archetype=archetype,
                       recent_history=history)
