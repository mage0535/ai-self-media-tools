"""Voice & Style Guide + few-shot loader, exact-budget XHS titles, Admin SOPs, and WeChat HTML."""

from __future__ import annotations

import hashlib
import html
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from content_platform import gzh_design

from .config import StudioConfig
from .gates import PlatformComplianceGate, WECHAT_ECOSYSTEM_CTA, WECHAT_ECOSYSTEM_TEXT

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_CODE_SPAN_RE = re.compile(r"`([^`]+?)`")
_LINK_RE = re.compile(r"\[([^\]]+?)\]\((https?://[^)\s]+)\)")
_IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
_GFM_ALERT_RE = re.compile(r"^\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]\s*(.*)$", re.IGNORECASE)

_GFM_PALETTE = {
    "WARNING": ("#fef2f2", "#dc2626", "#7f1d1d", "⚠️ 注意"),
    "CAUTION": ("#fef2f2", "#dc2626", "#7f1d1d", "🛑 红线"),
    "TIP": ("#ecfdf5", "#059669", "#065f46", "💡 提示"),
    "IMPORTANT": ("#eff6ff", "#2563eb", "#1e3a8a", "📌 要点"),
    "NOTE": ("#fff7ed", "#ea580c", "#7c2d12", "📝 说明"),
}


@dataclass(frozen=True)
class VoiceProfile:
    persona: str = "一线工程实践者 / 制造与企业数字化推进者"
    raw_guide: str = ""
    samples_excerpt: str = ""
    avoid_cliches: tuple[str, ...] = ("在当今数字化时代", "随着大模型的不断演进", "总而言之", "赋能抓手", "一键躺赢")
    preferred_cues: list[str] = field(default_factory=list)


def load_voice_profile(config: StudioConfig) -> VoiceProfile:
    raw_guide = config.voice_guide_path.read_text(encoding="utf-8", errors="replace") if (config.voice_guide_path and config.voice_guide_path.is_file()) else ""
    samples: list[str] = []
    if config.voice_samples_dir.is_dir():
        for path in sorted(config.voice_samples_dir.glob("*.md"))[:3]:
            if not path.is_symlink() and path.is_file():
                txt = path.read_text(encoding="utf-8", errors="replace").strip()
                if txt:
                    samples.append(f"### 个人历史范文：{path.stem}\n{txt[:700]}")
    return VoiceProfile(raw_guide=raw_guide, samples_excerpt="\n\n".join(samples))


def smart_xhs_title(text: str, *, prefix: str = "", suffix: str = "", max_len: int = 20) -> str:
    """Truncate Chinese/ASCII title strictly within `max_len` at word boundaries without clipping suffix."""
    raw = re.sub(r"\s+", " ", str(text or "")).strip(" ，。！？!?,.-")
    if not prefix and not suffix and len(raw) <= max_len:
        return raw or "实操笔记"
    budget = max_len - len(prefix) - len(suffix)
    if budget <= 0:
        return (prefix + suffix)[:max_len] or raw[:max_len]
    left_part = raw.split("：")[0].split(":")[0].strip(" ，。！？!?,.-")
    core = left_part if len(left_part) >= 6 else raw
    tokens = re.findall(r"[A-Za-z0-9._+-]+|[\u4e00-\u9fff]|[^\sA-Za-z0-9\u4e00-\u9fff]", core)
    built: list[str] = []
    cur_len = 0
    for tok in tokens:
        sep = 1 if (built and tok.isascii() and tok.isalnum() and built[-1].isascii() and built[-1].isalnum()) else 0
        if cur_len + sep + len(tok) > budget:
            break
        if sep:
            built.append(" ")
            cur_len += 1
        built.append(tok)
        cur_len += len(tok)
    assembled = "".join(built).strip(" ·|-") or (core[:budget] if len(core) >= 2 else "实操")[:budget]
    return f"{prefix}{assembled}{suffix}".strip()[:max_len]


def generate_admin_sop_template(topic: str, *, focus: str = "") -> str:
    subject = focus.strip() or topic.strip() or "企业行政高频事务自动化"
    return "\n".join([
        f"### 附：可抄作业的脱敏行政 SOP 与 Prompt 模板（{subject}）",
        "",
        "> [!WARNING] 使用红线：所有企业内部材料进入外部模型前，必须先经脱敏占位符替换（客户全称 -> `客户A`，姓名 -> `负责人甲`，金额/合同号 -> `[已脱敏]`）。",
        "",
        "**一、四步标准作业流程（SOP）**",
        "1. **输入分级与脱敏**：用正则/词表脚本先清洗手机号、邮箱、内部路径与专有客户名，严禁原文直传。",
        "2. **结构化提取**：要求模型严格按「待办事项 / 责任角色 / 截止时间 / 阻塞风险 / 待人工确认项」五列输出 JSON 或表格。",
        "3. **人工抽检复核**：重点核对日期、数量单位与承诺边界，不接受模型自行脑补截止时间。",
        "4. **归档留痕**：将输入摘要、人工修改说明与最终版本同时写入企业知识库，方便审计回溯。",
        "",
        "**二、可直接复用的 Prompt 模板**",
        "```text",
        "角色：企业行政与流程协助专员。",
        f"任务：围绕「{subject}」整理输入纪要/邮件中的可执行行动项。",
        "约束：",
        "1) 仅基于原文明确出现的事实输出，禁止猜测或补全未提及的日期与金额；",
        "2) 专有名称保持已脱敏占位符原样，不得反推；",
        "3) 按「优先级 | 事项 | 建议牵头角色 | 截止节点 | 需人工确认的问题」表格输出，末尾单独列出信息缺口。",
        "```",
        "",
        "**三、上线前检查清单（Checklist）**",
        "- [ ] 是否已确认不含真实客户名称、员工电话、内部地址或合同报价？",
        "- [ ] 是否设定了“缺信息直说、不编造”的失败兜底分支？",
        "- [ ] 外部发送或正式通知前，是否保留人工点击确认环节？",
    ])


def _format_inline_html(text: str) -> str:
    escaped = html.escape(text, quote=True)
    escaped = _CODE_SPAN_RE.sub(lambda m: f"<code style=\"background:#f3f4f6;color:#b45309;padding:2px 6px;border-radius:4px;font-family:Menlo,Consolas,monospace;font-size:14px;\">{m.group(1)}</code>", escaped)
    escaped = _BOLD_RE.sub(r"<strong style=\"color:#111827;\">\1</strong>", escaped)
    return _LINK_RE.sub(r"<a href=\"\2\" style=\"color:#c2410c;text-decoration:underline;\">\1</a>", escaped)


WECHAT_CTA_MARKER = "<!-- studio:wechat-ecosystem-cta -->"


def wechat_follow_card(*, qr_url: str = "", pending: bool = False) -> str:
    """Local HTML carries a reviewed slot only. Never put a private file path into the article."""
    message = (WECHAT_ECOSYSTEM_CTA if qr_url or pending else WECHAT_ECOSYSTEM_TEXT)["wechat"]
    if not PlatformComplianceGate().audit(message, platform="wechat", ecosystem_cta=True).passed:
        raise ValueError("invalid_wechat_cta")
    image = ""
    if qr_url:
        from .draft_media import cdn_key

        cdn_key("wechat", qr_url)
        image = (f'<img src="{html.escape(qr_url, quote=True)}" alt="马吉克AI视频号" '
                 'style="display:block;width:100%;max-width:340px;height:auto;margin:16px auto 0;"/>')
    return (WECHAT_CTA_MARKER + '<section style="margin:28px 0 8px;padding:20px 16px;text-align:center;'
            'background:#f2f7f3;border-radius:14px;">'
            f'<p style="font-size:16px;line-height:1.8;color:#154b3d;margin:0;">{message}</p>{image}</section>')


def wechat_article_only(content: str) -> str:
    """Legacy articles may lack a card. A marker inside arbitrary content grants no exemption."""
    if WECHAT_CTA_MARKER not in content:
        return content
    article, _, suffix = content.partition(WECHAT_CTA_MARKER)
    if WECHAT_CTA_MARKER + suffix not in (wechat_follow_card(), wechat_follow_card(pending=True)):
        raise ValueError("unexpected_wechat_footer")
    return article


_WECHAT_THEME_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("红白色系", re.compile(r"避坑|红黑榜|对比|反差|纠错|警惕|翻车|误区|错|漏|风险", re.I)),
    ("石墨极简风", re.compile(r"代码|开源|终端|架构|工程|脚本|部署|插件|CLI|API|Git", re.I)),
    ("摸鱼票据风", re.compile(r"清单|表格|报销|核对|账单|步骤|明细|公式|数据|预算|统计", re.I)),
    ("摸鱼绿", re.compile(r"效率|提效|快捷键|自动化|工具|技巧|模板|省时|工作流", re.I)),
    ("橄榄手记", re.compile(r"复盘|案例|经历|职场|管理|思考|总结|经验|交接|汇报", re.I)),
    ("留白禅意风", re.compile(r"方法论|原则|长期|认知|习惯|阅读|笔记|写作|专注", re.I)),
    ("深海科技蓝", re.compile(r"AI|大模型|评测|报告|算力|行业|政策|智能|系统|平台", re.I)),
    ("琥珀暖刊风", re.compile(r"成长|转型|洞察|沟通|团队|面试|晋升|年终|规划", re.I)),
    ("青瓷学院风", re.compile(r"教程|科普|入门|原理|拆解|图解|指南|体系|基础", re.I)),
    ("紫霞洞察风", re.compile(r"趋势|前瞻|观点|金句|预测|未来|升级|变革|观察", re.I)),
    ("赭石杂志风", re.compile(r"故事|人物|访谈|实录|现场|老板|创业|真实|一线", re.I)),
    ("午夜极客风", re.compile(r"源码|调试|排查|日志|内存|性能|并发|协议|底层|安全", re.I)),
    ("复古报纸风", re.compile(r"新闻|快讯|周报|纪实|深度报道|历史|回顾|时间线|盘点", re.I)),
    ("奶油手账风", re.compile(r"日常|手账|生活|清单体|实用贴士|灵感|记录|温柔|精选", re.I)),
    ("靛蓝架构风", re.compile(r"架构图|拓扑|微服务|分布式|网关|集群|云原生|迁移|升级方案", re.I)),
    ("森系笔记风", re.compile(r"读书|摘录|知识库|卡片笔记|整理|收纳|慢思考|静心|极简生活", re.I)),
    ("珊瑚视觉风", re.compile(r"爆款|设计|排版|审美|封面|视觉|配色|运营|增长|流量", re.I)),
    ("钛灰金融风", re.compile(r"财报|营收|成本|预算|合同|法务|风控|合规|审计|ROI", re.I)),
)


def select_wechat_theme(markdown_text: str, title: str = "", *, recent_themes: list[str] | None = None) -> str:
    """Adaptively choose a WeChat theme from gzh_design.VALID_THEMES using content signals and LRU anti-repetition."""
    themes = [t for t in gzh_design.VALID_THEMES if t in gzh_design.THEME_COLORS]
    if not themes:
        return "留白禅意风"
    combined = f"{title}\n{markdown_text[:1500]}"
    recent = [str(t).strip() for t in (recent_themes or []) if str(t).strip() in gzh_design.THEME_COLORS]
    recency = {}
    for idx, t in enumerate(recent):
        recency[t] = idx  # larger index = more recent
    seed = int(hashlib.sha256(f"{title}|{len(markdown_text)}".encode("utf-8")).hexdigest()[:8], 16)
    scored = []
    for pos, name in enumerate(themes):
        pat = dict(_WECHAT_THEME_SIGNALS).get(name)
        hits = len(pat.findall(combined)) if pat else 0
        signal = 1.0 - (0.55 ** hits) if hits else 0.0
        tie = ((seed + pos * 7) % 100) / 10000.0
        used_rank = recency.get(name, -1)
        # Prefer unused themes first; if all themes were recently used, pick the least recently used.
        scored.append((0 if used_rank < 0 else 1, used_rank, -(signal + tie), name))
    scored.sort()
    return scored[0][3]


def render_wechat_html(markdown_text: str, *, title: str = "", author: str = "工程笔记",
                       shipinhao_qr_file: Path | None = None, theme: str = "",
                       recent_themes: list[str] | None = None) -> str:
    """Render inline-styled rich HTML compatible with WeChat Official Account draft box."""
    chosen = theme if theme in gzh_design.THEME_COLORS else select_wechat_theme(
        markdown_text, title, recent_themes=recent_themes
    )
    palette = gzh_design.THEME_COLORS[chosen]
    clean_chars = len(re.sub(r"\s+", "", markdown_text))
    chapter = 0

    def magazine(markdown: str) -> str:
        # Retain the shared formatter's typography and leaf spans. Its parser accepts
        # raw HTML and arbitrary hrefs, so constrain links before passing any text.
        safe = html.escape(markdown, quote=True)
        safe = re.sub(r"\]\((?!https?://)", "]（", safe)
        safe = safe.replace("![", "！[")
        return gzh_design._md_to_html(safe, "", palette, chosen)

    read_mins = max(1, math.ceil(clean_chars / 420))
    blocks: list[str] = []
    if title.strip():
        blocks.append(f"<h1 style=\"font-size:22px;line-height:1.4;color:{palette['t']};border-left:4px solid {palette['p']};padding-left:10px;margin:0 0 10px 0;font-weight:700;\">{html.escape(title.strip())}</h1>")
        blocks.append(f"<p style=\"font-size:13px;color:#6b7280;margin:0 0 20px 0;\">作者：{html.escape(author)} · 约 {clean_chars} 字 · 预计阅读 {read_mins} 分钟</p>")

    lines, idx, in_code, code_buf = markdown_text.splitlines(), 0, False, []
    while idx < len(lines):
        stripped = lines[idx].strip()
        if stripped.startswith("```"):
            if in_code:
                blocks.append("<pre style=\"background:#1e293b;color:#f8fafc;padding:14px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.6;margin:14px 0;\"><code>" + html.escape("\n".join(code_buf)) + "</code></pre>")
                code_buf, in_code = [], False
            else:
                in_code = True
            idx += 1
            continue
        if in_code:
            code_buf.append(lines[idx])
            idx += 1
            continue
        if not stripped:
            idx += 1
            continue
        if stripped == "---":
            blocks.append("<hr style=\"border:none;border-top:1px solid #e5e7eb;margin:20px 0;\"/>")
            idx += 1
            continue
        if img_m := _IMAGE_RE.match(stripped):
            alt, src = img_m.group(1), img_m.group(2)
            if not re.fullmatch(r"(?:\./)?(?:[a-z]+/)?[\w-]+\.png|https://[^\s<>\"']+", src):
                raise ValueError("invalid_wechat_image")
            cap = f"<figcaption style=\"font-size:12px;color:#6b7280;margin-top:6px;\">{html.escape(alt)}</figcaption>" if alt else ""
            blocks.append(f"<figure style=\"margin:16px 0;text-align:center;\"><img src=\"{html.escape(src, quote=True)}\" alt=\"{html.escape(alt, quote=True)}\" style=\"max-width:100%;border-radius:10px;border:1px solid #e5e7eb;\"/>{cap}</figure>")
            idx += 1
            continue
        if h_m := _HEADING_RE.match(stripped):
            lvl = len(h_m.group(1))
            if lvl == 1 and h_m.group(2).strip() == title.strip():
                idx += 1
                continue
            if lvl == 2:
                chapter += 1
                card = magazine("## " + h_m.group(2).strip())
                blocks.append(card.replace('leaf="">01 ', f'leaf="">{chapter:02d} ', 1))
                idx += 1
                continue
            sz = "19px" if lvl <= 2 else "17px"
            blocks.append(f"<h{lvl} style=\"font-size:{sz};line-height:1.45;color:#111827;margin:22px 0 10px 0;font-weight:700;\">{_format_inline_html(h_m.group(2))}</h{lvl}>")
            idx += 1
            continue
        if stripped.startswith(">"):
            q_lines = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                q_lines.append(lines[idx].strip().lstrip(">").strip())
                idx += 1
            first_q = q_lines[0] if q_lines else ""
            if am := _GFM_ALERT_RE.match(first_q):
                pal = _GFM_PALETTE.get(am.group(1).upper(), _GFM_PALETTE["NOTE"])
                q_html = f"<strong style=\"display:block;margin-bottom:4px;\">{pal[3]}</strong>" + "<br/>".join(_format_inline_html(q) for q in [am.group(2), *q_lines[1:]] if q)
            else:
                pal = ("#fff7ed", "#ea580c", "#7c2d12", "")
                q_html = "<br/>".join(_format_inline_html(q) for q in q_lines if q)
            blocks.append(f"<blockquote style=\"margin:14px 0;padding:12px 14px;background:{pal[0]};border-left:4px solid {pal[1]};color:{pal[2]};font-size:15px;line-height:1.7;border-radius:0 6px 6px 0;\">{q_html}</blockquote>")
            continue
        if stripped.startswith("|") and "|" in stripped[1:]:
            table = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                table.append(lines[idx].strip())
                idx += 1
            blocks.append(magazine("\n".join(table)))
            continue
        blocks.append(magazine(stripped))
        idx += 1

    article = "<section style=\"font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Noto Sans CJK SC','Microsoft YaHei',sans-serif;max-width:680px;margin:0 auto;padding:8px 4px;\">" + "".join(blocks) + "</section>"
    pending = bool(shipinhao_qr_file and shipinhao_qr_file.is_file())
    return article + wechat_follow_card(pending=pending)
