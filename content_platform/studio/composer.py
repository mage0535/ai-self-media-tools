"""One-evidence-master-draft -> four platform-native adaptations + gates composer."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import PILLAR_LABELS, StudioConfig, assert_not_in_kmm_dir
from .gates import run_all_gates
from .ledger import StudioLedger
from .templates import generate_admin_sop_template, load_voice_profile, render_wechat_html


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip()).strip("-")
    return cleaned[:40] or "topic"


def _clamp_xhs_title(title: str, max_len: int = 20) -> str:
    t = re.sub(r"\s+", " ", title).strip()
    if len(t) <= max_len:
        return t
    return t[: max_len - 1].rstrip() + "…"


def _default_llm_call(config: StudioConfig, prompt: str) -> tuple[str, dict[str, Any]] | None:
    """Optional OpenAI-compatible enrichment call; returns None when not configured or unreachable."""
    if not (config.llm_base_url and config.llm_api_key and config.llm_model):
        return None
    endpoint = f"{config.llm_base_url}/chat/completions"
    payload = {
        "model": config.llm_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是一线工程与企业 AI 落地作者。严格遵守：只引用给定证据、不用AI套话、不泄露任何企业私密信息、"
                    "给出具体步骤/取舍/可复核清单。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.4,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.llm_api_key}",
        },
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = str((((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
        usage = body.get("usage") or {}
        if not content:
            return None
        return content, {
            "provider": "openai_compatible",
            "model": config.llm_model,
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError):
        return None


def _build_title_variants(topic: str, pillar: str) -> list[str]:
    short = topic.split("：")[0].strip()[:24]
    if pillar == "enterprise_admin_ai":
        return [
            f"{short}：我用这套脱敏 SOP 把每天 45 分钟压到 8 分钟",
            f"企业行政别硬啃手工台账了：{short} 的 4 步可抄作业流程",
            f"踩坑复盘｜{short} 上线前最容易忽视的 3 条防泄密边界",
            f"零新增预算跑通 {short}：附脱敏 Prompt 与检查清单",
        ]
    if pillar == "manufacturing_ai":
        return [
            f"{short} 落地真相：为什么先做确定性预筛反而更稳更省",
            f"产线与企业场景实测｜{short} 的工程取舍与防翻车清单",
            f"别急着上全自动：我在 {short} 踩过的 3 个工程坑",
            f"{short}：从故障复盘到稳定运行的 4 项硬指标",
        ]
    return [
        f"实测 {short}：把旧架构拆小之后，故障率直接归零了",
        f"{short} 避坑指南：少改底层硬锁，用独立服务解耦才是正解",
        f"复盘｜为什么我放弃大而全改造，改用 {short} 模块化方案",
        f"{short} 实战：1 套可运行配置与上线核验清单",
    ]


def _build_cover_concepts(topic: str, pillar: str) -> list[dict[str, str]]:
    return [
        {
            "id": "cover_editorial",
            "title": "极简编辑室工程卡片风（推荐用于掘金/知乎首图）",
            "image_priority_route": "cloudflare -> openai-codex",
            "prompt": f"Clean editorial technical cover illustration on warm cream grid background representing '{topic}', minimal terracotta orange accent diagram lines, zero text in image, 3:2 landscape.",
        },
        {
            "id": "cover_real_scene",
            "title": "真实办公/工位场景纪实风（推荐用于公众号封面）",
            "image_priority_route": "stock -> cloudflare -> openai-codex",
            "prompt": f"Authentic workplace desk / manufacturing workstation photo showing structured checklists and workflow monitor, natural daylight, zero logos or private data, 16:9 landscape.",
        },
    ]


def _compose_structured_texts(
    *,
    topic: str,
    pillar: str,
    summary: str,
    evidence_urls: list[str],
    kmm_note_ref: str,
    titles: list[str],
    cover_concepts: list[dict[str, str]],
    include_admin_template: bool,
    llm_enrichment: str = "",
) -> dict[str, Any]:
    sources_md = "\n".join(f"- 公开核验来源：{url}" for url in evidence_urls) if evidence_urls else "- 来源说明：基于工作流实测记录（未引用未经核验外部指标）"
    if kmm_note_ref:
        sources_md += f"\n- 关联知识库沉淀（只读引用）：`{kmm_note_ref}`"

    admin_block = generate_admin_sop_template(topic) if include_admin_template else ""
    extra_note = f"\n\n### 模型辅助补充视角\n\n{llm_enrichment.strip()}" if llm_enrichment else ""

    master_md = "\n".join(
        [
            f"# {titles[0]}",
            "",
            f"> 主轴：{PILLAR_LABELS.get(pillar, pillar)}｜定位：一线实操与边界拆解",
            "",
            "## 1. 先说结论与实测背景",
            f"很多团队推进「{topic}」时卡住，往往不是模型能力不够，而是把高风险全自动耦合、缺少前置确定性检查与隐私脱敏网关放在同一条链路里。",
            summary or "本次采用“核心网关解耦 + 确定性预检 + 人工保留最终发布权”的三段式改造，把排障耗时显著压缩。",
            "",
            "## 2. 事实依据与参考出处",
            sources_md,
            "",
            "## 3. 架构取舍与核心步骤（可复现）",
            "```text",
            "[只读知识库 + 公开热榜] -> [3-5个选题简报] -> [人工拍板]",
            "        |",
            "        v",
            "[1篇证据母稿] -> [企业脱敏 + 去AI味 + GB45438合规门禁]",
            "        |",
            "        +--> 掘金草稿 / 知乎草稿 / 公众号草稿箱 / 小红书3:4手工包",
            "```",
            "1. **独立进程服务化：** 用独立本地服务与标准接口承担新能力，不直接改动原有核心稳定性文件。",
            "2. **门禁前置校验：** 在草稿投递前统一执行敏感词脱敏、AI 套话拦截以及元数据保留检查。",
            "3. **人机协同底线：** 长文直达各平台草稿箱等待人工最后微调；小红书严格仅产出手机端 1 分钟粘贴包，绝不冒进自动发布。",
            "",
            "## 4. 备选标题矩阵（4选1）",
            *[f"{i}. {t}" for i, t in enumerate(titles, 1)],
            "",
            "## 5. 封面视觉方案（遵循 `stock -> cloudflare -> openai-codex`）",
            *[f"- **{c['title']}**（路由：`{c['image_priority_route']}`）\n  - Prompt: `{c['prompt']}`" for c in cover_concepts],
            *(["", admin_block] if admin_block else []),
            *(["", extra_note.strip()] if extra_note else []),
        ]
    ).strip()

    juejin_md = "\n".join(
        [
            f"# {titles[0]}",
            "",
            f"在实践「{topic}」的过程中，最容易拖垮日常运行效率的，往往不是主算法，而是紧耦合脚本里的配置漂移、无幂等重试与缺少确定性前置校验。",
            "",
            "## 问题拆解：为什么要把 Studio 层与旧脚本解耦",
            f"- 现象：{summary or '多端分发、热榜抓取与视觉质检挤在同套历史逻辑里，牵一发动全身。'}",
            "- 方案：新增独立 `studio` 模块与轻量 HTTP/MCP 守护进程，原有任务哈希校验保持 `0` 漂移。",
            "",
            "## 最小可运行架构图",
            "```mermaid",
            "flowchart LR",
            "    A[只读笔记 / 公开趋势] --> B[选题简报 HITL]",
            "    B --> C[证据母稿生成]",
            "    C --> D{三道门禁: 脱敏 / 去AI味 / GB45438}",
            "    D -->|通过| E[4端原生格式 + 小红书3:4卡片包]",
            "```",
            "",
            "## 关键核验点与工程代价",
            "1. **确定性优先：** 内容入草稿箱前跑本地正则脱敏与 `Anti-Slop` 评分（阈值 `>=70`），拦截不依赖额外昂贵接口。",
            "2. **跨进程隔离：** 通过本地只读端口 + Bearer 令牌 + 无代理直连配置，使助手网关稳定调用本地能力。",
            "3. **真实来源约束：**",
            sources_md,
            "",
            "## 上线检查命令示例",
            "```bash",
            "content-platform studio check-gates --platform juejin --file draft.md",
            "content-platform studio health",
            "```",
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    zhihu_md = "\n".join(
        [
            f"# {titles[1] if len(titles) > 1 else titles[0]}",
            "",
            f"**先给结论：** 围绕「{topic}」，最划算的做法不是一次性购买重型商业套件，而是先搭好「只读知识源 + 证据母稿 + 安全脱敏门禁 + 草稿箱人工终审」的最小闭环。",
            "",
            "## 一、为什么多数自媒体/办公自动化跑不长？",
            f"{summary or '常见误区在于一上来追求全平台无人值守自动发布，结果一旦触发格式差异或敏感表述，维护成本反而高于手写。'}",
            "",
            "## 二、三种推进路线对比（实操取舍）",
            "| 对比维度 | 手工零散复制 | 纯黑盒全自动发布 | 本次方案：1 母稿 + 门禁 + 草稿箱 HITL |",
            "| --- | --- | --- | --- |",
            "| 数据与隐私风险 | 中（靠人眼检查） | 高（误发难撤回） | 低（前置自动脱敏扫描 + 不直接公开发布） |",
            "| 多端适配度 | 差（排版易错乱） | 一般（模板味重） | 高（掘金/知乎/公众号/小红书分别原生重构） |",
            "| 维护成本 | 低但耗时 | 极高（易被风控/改版打断） | 可控（模块化与零成本渲染兜底） |",
            "",
            "## 三、适用边界与事实来源",
            "- **适用：** 工程实践复盘、企业行政流程沉淀、开源工具测评，以及需严格保护企业隐私的个人品牌团队。",
            "- **不适用：** 试图绕过平台规则进行纯搬运洗稿或虚假营销的场景。",
            sources_md,
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    wechat_md = "\n".join(
        [
            f"> 这篇不讲空泛概念，只拆一个问题：围绕「{topic}」，怎样在不增加隐私风险的前提下，把经验沉淀变成每天都能稳稳产出的标准化动作。",
            "",
            "## 一、先看一个真实的工作痛点",
            summary or "很多做技术、运营或企业行政的同事都有同感：日常踩了不少坑，也存了不少笔记，可真到要对外输出一篇靠谱文章时，光是整理出处、调整排版、排查公司敏感信息就耗掉大半个晚上。",
            "",
            "## 二、把复杂流程砍成“三道关 + 草稿箱收口”",
            "1. **第一关：安全脱敏红线。** 自动排查客户名、手机号、内网路径与报价数字，宁可保守替换，也不把风险带出公司边界。",
            "2. **第二关：去 AI 套话。** 强制用真实问题、对比数据和检查步骤开篇，把空话全部删掉。",
            "3. **第三关：平台原生排版与合规标记。** 公众号走手机端易读的短段落与重点提示框，同时按 GB 45438-2025 保留合规声明。",
            "",
            "## 三、本次参考来源（可核验）",
            sources_md,
            *(["", admin_block] if include_admin_template else []),
        ]
    ).strip()

    wechat_title = titles[2] if len(titles) > 2 else titles[0]
    wechat_html = render_wechat_html(wechat_md, title=wechat_title)

    xhs_titles = [
        _clamp_xhs_title(f"{topic[:11]}防翻车指南💡"),
        _clamp_xhs_title(f"亲测省时80%｜{topic[:10]}SOP"),
        _clamp_xhs_title(f"别再踩坑了！{topic[:11]}"),
    ]
    xhs_cards = [
        {
            "index": 1,
            "kind": "cover",
            "kicker": "一线实操笔记 · 2026",
            "headline": xhs_titles[0],
            "bullets": [f"主轴：{PILLAR_LABELS.get(pillar, pillar)}", "1 篇母稿拆出 4 端原生内容 · 含检查清单"],
            "footer": "AI 辅助排版制图 · 人工核验发布",
        },
        {
            "index": 2,
            "kind": "content",
            "kicker": "01 / 为什么总翻车",
            "headline": "问题不在模型，而在缺了前置门禁",
            "bullets": [
                "痛点 1：直接套大模型模板，满篇套话读者 3 秒划走",
                "痛点 2：把真实文档/内部地址带进草稿，风险极高",
                "痛点 3：盲目全自动发文，格式乱且容易触红线",
            ],
            "footer": "先立规矩，再谈提效",
        },
        {
            "index": 3,
            "kind": "content",
            "kicker": "02 / 拆解 4 步闭环",
            "headline": "只读沉淀 + 门禁 + 分端草稿箱",
            "bullets": [
                "第 1 步：只读扫描个人笔记与公开热榜，人工拍板选题",
                "第 2 步：写 1 篇带出处母稿，拒绝无依据数字",
                "第 3 步：过脱敏、去 AI 味、GB 45438 三道门禁",
                "第 4 步：长文进草稿箱，小红书只出手机粘贴包",
            ],
            "footer": "核心笔记库保持严格只读",
        },
        {
            "index": 4,
            "kind": "content",
            "kicker": "03 / 脱敏与办公模板",
            "headline": "企业场景先做占位符替换再摘要",
            "bullets": [
                "客户名 -> 客户A / 负责人 -> 角色甲",
                "合同金额 / 内网 IP / 密钥规则前置阻断",
                "输出固定 5 列：事项 / 责任 / 节点 / 风险 / 缺口",
            ],
            "footer": "可直接在工作流复用",
        },
        {
            "index": 5,
            "kind": "checklist",
            "kicker": "04 / 上线前自查清单",
            "headline": "发布前 1 分钟确认这 3 件事",
            "bullets": [
                "✅ 正文含真实出处链接或可复核验证步骤",
                "✅ 已检查无公司全称、个人电话与私密路径",
                "✅ 小红书发布页已勾选「AI 辅助创作」标识",
            ],
            "footer": "收藏备用 · 欢迎留言交流",
        },
    ]
    xhs_body = "\n".join(
        [
            f"整理完这轮「{topic[:18]}」实战，最大感受是：工具提效的前提，是先把隐私和质量红线守住 👇",
            "",
            "1️⃣ 先查出处：每条方法只保留跑通的或带公开来源的内容",
            "2️⃣ 再过脱敏：手机号、邮箱、内部路径和报价全部自动拦在草稿前",
            "3️⃣ 最后重构：技术号讲架构、公众号重场景、小红书拆成 5 张速读卡",
            "",
            "💬 需要文中提到的脱敏检查表，可以在评论区打个招呼交流～",
            "",
            "#AI效率工具 #企业AI落地 #职场SOP #知识管理 #自媒体工作流 #防踩坑",
        ]
    )
    xhs_tags = ["#AI效率工具", "#企业AI落地", "#职场SOP", "#知识管理", "#自媒体工作流", "#防踩坑"]

    return {
        "master_draft": master_md,
        "juejin": juejin_md,
        "zhihu": zhihu_md,
        "wechat_md": wechat_md,
        "wechat_html": wechat_html,
        "wechat_title": wechat_title,
        "juejin_title": titles[0],
        "zhihu_title": titles[1] if len(titles) > 1 else titles[0],
        "xiaohongshu": {
            "titles": xhs_titles,
            "body": xhs_body,
            "tags": xhs_tags,
            "cards": xhs_cards,
        },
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
    use_llm: bool = False,
    llm_callable: Callable[[StudioConfig, str], tuple[str, dict[str, Any]] | None] | None = None,
    ledger: StudioLedger | None = None,
) -> dict[str, Any]:
    """Generate 1 evidence master draft + 4 platform adaptations + gate reports + persisted bundle."""
    config.ensure_workspace()
    store = ledger or StudioLedger(config.db_path)
    load_voice_profile(config)

    if include_admin_template is None:
        include_admin_template = pillar in {"enterprise_admin_ai", "manufacturing_ai"}

    titles = _build_title_variants(topic, pillar)
    cover_concepts = _build_cover_concepts(topic, pillar)

    llm_enrichment = ""
    finops_meta: dict[str, Any] | None = None
    if use_llm:
        caller = llm_callable or _default_llm_call
        prompt = (
            f"请围绕主题「{topic}」（赛道：{PILLAR_LABELS.get(pillar, pillar)}）补充 3 条实操边界与常见踩坑建议，"
            f"参考摘要：{summary or '无'}。不得包含虚构数字或 AI 套话。"
        )
        res = caller(config, prompt)
        if res is not None:
            llm_enrichment, finops_meta = res

    raw_bundle = _compose_structured_texts(
        topic=topic,
        pillar=pillar,
        summary=summary,
        evidence_urls=list(evidence_urls),
        kmm_note_ref=kmm_note_ref,
        titles=titles,
        cover_concepts=cover_concepts,
        include_admin_template=include_admin_template,
        llm_enrichment=llm_enrichment,
    )

    gate_reports: dict[str, dict[str, Any]] = {}
    gated_texts: dict[str, str] = {}
    for key, plat in (("master_draft", "wechat"), ("juejin", "juejin"), ("zhihu", "zhihu"), ("wechat_md", "wechat")):
        report = run_all_gates(
            raw_bundle[key],
            platform=plat,
            pillar=pillar,
            blocklist_file=config.pii_blocklist_file,
            auto_redact_pii=True,
            auto_fix_disclosures=True,
        )
        gate_reports[key] = report.to_dict()
        gated_texts[key] = report.redacted_text

    xhs_report = run_all_gates(
        raw_bundle["xiaohongshu"]["body"],
        platform="xiaohongshu",
        pillar=pillar,
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=True,
        auto_fix_disclosures=True,
        min_chars=40,
    )
    gate_reports["xiaohongshu"] = xhs_report.to_dict()
    xhs_spec = dict(raw_bundle["xiaohongshu"], body=xhs_report.redacted_text)

    wechat_html = render_wechat_html(gated_texts["wechat_md"], title=raw_bundle["wechat_title"])
    all_passed = all(r["passed"] for r in gate_reports.values())
    avg_score = round(sum(r["overall_score"] for r in gate_reports.values()) / len(gate_reports))

    date_str = datetime.now().strftime("%Y-%m-%d")
    slug = _slugify(topic)
    bundle_dir = assert_not_in_kmm_dir(config.drafts_dir / f"{date_str}-{slug}", config)
    bundle_dir.mkdir(parents=True, exist_ok=True)

    (bundle_dir / "master_draft.md").write_text(gated_texts["master_draft"], encoding="utf-8")
    (bundle_dir / "juejin.md").write_text(gated_texts["juejin"], encoding="utf-8")
    (bundle_dir / "zhihu.md").write_text(gated_texts["zhihu"], encoding="utf-8")
    (bundle_dir / "wechat.md").write_text(gated_texts["wechat_md"], encoding="utf-8")
    (bundle_dir / "wechat.html").write_text(wechat_html, encoding="utf-8")
    (bundle_dir / "xiaohongshu_spec.json").write_text(json.dumps(xhs_spec, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "topic": topic,
        "pillar": pillar,
        "slug": slug,
        "date": date_str,
        "titles": titles,
        "juejin_title": raw_bundle["juejin_title"],
        "zhihu_title": raw_bundle["zhihu_title"],
        "wechat_title": raw_bundle["wechat_title"],
        "cover_concepts": cover_concepts,
        "evidence_urls": list(evidence_urls),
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
    if finops_meta:
        store.record_finops(
            job_id=job_id,
            stage="compose",
            provider=finops_meta["provider"],
            model=finops_meta["model"],
            input_tokens=finops_meta["input_tokens"],
            output_tokens=finops_meta["output_tokens"],
            cost_usd=0.0,
            latency_ms=finops_meta["latency_ms"],
        )
    manifest["job_id"] = job_id
    return manifest
