"""Excalidraw-inspired hand-drawn SVG + PNG technical diagram engine for articles and visual cards."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from .cards import inject_png_text_metadata

_EDGE_RE = re.compile(r"([A-Za-z0-9_-]+)\s*(?:\[([^\]]+)\])?\s*--+>?\s*(?:\|[^|]+\|\s*)?([A-Za-z0-9_-]+)\s*(?:\[([^\]]+)\])?")


def parse_mermaid_or_steps(source: str | list[str]) -> list[str]:
    """Extract clean ordered node labels from Mermaid flowchart code or a list of step strings."""
    if isinstance(source, list):
        cleaned = [str(x).strip() for x in source if str(x).strip()]
        return cleaned[:6] or ["采集", "分析", "输出"]

    labels: list[str] = []
    seen_ids: dict[str, str] = {}
    order: list[str] = []
    for line in str(source).splitlines():
        m = _EDGE_RE.search(line)
        if not m:
            continue
        id1, lbl1, id2, lbl2 = m.group(1), m.group(2), m.group(3), m.group(4)
        if lbl1:
            seen_ids[id1] = lbl1.strip().strip('"\'')
        elif id1 not in seen_ids:
            seen_ids[id1] = id1
        if lbl2:
            seen_ids[id2] = lbl2.strip().strip('"\'')
        elif id2 not in seen_ids:
            seen_ids[id2] = id2
        for node_id in (id1, id2):
            if node_id not in order:
                order.append(node_id)
    for node_id in order:
        labels.append(seen_ids[node_id])
    return labels[:6] or ["只读知识源", "多视角核验", "门禁脱敏", "多端适配输出"]


def _sketchy_rect_path(x: float, y: float, w: float, h: float, seed: int) -> str:
    """Create a subtle hand-drawn Excalidraw-like double-stroke SVG path without heavy JS libs."""
    j = 1.6 if seed % 2 == 0 else -1.4
    return (
        f"M {x + 6},{y} "
        f"Q {x + w * 0.5},{y + j} {x + w - 6},{y + 1} "
        f"Q {x + w + 1},{y + 1} {x + w},{y + 8} "
        f"Q {x + w - j},{y + h * 0.5} {x + w},{y + h - 8} "
        f"Q {x + w},{y + h} {x + w - 8},{y + h + 1} "
        f"Q {x + w * 0.5},{y + h - j} {x + 8},{y + h} "
        f"Q {x},{y + h} {x - 1},{y + h - 8} "
        f"Q {x + j},{y + h * 0.5} {x},{y + 8} Z"
    )


def render_excalidraw_diagram(
    mermaid_or_steps: str | list[str],
    title: str,
    svg_path: Path | str,
    *,
    png_path: Path | str | None = None,
    prefer_playwright: bool = True,
) -> dict[str, Any]:
    """Render a crisp Excalidraw-style technical diagram to SVG and optional high-DPI PNG."""
    steps = parse_mermaid_or_steps(mermaid_or_steps)
    svg_out = Path(svg_path)
    svg_out.parent.mkdir(parents=True, exist_ok=True)

    cols = 2 if len(steps) >= 4 else len(steps)
    rows = (len(steps) + cols - 1) // cols
    box_w = 340
    box_h = 108
    gap_x = 76
    gap_y = 64
    pad_x = 56
    top_y = 112
    width = pad_x * 2 + cols * box_w + max(0, cols - 1) * gap_x
    height = top_y + rows * box_h + max(0, rows - 1) * gap_y + 72

    accents = ("#D95D39", "#0F766E", "#2563EB", "#B45309", "#7C3AED", "#BE123C")
    fills = ("#FFF7ED", "#ECFDF5", "#EFF6FF", "#FEF3C7", "#F5F3FF", "#FFF1F2")

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" rx="20" fill="#FAF7F0"/>',
        '<defs><pattern id="dotgrid" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.2" fill="#D6D3D1"/></pattern></defs>',
        '<rect width="100%" height="100%" rx="20" fill="url(#dotgrid)" opacity="0.65"/>',
        f'<text x="{pad_x}" y="58" font-size="28" font-weight="800" fill="#1E293B" font-family="Noto Sans CJK SC, WenQuanYi Zen Hei, sans-serif">{html.escape(title[:34])}</text>',
        f'<text x="{pad_x}" y="86" font-size="14" fill="#64748B" font-family="sans-serif">Architecture Flow · Studio v2 Excalidraw Renderer</text>',
    ]

    centers: list[tuple[float, float]] = []
    for idx, label in enumerate(steps):
        r, c = divmod(idx, cols)
        # Serpentine flow on row 2 looks super natural
        if r % 2 == 1:
            c = cols - 1 - c
        bx = pad_x + c * (box_w + gap_x)
        by = top_y + r * (box_h + gap_y)
        centers.append((bx, by))
        stroke = accents[idx % len(accents)]
        fill = fills[idx % len(fills)]
        parts.append(f'<path d="{_sketchy_rect_path(bx, by, box_w, box_h, idx)}" fill="{fill}" stroke="{stroke}" stroke-width="2.6"/>')
        parts.append(f'<path d="{_sketchy_rect_path(bx + 2, by + 2, box_w - 2, box_h - 2, idx + 1)}" fill="none" stroke="{stroke}" stroke-width="1.1" opacity="0.5"/>')
        parts.append(f'<text x="{bx + 20}" y="{by + 36}" font-size="14" font-weight="700" fill="{stroke}" font-family="sans-serif">STEP {idx + 1:02d}</text>')
        short_lbl = label.strip()[:22]
        parts.append(f'<text x="{bx + 20}" y="{by + 74}" font-size="20" font-weight="700" fill="#0F172A" font-family="Noto Sans CJK SC, WenQuanYi Zen Hei, sans-serif">{html.escape(short_lbl)}</text>')

    for idx in range(len(centers) - 1):
        x1, y1 = centers[idx]
        x2, y2 = centers[idx + 1]
        if abs(y1 - y2) < 5:
            # Horizontal connector
            if x2 > x1:
                sx, ex = x1 + box_w + 4, x2 - 8
                dx = 1
            else:
                sx, ex = x1 - 4, x2 + box_w + 8
                dx = -1
            my = y1 + box_h * 0.5
            parts.append(f'<path d="M {sx},{my} Q {(sx + ex)/2},{my - 6} {ex},{my}" fill="none" stroke="#334155" stroke-width="2.6"/>')
            parts.append(f'<polygon points="{ex},{my - 6} {ex + 8 * dx},{my} {ex},{my + 6}" fill="#334155"/>')
        else:
            # Vertical drop connector
            mx = x1 + box_w * 0.5
            sy, ey = y1 + box_h + 4, y2 - 8
            parts.append(f'<path d="M {mx},{sy} Q {mx + 6},{(sy + ey)/2} {mx},{ey}" fill="none" stroke="#334155" stroke-width="2.6"/>')
            parts.append(f'<polygon points="{mx - 6},{ey} {mx},{ey + 8} {mx + 6},{ey}" fill="#334155"/>')

    parts.append(
        f'<text x="{width - pad_x}" y="{height - 24}" text-anchor="end" font-size="13" fill="#64748B" font-family="sans-serif">GB 45438-2025 · AI-Assisted Diagram</text>'
    )
    parts.append("</svg>")
    svg_text = "\n".join(parts)
    svg_out.write_text(svg_text, encoding="utf-8")

    png_rendered = False
    png_backend = ""
    if png_path is not None:
        png_out = Path(png_path)
        png_out.parent.mkdir(parents=True, exist_ok=True)
        meta = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Generator": "studio-excalidraw-v2"}
        if prefer_playwright:
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
                    try:
                        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
                        page.set_content(f'<html><body style="margin:0;padding:0;background:#FAF7F0;">{svg_text}</body></html>', wait_until="load")
                        raw = page.screenshot(type="png")
                        png_out.write_bytes(inject_png_text_metadata(raw, meta))
                        png_rendered = True
                        png_backend = "playwright"
                    finally:
                        browser.close()
            except Exception:
                png_rendered = False
        if not png_rendered:
            from .cards import _encode_solid_png

            png_out.write_bytes(_encode_solid_png(width, height, (250, 247, 240), meta))
            png_rendered = True
            png_backend = "stdlib_fallback"

    return {
        "svg_path": str(svg_out),
        "png_path": str(png_path) if png_path and png_rendered else "",
        "png_backend": png_backend,
        "steps": steps,
    }
