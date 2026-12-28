"""Evidence-anchored DAG composer with 2-stage LLM, Critique-Refine (incl. XHS), and atomic bundle writes."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import PILLAR_LABELS, StudioConfig
from .diagrams import render_excalidraw_diagram
from .gates import run_all_gates
from .ledger import StudioLedger
from .llm import StudioLLMClient
from .runtime import (
    assert_in_workspace,
    atomic_write_text,
    dir_lock,
    extract_json_object,
    slugify,
)
from .sources import read_kmm_note_full, strip_yaml_frontmatter, suggest_search_queries
from .templates import (
    generate_admin_sop_template,
    load_voice_profile,
    render_wechat_html,
    smart_xhs_title,
)


def _build_titles_and_covers(topic: str, pillar: str) -> tuple[list[str], list[dict[str, str]]]:
    short = smart_xhs_title(topic, max_len=24)
    if pillar == "enterprise_admin_ai":
        titles = [f"{short}：可落地的企业脱敏 SOP 与检查清单", f"企业行政效率实操｜{short} 的 4 步自动化分工与避坑", f"踩坑复盘：{short} 上线前必须先堵住的 3 条泄密边界", f"{short} 实战拆解：如何把人工重复工时压进结构化流程"]
    elif pillar == "manufacturing_ai":
        titles = [f"{short} 落地真相：先上确定性预筛为何比硬怼大模型更稳", f"产线与企业场景实测｜{short} 的工程取舍与防翻车清单", f"别急着上全自动：我在 {short} 踩过的 3 个工程坑", f"{short}：从故障复盘到稳定运行的 4 项硬指标"]
    else:
        titles = [f"实测拆解 {short}：架构边界、真实痛点与可复现清单", f"{short} 避坑指南：少改耦合底座，用独立模块逐步替换", f"复盘｜{short} 的方案对比与一线运维取舍", f"{short} 实战记录：附步骤清单与前置门禁检查命令"]
    covers = [
        {"id": "cover_editorial", "title": "极简工程手绘卡片风（推荐用于掘金/知乎首图）", "image_priority_route": "cloudflare -> openai-codex", "prompt": f"Clean hand-drawn editorial technical cover on warm cream grid representing '{topic[:40]}', terracotta accent schematic boxes, zero overlay text, 3:2 landscape."},
        {"id": "cover_real_scene", "title": "真实办公/工位场景纪实风（推荐用于公众号封面）", "image_priority_route": "stock -> cloudflare -> openai-codex", "prompt": f"Authentic workplace desk or hardware workbench representing '{topic[:40]}', natural daylight, crisp checklist layout, zero logos or private data, 16:9 landscape."},
    ]
    return titles, covers


def _trim_point(text: str, limit: int = 64) -> str:
    clean = re.sub(r"^\d+\.\s*", "", re.sub(r"[*_`#]", "", str(text or "")).strip()).strip()
    if len(clean) <= limit:
        return clean
    win = clean[:limit]
    for sep in ("。", "；", "，", " "):
        if (pos := win.rfind(sep)) >= max(16, limit // 2):
            return win[:pos].rstrip(" ，；。")
    return win.rstrip(" ，；。")


def _default_xhs_cards(topic: str, pillar: str, headline: str, bullets: list[str], kws: list[str]) -> list[dict[str, Any]]:
    short = smart_xhs_title(topic, max_len=14)
    return [
        {"index": 1, "kind": "cover", "kicker": "一线实操笔记 · 2026", "headline": headline, "subtitle": f"主轴：{PILLAR_LABELS.get(pillar, pillar)}", "highlights": bullets[:3], "chips": kws[:3], "footer": "1 篇母稿重构 · 含结构图与自查清单"},
        {"index": 2, "kind": "steps", "kicker": "01 / 核心要点拆解", "headline": f"{short} 重点梳理", "bullets": bullets[:4], "footer": "先立规矩，再做效率提升"},
        {"index": 3, "kind": "diagram", "kicker": "02 / 架构一目了然", "headline": "关键链路手绘流程图", "bullets": [f"搜索关键词：{', '.join(kws)}", "全链路经脱敏与平台规则前置核验"], "footer": "手绘结构图同步适用于公众号与知乎"},
        {"index": 4, "kind": "comparison", "kicker": "03 / 常见踩坑对比", "headline": "直接套模板 vs 证据工作流", "left_title": "直接套通用模型", "right_title": "证据驱动工作流", "bullets": ["缺上下文易写虚", "标题词边界截断", "核对一手笔记出处", "门禁拦截后再进草稿"], "footer": "实测踩坑经验对照"},
        {"index": 5, "kind": "checklist", "kicker": "04 / 上线前 1 分钟清单", "headline": "发布前只核对这 3 件事", "bullets": ["✅ 正文含真实出处、实测前提或可验证步骤", "✅ 已自动排查绝对化禁用词与私密字段", "✅ 小红书发布页已勾选「AI 辅助创作」"], "subtitle": f"欢迎聊聊你在「{smart_xhs_title(topic, max_len=12)}」的实操取舍", "footer": "收藏备用 · 欢迎留言交流"},
    ]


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
    include_admin_template: bool,
) -> dict[str, Any]:
    clean = strip_yaml_frontmatter(note_text)
    raw_bullets = [_trim_point(ln.strip(" -*>\t")) for ln in clean.splitlines() if ln.strip().startswith(("-", "*", "1.", "2.", "3.")) and "http" not in ln and len(ln.strip()) > 8]
    points = [p for p in (raw_bullets[:4] or note_headings[1:5]) if p] or ["保留可核验出处并明确工程取舍边界", "先验证关键路径再扩大自动化范围"]
    lead = summary.strip() or (" ".join(raw_bullets[:2])[:220] if raw_bullets else "基于已核验一手笔记与实操边界整理。")
    sources = "\n".join(f"- 公开核验来源：{u}" for u in evidence_urls) or "- 来源说明：基于工作流实测记录（未引用未经核验外部指标）"
    if kmm_note_ref:
        sources += f"\n- 关联知识库沉淀（只读引用）：`{kmm_note_ref}`"

    nodes = note_headings[1:5] if len(note_headings) >= 3 else ["只读知识与资料", "多视角事实核验", "门禁脱敏检测", "分端草稿交付"]
    mermaid = "flowchart LR\n" + "\n".join(f"    N{i}[{nodes[i][:14]}] --> N{i+1}[{nodes[i+1][:14]}]" for i in range(len(nodes) - 1))
    bullets_md = "\n".join(f"- {p}" for p in points)
    kws = suggest_search_queries(topic, pillar)
    admin = generate_admin_sop_template(topic) if include_admin_template else ""

    master = f"# {titles[0]}\n\n> 主轴：{PILLAR_LABELS.get(pillar, pillar)}｜长尾搜索词：`{'` / `'.join(kws)}`\n\n## 1. 先说结论\n围绕「{topic}」，真正决定工程落地质量的，是先把事实边界、取舍代价与验证步骤摆上桌面。\n{lead}\n\n## 2. 一手要点拆解\n{bullets_md}\n\n![核心架构与流程示意图](./diagram.png)\n\n## 3. 架构流程图\n```mermaid\n{mermaid}\n```\n\n## 4. 参考出处\n{sources}"
    juejin = f"# {titles[0]}\n\n落地「{topic}」的关键往往在环境边界与静默降级策略。{lead}\n\n## 核心拆解\n{bullets_md}\n\n![工程流程手绘图](./diagram.png)\n\n## 检查命令\n```bash\ncontent-platform studio check-gates --platform juejin --file juejin.md\ncontent-platform studio health\n```\n\n## 参考来源\n{sources}"
    zhihu = f"# {titles[1]}\n\n**先给结论：** 推进「{topic}」建议先基于一手实测搭出最小验证闭环，再决定是否扩大自动化。\n\n## 一、核心事实\n{lead}\n\n{bullets_md}\n\n![架构对比手绘图](./diagram.png)\n\n## 二、策略对比\n| 维度 | 手工零散整理 | 盲目全自动 | 证据驱动 + 门禁闭环 |\n| --- | --- | --- | --- |\n| 隐私风险 | 靠人眼自查 | 高（易带出敏感信息） | 低（前置正则/词表脱敏） |\n| 维护成本 | 低但耗时 | 易受改版打断 | 模块化解耦 |\n\n## 三、适用边界与出处\n{sources}"
    wechat = f"> [!TIP] 导读：围绕「{topic}」，不谈虚概念，只讲实操拆解、踩坑边界与执行清单。\n\n## 一、背景对齐\n{lead}\n\n## 二、核心要点\n{bullets_md}\n\n![一图看懂执行链路](./diagram.png)\n\n## 三、参考来源\n{sources}"
    if include_admin_template:
        master, juejin, zhihu, wechat = (f"{txt}\n\n{admin}" for txt in (master, juejin, zhihu, wechat))

    xhs_titles = [smart_xhs_title(topic, suffix="｜避坑指南💡", max_len=20), smart_xhs_title(topic, prefix="实战复盘：", max_len=20), smart_xhs_title(topic, suffix=" 要点梳理", max_len=20)]
    xhs_tags = [f"#{k.replace(' ', '')}" for k in kws[:3]] + ["#AI工程实践", "#知识管理", "#效率工具"]
    xhs_src = evidence_urls[0] if evidence_urls else (kmm_note_ref or "工程实测清单")
    xhs_body = "\n".join([f"整理「{smart_xhs_title(topic, max_len=18)}」实测笔记（3 步核验 👇）", "", *[f"{i}️⃣ {p}" for i, p in enumerate(points[:3], 1)], "", f"📎 参考出处：{xhs_src}", "💬 完整架构图与检查清单已同步，欢迎评论区交流取舍经验。", "", " ".join(xhs_tags)])
    return {
        "titles": titles,
        "mermaid_diagram": mermaid,
        "master_draft": master,
        "juejin": juejin,
        "zhihu": zhihu,
        "wechat_md": wechat,
        "xiaohongshu": {"titles": xhs_titles, "body": xhs_body, "tags": xhs_tags, "cards": _default_xhs_cards(topic, pillar, xhs_titles[0], points, kws)},
    }


def _sanitize_xhs_spec(raw_xhs: Any, topic: str, pillar: str, headline_fallback: str) -> dict[str, Any]:
    data = raw_xhs if isinstance(raw_xhs, dict) else {}
    raw_titles = [str(t).strip() for t in (data.get("titles") or []) if str(t).strip()]
    titles = [smart_xhs_title(t, max_len=20) for t in raw_titles[:3]]
    while len(titles) < 3:
        titles.append(smart_xhs_title(topic, prefix=f"笔记{len(titles)+1}：", max_len=20))
    kws = suggest_search_queries(topic, pillar)
    tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()][:8] or [f"#{k.replace(' ', '')}" for k in kws] + ["#AI效率工具"]
    cards = [c for c in (data.get("cards") or []) if isinstance(c, dict)]
    if len(cards) != 5:
        cards = _default_xhs_cards(topic, pillar, titles[0] or headline_fallback, [c.get("headline") or str(c) for c in cards[:3]] or ["明确适用边界与出处", "避免空洞模板套话", "保留可验证命令行"], kws)
    for idx, c in enumerate(cards, 1):
        c["index"] = idx
    return {"titles": titles[:3], "body": str(data.get("body") or f"围绕「{topic}」整理的一手实操与避坑梳理。"), "tags": tags, "cards": cards}


def _call_llm_two_stage(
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
    diagram_out_dir: Path,
    critique_hints: list[str] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any] | None]:
    """Run Stage 1 (master + mermaid + XHS), then run Stage 2 rewrites and Playwright diagram in parallel."""
    sys_p = (
        "你是一位一线制造/企业AI落地工程师与创作者。严禁编造未经证实的百分比或耗时、严禁AI套话、严禁极限词与硬引流；"
        "标题禁止英文词截断，小红书标题<=20字；禁止虚构个人经历、测试结果和客户案例。每个平台含小红书均保留可核验的原始链接或可执行的核验步骤。小红书输出五张卡片。只输出合法 json 对象。"
    )
    if voice_guide:
        sys_p += f"\n风格规范：{voice_guide[:1000]}"
    if samples_excerpt:
        sys_p += f"\n历史范文：\n{samples_excerpt[:800]}"
    crit = ("\n【上轮质检待修复项】:\n" + "\n".join(f"- {h}" for h in critique_hints)) if critique_hints else ""

    p1 = (
        f"第1步 json（母稿+架构图+小红书卡片）：主题「{topic}」，赛道：{PILLAR_LABELS.get(pillar, pillar)}。\n"
        f"引用链接：{json.dumps(evidence_urls, ensure_ascii=False)}，KMM路径：{kmm_note_ref or '无'}\n"
        f"原文节选：\n{(note_text[:6500] or summary or topic)}{crit}\n\n"
        '返回合法 json：{"titles":["掘金","知乎","公众号","备选"],"mermaid_diagram":"flowchart LR\\n  A[..] --> B[..]",'
        '"master_draft":"900-1300字Markdown含出处链接与![架构图](./diagram.png)",'
        '"xiaohongshu":{"titles":["<=20字1","<=20字2","<=20字3"],"body":"<=220字正文+标签","tags":["#标签1"],'
        '"cards":[{"index":1,"kind":"cover","kicker":"一线实操","headline":"<=16字","subtitle":"价值","highlights":["1","2","3"],"chips":["kw1","kw2"],"footer":"实操拆解"},'
        '{"index":2,"kind":"steps","kicker":"01 / 步骤","headline":"要点","bullets":["1","2","3"],"footer":"实测"},'
        '{"index":3,"kind":"diagram","kicker":"02 / 图解","headline":"架构链路","bullets":["1","2"],"footer":"图解"},'
        '{"index":4,"kind":"comparison","kicker":"03 / 对比","headline":"误区 vs 推荐","left_title":"常见误区","right_title":"推荐做法","bullets":["误1","误2","荐1","荐2"],"footer":"对照"},'
        '{"index":5,"kind":"checklist","kicker":"04 / 清单","headline":"上线自查","bullets":["✅ 1","✅ 2","✅ 勾选AI辅助创作"],"footer":"收藏"}]}}'
    )
    calls: list[dict[str, Any]] = []
    r1 = llm.complete(system_prompt=sys_p, user_prompt=p1, expect_json=True, temperature=0.35)
    if r1 is None:
        return None, calls, None
    calls.append({"provider": r1.provider, "model": r1.model, "input_tokens": r1.input_tokens, "output_tokens": r1.output_tokens, "latency_ms": r1.latency_ms})
    parsed1 = extract_json_object(r1.text)
    if not parsed1 or not parsed1.get("master_draft"):
        return None, calls, None
    if parsed1.get("juejin") and parsed1.get("zhihu") and parsed1.get("wechat_md"):
        return parsed1, calls, None

    p2 = (
        f"第2步 json（3端原生改写）：主题「{topic}」，标题：{json.dumps(parsed1.get('titles') or [], ensure_ascii=False)}，"
        f"链接：{json.dumps(evidence_urls, ensure_ascii=False)}，行政SOP：{'是' if include_admin_template else '否'}{crit}\n"
        f"母稿：\n{str(parsed1.get('master_draft'))[:4200]}\n"
        '返回 json（每端650-1050字含出处和![架构图](./diagram.png)）：{"juejin":"...","zhihu":"含对比表格...","wechat_md":"含> [!TIP]..."}'
    )
    mermaid_src = parsed1.get("mermaid_diagram") or ["资料收集", "多视角分析", "合规门禁", "分端发布"]
    diag_res: dict[str, Any] | None = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_llm = pool.submit(llm.complete, system_prompt=sys_p, user_prompt=p2, expect_json=True, temperature=0.35)
        f_diag = pool.submit(render_excalidraw_diagram, mermaid_src, smart_xhs_title(topic, max_len=24), diagram_out_dir / "diagram.svg", png_path=diagram_out_dir / "diagram.png", prefer_playwright=True, offline_only=True)
        r2 = f_llm.result()
        diag_res = f_diag.result()
    if r2 is not None:
        calls.append({"provider": r2.provider, "model": r2.model, "input_tokens": r2.input_tokens, "output_tokens": r2.output_tokens, "latency_ms": r2.latency_ms})
        if parsed2 := extract_json_object(r2.text):
            for k in ("juejin", "zhihu", "wechat_md"):
                if parsed2.get(k):
                    parsed1[k] = parsed2[k]
    return parsed1, calls, diag_res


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
    platforms: tuple[str, ...] | list[str] | None = None,
    offline_only: bool = False,
) -> dict[str, Any]:
    if type(offline_only) is not bool:
        raise ValueError("offline_only must be a boolean")
    if not str(topic).strip():
        raise ValueError("topic is required")
    config.ensure_workspace()
    store = ledger or StudioLedger(config.db_path)
    voice = load_voice_profile(config)
    if include_admin_template is None:
        include_admin_template = pillar == "enterprise_admin_ai"

    note_data = read_kmm_note_full(config.kmm_notes_dir, kmm_note_ref) if kmm_note_ref else {"content": "", "headings": [], "urls": []}
    note_text, note_headings = str(note_data.get("content") or ""), list(note_data.get("headings") or [])
    merged_urls = list(dict.fromkeys([*(evidence_urls or ()), *(note_data.get("urls") or [])]))[:8]
    titles, covers = _build_titles_and_covers(topic, pillar)

    date_str, slug = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d"), slugify(topic)
    bundle_dir = assert_in_workspace(config.drafts_dir / f"{date_str}-{slug}", config)
    try:
        bundle_dir.mkdir()
    except FileExistsError:
        # Never replace a previous job's source, cover or gate report.
        slug += "-" + uuid.uuid4().hex[:10]
        bundle_dir = assert_in_workspace(config.drafts_dir / f"{date_str}-{slug}", config)
        bundle_dir.mkdir()

    if not offline_only:
        from .articles import produce_articles
        return produce_articles(
            config, store, bundle_dir, topic=topic, pillar=pillar, summary=summary, platforms=platforms,
            note_text=note_text, evidence_urls=merged_urls, kmm_note_ref=kmm_note_ref,
            include_admin_template=include_admin_template, voice=voice, date_str=date_str, slug=slug,
            client=StudioLLMClient(config) if use_llm is not False else None,
        )

    # Local fixtures are isolated from the production pipeline and cannot be delivered.
    llm_client = StudioLLMClient(config)
    should_llm = (llm_client.available or llm_callable is not None) if use_llm is None else bool(use_llm)
    finops_calls: list[dict[str, Any]] = []
    bundle_data: dict[str, Any] | None = None
    diag_res: dict[str, Any] | None = None
    generation_mode = "offline_structured"

    if should_llm and llm_callable is not None:
        res = llm_callable(config, f"围绕「{topic}」补充实操边界：{summary or note_text[:500]}")
        if res is not None:
            enrich, meta = res
            finops_calls.append({"provider": meta.get("provider", "custom"), "model": meta.get("model", "custom"), **meta})
            bundle_data = _compose_offline_fallback(topic=topic, pillar=pillar, summary=f"{summary}\n{enrich}".strip(), note_text=note_text, note_headings=note_headings, evidence_urls=merged_urls, kmm_note_ref=kmm_note_ref, titles=titles, include_admin_template=include_admin_template)
            generation_mode = "custom_llm_enriched"
    elif should_llm and llm_client.available:
        critique_hints: list[str] | None = None
        for attempt in range(2):
            cand, calls, maybe_diag = _call_llm_two_stage(
                llm_client, topic=topic, pillar=pillar, note_text=note_text, summary=summary, evidence_urls=merged_urls, kmm_note_ref=kmm_note_ref,
                voice_guide=voice.raw_guide, samples_excerpt=voice.samples_excerpt, include_admin_template=include_admin_template,
                diagram_out_dir=bundle_dir, critique_hints=critique_hints,
            )
            finops_calls.extend(calls)
            if maybe_diag is not None:
                diag_res = maybe_diag
            if not cand or not cand.get("master_draft") or not cand.get("juejin"):
                continue
            cand_titles = [str(t) for t in (cand.get("titles") or titles) if str(t).strip()] or titles
            xhs_san = _sanitize_xhs_spec(cand.get("xiaohongshu"), topic, pillar, cand_titles[0])
            hints_acc: list[str] = []
            for key, plat, mc in (("master_draft", "wechat", 80), ("juejin", "juejin", 80), ("zhihu", "zhihu", 80), ("wechat_md", "wechat", 80)):
                rep = run_all_gates(str(cand.get(key) or ""), platform=plat, pillar=pillar, blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, min_chars=mc, titles=xhs_san["titles"] if key == "master_draft" else ())
                if not rep.passed:
                    for g in rep.gates.values():
                        hints_acc.extend(g.get("hints") or [])
            xhs_pre = run_all_gates(xhs_san["body"], platform="xiaohongshu", pillar=pillar, blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, min_chars=30, titles=xhs_san["titles"])
            if not xhs_pre.passed:
                for g in xhs_pre.gates.values():
                    hints_acc.extend(g.get("hints") or [])

            bundle_data = {"titles": cand_titles, "mermaid_diagram": str(cand.get("mermaid_diagram") or ""), "master_draft": str(cand.get("master_draft")), "juejin": str(cand.get("juejin")), "zhihu": str(cand.get("zhihu") or cand.get("master_draft")), "wechat_md": str(cand.get("wechat_md") or cand.get("master_draft")), "xiaohongshu": xhs_san}
            generation_mode = f"llm_critique_pass_{attempt + 1}"
            if not hints_acc or attempt == 1:
                break
            critique_hints = list(dict.fromkeys(hints_acc))[:8]

    if bundle_data is None:
        bundle_data = _compose_offline_fallback(topic=topic, pillar=pillar, summary=summary, note_text=note_text, note_headings=note_headings, evidence_urls=merged_urls, kmm_note_ref=kmm_note_ref, titles=titles, include_admin_template=include_admin_template)

    final_titles = list(bundle_data.get("titles") or titles)
    if include_admin_template and "Prompt 模板" not in bundle_data["wechat_md"]:
        admin_blk = generate_admin_sop_template(topic)
        bundle_data["master_draft"] = bundle_data["master_draft"].rstrip() + "\n\n" + admin_blk
        bundle_data["wechat_md"] = bundle_data["wechat_md"].rstrip() + "\n\n" + admin_blk

    xhs_spec = _sanitize_xhs_spec(bundle_data.get("xiaohongshu"), topic, pillar, final_titles[0])
    gate_reports: dict[str, dict[str, Any]] = {}
    gated: dict[str, str] = {}
    for key, plat in (("master_draft", "wechat"), ("juejin", "juejin"), ("zhihu", "zhihu"), ("wechat_md", "wechat")):
        rep = run_all_gates(str(bundle_data[key]), platform=plat, pillar=pillar, blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, titles=xhs_spec["titles"])
        gate_reports[key], gated[key] = rep.to_dict(), rep.redacted_text
    xhs_rep = run_all_gates(xhs_spec["body"], platform="xiaohongshu", pillar=pillar, blocklist_file=config.pii_blocklist_file, auto_redact_pii=True, auto_fix_disclosures=True, min_chars=30, titles=xhs_spec["titles"])
    gate_reports["xiaohongshu"], xhs_spec["body"] = xhs_rep.to_dict(), xhs_rep.redacted_text

    wechat_title = final_titles[2] if len(final_titles) > 2 else final_titles[0]
    wechat_html = render_wechat_html(gated["wechat_md"], title=wechat_title)
    all_passed = all(r["passed"] for r in gate_reports.values())
    avg_score = round(sum(r["overall_score"] for r in gate_reports.values()) / len(gate_reports))

    with dir_lock(bundle_dir):
        bundle_dir.mkdir(parents=True, exist_ok=True)
        if diag_res is None:
            diag_res = render_excalidraw_diagram(bundle_data.get("mermaid_diagram") or ["资料收集", "多视角分析", "合规门禁", "分端发布"], smart_xhs_title(topic, max_len=24), bundle_dir / "diagram.svg", png_path=bundle_dir / "diagram.png", prefer_playwright=True, offline_only=True)
        for fname, txt in (("master_draft.md", gated["master_draft"]), ("juejin.md", gated["juejin"]), ("zhihu.md", gated["zhihu"]), ("wechat.md", gated["wechat_md"]), ("wechat.html", wechat_html), ("xiaohongshu_spec.json", json.dumps(xhs_spec, ensure_ascii=False, indent=2))):
            atomic_write_text(bundle_dir / fname, txt)

        manifest: dict[str, Any] = {
            "offline_only": True, "assets": {}, "topic": topic, "pillar": pillar, "slug": slug, "date": date_str, "generation_mode": generation_mode,
            "titles": final_titles, "juejin_title": final_titles[0], "zhihu_title": final_titles[1] if len(final_titles) > 1 else final_titles[0],
            "wechat_title": wechat_title, "cover_concepts": covers, "diagram_svg": diag_res["svg_path"], "diagram_png": diag_res["png_path"],
            "evidence_urls": merged_urls, "kmm_note_ref": kmm_note_ref, "gate_passed": all_passed, "gate_score": avg_score, "gates": gate_reports, "bundle_dir": str(bundle_dir),
        }
        job_id = store.record_job(topic=topic, pillar=pillar, status="composed" if all_passed else "blocked", bundle_dir=str(bundle_dir), gate_passed=all_passed, gate_score=avg_score, blocker="" if all_passed else "content_gate_failed")
        for fc in finops_calls:
            store.record_finops(job_id=job_id, stage="compose", provider=str(fc.get("provider") or "llm"), model=str(fc.get("model") or "unknown"), input_tokens=int(fc.get("input_tokens") or 0), output_tokens=int(fc.get("output_tokens") or 0), cost_usd=0.0, latency_ms=int(fc.get("latency_ms") or 0))
        manifest["job_id"] = job_id
        atomic_write_text(bundle_dir / "bundle.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest
