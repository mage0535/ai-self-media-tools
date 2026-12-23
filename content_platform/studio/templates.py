"""Voice & Style Guide + few-shot loader, exact-budget XHS titles, Admin SOPs, and WeChat HTML."""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field

from .config import StudioConfig

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)$")
_LIST_RE = re.compile(r"^(?:[-*]|\d+\.)\s+(.+?)$")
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


def render_wechat_html(markdown_text: str, *, title: str = "", author: str = "工程笔记") -> str:
    """Render inline-styled rich HTML compatible with WeChat Official Account draft box."""
    clean_chars = len(re.sub(r"\s+", "", markdown_text))
    read_mins = max(1, math.ceil(clean_chars / 420))
    blocks: list[str] = []
    if title.strip():
        blocks.append(f"<h1 style=\"font-size:22px;line-height:1.4;color:#111827;margin:0 0 10px 0;font-weight:700;\">{html.escape(title.strip())}</h1>")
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
            cap = f"<figcaption style=\"font-size:12px;color:#6b7280;margin-top:6px;\">{html.escape(alt)}</figcaption>" if alt else ""
            blocks.append(f"<figure style=\"margin:16px 0;text-align:center;\"><img src=\"{html.escape(src, quote=True)}\" alt=\"{html.escape(alt, quote=True)}\" style=\"max-width:100%;border-radius:10px;border:1px solid #e5e7eb;\"/>{cap}</figure>")
            idx += 1
            continue
        if h_m := _HEADING_RE.match(stripped):
            lvl = len(h_m.group(1))
            sz = "19px" if lvl <= 2 else "17px"
            bdr = "border-left:4px solid #c2410c;padding-left:10px;" if lvl == 2 else ""
            blocks.append(f"<h{lvl} style=\"font-size:{sz};line-height:1.45;color:#111827;margin:22px 0 10px 0;font-weight:700;{bdr}\">{_format_inline_html(h_m.group(2))}</h{lvl}>")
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
            rows = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                rows.append([c for c in lines[idx].strip().strip("|").split("|")])
                idx += 1
            if rows:
                ths = "".join(f"<th style=\"background:#f9fafb;border:1px solid #e5e7eb;padding:8px 10px;text-align:left;font-size:14px;color:#111827;\">{_format_inline_html(c.strip())}</th>" for c in rows[0])
                body = [r for r in rows[1:] if not all(set(c.strip()) <= {"-", ":"} for c in r)]
                trs = "".join("<tr>" + "".join(f"<td style=\"border:1px solid #e5e7eb;padding:8px 10px;font-size:14px;color:#374151;vertical-align:top;\">{_format_inline_html(c.strip())}</td>" for c in r) + "</tr>" for r in body)
                blocks.append(f"<table style=\"width:100%;border-collapse:collapse;margin:14px 0 18px 0;\"><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>")
            continue
        if _LIST_RE.match(stripped):
            items = []
            while idx < len(lines) and (lm := _LIST_RE.match(lines[idx].strip())):
                items.append(lm.group(1))
                idx += 1
            lis = "".join(f"<li style=\"margin:6px 0;line-height:1.78;color:#1f2937;\">{_format_inline_html(it)}</li>" for it in items)
            blocks.append(f"<ul style=\"margin:12px 0 16px 0;padding-left:20px;\">{lis}</ul>")
            continue
        blocks.append(f"<p style=\"font-size:16px;line-height:1.82;color:#1f2937;margin:10px 0;\">{_format_inline_html(stripped)}</p>")
        idx += 1

    return "<section style=\"font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Noto Sans CJK SC','Microsoft YaHei',sans-serif;max-width:680px;margin:0 auto;padding:8px 4px;\">" + "".join(blocks) + "</section>"
