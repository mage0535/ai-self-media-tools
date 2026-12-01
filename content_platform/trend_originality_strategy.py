"""Multi-source topic diversification & trend-to-original content strategy engine (d117).

Broadens content sourcing across domestic/global platforms (Zhihu, Juejin, Bilibili,
Douyin, WeChat-lane hot signals, GitHub, and technical blogs) so article lanes are
never confined to GitHub repos or technical articles alone, while turning trending
topics into original works via structured expansion, multi-perspective analysis,
contrarian stress-testing, and deep iceberg breakdowns.
"""

from __future__ import annotations

import hashlib
from typing import Any

VERSION = "trend_originality_strategy_v1"

# Source-family normalization so no single channel (e.g., GitHub or Bilibili alone)
# monopolizes top candidate slots on WeChat, Juejin, or Zhihu.
def source_family(candidate: dict[str, Any] | None) -> str:
    if not isinstance(candidate, dict):
        return "web"
    src = str(candidate.get("source") or "").strip().casefold()
    url = str(candidate.get("url") or "").strip().casefold()
    if "github" in src or "github.com/" in url:
        return "github"
    if "zhihu" in src or "zhihu.com" in url:
        return "zhihu"
    if "juejin" in src or "juejin.cn" in url:
        return "juejin"
    if "bilibili" in src or "bilibili.com" in url:
        return "bilibili"
    if "douyin" in src or "douyin.com" in url:
        return "douyin"
    if "youtube" in src or "youtube.com" in url or "youtu.be" in url:
        return "youtube"
    if "tiktok" in src or "tiktok.com" in url:
        return "tiktok"
    if "hackernews" in src or src.startswith("hn"):
        return "hackernews"
    return src.split(":", 1)[0] or "web"


def interleave_diverse_sources(
    candidates: list[dict[str, Any]],
    *,
    preferred_first_families: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Round-robin interleave candidates across distinct source families while preserving rank inside each family.

    Prevents any single source (such as GitHub or Bilibili) from crowding out trending
    discussions from Zhihu, Juejin, Douyin, or industry articles.
    """
    if len(candidates) <= 1:
        return list(candidates)
    buckets: dict[str, list[dict[str, Any]]] = {}
    family_order: list[str] = []
    for cand in candidates:
        fam = source_family(cand)
        if fam not in buckets:
            buckets[fam] = []
            family_order.append(fam)
        buckets[fam].append(cand)
    if preferred_first_families:
        pref = [f for f in preferred_first_families if f in buckets]
        rest = [f for f in family_order if f not in pref]
        family_order = pref + rest
    interleaved: list[dict[str, Any]] = []
    idx = 0
    while True:
        added = False
        for fam in family_order:
            rows = buckets[fam]
            if idx < len(rows):
                interleaved.append(rows[idx])
                added = True
        if not added:
            break
        idx += 1
    return interleaved


PLAYBOOKS: dict[str, dict[str, Any]] = {
    "iceberg_deep_analysis": {
        "id": "iceberg_deep_analysis",
        "label": "冰山深度拆解（现象→机制→边界→决策）",
        "method": "deep_analysis",
        "platforms": {"wechat", "zhihu", "juejin"},
        "instructions": (
            "以热点现象或热门争议切入（水面），向下深挖三层：1) 驱动机制与隐性成本（为什么会这样）；"
            "2) 适用前提与失效边界（什么情况下不能照搬）；3) 给目标岗位的具体验收清单与人工接管点。"
        ),
    },
    "contrarian_stress_test": {
        "id": "contrarian_stress_test",
        "label": "反共识边界压测（热议观点→盲区→兜底方案）",
        "method": "different_perspective",
        "platforms": {"wechat", "zhihu", "juejin", "twitter", "x"},
        "instructions": (
            "不顺着热点情绪复读结论，而是挑出大家普遍忽略的一个关键前提或高发翻车点，"
            "用对比表拆清「主流做法 vs 边界失效场景 vs 人工复核兜底」，给出清晰可核验的判断标准。"
        ),
    },
    "multi_perspective_role_lens": {
        "id": "multi_perspective_role_lens",
        "label": "多角色视角对照（一线执行 / 技术负责 / 复核签字）",
        "method": "different_perspective",
        "platforms": {"wechat", "zhihu", "juejin"},
        "instructions": (
            "围绕同一热点场景，从 2–3 个真实相关岗位（例如一线操作员、流程/技术负责人、质检或财务签核人）"
            "拆解各自最关心的输入证据、交接摩擦与责任边界，避免单一技术视角悬浮。"
        ),
    },
    "scenario_expansion_playbook": {
        "id": "scenario_expansion_playbook",
        "label": "热点场景原创扩写（热门线索→完整可执行SOP）",
        "method": "content_expansion",
        "platforms": {"wechat", "zhihu", "juejin", "xiaohongshu", "rednote"},
        "instructions": (
            "把同赛道热门讨论或短视频痛点作为起点（明示为选题背景线索，不把热点概览冒充现场实测），"
            "扩写为一套结构完整的原创实操方案：输入字段、AI 处理边界、逐项核对表与异常升级路径。"
        ),
    },
    "cross_domain_transfer": {
        "id": "cross_domain_transfer",
        "label": "跨领域迁移复用（他山之石→本岗位落地改造）",
        "method": "content_expansion",
        "platforms": {"wechat", "zhihu", "juejin", "xiaohongshu", "rednote"},
        "instructions": (
            "借势一个跨平台热点案例，明确拆清「哪些机制可直接迁移」「哪些约束因行业/岗位不同必须重写」，"
            "落到具体岗位的最小试跑与核对步骤，形成差异化原创价值。"
        ),
    },
    "short_form_hook_reframe": {
        "id": "short_form_hook_reframe",
        "label": "热点强钩子快拆（黄金3秒反常识→3拍痛点→互动留评）",
        "method": "short_form_reframe",
        "platforms": {"douyin_ai", "kuaishou", "bilibili", "shipinhao", "youtube", "tiktok", "twitter", "x"},
        "instructions": (
            "借势同领域热点痛点，前3秒用反常识提问或直观冲突抓人，中段用3个具体可拍动作拆解核心差异与避坑边界，"
            "结尾抛出低门槛单选互动问题引导评论讨论。"
        ),
    },
}

PLATFORM_LENS_NOTES: dict[str, str] = {
    "wechat": "公众号定位：重深度逻辑、职场共鸣与可收藏清单；用具体场景冲突开篇，给出可落地核对表与清晰人工接管点。",
    "zhihu": "知乎定位：重反共识观点、严密逻辑链与可核验依据；开头先亮结论，分层拆解机制、反例与适用边界。",
    "juejin": "掘金定位：重工程落地、排错路径与可运行验证代码；把热点问题落到具体输入输出契约与标准库 Python 验证脚本。",
    "xiaohongshu": "小红书定位：重痛点直击、极简分步与高收藏清单密度；所有核心验收项用紧凑要点落在 950 字内无截断。",
    "twitter": "X/Twitter lens: sharp contrarian thesis in line 1, <=3 sentences per paragraph, concrete workflow boundary and handoff check.",
    "douyin_ai": "抖音AI定位：强视觉冲突前3秒钩子 + 快节奏场景拆解 + 清晰边界提醒 + 评论区互动提问。",
    "kuaishou": "快手AI定位：接地气岗位痛点直入 + 直观对比演示 + 可照做避坑清单。",
    "bilibili": "B站定位：结构清晰、干货扎实，讲透热点背后的真实流程与踩坑复盘。",
    "shipinhao": "视频号定位：职场/生活真实共鸣 + 稳重实用方法论 + 适合转发同事/家人的避坑清单。",
}


def select_trend_originality_strategy(
    platform: str,
    topic: str,
    *,
    source: str = "",
    url: str = "",
    source_richness: str = "",
    recent_strategies: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministically select a non-repeating trend-to-original transformation strategy per slot."""
    plat = str(platform or "").strip().casefold()
    fam = source_family({"source": source, "url": url})
    if plat == "douyin_pet":
        return {
            "version": VERSION,
            "platform": plat,
            "playbook_id": "pet_healing_original_story",
            "label": "宠物治愈原创叙事（热门情绪节奏学习 + 免版税实拍原创剪辑）",
            "method": "original_pet_story",
            "source_family": fam,
            "source_richness": source_richness or "royalty_free_stock_video",
            "instructions": "仅学习热门宠物视频的情绪钩子与节奏，使用免版税真实猫狗素材+原创中文旁白讲清一个可爱反差或养宠安全细节。",
            "platform_lens": "抖音宠物号：强治愈画面+温和反转+实用养宠提醒。",
        }
    eligible = [pb for pb in PLAYBOOKS.values() if plat in pb["platforms"]]
    if not eligible:
        eligible = [PLAYBOOKS["scenario_expansion_playbook"], PLAYBOOKS["iceberg_deep_analysis"]]
    recent = [str(x) for x in (recent_strategies or []) if str(x).strip()]
    # Prefer scenario_expansion / contrarian / multi_perspective when expanding a hot trend summary,
    # while rotating away from recently used playbooks.
    thin_trend = source_richness in {"thin_video_summary", "thin_summary"}
    scored = []
    for pb in eligible:
        pid = pb["id"]
        recent_penalty = 3 if pid in recent[:2] else (1 if pid in recent[:5] else 0)
        fit_bonus = 0
        if thin_trend and pid in {"scenario_expansion_playbook", "multi_perspective_role_lens", "contrarian_stress_test"}:
            fit_bonus = 2
        elif not thin_trend and pid in {"iceberg_deep_analysis", "contrarian_stress_test"}:
            fit_bonus = 2
        tie = hashlib.sha256(f"{plat}|{topic}|{pid}".encode("utf-8")).hexdigest()[:8]
        scored.append((recent_penalty, -fit_bonus, tie, pb))
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    chosen = scored[0][3]
    lens_key = "twitter" if plat == "x" else ("xiaohongshu" if plat == "rednote" else plat)
    return {
        "version": VERSION,
        "platform": plat,
        "playbook_id": chosen["id"],
        "label": chosen["label"],
        "method": chosen["method"],
        "source_family": fam,
        "source_richness": source_richness or "standard",
        "instructions": chosen["instructions"],
        "platform_lens": PLATFORM_LENS_NOTES.get(lens_key, ""),
    }


def format_trend_originality_strategy(strategy: dict[str, Any] | None) -> str:
    """Format the assigned trend-to-original strategy into concise writer instructions."""
    if not isinstance(strategy, dict) or not strategy.get("playbook_id"):
        return ""
    lines = [
        f"Original trend-transformation strategy: {strategy.get('label', strategy.get('playbook_id'))} (method={strategy.get('method', '')}, source_family={strategy.get('source_family', '')}).",
        f"Execution angle: {strategy.get('instructions', '')}",
    ]
    if strategy.get("platform_lens"):
        lines.append(f"Platform lens: {strategy['platform_lens']}")
    lines.append(
        "Originality & truth rule: use the trending source as an explicit topic cue, build genuine original analysis/expansion/multi-angle insight, "
        "and never fabricate unverified metrics, logs, or first-hand measurements."
    )
    return "\n".join(lines)
