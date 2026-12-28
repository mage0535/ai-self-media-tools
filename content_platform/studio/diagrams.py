"""Excalidraw-inspired sketchy SVG + pooled Playwright PNG diagram engine."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from .media import encode_solid_png, inject_png_text_metadata, render_html_batch
from .runtime import atomic_write_bytes, atomic_write_text, get_logger

_LOG = get_logger("studio.diagrams")
_EDGE_RE = re.compile(r"([A-Za-z0-9_-]+)\s*(?:\[([^\]]+)\])?\s*--+>?\s*(?:\|[^|]+\|\s*)?([A-Za-z0-9_-]+)\s*(?:\[([^\]]+)\])?")


def parse_mermaid_or_steps(source: str | list[str]) -> list[str]:
    if isinstance(source, list):
        return [str(x).strip() for x in source if str(x).strip()][:6] or ["采集", "分析", "输出"]
    seen: dict[str, str] = {}
    order: list[str] = []
    for line in str(source).splitlines():
        m = _EDGE_RE.search(line)
        if not m:
            continue
        for nid, lbl in ((m.group(1), m.group(2)), (m.group(3), m.group(4))):
            if lbl:
                seen[nid] = lbl.strip().strip("\"'")
            elif nid not in seen:
                seen[nid] = nid
            if nid not in order:
                order.append(nid)
    return [seen[i] for i in order][:6] or ["只读知识源", "多视角核验", "门禁脱敏", "多端适配输出"]


def _sketchy_rect_path(x: float, y: float, w: float, h: float, seed: int) -> str:
    j = 1.6 if seed % 2 == 0 else -1.4
    return (
        f"M {x+6},{y} Q {x+w*0.5},{y+j} {x+w-6},{y+1} Q {x+w+1},{y+1} {x+w},{y+8} "
        f"Q {x+w-j},{y+h*0.5} {x+w},{y+h-8} Q {x+w},{y+h} {x+w-8},{y+h+1} "
        f"Q {x+w*0.5},{y+h-j} {x+8},{y+h} Q {x},{y+h} {x-1},{y+h-8} Q {x+j},{y+h*0.5} {x},{y+8} Z"
    )


def render_excalidraw_diagram(
    mermaid_or_steps: str | list[str],
    title: str,
    svg_path: Path | str,
    *,
    png_path: Path | str | None = None,
    prefer_playwright: bool = True,
    offline_only: bool = False,
) -> dict[str, Any]:
    if not offline_only and isinstance(mermaid_or_steps, list) and not any(mermaid_or_steps):
        raise ValueError("missing_diagram_steps")
    steps = parse_mermaid_or_steps(mermaid_or_steps)
    svg_out = Path(svg_path)
    cols = 2 if len(steps) >= 4 else len(steps)
    rows = (len(steps) + cols - 1) // cols
    box_w, box_h, gap_x, gap_y, pad_x, top_y = 340, 108, 76, 64, 56, 112
    w = pad_x * 2 + cols * box_w + max(0, cols - 1) * gap_x
    h = top_y + rows * box_h + max(0, rows - 1) * gap_y + 72
    accents = ("#D95D39", "#0F766E", "#2563EB", "#B45309", "#7C3AED", "#BE123C")
    fills = ("#FFF7ED", "#ECFDF5", "#EFF6FF", "#FEF3C7", "#F5F3FF", "#FFF1F2")

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" rx="20" fill="#FAF7F0"/>',
        '<defs><pattern id="dotgrid" width="24" height="24" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.2" fill="#D6D3D1"/></pattern></defs>',
        '<rect width="100%" height="100%" rx="20" fill="url(#dotgrid)" opacity="0.65"/>',
        f'<text x="{pad_x}" y="58" font-size="28" font-weight="800" fill="#1E293B" font-family="Noto Sans CJK SC, WenQuanYi Zen Hei, sans-serif">{html.escape(title[:max(10, (w - 2 * pad_x) // 28)])}</text>',
        f'<text x="{pad_x}" y="86" font-size="14" fill="#64748B" font-family="sans-serif">SYSTEM FLOW  /  依箭头阅读</text>',
    ]
    centers: list[tuple[float, float]] = []
    for idx, label in enumerate(steps):
        r, c = divmod(idx, cols)
        if r % 2 == 1:
            c = cols - 1 - c
        bx, by = pad_x + c * (box_w + gap_x), top_y + r * (box_h + gap_y)
        centers.append((bx, by))
        st, fl = accents[idx % len(accents)], fills[idx % len(fills)]
        parts.extend([
            f'<path d="{_sketchy_rect_path(bx, by, box_w, box_h, idx)}" fill="{fl}" stroke="{st}" stroke-width="2.6"/>',
            f'<path d="{_sketchy_rect_path(bx+2, by+2, box_w-2, box_h-2, idx+1)}" fill="none" stroke="{st}" stroke-width="1.1" opacity="0.5"/>',
            f'<text x="{bx+20}" y="{by+36}" font-size="14" font-weight="700" fill="{st}" font-family="sans-serif">STEP {idx+1:02d}</text>',
            f'<text x="{bx+20}" y="{by+74}" font-size="{min(21, (box_w-40)//max(1,len(label[:22])))}" font-weight="700" fill="#0F172A" font-family="Noto Sans CJK SC, WenQuanYi Zen Hei, sans-serif">{html.escape(label.strip()[:22])}</text>',
        ])
    for idx in range(len(centers) - 1):
        x1, y1 = centers[idx]
        x2, y2 = centers[idx + 1]
        if abs(y1 - y2) < 5:
            sx, ex, dx = (x1 + box_w + 4, x2 - 8, 1) if x2 > x1 else (x1 - 4, x2 + box_w + 8, -1)
            my = y1 + box_h * 0.5
            parts.extend([
                f'<path d="M {sx},{my} Q {(sx+ex)/2},{my-6} {ex},{my}" fill="none" stroke="#334155" stroke-width="2.6"/>',
                f'<polygon points="{ex},{my-6} {ex+8*dx},{my} {ex},{my+6}" fill="#334155"/>',
            ])
        else:
            mx, sy, ey = x1 + box_w * 0.5, y1 + box_h + 4, y2 - 8
            parts.extend([
                f'<path d="M {mx},{sy} Q {mx+6},{(sy+ey)/2} {mx},{ey}" fill="none" stroke="#334155" stroke-width="2.6"/>',
                f'<polygon points="{mx-6},{ey} {mx},{ey+8} {mx+6},{ey}" fill="#334155"/>',
            ])
    parts.append(f'<text x="{w-pad_x}" y="{h-24}" text-anchor="end" font-size="13" fill="#64748B" font-family="sans-serif">GB 45438-2025 · AI-Assisted Diagram</text></svg>')
    svg_text = "\n".join(parts)
    atomic_write_text(svg_out, svg_text)

    png_backend, degraded_reason, png_written = "", "", False
    if png_path is not None:
        png_out = Path(png_path)
        meta = {"AI-Assisted": "true", "Standard": "GB-45438-2025", "Generator": "studio-excalidraw-v4"}
        if prefer_playwright:
            try:
                raw = render_html_batch([(f'<html><body style="margin:0;padding:0;background:#FAF7F0;">{svg_text}</body></html>', w, h, 2)])[0]
                atomic_write_bytes(png_out, inject_png_text_metadata(raw, meta))
                png_backend, png_written = "playwright", True
            except Exception as exc:
                degraded_reason = f"playwright_err:{type(exc).__name__}"
                _LOG.warning("diagram rendering failed (%s)", degraded_reason)
        if not png_written and not offline_only:
            raise RuntimeError("diagram_render_unavailable")
        if not png_written:
            atomic_write_bytes(png_out, encode_solid_png(w, h, (250, 247, 240), meta))
            png_backend, png_written = "stdlib_fallback", True

    return {"svg_path": str(svg_out), "png_path": str(png_path) if png_path and png_written else "", "png_backend": png_backend, "degraded_reason": degraded_reason, "steps": steps}
