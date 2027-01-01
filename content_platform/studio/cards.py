"""Editorial CSS-variable Playwright/Pillow renderer for 3:4 Xiaohongshu cards."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import textwrap
from pathlib import Path
from typing import Any

from .config import PolicyViolationError, StudioConfig
from .media import encode_solid_png, inject_png_text_metadata, load_cjk_font, render_html_batch
from .runtime import assert_in_workspace, atomic_write_bytes, atomic_write_text, dir_lock, get_logger, load_bundle_manifest

_LOG = get_logger("studio.cards")
_CARD_WIDTH, _CARD_HEIGHT = 1080, 1440
_encode_solid_png = encode_solid_png  # backward-compatible alias for unit tests

CARD_THEMES: dict[str, dict[str, str]] = {
    "editorial_warm": {"cover_bg": "#1B2430", "cover_fg": "#F8FAFC", "cover_card": "#263344", "body_bg": "#FAF7F2", "body_fg": "#1E293B", "body_card": "#FFFFFF", "accent": "#D95D39", "secondary": "#0F766E", "muted": "#64748B", "border": "rgba(148,163,184,0.28)"},
    "tech_blueprint": {"cover_bg": "#0F172A", "cover_fg": "#F1F5F9", "cover_card": "#1E293B", "body_bg": "#F8FAFC", "body_fg": "#0F172A", "body_card": "#FFFFFF", "accent": "#2563EB", "secondary": "#0284C7", "muted": "#475569", "border": "rgba(37,99,235,0.20)"},
    "morandi_sage": {"cover_bg": "#1F332D", "cover_fg": "#F5F7F4", "cover_card": "#2C473F", "body_bg": "#F5F7F4", "body_fg": "#1E2B26", "body_card": "#FFFFFF", "accent": "#0F766E", "secondary": "#B45309", "muted": "#52635D", "border": "rgba(15,118,110,0.22)"},
    "minimal_ink": {"cover_bg": "#18181B", "cover_fg": "#FAFAFA", "cover_card": "#27272A", "body_bg": "#FFFFFF", "body_fg": "#18181B", "body_card": "#F4F4F5", "accent": "#EA580C", "secondary": "#3F3F46", "muted": "#71717A", "border": "rgba(24,24,27,0.14)"},
    "cream_magazine": {"cover_bg": "#292524", "cover_fg": "#FAFAF9", "cover_card": "#44403C", "body_bg": "#FFFDF7", "body_fg": "#292524", "body_card": "#FFFFFF", "accent": "#B45309", "secondary": "#78716C", "muted": "#57534E", "border": "rgba(180,83,9,0.22)"},
    "cobalt_brief": {"cover_bg": "#172554", "cover_fg": "#EFF6FF", "cover_card": "#1E3A8A", "body_bg": "#F8FAFF", "body_fg": "#0F172A", "body_card": "#FFFFFF", "accent": "#1D4ED8", "secondary": "#0369A1", "muted": "#475569", "border": "rgba(29,78,216,0.20)"},
    "crimson_alert": {"cover_bg": "#1C1917", "cover_fg": "#FEF2F2", "cover_card": "#292524", "body_bg": "#FFFFFF", "body_fg": "#1C1917", "body_card": "#FEF2F2", "accent": "#DC2626", "secondary": "#991B1B", "muted": "#57534E", "border": "rgba(220,38,38,0.22)"},
    "forest_journal": {"cover_bg": "#14532D", "cover_fg": "#F0FDF4", "cover_card": "#166534", "body_bg": "#F0FDF4", "body_fg": "#14532D", "body_card": "#FFFFFF", "accent": "#15803D", "secondary": "#0F766E", "muted": "#3F6212", "border": "rgba(21,128,61,0.22)"},
    "violet_studio": {"cover_bg": "#2E1065", "cover_fg": "#F5F3FF", "cover_card": "#4C1D95", "body_bg": "#FAF5FF", "body_fg": "#1E1B4B", "body_card": "#FFFFFF", "accent": "#6D28D9", "secondary": "#4338CA", "muted": "#5B21B6", "border": "rgba(109,40,217,0.20)"},
    "amber_receipt": {"cover_bg": "#451A03", "cover_fg": "#FFFBEB", "cover_card": "#78350F", "body_bg": "#FEFCE8", "body_fg": "#1C1917", "body_card": "#FFFFFF", "accent": "#D97706", "secondary": "#0F766E", "muted": "#78350F", "border": "rgba(217,119,6,0.24)"},
    "vintage_newspaper": {"cover_bg": "#292524", "cover_fg": "#FAF8F5", "cover_card": "#44403C", "body_bg": "#FAF8F5", "body_fg": "#1C1917", "body_card": "#FFFFFF", "accent": "#78350F", "secondary": "#57534E", "muted": "#78716C", "border": "rgba(41,37,36,0.20)"},
    "butter_notebook": {"cover_bg": "#431407", "cover_fg": "#FFF7ED", "cover_card": "#7C2D12", "body_bg": "#FFFBF5", "body_fg": "#292524", "body_card": "#FFFFFF", "accent": "#EA580C", "secondary": "#D97706", "muted": "#78716C", "border": "rgba(234,88,12,0.20)"},
    "mint_checklist": {"cover_bg": "#064E3B", "cover_fg": "#ECFDF5", "cover_card": "#065F46", "body_bg": "#F0FDF9", "body_fg": "#0F172A", "body_card": "#FFFFFF", "accent": "#059669", "secondary": "#0D9488", "muted": "#475569", "border": "rgba(5,150,105,0.22)"},
    "slate_terminal": {"cover_bg": "#020617", "cover_fg": "#F8FAFC", "cover_card": "#0F172A", "body_bg": "#F8FAFC", "body_fg": "#0F172A", "body_card": "#FFFFFF", "accent": "#0284C7", "secondary": "#334155", "muted": "#475569", "border": "rgba(15,23,42,0.18)"},
    "rose_editorial": {"cover_bg": "#4C0519", "cover_fg": "#FFF1F2", "cover_card": "#881337", "body_bg": "#FFF9FA", "body_fg": "#1F2937", "body_card": "#FFFFFF", "accent": "#E11D48", "secondary": "#BE123C", "muted": "#6B7280", "border": "rgba(225,29,72,0.20)"},
    "indigo_roadmap": {"cover_bg": "#1E1B4B", "cover_fg": "#EEF2FF", "cover_card": "#312E81", "body_bg": "#F8FAFF", "body_fg": "#1E1B4B", "body_card": "#FFFFFF", "accent": "#4338CA", "secondary": "#0284C7", "muted": "#4F46E5", "border": "rgba(67,56,202,0.20)"},
    "crt_phosphor": {"cover_bg": "#06110B", "cover_fg": "#ECFDF5", "cover_card": "#0B1F14", "body_bg": "#08140E", "body_fg": "#E2F8EC", "body_card": "#0F2419", "accent": "#15803D", "secondary": "#F59E0B", "muted": "#86EFAC", "border": "rgba(34,197,94,0.28)"},
}

_CARD_THEME_SIGNALS: dict[str, re.Pattern[str]] = {
    "tech_blueprint": re.compile(r"代码|开源|插件|脚本|架构|Git|API|终端|部署|CLI", re.I),
    "minimal_ink": re.compile(r"实测|排查|对比|步骤|检查|干货|极简|效率", re.I),
    "morandi_sage": re.compile(r"方法|流程|笔记|习惯|整理|工作流|阅读|模板", re.I),
    "editorial_warm": re.compile(r"职场|故事|复盘|经验|日常|思考|建议|新手|沟通", re.I),
    "cream_magazine": re.compile(r"杂志|深度|专栏|案例|原则|长期|写作|品味", re.I),
    "cobalt_brief": re.compile(r"AI|报告|数据|行业|政策|简报|评测|指标|模型", re.I),
    "crimson_alert": re.compile(r"避坑|红黑榜|翻车|误区|警惕|别再|坑|雷|错误", re.I),
    "forest_journal": re.compile(r"手账|生活|技巧|收纳|养宠|放松|健康|清爽", re.I),
    "violet_studio": re.compile(r"趋势|创意|设计|提示词|灵感|工具箱|前沿|升级", re.I),
    "amber_receipt": re.compile(r"清单|表格|报销|账单|核对|明细|预算|公式", re.I),
    "vintage_newspaper": re.compile(r"新闻|盘点|周报|时间线|纪实|事件|回顾|热点", re.I),
    "butter_notebook": re.compile(r"便签|贴士|温柔|好物|分享|合集|笔记体|随记", re.I),
    "mint_checklist": re.compile(r"打卡|清单|必看|自查|清单体|SOP|一步步|新手必看", re.I),
    "slate_terminal": re.compile(r"命令|日志|调试|Linux|Docker|Python|报错|修复", re.I),
    "rose_editorial": re.compile(r"爆款|封面|排版|审美|观点|金句|运营|涨粉", re.I),
    "indigo_roadmap": re.compile(r"路线图|规划|体系|进阶|框架|学习路径|阶段|蓝图", re.I),
    # Not \b: CJK characters are word characters, so \bGit\b would miss "用Git提交".
    "crt_phosphor": re.compile(r"(?<![A-Za-z0-9])(?:CLI|Shell|SSH|Vim|Git)(?![A-Za-z0-9])|终端|内核|反编译|逆向|命令行|极客|复古", re.I),
}
# Never picked by default rotation. Use an explicit theme name or include_opt_in=True.
OPT_IN_CARD_THEMES = frozenset({"crt_phosphor"})


def select_card_theme(
    title: str = "",
    body: str = "",
    *,
    pillar: str = "",
    recent_themes: list[str] | None = None,
    include_opt_in: bool = False,
) -> str:
    """Adaptively choose across the standard CARD_THEMES (plus opt-in skins on request) using content signals, mild pillar hint, and LRU anti-repetition."""
    themes = [name for name in CARD_THEMES if include_opt_in is True or name not in OPT_IN_CARD_THEMES]
    combined = f"{title}\n{body[:1200]}"
    recent = [str(t).strip() for t in (recent_themes or []) if str(t).strip() in CARD_THEMES]
    recency = {t: idx for idx, t in enumerate(recent)}
    seed = int(hashlib.sha256(f"{title}|{pillar}".encode("utf-8")).hexdigest()[:8], 16)
    pillar_hint = {
        "opensource_automation": "tech_blueprint",
        "manufacturing_ai": "minimal_ink",
        "enterprise_admin_ai": "morandi_sage",
        "douyin_pet": "editorial_warm",
    }.get(pillar, "")
    scored = []
    for pos, name in enumerate(themes):
        pat = _CARD_THEME_SIGNALS.get(name)
        hits = len(pat.findall(combined)) if pat else 0
        signal = (1.0 - (0.55 ** hits) if hits else 0.0) + (0.15 if name == pillar_hint else 0.0)
        tie = ((seed + pos * 11) % 100) / 10000.0
        used_rank = recency.get(name, -1)
        scored.append((0 if used_rank < 0 else 1, used_rank, -(signal + tie), name))
    scored.sort()
    return scored[0][3]


_CARD_CSS = """
*{box-sizing:border-box}
body{margin:0;padding:56px 64px;width:1080px;height:1440px;overflow:hidden;background:var(--bg);color:var(--fg);
background-image:linear-gradient(rgba(148,163,184,.11) 1px,transparent 1px),linear-gradient(90deg,rgba(148,163,184,.11) 1px,transparent 1px);
background-size:48px 48px;font-family:'Noto Sans CJK SC','WenQuanYi Zen Hei','PingFang SC','Microsoft YaHei',sans-serif;
display:flex;flex-direction:column;justify-content:space-between}
.top{flex:1;display:flex;flex-direction:column}.meta{display:flex;justify-content:space-between;align-items:center;margin-bottom:36px}
.pill{background:var(--acc);color:#fff;padding:12px 28px;border-radius:999px;font-size:28px;font-weight:700;letter-spacing:1px}
.pill-stamp{background:transparent;color:var(--acc);border:3px solid var(--acc);border-radius:8px;padding:8px 22px;transform:rotate(-1.5deg);box-shadow:inset 0 0 0 1px var(--acc)}
.num{font-size:28px;color:var(--acc);font-weight:800}.hl{margin:0 0 34px 0;font-weight:800;line-height:1.28}
.hl-highlighter{background-image:linear-gradient(transparent 66%,color-mix(in srgb,var(--acc) 26%,transparent) 66%,color-mix(in srgb,var(--acc) 26%,transparent) 94%,transparent 94%);box-decoration-break:clone;-webkit-box-decoration-break:clone;padding:0 6px}
.card-tape{position:relative}.card-tape::before{content:"";position:absolute;top:-12px;right:42px;width:118px;height:26px;background:color-mix(in srgb,var(--acc) 20%,rgba(255,255,255,.55));border:1px solid var(--bdr);transform:rotate(2.2deg);border-radius:3px;pointer-events:none}
body.crt-mode{background-image:repeating-linear-gradient(0deg,rgba(34,197,94,.06) 0px,rgba(34,197,94,.06) 1px,transparent 1px,transparent 4px);background-size:100% 4px}
body.crt-mode .meta{border-bottom:2px solid var(--bdr);padding-bottom:18px}
body.crt-mode .pill{border-radius:6px;background:transparent;color:var(--acc);border:2px solid var(--acc);font-family:monospace,'Noto Sans CJK SC',sans-serif}
.body{flex:1;display:flex;flex-direction:column;justify-content:space-evenly}.sub{font-size:32px;line-height:1.48;opacity:.86;margin-bottom:26px}
.box{background:var(--card);border-left:9px solid var(--acc);border-radius:18px;border:1px solid var(--bdr);border-left-width:9px;border-left-color:var(--acc);box-shadow:0 8px 24px rgba(15,23,42,.06)}
.cov{background:var(--ccard);border-left:10px solid var(--acc);border-radius:20px;padding:24px 30px;margin-bottom:20px;box-shadow:0 12px 28px rgba(0,0,0,.22)}
.ck{font-size:21px;font-weight:700;color:var(--acc);margin-bottom:6px;letter-spacing:1px}.ct{font-size:33px;line-height:1.42;font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:12px;margin-top:16px}
.chip{background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.22);padding:9px 20px;border-radius:12px;font-size:25px}
.cmp{display:flex;flex-direction:column;gap:28px;margin-top:12px}.cmp-bad{background:#FEF2F2;border:2px solid #FECACA;border-radius:22px;padding:34px 36px;color:#7F1D1D}
.cmp-ok{background:#ECFDF5;border:2px solid #A7F3D0;border-radius:22px;padding:34px 36px;color:#064E3B}
.cmp ul{list-style:none;padding:0;margin:0;font-size:30px;line-height:1.5}.cmp li{margin:14px 0}
.step{display:flex;gap:22px;align-items:flex-start;background:var(--card);border:1px solid var(--bdr);border-radius:20px;box-shadow:0 8px 22px rgba(15,23,42,.05)}
.badge{min-width:64px;height:64px;border-radius:16px;background:var(--acc);color:#fff;display:flex;align-items:center;justify-content:center;font-size:30px;font-weight:800}
.diag-wrap{background:#fff;border:2px solid var(--bdr);border-radius:22px;padding:22px;text-align:center;box-shadow:0 10px 28px rgba(15,23,42,.07)}
.diag-wrap img{width:100%;max-height:420px;object-fit:contain;border-radius:12px}
.note{background:var(--card);border-left:8px solid var(--sec);border-radius:14px;padding:22px 28px;font-size:30px;line-height:1.45}
.tip{background:#FFF7ED;border:2px dashed var(--acc);border-radius:16px;padding:22px 28px;margin-top:10px;font-size:29px;color:#9A3412;font-weight:600}
.foot{display:flex;justify-content:space-between;align-items:center;border-top:2px solid var(--bdr);padding-top:26px;margin-top:24px;font-size:25px;opacity:.82}
"""


def _format_inline(text: str) -> str:
    esc = html.escape(str(text or "").strip())
    esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
    return re.sub(r"`([^`]+?)`", r'<code style="background:rgba(148,163,184,.22);padding:2px 8px;border-radius:6px;font-family:monospace;">\1</code>', esc)


def _body_html(card: dict[str, Any], diagram_data_uri: str = "") -> str:
    kind = str(card.get("kind") or "content").casefold()
    bullets = [str(b)[:68] for b in (card.get("bullets") or []) if str(b).strip()]
    sub = str(card.get("subtitle") or "").strip()

    if kind == "cover":
        hls = [str(x)[:64] for x in (card.get("highlights") or bullets[:3] or ["真实证据整理", "多端适配模板", "可执行检查清单"])]
        chips = [str(c) for c in (card.get("chips") or []) if str(c).strip()][:4]
        items = "".join(f'<div class="cov"><div class="ck">核心看点 0{i}</div><div class="ct">{_format_inline(it)}</div></div>' for i, it in enumerate(hls[:3], 1))
        ch_html = f'<div class="chips">{"".join(f"<span class=chip>{html.escape(c)}</span>" for c in chips)}</div>' if chips else ""
        return (f'<div class="sub">{_format_inline(sub)}</div>' if sub else "") + items + ch_html

    if kind == "comparison" and len(bullets) >= 2:
        mid = (len(bullets) + 1) // 2
        left = "".join(f"<li>• {_format_inline(x)}</li>" for x in bullets[:mid])
        right = "".join(f"<li>✓ {_format_inline(x)}</li>" for x in bullets[mid:])
        return (
            f'<div class="cmp"><div class="cmp-bad"><div style="font-size:30px;font-weight:800;margin-bottom:16px;color:#DC2626;">✗ {html.escape(str(card.get("left_title") or "常见踩坑做法"))}</div><ul>{left}</ul></div>'
            f'<div class="cmp-ok"><div style="font-size:30px;font-weight:800;margin-bottom:16px;color:#059669;">✓ {html.escape(str(card.get("right_title") or "实测优化方案"))}</div><ul>{right}</ul></div></div>'
        )

    if kind == "diagram" and diagram_data_uri:
        notes = "".join(f'<div class="note">{_format_inline(b)}</div>' for b in bullets[:2])
        return f'<div style="display:flex;flex-direction:column;gap:24px;"><div class="diag-wrap"><img src="{diagram_data_uri}"/></div>{notes}</div>'

    if kind == "steps":
        items = bullets[:4]
        dense = len(items) >= 4
        pad, gap, fsz = ("20px 26px", "16px", "29px") if dense else ("28px 32px", "22px", "34px")
        rows = "".join(f'<div class="step" style="padding:{pad};margin-bottom:{gap};"><div class="badge">0{i}</div><div style="font-size:{fsz};line-height:1.46;font-weight:600;">{_format_inline(it)}</div></div>' for i, it in enumerate(items, 1))
        return f'<div style="margin-top:6px;">{rows}</div>'

    cnt = max(1, len(bullets))
    fsz, pad = ("36px", "30px 32px") if cnt <= 3 else (("31px", "22px 28px") if cnt == 4 else ("28px", "22px 28px"))
    blocks = "".join(f'<div class="box" style="padding:{pad};margin-bottom:20px;font-size:{fsz};line-height:1.5;font-weight:500;">{_format_inline(it)}</div>' for it in bullets)
    return blocks + (f'<div class="tip">💬 {_format_inline(sub)}</div>' if sub else "")


def ribbon_layout(kind):
    return (124 if kind == "diagram" else 184,
            {"steps": 66, "diagram": 74, "comparison": 82, "checklist": 90}.get(kind, 70))


CARD_TITLE_ACCENTS: tuple[str, ...] = ("none", "highlighter", "stamp", "tape")


def select_title_accent(theme_name: str = "editorial_warm", kind: str = "cover") -> str:
    """Choose a subtle OCR-safe CSS accent matching the editorial skin without touching glyph readability."""
    if str(kind or "").casefold() != "cover":
        return "none"
    mapping = {
        "butter_notebook": "highlighter",
        "mint_checklist": "highlighter",
        "cream_magazine": "highlighter",
        "amber_receipt": "stamp",
        "vintage_newspaper": "stamp",
        "crimson_alert": "stamp",
        "forest_journal": "tape",
        "morandi_sage": "tape",
        "editorial_warm": "tape",
    }
    return mapping.get(str(theme_name or "").strip(), "none")


def _card_html(
    card: dict[str, Any],
    total_cards: int,
    *,
    theme_name: str = "editorial_warm",
    diagram_data_uri: str = "",
    art_data_uri: str = "",
    title_accent: str = "none",
) -> str:
    pal = CARD_THEMES.get(theme_name, CARD_THEMES["editorial_warm"])
    idx, kind = int(card.get("index") or 1), str(card.get("kind") or "content").casefold()
    is_cov = kind == "cover"
    bg, fg = (pal["cover_bg"], pal["cover_fg"]) if is_cov else (pal["body_bg"], pal["body_fg"])
    acc = pal["accent"] if is_cov else (pal["secondary"] if kind == "checklist" else pal["accent"])
    accent = str(title_accent or "none").strip().casefold()
    if accent not in CARD_TITLE_ACCENTS:
        accent = "none"
    hl = html.escape(str(card.get("headline") or ""))
    hsz = "70px" if (is_cov and len(hl) <= 14) else ("60px" if is_cov else "52px")
    hl_inner = f'<span class="hl-highlighter">{hl}</span>' if accent == "highlighter" else hl
    pill_cls = "pill pill-stamp" if accent == "stamp" else "pill"
    body_cls = "body card-tape" if accent == "tape" else "body"
    ribbon = ""
    if art_data_uri:
        # Crop the lower photo zone. The poster headline occupies the top half.
        height, pos = ribbon_layout(kind)
        ribbon = (f'<div style="height:{height}px;border-radius:20px;margin-bottom:22px;background-image:url({art_data_uri});'
                  f'background-size:cover;background-position:50% {pos}%"></div>')
    css_vars = f":root{{--bg:{bg};--fg:{fg};--card:{pal['body_card']};--ccard:{pal['cover_card']};--acc:{acc};--sec:{pal['secondary']};--bdr:{pal['border']};}}"
    body_tag = '<body class="crt-mode">' if theme_name == "crt_phosphor" else "<body>"
    return (
        f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/><style>{css_vars}{_CARD_CSS}</style></head>{body_tag}'
        f'<div class="top"><div class="meta"><span class="{pill_cls}">{html.escape(str(card.get("kicker") or f"Card {idx}"))}</span>'
        f'<span class="num">{idx:02d} / {total_cards:02d}</span></div><h1 class="hl" style="font-size:{hsz};">{hl_inner}</h1>'
        f'{ribbon}<div class="{body_cls}">{_body_html(card, diagram_data_uri)}</div></div>'
        f'<div class="foot"><span>{html.escape(str(card.get("footer") or "AI 辅助排版制图 · 人工核验"))}</span><span>GB 45438-2025 · AI 辅助排版</span></div>'
        "</body></html>"
    )


def _render_cards_pillow(cards: list[dict[str, Any]], out_paths: list[Path], metadata: dict[str, str]) -> bool:
    try:
        from io import BytesIO
        from PIL import Image, ImageDraw
    except ImportError:
        return False
    fk, ft, fb, ff = load_cjk_font(30), load_cjk_font(52), load_cjk_font(34), load_cjk_font(24)
    total = len(cards)
    for card, out_path in zip(cards, out_paths):
        cov = card.get("kind") == "cover"
        bg, fg, acc = ((27, 36, 48), (248, 250, 252), (217, 93, 57)) if cov else ((250, 247, 242), (30, 41, 59), (15, 118, 110))
        img = Image.new("RGB", (_CARD_WIDTH, _CARD_HEIGHT), color=bg)
        d = ImageDraw.Draw(img)
        idx = int(card.get("index") or 1)
        d.rectangle([68, 68, 430, 128], fill=acc)
        d.text((88, 82), str(card.get("kicker") or f"Card {idx}"), fill=(255, 255, 255), font=fk)
        d.text((900, 82), f"{idx:02d}/{total:02d}", fill=acc, font=fk)
        y = 184
        for line in textwrap.wrap(str(card.get("headline") or ""), width=16):
            d.text((68, y), line, fill=fg, font=ft)
            y += 70
        y += 32
        for bullet in list(card.get("highlights") or card.get("bullets") or [])[:4]:
            wrapped = textwrap.wrap(str(bullet), width=23)
            bh = max(108, len(wrapped) * 48 + 40)
            d.rectangle([68, y, 1012, y + bh], fill=(38, 51, 68) if cov else (255, 255, 255))
            d.rectangle([68, y, 80, y + bh], fill=acc)
            ty = y + 20
            for wl in wrapped:
                d.text((104, ty), wl, fill=fg, font=fb)
                ty += 48
            y += bh + 26
        d.line([(68, 1330), (1012, 1330)], fill=(148, 163, 184), width=2)
        d.text((68, 1356), f"{card.get('footer') or ''} | GB 45438-2025", fill=fg, font=ff)
        buf = BytesIO()
        img.save(buf, format="PNG")
        atomic_write_bytes(out_path, inject_png_text_metadata(buf.getvalue(), metadata))
    return True


def render_xhs_carousel(
    config: StudioConfig,
    bundle: dict[str, Any],
    *,
    prefer_playwright: bool = True,
    cover_path: Path | str | None = None,
    offline_only: bool = False,
    theme_name: str = "editorial_warm",
) -> dict[str, Any]:
    """Render 1080x1440 Xiaohongshu PNG cards in one pooled Playwright batch + paste card."""
    if type(offline_only) is not bool:
        raise TypeError("offline_only must be a boolean")
    config.ensure_workspace()
    bundle_dir = assert_in_workspace(str(bundle.get("bundle_dir") or config.drafts_dir), config)
    spec = bundle_dir / "xiaohongshu_spec.json"
    if spec.is_symlink():
        raise PolicyViolationError("unsafe_carousel_spec")
    xhs_spec = bundle.get("xiaohongshu")
    if not xhs_spec and spec.is_file():
        xhs_spec = json.loads(spec.read_text(encoding="utf-8"))
    if not isinstance(xhs_spec, dict):
        raise ValueError("xiaohongshu_spec missing from bundle")
    if offline_only and "skeleton" in xhs_spec:
        raise PolicyViolationError("unapproved_carousel")

    pack_dir = assert_in_workspace(config.xhs_handoff_dir / f"{bundle.get('date', '2026-01-01')}-{bundle.get('slug', 'topic')}", config)
    diag_png = assert_in_workspace(bundle.get("diagram_png") or (bundle_dir / "diagram.png"), config)
    art_uri = ""
    if not offline_only:
        from .playbooks import get_playbook
        from PIL import Image
        book = get_playbook("xiaohongshu")
        if bundle.get("offline_only") is not False or bundle.get("gate_passed") is not True:
            raise PolicyViolationError("unapproved_carousel")
        assets = bundle["assets"]["xiaohongshu"]
        cover = assert_in_workspace(cover_path or bundle_dir / "xiaohongshu/cover.png", config)
        approval = assets["cover"]
        if "skeleton" in xhs_spec:
            flow_changed = any(hashlib.sha256((bundle_dir / "xiaohongshu" / row["file"]).read_bytes()).hexdigest()
                               != row["sha256"] for row in assets["illustrations"])
        else:
            flow_changed = (diag_png != bundle_dir / "xiaohongshu/diagram.png"
                            or hashlib.sha256(diag_png.read_bytes()).hexdigest() != assets["illustrations"][0]["sha256"])
        if (cover != bundle_dir / "xiaohongshu/cover.png" or flow_changed
                or approval.get("passed") is not True or not 8.5 <= float(approval.get("score", 0)) <= 10
                or cover.with_suffix(".review.json").is_symlink() or not cover.with_suffix(".review.json").is_file()
                or hashlib.sha256(cover.read_bytes()).hexdigest() != approval.get("sha256")
                or hashlib.sha256(spec.read_bytes()).hexdigest() != assets["body_sha256"]
                or json.loads(spec.read_bytes()) != xhs_spec
                or not book["min_images"] <= len(xhs_spec["cards"]) <= book["max_images"]):
            raise PolicyViolationError("unverified_carousel")
        art_uri = "data:image/png;base64," + base64.b64encode(cover.read_bytes()).decode("ascii")
        with Image.open(cover) as image:
            if image.size != (book["width"], book["height"]) or image.format != "PNG":
                raise PolicyViolationError("invalid_carousel_cover")

    diag_uri = ("data:image/png;base64," + base64.b64encode(diag_png.read_bytes()).decode("ascii")) if diag_png.is_file() else ""
    cards = list(xhs_spec.get("cards") or [])
    out_paths = [pack_dir / ("01_封面.png" if i == 1 else f"{i:02d}_内容卡.png") for i in range(1, len(cards) + 1)]
    meta = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Generator": "ai-self-media-studio-v4", "Platform": "xiaohongshu-manual-handoff"}

    with dir_lock(pack_dir):
        pack_dir.mkdir(parents=True, exist_ok=True)
        backend, degraded_reason, rendered = "playwright", "", False
        offset = 0 if offline_only else 1
        if prefer_playwright and "skeleton" in xhs_spec:
            from . import xhs_pages
            try:
                photos = {row["file"]: (bundle_dir / "xiaohongshu" / row["file"]).read_bytes()
                          for row in assets["illustrations"]}
                for raw, op in zip(xhs_pages.render(xhs_spec, theme_name, photos), out_paths[1:], strict=True):
                    atomic_write_bytes(op, inject_png_text_metadata(raw, meta))
                rendered = True
            except Exception as exc:
                degraded_reason = f"playwright_err:{type(exc).__name__}"
                _LOG.warning("XHS rendering failed (%s)", str(exc)[:80] if isinstance(exc, ValueError) else degraded_reason)
        elif prefer_playwright:
            try:
                html_specs = [
                    (_card_html(
                        c, len(cards), theme_name=theme_name, diagram_data_uri=diag_uri, art_data_uri=art_uri,
                        title_accent=select_title_accent(theme_name, str(c.get("kind") or "")),
                    ), _CARD_WIDTH, _CARD_HEIGHT, 1)
                    for c in cards[offset:]
                ]
                for png_raw, op in zip(render_html_batch(html_specs), out_paths[offset:], strict=True):
                    atomic_write_bytes(op, inject_png_text_metadata(png_raw, meta))
                rendered = True
            except Exception as exc:
                degraded_reason = f"playwright_err:{type(exc).__name__}"
                _LOG.warning("XHS rendering failed (%s)", degraded_reason)
        if not offline_only:
            if not rendered:
                raise PolicyViolationError("carousel_render_unavailable")
            # Preserve the exact reviewed bytes when assigning the handoff filename.
            atomic_write_bytes(out_paths[0], cover.read_bytes())
            atomic_write_bytes(out_paths[0].with_suffix(".review.json"), cover.with_suffix(".review.json").read_bytes())
            if len({hashlib.sha256(p.read_bytes()).digest() for p in out_paths}) != len(out_paths):
                raise PolicyViolationError("duplicate_carousel_cards")
            for image_path in out_paths:
                with Image.open(image_path) as image:
                    if image.size != (_CARD_WIDTH, _CARD_HEIGHT) or image.format != "PNG":
                        raise PolicyViolationError("invalid_carousel_card")
        if not rendered:
            backend = "pillow"
            rendered = _render_cards_pillow(cards, out_paths, meta)
        if not rendered:
            backend = "stdlib_png_fallback"
            for idx, op in enumerate(out_paths):
                atomic_write_bytes(op, encode_solid_png(_CARD_WIDTH, _CARD_HEIGHT, (27, 36, 48) if idx == 0 else (250, 247, 242), meta))

        titles = list(xhs_spec.get("titles") or [])
        paste_md = "\n".join([
            f"# 小红书 1 分钟手工发布粘贴卡｜{bundle.get('topic', bundle.get('slug', 'topic'))}",
            "",
            "> **发布红线：** 小红书严禁自动发布！请打开手机小红书 App 依次选图、粘贴标题正文并手动勾选 **「AI 辅助创作」** 声明后发布。",
            "",
            "## 一、备选标题（词边界完整，严格 <= 20 字）",
            *[f"{i}. `{t}` （{len(t)} 字）" for i, t in enumerate(titles[:3], 1)],
            "",
            "## 二、可直接复制的正文",
            "```text",
            str(xhs_spec.get("body") or "").strip(),
            "```",
            "",
            "## 三、话题标签",
            " ".join(list(xhs_spec.get("tags") or [])),
            "",
            "## 四、图片上传顺序（3:4 竖版 `1080x1440`）",
            *[f"- [ ] `{p.name}` (`{_CARD_WIDTH}x{_CARD_HEIGHT}`)" for p in out_paths],
            "",
            f"- 视觉主题：`{theme_name}` · 渲染引擎：`{backend}`",
            "- 仅供离线测试，不得交付。" if offline_only else "- 发布前请复核图片、引用及 AI 辅助标识。",
        ]).rstrip() + "\n"
        paste_path = pack_dir / "发布粘贴卡.md"
        atomic_write_text(paste_path, paste_md)

    return {"pack_dir": str(pack_dir), "paste_card_path": str(paste_path), "cards": [str(p) for p in out_paths], "card_count": len(out_paths), "dimensions": f"{_CARD_WIDTH}x{_CARD_HEIGHT}", "renderer": backend, "degraded_reason": degraded_reason, "theme": theme_name, "titles": titles[:3]}


def render_diagram_svg(title: str, steps: list[str], output_path: Path | str) -> str:
    from .diagrams import render_excalidraw_diagram

    return str(render_excalidraw_diagram(steps, title, output_path, prefer_playwright=False)["svg_path"])
