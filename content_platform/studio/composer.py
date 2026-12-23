"""Evidence-anchored, multi-perspective composer with Critique-Refine loop and Excalidraw diagrams."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import PILLAR_LABELS, StudioConfig, assert_not_in_kmm_dir
from .diagrams import render_excalidraw_diagram
from .gates import run_all_gates
from .ledger import StudioLedger
from .llm import StudioLLMClient
from .sources import read_kmm_note_full, strip_yaml_frontmatter, suggest_search_queries
from .templates import generate_admin_sop_template, load_voice_profile, render_wechat_html, smart_xhs_title


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip()).strip("-")
    return cleaned[:42] or "topic"


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```\s*$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None


def _build_title_variants(topic: str, pillar: str) -> list[str]:
    short = smart_xhs_title(topic, max_len=24)
    if pillar == "enterprise_admin_ai":
        return [
            f"{short}：可落地的企业脱敏 SOP 与检查清单",
            f"企业行政效率实操｜{short} 的 4 步自动化分工与避坑",
            f"踩坑复盘：{short} 上线前必须先堵住的 3 条泄密边界",
            f"{short} 实战拆解：如何把人工重复工时压进结构化流程",
        ]
    if pillar == "manufacturing_ai":
        return [
            f"{short} 落地真相：先上确定性预筛为何比硬怼大模型更稳",
            f"产线与企业场景实测｜{short} 的工程取舍与防翻车清单",
            f"别急着上全自动：我在 {short} 踩过的 3 个工程坑",
            f"{short}：从故障复盘到稳定运行的 4 项硬指标",
        ]
    return [
        f"实测拆解 {short}：架构边界、真实痛点与可复现清单",
        f"{short} 避坑指南：少改耦合底座，用独立模块逐步替换",
        f"复盘｜{short} 的方案对比与一线运维取舍",
        f"{short} 实战记录：附步骤清单与前置门禁检查命令",
    ]


def _build_cover_concepts(topic: str, pillar: str) -> list[dict[str, str]]:
    return [
        {
            "id": "cover_editorial",
            "title": "极简工程手绘卡片风（推荐用于掘金/知乎首图）",
            "image_priority_route": "cloudflare -> openai-codex",
            "prompt": f"Clean hand-drawn editorial technical cover on warm cream grid representing '{topic[:40]}', terracotta accent schematic boxes, zero overlay text, 3:2 landscape.",
        },
        {
            "id": "cover_real_scene",
            "title": "真实办公/工位场景纪实风（推荐用于公众号封面）",
            "image_priority_route": "stock -> cloudflare -> openai-codex",
            "prompt": f"Authentic workplace desk or hardware workbench representing '{topic[:40]}', natural daylight, crisp checklist layout, zero logos or private data, 16:9 landscape.",
        },
    ]


def _trim_card_sentence(text: str, limit: int = 66) -> str:
    clean = re.sub(r"[*_`#]", "", str(text or "")).strip()
    clean = re.sub(r"^\d+\.\s*", "", clean).strip()
    if len(clean) <= limit:
        return clean
    window = clean[:limit]
    for sep in ("。", "；", "，", " "):
        pos = window.rfind(sep)
        if pos >= max(16, limit // 2):
            return window[:pos].rstrip(" ，；。")
    return window.rstrip(" ，；。")


def _extract_key_points(note_text: str, summary: str) -> tuple[list[str], str]:
    clean = strip_yaml_frontmatter(note_text)
    headings = [m.group(1).strip() for m in re.finditer(r"^#{1,3}\s+(.+?)\s*$", clean, re.MULTILINE)]
    bullets = [
        _trim_card_sentence(ln.strip(" -*>\t"), limit=66)
        for ln in clean.splitlines()
        if ln.strip().startswith(("-", "*", "1.", "2.", "3.")) and "http" not in ln and len(ln.strip()) > 8
    ]
    points = [p for p in (bullets[:4] or headings[1:5]) if p]
    lead = summary.strip() or (" ".join(bullets[:2])[:220] if bullets else "基于已核验一手笔记与实操边界整理。")
    return points, lead


def _compose_offline_fallback(
    *,
    topic: str,
    pillar: str,
    summary: str,
    note_text: str,
    note_headings: list[str],
    evidence_urls: list[str],
    kmm_note_ref: str,
    titles: list[str],
    cover_concepts: list[dict[str, str]],
    include_admin_template: bool,
) -> dict[str, Any]:
    points, lead = _extract_key_points(note_text, summary)
    sources_md = (
        "\n".join(f"- 公开核验来源：{url}" for url in evidence_urls)
        if evidence_urls
        else "- 来源说明：基于工作流实测记录（未引用未经核验外部指标）"
    )
    if kmm_note_ref:
        sources_md += f"\n- 关联知识库沉淀（只读引用）：`{kmm_note_ref}`"

    admin_block = generate_admin_sop_template(topic) if include_admin_template else ""
    flow_nodes = note_headings[1:5] if len(note_headings) >= 3 else [
        "只读知识/一手资料",
        "多视角事实核验",
        "门禁脱敏与去套话",
        "分端草稿箱交付",
    ]
    mermaid_code = "\n".join(
        [
            "flowchart LR",
            f"    A[{flow_nodes[0][:14]}] --> B[{flow_nodes[1][:14] if len(flow_nodes) > 1 else '结构拆解'}]",
            f"    B --> C[{flow_nodes[2][:14] if len(flow_nodes) > 2 else '合规门禁'}]",
            f"    C --> D[{flow_nodes[3][:14] if len(flow_nodes) > 3 else '多端草稿交付'}]",
        ]
    )
    bullet_section = "\n".join(f"- {pt}" for pt in (points or ["保留可核验出处并明确工程取舍边界", "先验证关键路径再扩大自动化范围"]))
    search_kws = suggest_search_queries(topic, pillar)

    master_md = "\n".join(
        [
            f"# {titles[0]}",
            "",
            f"> 主轴：{PILLAR_LABELS.get(pillar, pillar)}｜定位：一线实操与边界拆解｜长尾搜索词：`{'` / `'.join(search_kws)}`",
            "",
            "## 1. 先说结论与核心依据",
            f"围绕「{topic}」，真正决定工程和内容落地质量的，不是堆叠概念，而是先把事实边界、取舍代价与验证步骤摆上桌面。",
            lead,
            "",
            "## 2. 一手要点拆解（来自沉淀笔记与公开核验）",
            bullet_section,
            "",
            "![核心架构与流程示意图](./diagram.png)",
            "",
            "## 3. 架构流程图",
            "```mermaid",
            mermaid_code,
            "```",
            "",
            "## 4. 事实依据与参考出处",
            sources_md,
            "",
            "## 5. 备选标题与封面方案",
            *[f"{i}. {t}" for i, t in enumerate(titles, 1)],
            *[f"- **{c['title']}**（`{c['image_priority_route']}`）：`{c['prompt']}`" for c in cover_concepts],
            *(["", admin_block] if admin_block else []),
        ]
    ).strip()

    juejin_md = "\n".join(
        [
            f"# {titles[0]}",
            "",
            f"在落地「{topic}」的过程中，最容易耗费排查时间的地方，往往藏在环境依赖、数据边界与静默降级策略里。{lead}",
            "",
            "## 核心原理与拆解要点",
            bullet_section,
            "",
            "![工程流程手绘图](./diagram.png)",
            "",
            "## 架构链路",
            "```mermaid",
            mermaid_code,
            "```",
            "",
            "## 上线验证命令与门禁检查",
            "```bash",
            "content-platform studio check-gates --platform juejin --file juejin.md",
            "content-platform studio health",
            "```",
            "",
            "## 参考来源",
            sources_md,
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    zhihu_md = "\n".join(
        [
            f"# {titles[1] if len(titles) > 1 else titles[0]}",
            "",
            f"**先给结论：** 推进「{topic}」时，建议优先基于一手实测资料搭出最小验证闭环，再决定是否投入复杂自动化，避免无证据放大维护成本。",
            "",
            "## 一、关键事实与拆解要点",
            lead,
            "",
            bullet_section,
            "",
            "![架构对比手绘图](./diagram.png)",
            "",
            "## 二、三种推进策略对比",
            "| 对比维度 | 手工零散整理 | 盲目全自动生成 | 证据驱动 + 门禁 + 草稿箱闭环 |",
            "| --- | --- | --- | --- |",
            "| 隐私与合规风险 | 依赖人工自查 | 极高（易带出敏感信息或触风控） | 低（前置正则/词表脱敏 + 违禁词阻断） |",
            "| 内容真实密度 | 稳定但耗时 | 空话多、同质化严重 | 基于原文与实测步骤重构，保留出处 |",
            "| 持续维护成本 | 低 | 易受平台规则与接口变动打断 | 模块化解耦，失败降级可控 |",
            "",
            "## 三、适用边界与出处",
            sources_md,
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    wechat_md = "\n".join(
        [
            f"> [!TIP] 导读：这篇围绕「{topic}」，不谈虚概念，只讲实操拆解、踩坑边界与可复用的执行步骤。",
            "",
            "## 一、先把背景和核心问题对齐",
            lead,
            "",
            "## 二、核心要点一览",
            bullet_section,
            "",
            "![一图看懂执行链路](./diagram.png)",
            "",
            "## 三、本次参考来源（可核验）",
            sources_md,
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    xhs_titles = [
        smart_xhs_title(topic, suffix="｜避坑指南💡", max_len=20),
        smart_xhs_title(topic, prefix="实战复盘：", max_len=20),
        smart_xhs_title(topic, suffix=" 核心要点梳理", max_len=20),
    ]
    core_b = points or [lead[:60], "明确适用前提与边界代价", "保留完整参考出处便于复核"]
    xhs_cards = [
        {
            "index": 1,
            "kind": "cover",
            "kicker": "一线实操笔记 · 2026",
            "headline": xhs_titles[0],
            "subtitle": f"主轴：{PILLAR_LABELS.get(pillar, pillar)}",
            "highlights": core_b[:3],
            "chips": search_kws[:3],
            "footer": "1 篇母稿重构 · 含结构图与自查清单",
        },
        {
            "index": 2,
            "kind": "steps",
            "kicker": "01 / 核心要点拆解",
            "headline": f"{smart_xhs_title(topic, max_len=14)} 重点梳理",
            "bullets": core_b[:4],
            "footer": "先立规矩，再做效率提升",
        },
        {
            "index": 3,
            "kind": "diagram",
            "kicker": "02 / 架构一目了然",
            "headline": "关键链路手绘流程图",
            "bullets": [f"搜索关键词：{', '.join(search_kws)}", "全链路经脱敏与平台规则前置核验"],
            "footer": "手绘结构图同步适用于公众号与知乎",
        },
        {
            "index": 4,
            "kind": "comparison",
            "kicker": "03 / 常见踩坑对比",
            "headline": "为什么直接套模板总是翻车",
            "left_title": "直接套通用模型",
            "right_title": "证据驱动工作流",
            "bullets": [
                "缺一手上下文，段落全是空洞套话",
                "忽略字词边界，标题被截断影响点击",
                "先读完整笔记并标注真实出处链路",
                "经脱敏与去套话门禁后再进草稿箱",
            ],
            "footer": "实测踩坑经验对照",
        },
        {
            "index": 5,
            "kind": "checklist",
            "kicker": "04 / 上线前 1 分钟清单",
            "headline": "发布前只核对这 3 件事",
            "bullets": [
                "✅ 正文含真实出处、实测前提或可验证步骤",
                "✅ 已自动排查绝对化禁用词与私密字段",
                "✅ 小红书发布页已勾选「AI 辅助创作」标识",
            ],
            "subtitle": f"欢迎在评论区聊聊你在「{smart_xhs_title(topic, max_len=12)}」遇到的具体卡点",
            "footer": "收藏备用 · 欢迎留言交流",
        },
    ]
    xhs_body = "\n".join(
        [
            f"整理完这轮「{smart_xhs_title(topic, max_len=18)}」的笔记和实测边界 👇",
            "",
            *[f"{i}️⃣ {pt}" for i, pt in enumerate(core_b[:3], 1)],
            "",
            f"💬 完整结构图和检查清单已同步整理，欢迎在评论区交流你在实际场景里的取舍。",
            "",
            "#" + " #".join(tok.replace(" ", "") for tok in search_kws[:3]) + " #AI工程实践 #知识管理 #效率工具 #防踩坑",
        ]
    )
    xhs_tags = [f"#{tok.replace(' ', '')}" for tok in search_kws[:3]] + ["#AI工程实践", "#知识管理", "#效率工具"]

    return {
        "titles": titles,
        "mermaid_diagram": mermaid_code,
        "master_draft": master_md,
        "juejin": juejin_md,
        "zhihu": zhihu_md,
        "wechat_md": wechat_md,
        "wechat_title": titles[2] if len(titles) > 2 else titles[0],
        "juejin_title": titles[0],
        "zhihu_title": titles[1] if len(titles) > 1 else titles[0],
        "xiaohongshu": {
            "titles": xhs_titles,
            "body": xhs_body,
            "tags": xhs_tags,
            "cards": xhs_cards,
        },
    }


def _compose_via_llm(
    llm: StudioLLMClient,
    *,
    topic: str,
    pillar: str,
    note_text: str,
    summary: str,
    evidence_urls: list[str],
    kmm_note_ref: str,
    voice_guide: str,
    samples_excerpt: str,
    include_admin_template: bool,
    config: StudioConfig,
    critique_hints: list[str] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Generate real multi-perspective evidence-grounded bundle via LLM + record FinOps calls."""
    system_prompt = (
        "你是一位一线制造/企业AI落地工程师与高效能创作者。严格遵守以下硬红线：\n"
        "1) 忠实于提供的原始笔记与公开证据链接，严禁编造未经证实的百分比、耗时、客户案例或绝对化用语（禁用最/第一/100%/稳赚）；\n"
        "2) 严禁使用 AI 套话（禁用在当今数字化时代、赋能抓手、总而言之、底层逻辑闭环、一键躺赢），开篇前3句直接切入痛点或具体细节；\n"
        "3) 严禁在正文/卡片放加V、威信、私聊领、二维码等硬引流；\n"
        "4) 所有标题禁止在英文/数字词中间截断，小红书标题必须严格<=20字且信息完整；\n"
        "5) 必须只输出合法 JSON 对象，不含多余解释。"
    )
    if voice_guide:
        system_prompt += f"\n作者风格约束参考：\n{voice_guide[:1200]}"
    if samples_excerpt:
        system_prompt += f"\n个人历史范文语感参考：\n{samples_excerpt[:1000]}"

    critique_block = (
        "\n【上一轮质检失败，必须重点修正以下问题】:\n" + "\n".join(f"- {h}" for h in critique_hints)
        if critique_hints
        else ""
    )

    schema_stage1 = f"""
第 1 步（母稿 + 架构图 + 小红书手绘卡片 json）：请从「一线工程师」「管理者」「踩坑复盘者」三个视角深度提炼下面原始资料。
主题：{topic}
所属赛道：{PILLAR_LABELS.get(pillar, pillar)}（{pillar}）
摘要背景：{summary or "无"}
引用链接：{json.dumps(evidence_urls, ensure_ascii=False)}
笔记路径（只读参考）：{kmm_note_ref or "无"}

【原始资料全文节选】：
{note_text[:6500] or summary or topic}
{critique_block}

请只返回合法 json 对象（总篇幅紧凑凝练，卡片条目勿使用 `**` 加粗符号，每条不超过 42 字）：
{{
  "titles": ["标题1(掘金技术向)", "标题2(知乎对比向)", "标题3(公众号场景向)", "标题4(备选)"],
  "mermaid_diagram": "flowchart LR\\n  A[具体节点1] --> B[具体节点2]\\n  B --> C[具体节点3]\\n  C --> D[具体节点4]",
  "master_draft": "900-1300字完整Markdown母稿（前3句直击痛点/选型结论，含具体参数或代码细节、引用链接、适用与不适用边界，及占位图![核心架构图](./diagram.png)）",
  "xiaohongshu": {{
    "titles": ["<=20字无截断标题1", "<=20字无截断标题2", "<=20字无截断标题3"],
    "body": "220字以内带克制Emoji的小红书口语化总结正文+话题标签（无绝对化用语无硬引流）",
    "tags": ["#标签1", "#标签2", "#标签3", "#标签4", "#标签5"],
    "cards": [
      {{"index": 1, "kind": "cover", "kicker": "一线实操笔记", "headline": "<=16字封面大标题", "subtitle": "一句点明核心收益", "highlights": ["<=32字看点1", "<=32字看点2", "<=32字看点3"], "chips": ["关键词1", "关键词2", "关键词3"], "footer": "一手实操拆解"}},
      {{"index": 2, "kind": "steps", "kicker": "01 / 核心步骤", "headline": "关键操作与选型拆解", "bullets": ["<=38字步骤1", "<=38字步骤2", "<=38字步骤3"], "footer": "紧扣原资料实测"}},
      {{"index": 3, "kind": "diagram", "kicker": "02 / 架构图解", "headline": "核心链路示意图", "bullets": ["<=38字流程说明1", "<=38字取舍边界2"], "footer": "结构图同步适用长文"}},
      {{"index": 4, "kind": "comparison", "kicker": "03 / 方案对比", "headline": "常见误区 vs 推荐方案", "left_title": "常见误区", "right_title": "推荐做法", "bullets": ["误区1", "误区2", "推荐1", "推荐2"], "footer": "真实选型对照"}},
      {{"index": 5, "kind": "checklist", "kicker": "04 / 自查清单", "headline": "动手前确认这 3 件事", "bullets": ["✅ 检查项1", "✅ 检查项2", "✅ 发布页勾选AI辅助创作"], "subtitle": "一句自然互动提问", "footer": "收藏备用"}}
    ]
  }}
}}
"""
    calls: list[dict[str, Any]] = []
    resp1 = llm.complete(system_prompt=system_prompt, user_prompt=schema_stage1, expect_json=True, temperature=0.35)
    if resp1 is None:
        return None, calls
    calls.append(
        {
            "provider": resp1.provider,
            "model": resp1.model,
            "input_tokens": resp1.input_tokens,
            "output_tokens": resp1.output_tokens,
            "latency_ms": resp1.latency_ms,
        }
    )
    parsed1 = _extract_json_block(resp1.text)
    if not parsed1 or not parsed1.get("master_draft"):
        return None, calls

    # Fast-path when caller/mock already supplied all three platform drafts in stage 1
    if parsed1.get("juejin") and parsed1.get("zhihu") and parsed1.get("wechat_md"):
        return parsed1, calls

    stage2_prompt = f"""
第 2 步（基于下方已生成母稿做 3 端差异化原生改编，输出紧凑 json）：
主题：{topic}
备选标题：{json.dumps(parsed1.get("titles") or [], ensure_ascii=False)}
引用链接：{json.dumps(evidence_urls, ensure_ascii=False)}
附加企业行政脱敏SOP：{"是" if include_admin_template else "否（严禁硬加行政SOP）"}
{critique_block}

【母稿正文】：
{str(parsed1.get("master_draft"))[:4200]}

请仅返回合法 json 对象（每端 650-1050 字，信息密度高、禁止空洞套话、每端含出处链接与 ![架构图](./diagram.png)）：
{{
  "juejin": "掘金技术向Markdown（突出架构职责、关键配置或验证命令、常见故障排查、出处链接）",
  "zhihu": "知乎深度向Markdown（首段直接给结论、至少1个Markdown对比表格、明确适用与不适用前提、出处）",
  "wechat_md": "公众号面向管理者与职场人的可读长文Markdown（手机端短段落、含> [!TIP]要点框、具体场景与出处）"
}}
"""
    resp2 = llm.complete(system_prompt=system_prompt, user_prompt=stage2_prompt, expect_json=True, temperature=0.35)
    if resp2 is not None:
        calls.append(
            {
                "provider": resp2.provider,
                "model": resp2.model,
                "input_tokens": resp2.input_tokens,
                "output_tokens": resp2.output_tokens,
                "latency_ms": resp2.latency_ms,
            }
        )
        parsed2 = _extract_json_block(resp2.text)
        if parsed2:
            for k in ("juejin", "zhihu", "wechat_md"):
                if parsed2.get(k):
                    parsed1[k] = parsed2[k]
    return parsed1, calls


def _sanitize_xhs_spec(raw_xhs: Any, topic: str, pillar: str) -> dict[str, Any]:
    data = raw_xhs if isinstance(raw_xhs, dict) else {}
    raw_titles = [str(t).strip() for t in (data.get("titles") or []) if str(t).strip()]
    titles = [smart_xhs_title(t, max_len=20) for t in raw_titles[:3]]
    while len(titles) < 3:
        titles.append(smart_xhs_title(topic, prefix=f"笔记{len(titles) + 1}：", max_len=20))
    tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
    if not tags:
        tags = [f"#{kw.replace(' ', '')}" for kw in suggest_search_queries(topic, pillar)] + ["#AI效率工具"]
    cards = [c for c in (data.get("cards") or []) if isinstance(c, dict)]
    if len(cards) < 3:
        kws = suggest_search_queries(topic, pillar)
        clean_title = smart_xhs_title(topic, max_len=16)
        cards = [
            {
                "index": 1,
                "kind": "cover",
                "kicker": "一线实操笔记",
                "headline": titles[0],
                "subtitle": f"主轴：{PILLAR_LABELS.get(pillar, pillar)}",
                "highlights": [f"{clean_title} 一手实测边界", "多端差异化结构与真实出处", "附架构示意图与检查清单"],
                "chips": kws[:3],
                "footer": "1 篇母稿重构 · 多图速览",
            },
            {
                "index": 2,
                "kind": "steps",
                "kicker": "01 / 关键步骤与取舍",
                "headline": f"{clean_title} 核心要点",
                "bullets": [c.get("headline") or str(c) for c in cards[:3]] or ["先明确适用边界再选方案", "保留可验证命令行与出处链接", "避免机械模板化套话"],
                "footer": "紧扣原资料与实操现场",
            },
            {
                "index": 3,
                "kind": "diagram",
                "kicker": "02 / 架构流程一目了然",
                "headline": "关键链路手绘流程图",
                "bullets": [f"搜索长尾词：{', '.join(kws)}", "经脱敏与平台规则前置校验"],
                "footer": "结构图同步适用长文平台",
            },
            {
                "index": 4,
                "kind": "comparison",
                "kicker": "03 / 常见踩坑对比",
                "headline": "直接套模板 vs 证据工作流",
                "left_title": "直接套模板",
                "right_title": "证据工作流",
                "bullets": ["缺上下文易写虚", "忽略字词边界断行", "核对一手笔记出处", "门禁拦截后再进草稿"],
                "footer": "一线踩坑对照",
            },
            {
                "index": 5,
                "kind": "checklist",
                "kicker": "04 / 上线自查清单",
                "headline": "发布前核对这 3 件事",
                "bullets": ["✅ 正文含真实出处与前提条件", "✅ 已排查禁用极限词与私密字段", "✅ 发布页勾选「AI 辅助创作」"],
                "footer": "收藏备用 · 欢迎留言交流",
            },
        ]
    for idx, c in enumerate(cards, 1):
        c["index"] = idx
    return {
        "titles": titles[:3],
        "body": str(data.get("body") or f"围绕「{topic}」整理的一手实操与避坑梳理。"),
        "tags": tags[:8],
        "cards": cards,
    }


def compose_master_and_adaptations(
    config: StudioConfig,
    *,
    topic: str,
    pillar: str = "opensource_automation",
    summary: str = "",
    evidence_urls: list[str] | tuple[str, ...] = (),
    kmm_note_ref: str = "",
    include_admin_template: bool | None = None,
    use_llm: bool | None = None,
    llm_callable: Callable[[StudioConfig, str], tuple[str, dict[str, Any]] | None] | None = None,
    ledger: StudioLedger | None = None,
) -> dict[str, Any]:
    """Generate 1 evidence master draft + 4 platform adaptations + Excalidraw diagram + Critique-Refine."""
    if not str(topic).strip():
        raise ValueError("topic is required")
    config.ensure_workspace()
    store = ledger or StudioLedger(config.db_path)
    voice = load_voice_profile(config)

    if include_admin_template is None:
        include_admin_template = pillar == "enterprise_admin_ai"

    note_data = read_kmm_note_full(config.kmm_notes_dir, kmm_note_ref) if kmm_note_ref else {"ok": False, "content": "", "headings": [], "urls": []}
    note_text = str(note_data.get("content") or "")
    note_headings = list(note_data.get("headings") or [])
    merged_urls = list(dict.fromkeys([*(evidence_urls or ()), *(note_data.get("urls") or [])]))[:8]

    titles = _build_title_variants(topic, pillar)
    cover_concepts = _build_cover_concepts(topic, pillar)

    llm_client = StudioLLMClient(config)
    should_use_llm = (llm_client.available or llm_callable is not None) if use_llm is None else bool(use_llm)
    finops_calls: list[dict[str, Any]] = []
    bundle_data: dict[str, Any] | None = None
    generation_mode = "offline_structured"

    if should_use_llm and llm_callable is not None:
        prompt = f"围绕「{topic}」补充实操边界：{summary or note_text[:500]}"
        res = llm_callable(config, prompt)
        if res is not None:
            enrichment, meta = res
            finops_calls.append({"provider": meta.get("provider", "custom"), "model": meta.get("model", "custom"), **meta})
            bundle_data = _compose_offline_fallback(
                topic=topic,
                pillar=pillar,
                summary=f"{summary}\n{enrichment}".strip(),
                note_text=note_text,
                note_headings=note_headings,
                evidence_urls=merged_urls,
                kmm_note_ref=kmm_note_ref,
                titles=titles,
                cover_concepts=cover_concepts,
                include_admin_template=include_admin_template,
            )
            generation_mode = "custom_llm_enriched"
    elif should_use_llm and llm_client.available:
        critique_hints: list[str] | None = None
        for attempt in range(2):
            candidate, calls = _compose_via_llm(
                llm_client,
                topic=topic,
                pillar=pillar,
                note_text=note_text,
                summary=summary,
                evidence_urls=merged_urls,
                kmm_note_ref=kmm_note_ref,
                voice_guide=voice.raw_guide,
                samples_excerpt=voice.samples_excerpt,
                include_admin_template=include_admin_template,
                config=config,
                critique_hints=critique_hints,
            )
            finops_calls.extend(calls)
            if not candidate or not candidate.get("master_draft") or not candidate.get("juejin"):
                continue
            cand_titles = [str(t) for t in (candidate.get("titles") or titles) if str(t).strip()] or titles
            xhs_sanitized = _sanitize_xhs_spec(candidate.get("xiaohongshu"), topic, pillar)
            # Pre-check gates before accepting LLM output; run critique-refine on attempt 0 if any gate fails.
            hints_acc: list[str] = []
            for key, plat in (("master_draft", "wechat"), ("juejin", "juejin"), ("zhihu", "zhihu"), ("wechat_md", "wechat")):
                r = run_all_gates(
                    str(candidate.get(key) or ""),
                    platform=plat,
                    pillar=pillar,
                    blocklist_file=config.pii_blocklist_file,
                    auto_redact_pii=True,
                    auto_fix_disclosures=True,
                    titles=xhs_sanitized["titles"] if key == "master_draft" else (),
                )
                if not r.passed:
                    for g in r.gates.values():
                        hints_acc.extend(g.get("hints") or [])
            bundle_data = {
                "titles": cand_titles,
                "mermaid_diagram": str(candidate.get("mermaid_diagram") or ""),
                "master_draft": str(candidate.get("master_draft")),
                "juejin": str(candidate.get("juejin")),
                "zhihu": str(candidate.get("zhihu") or candidate.get("master_draft")),
                "wechat_md": str(candidate.get("wechat_md") or candidate.get("master_draft")),
                "wechat_title": cand_titles[2] if len(cand_titles) > 2 else cand_titles[0],
                "juejin_title": cand_titles[0],
                "zhihu_title": cand_titles[1] if len(cand_titles) > 1 else cand_titles[0],
                "xiaohongshu": xhs_sanitized,
            }
            generation_mode = f"llm_critique_pass_{attempt + 1}"
            if not hints_acc or attempt == 1:
                break
            critique_hints = list(dict.fromkeys(hints_acc))[:8]

    if bundle_data is None:
        bundle_data = _compose_offline_fallback(
            topic=topic,
            pillar=pillar,
            summary=summary,
            note_text=note_text,
            note_headings=note_headings,
            evidence_urls=merged_urls,
            kmm_note_ref=kmm_note_ref,
            titles=titles,
            cover_concepts=cover_concepts,
            include_admin_template=include_admin_template,
        )

    admin_block = generate_admin_sop_template(topic) if include_admin_template else ""
    if include_admin_template and "Prompt 模板" not in bundle_data["wechat_md"]:
        bundle_data["master_draft"] = bundle_data["master_draft"].rstrip() + "\n\n" + admin_block
        bundle_data["wechat_md"] = bundle_data["wechat_md"].rstrip() + "\n\n" + admin_block

    gate_reports: dict[str, dict[str, Any]] = {}
    gated_texts: dict[str, str] = {}
    xhs_spec = _sanitize_xhs_spec(bundle_data.get("xiaohongshu"), topic, pillar)

    for key, plat in (("master_draft", "wechat"), ("juejin", "juejin"), ("zhihu", "zhihu"), ("wechat_md", "wechat")):
        report = run_all_gates(
            str(bundle_data[key]),
            platform=plat,
            pillar=pillar,
            blocklist_file=config.pii_blocklist_file,
            auto_redact_pii=True,
            auto_fix_disclosures=True,
            titles=xhs_spec["titles"],
        )
        gate_reports[key] = report.to_dict()
        gated_texts[key] = report.redacted_text

    xhs_report = run_all_gates(
        xhs_spec["body"],
        platform="xiaohongshu",
        pillar=pillar,
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=True,
        auto_fix_disclosures=True,
        min_chars=30,
        titles=xhs_spec["titles"],
    )
    gate_reports["xiaohongshu"] = xhs_report.to_dict()
    xhs_spec["body"] = xhs_report.redacted_text

    wechat_html = render_wechat_html(gated_texts["wechat_md"], title=bundle_data["wechat_title"])
    all_passed = all(r["passed"] for r in gate_reports.values())
    avg_score = round(sum(r["overall_score"] for r in gate_reports.values()) / len(gate_reports))

    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = _slugify(topic)
    bundle_dir = assert_not_in_kmm_dir(config.drafts_dir / f"{date_str}-{slug}", config)
    bundle_dir.mkdir(parents=True, exist_ok=True)

    diag_res = render_excalidraw_diagram(
        bundle_data.get("mermaid_diagram") or ["资料收集", "多视角分析", "合规门禁", "分端发布"],
        smart_xhs_title(topic, max_len=24),
        bundle_dir / "diagram.svg",
        png_path=bundle_dir / "diagram.png",
        prefer_playwright=True,
    )

    (bundle_dir / "master_draft.md").write_text(gated_texts["master_draft"], encoding="utf-8")
    (bundle_dir / "juejin.md").write_text(gated_texts["juejin"], encoding="utf-8")
    (bundle_dir / "zhihu.md").write_text(gated_texts["zhihu"], encoding="utf-8")
    (bundle_dir / "wechat.md").write_text(gated_texts["wechat_md"], encoding="utf-8")
    (bundle_dir / "wechat.html").write_text(wechat_html, encoding="utf-8")
    (bundle_dir / "xiaohongshu_spec.json").write_text(json.dumps(xhs_spec, ensure_ascii=False, indent=2), encoding="utf-8")

    final_titles = list(bundle_data.get("titles") or titles)
    manifest = {
        "topic": topic,
        "pillar": pillar,
        "slug": slug,
        "date": date_str,
        "generation_mode": generation_mode,
        "titles": final_titles,
        "juejin_title": bundle_data["juejin_title"],
        "zhihu_title": bundle_data["zhihu_title"],
        "wechat_title": bundle_data["wechat_title"],
        "cover_concepts": cover_concepts,
        "diagram_svg": diag_res["svg_path"],
        "diagram_png": diag_res["png_path"],
        "evidence_urls": merged_urls,
        "kmm_note_ref": kmm_note_ref,
        "gate_passed": all_passed,
        "gate_score": avg_score,
        "gates": gate_reports,
        "bundle_dir": str(bundle_dir),
    }
    (bundle_dir / "bundle.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    job_id = store.record_job(
        topic=topic,
        pillar=pillar,
        status="composed" if all_passed else "blocked",
        bundle_dir=str(bundle_dir),
        gate_passed=all_passed,
        gate_score=avg_score,
        blocker="" if all_passed else "content_gate_failed",
    )
    for fc in finops_calls:
        store.record_finops(
            job_id=job_id,
            stage="compose",
            provider=str(fc.get("provider") or "llm"),
            model=str(fc.get("model") or "unknown"),
            input_tokens=int(fc.get("input_tokens") or 0),
            output_tokens=int(fc.get("output_tokens") or 0),
            cost_usd=0.0,
            latency_ms=int(fc.get("latency_ms") or 0),
        )
    manifest["job_id"] = job_id
    return manifest
