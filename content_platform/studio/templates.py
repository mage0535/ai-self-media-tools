"""Voice & Style Guide loader, Enterprise Admin SOP templates, and WeChat rich HTML renderer."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from .config import StudioConfig

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)$")
_LIST_RE = re.compile(r"^(?:[-*]|\d+\.)\s+(.+?)$")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_CODE_SPAN_RE = re.compile(r"`([^`]+?)`")
_LINK_RE = re.compile(r"\[([^\]]+?)\]\((https?://[^)\s]+)\)")


@dataclass(frozen=True)
class VoiceProfile:
    """Author voice, domain pillars, and style guardrails."""

    persona: str = "一线工程实践者 / 制造与企业数字化推进者"
    raw_guide: str = ""
    avoid_cliches: tuple[str, ...] = (
        "在当今数字化时代",
        "随着大模型的不断演进",
        "总而言之",
        "赋能抓手",
        "一键躺赢",
    )


def load_voice_profile(config: StudioConfig) -> VoiceProfile:
    """Load Voice-Style-Guide.md from the Studio workspace if present."""
    if config.voice_guide_path and config.voice_guide_path.is_file():
        text = config.voice_guide_path.read_text(encoding="utf-8", errors="replace")
        return VoiceProfile(raw_guide=text)
    return VoiceProfile()


def generate_admin_sop_template(topic: str, *, focus: str = "") -> str:
    """Return an anonymized, copy-ready Enterprise Admin AI SOP + Prompt + Checklist block."""
    subject = focus.strip() or topic.strip() or "企业行政高频事务自动化"
    return "\n".join(
        [
            f"### 附：可抄作业的脱敏行政 SOP 与 Prompt 模板（{subject}）",
            "",
            "> 使用红线：所有企业内部材料进入外部模型前，必须先经脱敏占位符替换（客户全称 -> `客户A`，姓名 -> `负责人甲`，金额/合同号 -> `[已脱敏]`）。",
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
        ]
    )


def _format_inline_html(text: str) -> str:
    escaped = html.escape(text, quote=True)
    escaped = _CODE_SPAN_RE.sub(
        lambda m: f"<code style=\"background:#f3f4f6;color:#b45309;padding:2px 5px;border-radius:4px;font-family:Menlo,Consolas,monospace;font-size:14px;\">{m.group(1)}</code>",
        escaped,
    )
    escaped = _BOLD_RE.sub(r"<strong style=\"color:#111827;\">\1</strong>", escaped)
    escaped = _LINK_RE.sub(
        r"<a href=\"\2\" style=\"color:#c2410c;text-decoration:underline;\">\1</a>",
        escaped,
    )
    return escaped


def render_wechat_html(markdown_text: str, *, title: str = "", author: str = "工程笔记") -> str:
    """Render clean inline-styled HTML safe for WeChat Official Account draft box paste/API."""
    blocks: list[str] = []
    if title.strip():
        blocks.append(
            f"<h1 style=\"font-size:22px;line-height:1.4;color:#111827;margin:0 0 12px 0;font-weight:700;\">{html.escape(title.strip())}</h1>"
        )
        blocks.append(
            f"<p style=\"font-size:13px;color:#6b7280;margin:0 0 20px 0;\">作者：{html.escape(author)}</p>"
        )

    lines = markdown_text.splitlines()
    idx = 0
    in_code = False
    code_buf: list[str] = []

    def _flush_list(items: list[str]) -> str:
        lis = "".join(
            f"<li style=\"margin:6px 0;line-height:1.75;color:#1f2937;\">{_format_inline_html(it)}</li>"
            for it in items
        )
        return f"<ul style=\"margin:12px 0 16px 0;padding-left:20px;\">{lis}</ul>"

    def _flush_table(rows: list[list[str]]) -> str:
        if not rows:
            return ""
        head = rows[0]
        body = [r for r in rows[1:] if not all(set(cell.strip()) <= {"-", ":"} for cell in r)]
        ths = "".join(
            f"<th style=\"background:#f9fafb;border:1px solid #e5e7eb;padding:8px 10px;text-align:left;font-size:14px;color:#111827;\">{_format_inline_html(c.strip())}</th>"
            for c in head
        )
        trs = "".join(
            "<tr>"
            + "".join(
                f"<td style=\"border:1px solid #e5e7eb;padding:8px 10px;font-size:14px;color:#374151;vertical-align:top;\">{_format_inline_html(c.strip())}</td>"
                for c in row
            )
            + "</tr>"
            for row in body
        )
        return (
            "<table style=\"width:100%;border-collapse:collapse;margin:14px 0 18px 0;\">"
            f"<thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>"
        )

    while idx < len(lines):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped.startswith("```"):
            if not in_code:
                in_code = True
                code_buf = []
            else:
                in_code = False
                code_html = html.escape("\n".join(code_buf))
                blocks.append(
                    f"<pre style=\"background:#1e293b;color:#f8fafc;padding:14px 16px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.55;margin:14px 0;\"><code>{code_html}</code></pre>"
                )
            idx += 1
            continue
        if in_code:
            code_buf.append(raw)
            idx += 1
            continue
        if not stripped:
            idx += 1
            continue
        if stripped == "---":
            blocks.append("<hr style=\"border:none;border-top:1px solid #e5e7eb;margin:20px 0;\"/>")
            idx += 1
            continue

        h_match = _HEADING_RE.match(stripped)
        if h_match:
            level = len(h_match.group(1))
            text = _format_inline_html(h_match.group(2))
            if level == 1:
                blocks.append(f"<h1 style=\"font-size:21px;line-height:1.4;color:#111827;margin:22px 0 12px 0;\">{text}</h1>")
            elif level == 2:
                blocks.append(
                    f"<h2 style=\"font-size:18px;line-height:1.4;color:#111827;border-left:4px solid #d95d39;padding-left:10px;margin:22px 0 12px 0;\">{text}</h2>"
                )
            else:
                blocks.append(f"<h3 style=\"font-size:16px;line-height:1.45;color:#1f2937;margin:16px 0 8px 0;\">{text}</h3>")
            idx += 1
            continue

        if stripped.startswith(">"):
            quote_lines: list[str] = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                quote_lines.append(lines[idx].strip().lstrip(">").strip())
                idx += 1
            quote_html = "<br/>".join(_format_inline_html(q) for q in quote_lines if q)
            blocks.append(
                f"<blockquote style=\"margin:14px 0;padding:12px 14px;background:#fff7ed;border-left:4px solid #ea580c;color:#7c2d12;font-size:15px;line-height:1.7;border-radius:0 6px 6px 0;\">{quote_html}</blockquote>"
            )
            continue

        if stripped.startswith("|") and "|" in stripped[1:]:
            table_rows: list[list[str]] = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                cells = [c for c in lines[idx].strip().strip("|").split("|")]
                table_rows.append(cells)
                idx += 1
            blocks.append(_flush_table(table_rows))
            continue

        if _LIST_RE.match(stripped):
            list_items: list[str] = []
            while idx < len(lines) and _LIST_RE.match(lines[idx].strip()):
                m = _LIST_RE.match(lines[idx].strip())
                if m:
                    list_items.append(m.group(1))
                idx += 1
            blocks.append(_flush_list(list_items))
            continue

        blocks.append(
            f"<p style=\"font-size:16px;line-height:1.8;color:#1f2937;margin:10px 0;\">{_format_inline_html(stripped)}</p>"
        )
        idx += 1

    wrapper = (
        "<section style=\"font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Noto Sans CJK SC','Microsoft YaHei',sans-serif;"
        "max-width:680px;margin:0 auto;padding:8px 4px;\">"
        + "".join(blocks)
        + "</section>"
    )
    return wrapper
