"""One data-driven profile per account, and the content-driven zero-GPU / GPU decision.

This is the only place that ties an account name to its niche, language, frame, cast, look and
compute policy. Other modules ask for an attribute (``is_pet``, ``VIDEO[platform].pace``), never
for a particular name. This module must not import other Studio modules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NamedTuple

PET = "pet"


@dataclass(frozen=True)
class VideoAccount:
    niche: str
    lane: str                       # content pillar used by the calendar and the trend radar
    voice: str
    bgm: str                        # licensed music mood
    seconds: tuple[int, int]
    style: str
    audience: str
    template: str                   # caption/transition family
    skins: tuple[str, ...]
    layouts: tuple[str, ...]        # spatial panel compositions, see remotion_studio/index.jsx
    defaults: tuple[str, str, str, str, str]  # skin, narrative arc, tone, lighting, camera
    persona: tuple[str, ...]        # gender, hair, outfit, room, light, palette, photographic style
    brand: tuple[str, str, str, str]  # name, strapline, accent colour, background art direction
    landscape: bool = False
    pace: str = "+0%"               # speaking rate
    fast_cuts: bool = False
    presenter_limit: int = 0        # verified digital-host appearances in the last ten films
    # Compute policy. ``gpu_lean`` is a starting score, never a decision: the topic and copy move it.
    gpu_lean: int = 0
    # True when a story film cannot be replaced by diagrams just because the GPU is off.
    gpu_required: bool = False
    # Older sealed plans carry no compute decision. Replay them with their original rule.
    legacy_story: tuple[str, ...] = ()

    @property
    def language(self):
        return self.voice[:2]


_ALL_ARCHETYPES = ("contrarian", "postmortem", "walkthrough", "comparison", "mystery", "reversal")
_GENERAL_ZH = "没有技术背景的普通读者和上班族"
_GENERAL_EN = "Curious beginners with no technical background"

# Order is part of the contract: batches, previews and the CLI list accounts in this sequence.
VIDEO: dict[str, VideoAccount] = {
    "bilibili": VideoAccount(
        niche="ai_explainer", lane="opensource_automation", voice="zh-CN-YunyangNeural", bgm="tech_pulse",
        seconds=(60, 90), landscape=True, audience=_GENERAL_ZH,
        style="中文横屏科普，从常见误会出发，拆解可复做的生活小实验，三连与弹幕交流",
        template="bili_explainer",
        skins=("blueprint_grid", "dark_terminal", "editorial_magazine", "minimal_glass"),
        layouts=("evidence_hero", "split_compare", "vertical_timeline", "editorial_sheet"),
        defaults=("blueprint_grid", "deep_breakdown", "calm_analyst", "crisp_workbench", "clean_desk_demo"),
        persona=("man", "short black curls", "indigo overshirt", "blue workshop table",
                 "soft side light", "slate blue and ice", "documentary realism"),
        brand=("生活实验桌", "TRY IT OUT", "#82E0FF", "landscape studio tutorial, eye-level demonstration on a blue workbench, crisp side light, subject in center"),
        presenter_limit=4),
    "douyin_ai": VideoAccount(
        niche="office_ai", lane="enterprise_admin_ai", voice="zh-CN-YunxiNeural", bgm="tech_pulse",
        seconds=(35, 45), audience=_GENERAL_ZH,
        style="可直接照抄的 AI 用法与易错点，演示输入、对比结果、逐项核验",
        template="ai_chat_demo",
        skins=("dark_terminal", "minimal_glass", "blueprint_grid", "pop_sticker"),
        layouts=("chat_thread", "split_compare", "evidence_hero", "vertical_timeline"),
        defaults=("dark_terminal", "contrast_fix", "sharp_pitfall", "cyan_rim_studio", "crisp_50mm_focus"),
        persona=("woman", "black bob", "charcoal jacket", "graphite desk",
                 "moody cyan rim light", "teal and charcoal", "high contrast photography"),
        brand=("办公实验桌", "AI IN PRACTICE", "#45F5D2", "dark graphite technology studio, electric cyan rim lights, isometric product render, deep blacks"),
        pace="+4%", fast_cuts=True, presenter_limit=4),
    "douyin_pet": VideoAccount(
        niche=PET, lane="douyin_pet", voice="zh-CN-XiaoxiaoNeural", bgm="pet_warm",
        seconds=(30, 50), audience="初次养宠的普通家庭",
        style="新手养宠的日常观察与陪伴，暖光实景，温暖女声，执业兽医免责",
        template="warm_journal",
        skins=("warm_journal", "minimal_glass", "editorial_magazine"),
        layouts=("vertical_timeline", "editorial_sheet", "split_compare", "evidence_hero"),
        defaults=("warm_journal", "scene_story", "warm_companion", "warm_morning_window", "gentle_intimate_35mm"),
        persona=("woman", "black ponytail", "cream sweater", "tidy living room",
                 "soft window light", "apricot and honey", "hand-painted watercolor storybook"),
        brand=("萌宠观察室", "PAW JOURNAL", "#FFC67B", "bright hand-painted storybook gouache, soft apricot watercolor washes, round silhouettes, sunny safe home"),
        pace="-2%", gpu_lean=2, gpu_required=True, legacy_story=_ALL_ARCHETYPES),
    "shipinhao": VideoAccount(
        niche="office_ai", lane="enterprise_admin_ai", voice="zh-CN-YunyangNeural", bgm="office_lofi",
        seconds=(45, 75), audience=_GENERAL_ZH,
        style="上班族当天能照做的办公妙招，沉稳职场声线，办公摄影与易读大字幕",
        template="light_magazine_split",
        skins=("editorial_magazine", "warm_journal", "minimal_glass", "blueprint_grid"),
        layouts=("editorial_sheet", "chat_thread", "vertical_timeline", "split_compare"),
        defaults=("editorial_magazine", "myth_bust", "calm_analyst", "ivory_editorial_daylight", "steady_eye_level"),
        persona=("man", "neat chestnut crop", "sage cotton shirt", "bright shared office",
                 "natural window backlight", "ivory and sage", "editorial photography"),
        brand=("职场手账", "WORK NOTES", "#B8E5C3", "high-key workplace editorial against an ivory backdrop, diffused window light, matte sage accents, centered subject"),
        pace="-3%", presenter_limit=6),
    "kuaishou": VideoAccount(
        niche="home_hacks", lane="manufacturing_ai", voice="zh-CN-YunjianNeural", bgm="tech_pulse",
        seconds=(30, 45), audience=_GENERAL_ZH,
        style="用家里常见物品直接演示生活妙招，高对比摄影与明快转场",
        template="street_bold_sticker",
        skins=("pop_sticker", "warm_journal", "editorial_magazine", "minimal_glass"),
        layouts=("split_compare", "vertical_timeline", "evidence_hero", "chat_thread"),
        defaults=("pop_sticker", "step_checklist", "punchy_direct", "golden_afternoon", "dynamic_wide_candid"),
        persona=("woman", "dark hair in a bun", "red linen blouse", "sunny apartment",
                 "warm window light", "red and amber", "candid saturated photography"),
        brand=("手机就能拍", "HANDS ON", "#FFB256", "saturated street-market colors, real everyday home, candid mobile photography, golden daylight"),
        fast_cuts=True, presenter_limit=2, gpu_lean=1, legacy_story=("postmortem", "reversal")),
    "youtube_shorts": VideoAccount(
        niche="everyday_ai", lane="manufacturing_ai", voice="en-US-GuyNeural", bgm="global_upbeat",
        seconds=(30, 55), audience=_GENERAL_EN,
        style="Everyday AI tips for first-time users, conversational US English and a simple visual test",
        template="yt_clean_tech",
        skins=("minimal_glass", "blueprint_grid", "dark_terminal", "editorial_magazine"),
        layouts=("evidence_hero", "vertical_timeline", "split_compare", "chat_thread"),
        defaults=("minimal_glass", "step_checklist", "peer_pragmatic", "airy_mint_daylight", "crisp_50mm_focus"),
        persona=("woman", "brown curls", "mint pullover", "airy home studio",
                 "natural window backlight", "white and cool mint", "clean product photography"),
        brand=("DAILY SHORTCUTS", "FIELD TEST", "#FFD676", "minimal clean tech product photography, airy white background, cool mint accents, generous negative space")),
    "tiktok": VideoAccount(
        niche="everyday_ai", lane="manufacturing_ai", voice="en-US-AriaNeural", bgm="global_upbeat",
        seconds=(25, 45), audience=_GENERAL_EN,
        style="Quick everyday hacks for curious beginners, plain US English, kinetic cuts and vivid photography",
        template="tiktok_kinetic_pop",
        skins=("pop_sticker", "dark_terminal", "minimal_glass", "blueprint_grid"),
        layouts=("chat_thread", "evidence_hero", "split_compare", "vertical_timeline"),
        defaults=("pop_sticker", "pain_question", "punchy_direct", "cyan_rim_studio", "dynamic_wide_candid"),
        persona=("woman", "brown high ponytail", "magenta jacket", "daylight loft",
                 "bright directional light", "magenta and cobalt", "punchy street photography"),
        brand=("TRY THIS", "FRAME BY FRAME", "#84F0F0", "playful ultra-wide action photography, punchy magenta and cobalt, flash-lit lifestyle, dynamic perspective"),
        pace="+9%", fast_cuts=True),
}

LANES = {
    "wechat": "enterprise_admin_ai", "zhihu": "enterprise_admin_ai",
    "juejin": "opensource_automation", "xiaohongshu": "opensource_automation",
    **{name: account.lane for name, account in VIDEO.items()},
}
ENGLISH = tuple(name for name, account in VIDEO.items() if account.language == "en")


def is_pet(platform) -> bool:
    """Pet welfare, veterinary and single-animal rules follow the niche, not one account name."""
    account = VIDEO.get(platform)
    return account is not None and account.niche == PET


def pillar(platform) -> str:
    """The production pillar. Only the pet niche has separate gates and music."""
    return VIDEO[platform].lane if is_pet(platform) else "opensource_automation"


# --- Zero-GPU / GPU -------------------------------------------------------------------------

# Films per batch. One lease window has to fit every scheduled film, its review and the shutdown.
MAX_GPU_FILMS = 2
_GPU_AT = 2

# Each pattern is one independent reason. Counting reasons, not words, keeps a repeated noun from
# buying a render. Compounds avoid everyday idioms: 白跑一趟, 跳过, 追加, 风险, "run a check".
_ON_SCREEN = tuple(re.compile(p, re.I) for p in (
    r"清单|对照表|步骤|[1-9一二三四五六七八九十两]\s*(?:样|项|条|步|件|个(?:动作|细节|信号|习惯|误区|问题))|逐[项条]|"
    r"\b(?:checklists?|lists?|steps?|\d+ (?:signs|things|ways|items|tips))\b",
    r"软件|表格|屏幕|录屏|备忘录|备注|日历|设置提醒|[改设加写]提醒|手机.{0,8}(?:设置|清单|提醒|操作|应用)|"
    r"操作界面|快捷键|小程序|截屏|截图|App|电子账单|生成清单|公式|代码|(?<![A-Za-z])AI(?![A-Za-z])|"
    r"\b(?:apps?|excel|pdf|screenshots?|spreadsheets?|settings|prompts?|code)\b",
    r"账单|报销|周报|纪要|邮件|合同|预算|价格|成分表|标签|时间表|日期|群消息|"
    r"\b(?:bills?|invoices?|emails?|reports?|budgets?|prices?|labels?|schedules?|receipts?)\b",
    r"怎么选|怎么挑|区别|对比|哪种更|对照|\b(?:versus|vs|compare|comparison|difference|which one)\b",
))
_ON_CAMERA = tuple(re.compile(p, re.I) for p in (
    r"(?<![白少多])跑(?!一趟|[两几]趟|腿|题|偏|冤枉|分|流程|通)|扑(?!克)|蹦|蹭|拽|躲|打滚|摇尾|伸懒腰|蹲|爬(?!虫)|翻身|(?<!倾)摔|"
    r"奔|跳(?!过|转|出|槽|闸|蚤)|靠近|玩耍|陪它玩|"
    r"\b(?:jump(?:s|ing)?(?! start)|chas(?:e|es|ing)|leap\w*|climb\w*|cuddl\w*|zoomies|sprint\w*)\b",
    r"雨天|雨夜|下雪|雪地|海边|露营|山路|街头|夜路|日出|日落|森林|草地|窗边|阳台外|"
    r"\b(?:rain(?:y|storm)?|snow(?:y|storm)?|beach|camping|trail|sunrise|sunset|forest|street at night)\b",
    r"害怕|受惊|吓[一到跑坏]|紧张|惊喜|安心|陪伴|温暖|孤单|治愈|"
    r"\b(?:scared|startled|nervous|surprised|comfort(?:ed|ing)?|lonely|heartwarming)\b",
    # Hands or a body at work. Together with the first pattern, this is what only a camera can show.
    r"揉面|颠勺|翻炒|骑(?:车|行)|拉伸|深蹲|跳绳|搬[家箱]|擦洗|手冲|撒网|徒步|"
    r"\b(?:knead\w*|stretch(?:es|ing)?|squats?|cycl(?:e|ing)|hik(?:e|ing)|scrub\w*|stir[- ]fr\w+)\b",
))
_MOVEMENT = (_ON_CAMERA[0], _ON_CAMERA[-1])
# Running a script is not running. Here the action word has software as its object or subject.
_COMPUTING = re.compile(
    r"脚本|程序|代码|服务器|数据库|大?模型|算法|爬虫|线程|进程|终端|命令行|自动化|批处理|流水线|"
    r"跑(?:个|一个|一下|完|通)?\s*(?:[A-Za-z]|数据|测试|任务|分析|报表)|"
    r"\b(?:python|java(?:script)?|shell|bash|sql|docker|scripts?|servers?|databases?|workflows?|pipelines?|automation|models?)\b", re.I)


class Decision(NamedTuple):
    compute: str    # "gpu" or "cpu"
    score: int
    reason: str     # a fixed code, safe for logs and previews


def needs_interface(text) -> bool:
    """Exact interface instructions cannot be filmed as a generic reaction."""
    return bool(_ON_SCREEN[1].search(text))


def decide(platform, topic, copy="", *, gpu_available=True) -> Decision:
    """Choose a route from the niche, the topic and its approved copy.

    A story film shows one living subject reacting in a real setting. It earns a GPU only when that
    is what the copy is about. Anything whose evidence is words, values or steps is clearer, faster
    and free as a diagram. The full narration does not exist yet when a plan is confirmed, so
    ``copy`` is the slot's approved angle and hook.
    """
    account = VIDEO[platform]
    text = f"{topic}\n{copy}"
    shown = sum(bool(p.search(text)) for p in _ON_SCREEN)
    if _COMPUTING.search(text):
        return Decision("cpu", account.gpu_lean - 2 * max(1, shown), "structured_evidence")
    filmed = sum(bool(p.search(text)) for p in _ON_CAMERA)
    score = account.gpu_lean + filmed - 2 * shown
    # One stray word must never buy a render: "剩菜别紧张" names a mood, not a scene. Outside a niche that
    # has to be filmed, the topic needs a visible movement and a second, independent reason.
    moving = filmed >= 2 and any(p.search(text) for p in _MOVEMENT)
    if score < _GPU_AT or not (account.gpu_required or moving):
        return Decision("cpu", score, "structured_evidence" if shown else "no_physical_story")
    if not gpu_available and not account.gpu_required:
        return Decision("cpu", score, "gpu_off")
    return Decision("gpu", score, "physical_story" if filmed else "niche_story")


def within_budget(decisions, limit=MAX_GPU_FILMS) -> dict:
    """Keep the strongest stories. Films that must be shot go first. The limit has no exceptions."""
    films = [name for name, d in decisions.items() if d.compute == "gpu"]
    films.sort(key=lambda name: (not VIDEO[name].gpu_required, -decisions[name].score))
    drop = set(films[limit:])
    return {name: Decision("cpu", d.score, "gpu_budget") if name in drop else d for name, d in decisions.items()}


def legacy_compute(platform, archetype) -> str:
    return "gpu" if archetype in VIDEO[platform].legacy_story else "cpu"
