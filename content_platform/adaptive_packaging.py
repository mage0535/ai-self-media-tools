"""Adaptive HTML/CSS 3:4 carousels, whiteboard infographics, PREP longform, and claim_ledger derivation."""
from __future__ import annotations

import html
from typing import Any

from .claim_ledger import validate_claims
from .video_recipe import build_visual_recipe, plan_micro_sfx, validate_commercial_font, validate_safe_zone

CAROUSEL_SKINS: dict[str, dict[str, str]] = {
    "magazine_whitespace": {"label": "杂志留白", "bg": "#FAFAF9", "ink": "#1C1917", "accent": "#B45309", "font": "Noto Serif CJK SC"},
    "color_block_impact":  {"label": "色块冲击", "bg": "#0F172A", "ink": "#F8FAFC", "accent": "#38BDF8", "font": "Smiley Sans"},
    "retro_collage":       {"label": "复古拼贴", "bg": "#FEF3C7", "ink": "#292524", "accent": "#DC2626", "font": "Alibaba PuHuiTi 3.0"},
    "clean_handwritten":   {"label": "清爽手写", "bg": "#F0FDF4", "ink": "#14532D", "accent": "#16A34A", "font": "Noto Sans CJK SC"},
}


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
    """Generate 4-6 page 3:4 HTML/CSS Xiaohongshu carousel cards (<=3 colors, free commercial font, truthful safe zones)."""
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
        f"h1{{font-size:64px;line-height:1.25;margin:0 0 28px 0;}}p,li{{font-size:36px;line-height:1.55;}}"
    )
    wrap = lambda badge, h1, body: (
        f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'/><style>{css}</style></head>"
        f"<body><div class='badge'>{html.escape(badge)}</div><h1>{html.escape(h1)}</h1>{body}</body></html>"
    )
    point_slides = list(slides[:3]) or [{"title": "核心要点", "body": cta_text or cover_title}]
    specs = [
        ("cover", f"01 · {theme['label']}", (cover_title or "核心拆解")[:18], "<p>滑动查看完整拆解清单</p>"),
        ("pain_toc", "02 · 核心痛点与目录", "先看这几个最容易踩的坑", "<ul>" + "".join(f"<li>{html.escape(p)}</li>" for p in (pain_points[:4] or ["先核对出处再引用"])) + "</ul>"),
        *[("point", f"0{i} · 要点拆解", str(s.get("title") or f"要点 {i - 2}"), f"<p>{html.escape(str(s.get('body') or ''))}</p>") for i, s in enumerate(point_slides, 3)],
        ("cta", f"0{len(point_slides) + 3} · 总结与行动", "带走这份核对顺序", f"<p>{html.escape(cta_text or '收藏备用')}</p>"),
    ]
    pages = [{"page": idx, "role": role, "html": wrap(badge, h1, body)} for idx, (role, badge, h1, body) in enumerate(specs, 1)]
    content_box = {"name": "card_content", "x": pad_l / width, "y": pad_t / height, "w": (width - pad_l - pad_r) / width, "h": (height - pad_t - pad_b) / height}
    palette = [theme["bg"], theme["ink"], theme["accent"]]
    return {
        "exemplar_id": "xhs_carousel_3x4",
        "skin": skin,
        "canvas": {"width": width, "height": height, "aspect": "3:4"},
        "palette": palette,
        "color_count": len(set(palette)),
        "font": theme["font"],
        "safe_zone": validate_safe_zone("xiaohongshu", [content_box]),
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
    verified = [str(r.get("claim") or "").strip() for r in claim_ledger if r.get("verified") is True and r.get("claim")]
    video_recipe = build_visual_recipe({"platforms": [video_platform]}, script_body=script_body, title=title, prompt=prompt, platform=video_platform, recent_templates=recent_templates, performance_weights=performance_weights)
    carousel = render_xhs_carousel(
        cover_title=title[:12] or "核心拆解",
        pain_points=verified[:3] or ["核对出处再使用", "分清事实与示例"],
        slides=[{"title": f"实证 {i + 1}", "body": c} for i, c in enumerate(verified[:3])] or [{"title": "核心动作", "body": script_body[:80]}],
        cta_text="先把这份核对顺序收藏下来，评论区留言你最常卡住的步骤。",
        skin=carousel_skin,
    )
    article = build_wechat_prep_article(
        title=title,
        hook_story=script_body.splitlines()[0] if script_body.strip() else title,
        point=verified[0] if verified else title,
        reasons=verified[:3] or ["保持事实与表达口径一致"],
        examples=verified[1:3] or [script_body[:120]],
        summary_point="所有形态共享同一份已核实事实账本，确保短视频、图文与长文零口径冲突。",
        private_cta="评论区回复你遇到的具体场景，下一期按高频问题拆解。",
    )
    article_audit = validate_claims(article["markdown"], claim_ledger)
    if not article_audit["passed"]:
        raise ValueError("derived_article_claim_mismatch:" + ",".join(article_audit["failures"]))
    return {"claim_audit": claim_audit, "shared_claim_count": len(verified), "short_video": {"recipe": video_recipe, "micro_sfx": plan_micro_sfx([0.5, 4.0, 8.2, 12.5, 16.0])}, "xhs_carousel": carousel, "wechat_article": article}
