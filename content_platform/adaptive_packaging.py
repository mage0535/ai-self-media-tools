"""Adaptive HTML/CSS 3:4 carousels, whiteboard infographics, PREP longform, and claim_ledger derivation.

Experimental and not connected to production. Studio must not import this module; its film looks
come from ``studio/recipes.py`` and its handoff metadata from ``studio/cinema_review.paste_card``.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
import re
import shlex
import unicodedata
from typing import Any

from .claim_ledger import has_valid_evidence, validate_claims
from .video_recipe import (
    build_four_plus_one_metadata,
    build_visual_recipe,
    plan_micro_sfx,
    tag_material_processes,
    validate_commercial_font,
    validate_safe_zone,
)

CAROUSEL_SKINS: dict[str, dict[str, str]] = {
    "magazine_whitespace": {"label": "杂志留白", "bg": "#FAFAF9", "ink": "#1C1917", "accent": "#B45309", "font": "Noto Serif CJK SC"},
    "color_block_impact":  {"label": "色块冲击", "bg": "#0F172A", "ink": "#F8FAFC", "accent": "#38BDF8", "font": "Smiley Sans"},
    "retro_collage":       {"label": "复古拼贴", "bg": "#FEF3C7", "ink": "#292524", "accent": "#DC2626", "font": "Alibaba PuHuiTi 3.0"},
    "clean_handwritten":   {"label": "清爽手写", "bg": "#F0FDF4", "ink": "#14532D", "accent": "#16A34A", "font": "Noto Sans CJK SC"},
}


def _line_count(text: str, size: int, width: float) -> int:
    """Upper-bound line count for browser wrapping, using wide glyph widths and one spare glyph per line."""
    limit = max(size, width - size)
    lines, used = 1, 0.0
    for token in re.findall(r"[!-~]+|.", str(text), re.S):
        if token == "\n":
            token = " "
        # Latin capitals and m/w can be nearly as wide as a CJK glyph.
        size_of = lambda ch: size * (1.0 if unicodedata.east_asian_width(ch) in "WFA" or ch in "mwMW@%" else 0.8 if ch.isupper() else 0.65)
        extent = sum(map(size_of, token))
        if used and used + extent > limit:
            lines, used = lines + 1, 0.0
        if extent > limit:  # overflow-wrap:anywhere splits long words and URLs
            lines += int(extent // limit)
            extent %= limit
        used += extent
    return lines


def _content_height(h1: str, body: list[str], is_list: bool, width: float) -> float:
    """Upper-bound rendered height of badge + h1 + body. Keep in step with the CSS below."""
    badge = 28 * 1.5 + 16 + 24
    heading = _line_count(h1, 64, width) * 64 * 1.25 + 28
    inner = width - (40 if is_list else 0)
    return badge + heading + 72 + sum(_line_count(t, 36, inner) for t in body) * 36 * 1.55


def render_xhs_carousel(
    *,
    cover_title: str,
    pain_points: list[str],
    slides: list[dict[str, str]],
    cta_text: str,
    skin: str = "magazine_whitespace",
    width: int = 1080,
    height: int = 1440,
) -> dict[str, Any]:
    """Generate 4-6 page 3:4 HTML/CSS Xiaohongshu carousel cards (<=3 colors, free commercial font).

    Copy is never truncated. ``safe_zone`` is checked against an upper-bound text height for
    each page, so copy that would spill into platform UI fails. It is an estimate, not a pixel measurement.
    """
    if skin not in CAROUSEL_SKINS:
        raise ValueError(f"unknown_carousel_skin:{skin}")
    if width <= 0 or height <= 0:
        raise ValueError("invalid_canvas_dimensions")
    theme = CAROUSEL_SKINS[skin]
    if not validate_commercial_font(theme["font"])["passed"]:
        raise ValueError(f"non_commercial_font:{theme['font']}")

    # Proportional padding so safe-zone box stays truthful at any 3:4 resolution
    pad_t, pad_r, pad_b, pad_l = round(height * 0.14), round(width * 0.16), round(height * 0.35), round(width * 0.08)
    font_esc = html.escape(theme["font"], quote=True)
    css = (
        f"body{{margin:0;width:{width}px;height:{height}px;background:{theme['bg']};color:{theme['ink']};"
        f"font-family:'{font_esc}','Noto Sans CJK SC',sans-serif;box-sizing:border-box;"
        f"padding:{pad_t}px {pad_r}px {pad_b}px {pad_l}px;display:flex;flex-direction:column;justify-content:center;}}"
        f".badge{{display:inline-block;padding:8px 18px;border-radius:999px;background:{theme['accent']};"
        f"color:{theme['bg']};font-size:28px;font-weight:700;width:fit-content;margin-bottom:24px;}}"
        f"h1{{font-size:64px;line-height:1.25;margin:0 0 28px 0;}}h1,p,li{{overflow-wrap:anywhere;}}p,li{{font-size:36px;line-height:1.55;}}ul{{padding-left:40px;}}p,ul{{margin:36px 0;}}"
    )
    point_slides = list(slides[:3]) or [{"title": "核心要点", "body": cta_text or cover_title}]
    specs = [
        ("cover", f"01 · {theme['label']}", cover_title or "核心拆解", ["滑动查看完整拆解清单"]),
        ("pain_toc", "02 · 核心痛点与目录", "先看这几个最容易踩的坑", [str(p) for p in pain_points[:4]] or ["先核对出处再引用"]),
        *[("point", f"0{i} · 要点拆解", str(s.get("title") or f"要点 {i - 2}"), [str(s.get("body") or "")]) for i, s in enumerate(point_slides, 3)],
        ("cta", f"0{len(point_slides) + 3} · 总结与行动", "带走这份核对顺序", [cta_text or "收藏备用"]),
    ]
    inner_w, inner_h = width - pad_l - pad_r, height - pad_t - pad_b
    pages, boxes = [], []
    for idx, (role, badge, h1, body) in enumerate(specs, 1):
        is_list = role == "pain_toc"
        body_html = "<ul>" + "".join(f"<li>{html.escape(t)}</li>" for t in body) + "</ul>" if is_list else f"<p>{html.escape(body[0])}</p>"
        pages.append({
            "page": idx, "role": role, "text": "\n".join([h1, *body]),
            "html": f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'/><style>{css}</style></head>"
                    f"<body><div class='badge'>{html.escape(badge)}</div><h1>{html.escape(h1)}</h1>{body_html}</body></html>",
        })
        # The column is vertically centred, so overflow spills equally past the top and bottom.
        used = _content_height(h1, body, is_list, inner_w)
        boxes.append({"name": f"page_{idx}", "x": pad_l / width, "y": (pad_t + (inner_h - used) / 2) / height, "w": inner_w / width, "h": used / height})
    palette = [theme["bg"], theme["ink"], theme["accent"]]
    return {
        "exemplar_id": "xhs_carousel_3x4",
        "skin": skin,
        "canvas": {"width": width, "height": height, "aspect": "3:4"},
        "palette": palette,
        "color_count": len(set(palette)),
        "font": theme["font"],
        "safe_zone": validate_safe_zone("xiaohongshu", boxes),
        "page_count": len(pages),
        "pages": pages,
        "text_separated_from_base_media": True,
    }


def render_whiteboard_infographic(
    *,
    title: str,
    diagram_type: str,
    nodes: list[dict[str, str]],
    font: str = "Noto Sans CJK SC",
) -> dict[str, Any]:
    """Generate distinct restrained hand-drawn whiteboard SVG layouts (flow / matrix / cycle / before_after)."""
    if diagram_type not in {"flow", "matrix", "cycle", "before_after"}:
        raise ValueError(f"unsupported_diagram_type:{diagram_type}")
    if not validate_commercial_font(font)["passed"]:
        raise ValueError(f"non_commercial_font:{font}")
    palette = ["#FFFDF7", "#1F2937", "#DC2626"]
    items = list(nodes[:6]) or [{"label": "01 核心判断", "detail": title}]
    parts: list[str] = []
    for i, node in enumerate(items):
        lbl, det = html.escape(str(node.get("label") or f"Step {i + 1}")), html.escape(str(node.get("detail") or ""))
        if diagram_type in {"matrix", "before_after"}:
            col, row = i % 2, i // 2
            x, y, w, h = 80 + col * 480, 150 + row * 220, 440, 180
            stroke = "#DC2626" if (diagram_type == "before_after" and col == 0) else "#1F2937"
            parts.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='14' fill='none' stroke='{stroke}' stroke-width='3'/>"
                         f"<text x='{x + 24}' y='{y + 52}' font-size='26' font-weight='700' fill='{stroke}'>{lbl}</text>"
                         f"<line x1='{x + 24}' y1='{y + 62}' x2='{x + 220}' y2='{y + 62}' stroke='#DC2626' stroke-width='4'/>"
                         f"<text x='{x + 24}' y='{y + 110}' font-size='22' fill='#1F2937'>{det}</text>")
        else:
            y = 140 + i * 124
            parts.append(f"<rect x='80' y='{y}' width='920' height='88' rx='12' fill='none' stroke='#1F2937' stroke-width='3'/>"
                         f"<text x='110' y='{y + 38}' font-size='28' font-weight='700' fill='#1F2937'>{lbl}</text>"
                         f"<line x1='110' y1='{y + 46}' x2='360' y2='{y + 46}' stroke='#DC2626' stroke-width='4'/>"
                         f"<text x='110' y='{y + 74}' font-size='22' fill='#1F2937'>{det}</text>")
            if i + 1 < len(items):
                parts.append(f"<line x1='540' y1='{y + 88}' x2='540' y2='{y + 124}' stroke='#DC2626' stroke-width='3'/>")
    if diagram_type == "cycle" and len(items) >= 2:
        last_y = 140 + (len(items) - 1) * 124 + 44
        parts.append(f"<path d='M 1000 {last_y} C 1055 {last_y}, 1055 184, 1000 184' fill='none' stroke='#DC2626' stroke-width='3' stroke-dasharray='8 6'/>")
    font_esc = html.escape(font, quote=True)
    svg = (
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1080 960' style=\"background:{palette[0]};font-family:'{font_esc}',sans-serif\">"
        f"<text x='80' y='88' font-size='42' font-weight='800' fill='#1F2937'>{html.escape(title)}</text>{''.join(parts)}</svg>"
    )
    return {"exemplar_id": "whiteboard_infographic_card", "diagram_type": diagram_type, "palette": palette, "color_count": 3, "font": font, "node_count": len(items), "svg": svg, "text_separated_from_base_media": True}


def build_wechat_prep_article(*, title: str, hook_story: str, point: str, reasons: list[str], examples: list[str], summary_point: str, private_cta: str) -> dict[str, Any]:
    """Generate a WeChat PREP longform Markdown article with breathing H2/H3 typography and quote callouts."""
    reasons_md = "\n".join(f"- **{i}.** {r}" for i, r in enumerate(reasons, 1))
    examples_md = "\n\n".join(f"> {ex}" for ex in examples)
    markdown = (
        f"# {title}\n\n{hook_story}\n\n## 一、核心判断（Point）\n\n{point}\n\n"
        f"## 二、为什么会这样（Reason）\n\n{reasons_md}\n\n## 三、真实拆解与对照（Example）\n\n{examples_md}\n\n"
        f"## 四、带走这份核对顺序（Point）\n\n{summary_point}\n\n> **互动与清单**：{private_cta}\n"
    )
    return {"exemplar_id": "wechat_prep_longform", "title": title, "markdown": markdown, "section_count": 4}


def derive_cross_format_bundle(
    *,
    title: str,
    script_body: str,
    claim_ledger: list[dict[str, Any]],
    prompt: str = "",
    video_platform: str = "douyin",
    carousel_skin: str = "magazine_whitespace",
    recent_templates: list[str] | None = None,
    performance_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Derive short-video recipe + XHS 3:4 carousel + WeChat PREP article from one verified claim_ledger."""
    claim_audit = validate_claims(f"{title}\n{script_body}", claim_ledger)
    if not claim_audit["passed"]:
        raise ValueError("claim_ledger_failed:" + ",".join(claim_audit["failures"]))
    claimed = [r for r in claim_ledger if isinstance(r, dict) and r.get("verified") is True and str(r.get("claim") or "").strip()]
    # The text audit only sees numeric and first-person claims. Every published row needs its own source.
    if not all(map(has_valid_evidence, claimed)):
        raise ValueError("claim_ledger_failed:verified_claim_without_source")
    verified = [str(r["claim"]).strip() for r in claimed]
    opening = next((line.strip() for line in script_body.splitlines() if line.strip()), title)
    video_recipe = build_visual_recipe({"platforms": [video_platform], "adaptive_routing": True}, script_body=script_body, title=title, prompt=prompt, platform=video_platform, recent_templates=recent_templates, performance_weights=performance_weights)
    carousel = render_xhs_carousel(
        cover_title=title,
        pain_points=verified[:3] or ["核对出处再使用", "分清事实与示例"],
        slides=[{"title": f"实证 {i + 1}", "body": c} for i, c in enumerate(verified[:3])] or [{"title": "核心动作", "body": opening}],
        cta_text="先把这份核对顺序收藏下来，评论区留言你最常卡住的步骤。",
        skin=carousel_skin,
    )
    carousel_audit = validate_claims("\n".join(page["text"] for page in carousel["pages"]), claim_ledger)
    if not carousel_audit["passed"]:
        raise ValueError("derived_carousel_claim_mismatch:" + ",".join(carousel_audit["failures"]))
    if not carousel["safe_zone"]["passed"]:
        raise ValueError("derived_carousel_safe_zone:" + ",".join(sorted({c["overlay"] for c in carousel["safe_zone"]["collisions"]})))
    article = build_wechat_prep_article(
        title=title,
        hook_story=opening,
        point=verified[0] if verified else title,
        reasons=verified[:3] or ["保持事实与表达口径一致"],
        examples=verified[1:3] or [opening],
        summary_point="所有形态共享同一份已核实事实账本，确保短视频、图文与长文零口径冲突。",
        private_cta="评论区回复你遇到的具体场景，下一期按高频问题拆解。",
    )
    article_audit = validate_claims(article["markdown"], claim_ledger)
    if not article_audit["passed"]:
        raise ValueError("derived_article_claim_mismatch:" + ",".join(article_audit["failures"]))
    return {"claim_audit": claim_audit, "shared_claim_count": len(verified), "short_video": {"recipe": video_recipe, "micro_sfx": plan_micro_sfx([0.5, 4.0, 8.2, 12.5, 16.0])}, "xhs_carousel": carousel, "wechat_article": article}


def render_wechat_image_post(
    *,
    title: str,
    slides: list[dict[str, str]],
    summary_caption: str = "",
    skin: str = "magazine_whitespace",
    width: int = 1080,
    height: int = 1440,
) -> dict[str, Any]:
    """Generate a WeChat Official Account image post (公众号贴图 / 小绿书) 3:4 card bundle."""
    if skin not in CAROUSEL_SKINS:
        raise ValueError(f"unknown_carousel_skin:{skin}")
    if width <= 0 or height <= 0:
        raise ValueError("invalid_canvas_dimensions")
    theme = CAROUSEL_SKINS[skin]
    if not validate_commercial_font(theme["font"])["passed"]:
        raise ValueError(f"non_commercial_font:{theme['font']}")

    pad_t, pad_r, pad_b, pad_l = round(height * 0.12), round(width * 0.10), round(height * 0.14), round(width * 0.10)
    font_esc = html.escape(theme["font"], quote=True)
    css = (
        f"body{{margin:0;width:{width}px;height:{height}px;background:{theme['bg']};color:{theme['ink']};"
        f"font-family:'{font_esc}','Noto Sans CJK SC',sans-serif;box-sizing:border-box;"
        f"padding:{pad_t}px {pad_r}px {pad_b}px {pad_l}px;display:flex;flex-direction:column;justify-content:center;}}"
        f".tag{{display:inline-block;padding:6px 16px;border-radius:999px;background:{theme['accent']};"
        f"color:{theme['bg']};font-size:26px;font-weight:700;width:fit-content;margin-bottom:20px;}}"
        f"h1{{font-size:60px;line-height:1.28;margin:0 0 24px 0;}}p{{font-size:34px;line-height:1.6;margin:0;overflow-wrap:anywhere;}}"
    )
    items = list(slides[:6]) or [{"title": title, "body": summary_caption or "一图看懂核心要点"}]
    cards: list[dict[str, Any]] = []
    for idx, slide in enumerate(items, 1):
        heading = str(slide.get("title") or (title if idx == 1 else f"要点 {idx}"))
        body = str(slide.get("body") or "")
        badge = f"{idx:02d}/{len(items):02d} · 小绿书"
        cards.append({
            "card": idx,
            "title": heading,
            "body": body,
            "html": (
                f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'/><style>{css}</style></head>"
                f"<body><div class='tag'>{html.escape(badge)}</div><h1>{html.escape(heading)}</h1>"
                f"<p>{html.escape(body)}</p></body></html>"
            ),
        })
    palette = [theme["bg"], theme["ink"], theme["accent"]]
    caption = str(summary_caption or "").strip() or f"{title}｜左右滑动看完整 {len(cards)} 张要点卡片，欢迎留言讨论。"
    return {
        "format": "wechat_image_post",
        "skin": skin,
        "canvas": {"width": width, "height": height, "aspect": "3:4"},
        "palette": palette,
        "color_count": len(set(palette)),
        "font": theme["font"],
        "card_count": len(cards),
        "cards": cards,
        "caption": caption,
        "text_separated_from_base_media": True,
    }


_IMAGE_DATA_URI_RE = re.compile(r"data:image/(?:png|jpeg|jpg|webp);base64,[A-Za-z0-9+/=]+")


def render_diptych_editorial_cover(
    *,
    title: str,
    subtitle: str = "",
    kicker: str = "深度拆解",
    image_data_uri: str = "",
    skin: str = "magazine_whitespace",
    width: int = 1080,
    height: int = 1440,
) -> dict[str, Any]:
    """Generate a minimalist diptych editorial cover (top pure visual panel + bottom abstract summary panel).

    Enforces strict text/image separation: the upper visual zone carries zero text overlay, while
    the lower panel renders crisp commercial-font typography with <=3 restrained colors.
    """
    if skin not in CAROUSEL_SKINS:
        raise ValueError(f"unknown_carousel_skin:{skin}")
    if width <= 0 or height <= 0:
        raise ValueError("invalid_canvas_dimensions")
    theme = CAROUSEL_SKINS[skin]
    if not validate_commercial_font(theme["font"])["passed"]:
        raise ValueError(f"non_commercial_font:{theme['font']}")
    if image_data_uri and not (isinstance(image_data_uri, str) and _IMAGE_DATA_URI_RE.fullmatch(image_data_uri)):
        raise ValueError("invalid_image_data_uri")

    top_h = round(height * 0.54)
    bot_h = height - top_h
    pad_x = round(width * 0.08)
    font_esc = html.escape(theme["font"], quote=True)
    bg_style = (
        f"background-image:url('{image_data_uri}');background-size:cover;background-position:center;"
        if image_data_uri
        else f"background:linear-gradient(135deg,{theme['ink']} 0%,{theme['accent']} 100%);"
    )
    css = (
        f"*{{box-sizing:border-box}}body{{margin:0;width:{width}px;height:{height}px;overflow:hidden;"
        f"background:{theme['bg']};color:{theme['ink']};font-family:'{font_esc}','Noto Sans CJK SC',sans-serif;"
        f"display:flex;flex-direction:column;}}"
        f".visual-pane{{width:100%;height:{top_h}px;flex:none;{bg_style}}}"
        f".summary-pane{{width:100%;height:{bot_h}px;padding:48px {pad_x}px 56px;display:flex;flex-direction:column;"
        f"justify-content:space-between;border-top:6px solid {theme['accent']};background:{theme['bg']};}}"
        f".kicker{{font-size:26px;font-weight:700;letter-spacing:2px;color:{theme['accent']};text-transform:uppercase;}}"
        f"h1{{font-size:64px;line-height:1.25;margin:18px 0 20px;font-weight:800;overflow-wrap:anywhere;}}"
        f".sub{{font-size:32px;line-height:1.5;opacity:.82;margin:0;overflow-wrap:anywhere;}}"
        f".tone-bar{{display:flex;gap:12px;align-items:center;margin-top:24px;}}"
        f".swatch{{width:44px;height:10px;border-radius:999px;}}"
    )
    doc = (
        f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'/><style>{css}</style></head><body>"
        f"<div class='visual-pane' aria-label='pure-visual-zone'></div>"
        f"<div class='summary-pane'><div>"
        f"<div class='kicker'>{html.escape(kicker or '深度拆解')}</div>"
        f"<h1>{html.escape(title)}</h1>"
        f"<p class='sub'>{html.escape(subtitle or '图文绝对分离 · 视觉主体与摘要双联版式')}</p>"
        f"</div><div class='tone-bar'>"
        f"<span class='swatch' style='background:{theme['ink']}'></span>"
        f"<span class='swatch' style='background:{theme['accent']}'></span>"
        f"<span class='swatch' style='background:{theme['bg']};border:1px solid {theme['ink']}'></span>"
        f"</div></div></body></html>"
    )
    palette = [theme["bg"], theme["ink"], theme["accent"]]
    return {
        "format": "diptych_editorial_cover",
        "skin": skin,
        "canvas": {"width": width, "height": height, "top_visual_height": top_h, "bottom_summary_height": bot_h},
        "palette": palette,
        "color_count": len(set(palette)),
        "font": theme["font"],
        "title": title,
        "subtitle": subtitle,
        "html": doc,
        "text_separated_from_base_media": True,
    }


_FACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("date_or_year", re.compile(r"(?:\b20\d{2}(?:[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?)?)?|\d{1,2}月\d{1,2}日)")),
    ("percentage_or_ratio", re.compile(r"\d+(?:\.\d+)?%|\d+(?:\.\d+)?倍")),
    ("currency_or_price", re.compile(r"(?:[$¥￥]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:元|块|万元|美元))")),
    ("numeric_metric", re.compile(r"\b\d+(?:\.\d+)?\s*(?:分钟|小时|秒|天|步|个|次|万|千|人|家)\b|\d+(?:\.\d+)?(?:分钟|小时|秒|天|步|万|千|人|家)")),
    ("source_or_claim_cue", re.compile(r"研究表明|数据显示|官方统计|实测证明|同比|环比|according to", re.I)),
)


def build_fact_check_highlights(
    text: str,
    *,
    claim_ledger: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract numbers, dates, prices, and factual claims for human pre-publish verification."""
    raw = str(text or "")
    verified_corpus = "\n".join(
        str(row.get("claim") or "")
        for row in (claim_ledger or [])
        if isinstance(row, dict) and row.get("verified") is True and has_valid_evidence(row)
    )
    highlights: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for kind, pattern in _FACT_PATTERNS:
        for match in pattern.finditer(raw):
            token = match.group(0).strip()
            key = (kind, token)
            if not token or key in seen:
                continue
            seen.add(key)
            start = max(0, match.start() - 16)
            end = min(len(raw), match.end() + 16)
            snippet = raw[start:end].replace("\n", " ").strip()
            in_ledger = bool(verified_corpus and token in verified_corpus)
            highlights.append({
                "kind": kind,
                "token": token,
                "context": snippet,
                "verified_in_ledger": in_ledger,
                "needs_human_check": not in_ledger,
            })
    unverified_count = sum(1 for h in highlights if h["needs_human_check"])
    return {
        "total_highlights": len(highlights),
        "unverified_count": unverified_count,
        "all_verified": unverified_count == 0,
        "highlights": highlights,
    }


def export_publish_kit(
    *,
    title: str,
    script_body: str,
    platform: str = "douyin",
    recipe: dict[str, Any] | None = None,
    metadata_4p1: dict[str, Any] | None = None,
    assets: list[dict[str, Any]] | None = None,
    claim_ledger: list[dict[str, Any]] | None = None,
    output_dir: str | Path | None = None,
    overlay_boxes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export a draft-box semi-auto publish kit (4+1 metadata, tagged assets, fact-check highlights, checklist).

    ``overlay_boxes`` are the normalized boxes actually laid out. Without them the safe-zone item stays open.
    Never auto-posts or drives a browser; strictly prepares human-reviewable draft-box payloads.
    """
    meta = metadata_4p1 or build_four_plus_one_metadata(title=title, script_body=script_body, platform=platform)
    tagged_assets = tag_material_processes(assets or [])
    fact_check = build_fact_check_highlights(f"{title}\n{script_body}", claim_ledger=claim_ledger)
    safe_zone_passed = (
        isinstance(overlay_boxes, list) and bool(overlay_boxes) and all(isinstance(box, dict) for box in overlay_boxes)
        and validate_safe_zone(str(meta["platform"]), overlay_boxes)["passed"]
    )
    checklist = [
        {"item": "platform_safe_zone_checked", "required": True, "done": safe_zone_passed},
        {"item": "commercial_font_verified", "required": True, "done": validate_commercial_font(str((recipe or {}).get("commercial_font") or "Noto Sans CJK SC"))["passed"]},
        {"item": "fact_check_highlights_reviewed", "required": True, "done": fact_check["all_verified"]},
        {"item": "ai_disclosure_flag_confirmed", "required": tagged_assets["requires_ai_disclosure"], "done": not tagged_assets["requires_ai_disclosure"]},
        {"item": "human_draft_box_final_review", "required": True, "done": False},
    ]
    kit: dict[str, Any] = {
        "version": "publish_kit_v1",
        "publish_mode": "draft_box_semi_auto",
        "auto_post_enabled": False,
        "platform": meta["platform"],
        "metadata_4p1": meta,
        "assets": tagged_assets,
        "fact_check": fact_check,
        "checklist": checklist,
        "recipe_summary": {
            "template_family": (recipe or {}).get("template_family", ""),
            "adaptive_exemplar": (recipe or {}).get("adaptive_exemplar", ""),
            "core_fingerprint": (recipe or {}).get("core_fingerprint", ""),
        },
    }
    if output_dir is not None:
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        kit_file = out_path / "publish_kit.json"
        kit_file.write_text(json.dumps(kit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        kit["exported_path"] = str(kit_file)
    return kit


def autoclip_mcp_command(
    video_path: str,
    *,
    output_dir: str = "",
    preset: str = "highlights",
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    """Build a decoupled optional ``uvx autoclip-mcp`` CLI/MCP command stub (zero hard dependency, offline-safe)."""
    src = str(video_path or "").strip()
    if not src:
        raise ValueError("video_path_required")
    argv = ["uvx", "autoclip-mcp", "--input", src, "--preset", str(preset or "highlights")]
    if output_dir:
        argv.extend(["--output-dir", str(output_dir)])
    if extra_args:
        argv.extend(str(a) for a in extra_args if str(a).strip())
    return {
        "tool": "autoclip-mcp",
        "integration_mode": "loose_cli_mcp_stub",
        "hard_dependency": False,
        "argv": argv,
        "shell_preview": shlex.join(argv),
    }
