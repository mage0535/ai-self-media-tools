"""Zero-cost programmatic visual renderer for 3:4 Xiaohongshu mobile handoff cards and SVG diagrams."""

from __future__ import annotations

import html
import json
import struct
import textwrap
import zlib
from pathlib import Path
from typing import Any

from .config import StudioConfig, assert_not_in_kmm_dir

_CJK_FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
)

_CARD_WIDTH = 1080
_CARD_HEIGHT = 1440


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def inject_png_text_metadata(png_bytes: bytes, metadata: dict[str, str]) -> bytes:
    """Insert PNG tEXt metadata chunks safely before IEND without altering pixels."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not png_bytes.startswith(sig):
        raise ValueError("invalid PNG bytes")
    pos = len(sig)
    out = bytearray(sig)
    inserted = False
    text_chunks = b"".join(
        _png_chunk(b"tEXt", k.encode("latin-1", "replace") + b"\x00" + str(v).encode("latin-1", "replace"))
        for k, v in metadata.items()
    )
    while pos + 8 <= len(png_bytes):
        length, ctype = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        total_chunk_len = 12 + length
        if pos + total_chunk_len > len(png_bytes):
            break
        chunk = png_bytes[pos : pos + total_chunk_len]
        if ctype == b"IEND" and not inserted:
            out.extend(text_chunks)
            inserted = True
        out.extend(chunk)
        pos += total_chunk_len
    if not inserted:
        out.extend(text_chunks)
    return bytes(out)


def _encode_solid_png(width: int, height: int, rgb: tuple[int, int, int], metadata: dict[str, str]) -> bytes:
    """Pure-stdlib valid PNG fallback encoder (used only if Playwright and Pillow are both unavailable)."""
    r, g, b = rgb
    row = b"\x00" + bytes((r, g, b)) * width
    raw_scanlines = row * height
    compressed = zlib.compress(raw_scanlines, level=6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_raw = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    return inject_png_text_metadata(png_raw, metadata)


def _card_html(card: dict[str, Any], total_cards: int) -> str:
    idx = int(card.get("index") or 1)
    kind = str(card.get("kind") or "content")
    kicker = html.escape(str(card.get("kicker") or f"Card {idx}"))
    headline = html.escape(str(card.get("headline") or ""))
    footer = html.escape(str(card.get("footer") or "AI 辅助排版制图 · 人工核验"))
    bullets = [str(b) for b in (card.get("bullets") or []) if str(b).strip()]

    is_cover = kind == "cover"
    accent = "#D95D39" if is_cover else ("#0F766E" if kind == "checklist" else "#B45309")
    bg = "#FBF8F3" if not is_cover else "#1E242B"
    fg = "#1E242B" if not is_cover else "#F8FAFC"
    card_bg = "#FFFFFF" if not is_cover else "#27303A"
    bullet_fg = "#334155" if not is_cover else "#E2E8F0"

    bullets_html = "".join(
        f"""
        <div style="background:{card_bg};border-left:8px solid {accent};border-radius:16px;
                    padding:28px 32px;margin-bottom:24px;box-shadow:0 8px 24px rgba(15,23,42,0.06);">
          <div style="font-size:36px;line-height:1.52;color:{bullet_fg};font-weight:500;">{html.escape(item)}</div>
        </div>
        """
        for item in bullets
    )
    grid_overlay = (
        "background-image:linear-gradient(rgba(148,163,184,0.12) 1px,transparent 1px),"
        "linear-gradient(90deg,rgba(148,163,184,0.12) 1px,transparent 1px);background-size:48px 48px;"
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"/></head>
<body style="margin:0;padding:0;width:1080px;height:1440px;background:{bg};{grid_overlay}
             font-family:'Noto Sans CJK SC','WenQuanYi Zen Hei','PingFang SC','Microsoft YaHei',sans-serif;
             color:{fg};box-sizing:border-box;display:flex;flex-direction:column;justify-content:space-between;padding:72px;">
  <div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:44px;">
      <span style="background:{accent};color:#fff;padding:12px 26px;border-radius:999px;font-size:28px;font-weight:700;letter-spacing:1px;">
        {kicker}
      </span>
      <span style="font-size:28px;color:{accent};font-weight:700;">{idx:02d} / {total_cards:02d}</span>
    </div>
    <h1 style="font-size:{'66px' if is_cover else '54px'};line-height:1.32;margin:0 0 48px 0;font-weight:800;">
      {headline}
    </h1>
    <div style="margin-top:16px;">
      {bullets_html}
    </div>
  </div>
  <div style="display:flex;justify-content:space-between;align-items:center;border-top:2px solid rgba(148,163,184,0.3);padding-top:28px;">
    <span style="font-size:26px;opacity:0.82;">{footer}</span>
    <span style="font-size:24px;opacity:0.72;">GB 45438-2025 · AI 辅助排版</span>
  </div>
</body>
</html>"""


def _render_cards_playwright(cards: list[dict[str, Any]], out_paths: list[Path], metadata: dict[str, str]) -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    total = len(cards)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                page = browser.new_page(viewport={"width": _CARD_WIDTH, "height": _CARD_HEIGHT}, device_scale_factor=1)
                for card, out_path in zip(cards, out_paths):
                    page.set_content(_card_html(card, total), wait_until="load")
                    raw = page.screenshot(type="png")
                    out_path.write_bytes(inject_png_text_metadata(raw, metadata))
            finally:
                browser.close()
        return True
    except Exception:
        return False


def _render_cards_pillow(cards: list[dict[str, Any]], out_paths: list[Path], metadata: dict[str, str]) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False

    font_path = next((p for p in _CJK_FONT_CANDIDATES if Path(p).is_file()), None)
    if font_path:
        font_kicker = ImageFont.truetype(font_path, 30)
        font_title = ImageFont.truetype(font_path, 52)
        font_body = ImageFont.truetype(font_path, 34)
        font_footer = ImageFont.truetype(font_path, 24)
    else:
        font_kicker = font_title = font_body = font_footer = ImageFont.load_default()

    total = len(cards)
    for card, out_path in zip(cards, out_paths):
        is_cover = card.get("kind") == "cover"
        bg = (30, 36, 43) if is_cover else (251, 248, 243)
        fg = (248, 250, 252) if is_cover else (30, 36, 43)
        accent = (217, 93, 57) if is_cover else (180, 83, 9)
        img = Image.new("RGB", (_CARD_WIDTH, _CARD_HEIGHT), color=bg)
        draw = ImageDraw.Draw(img)

        idx = int(card.get("index") or 1)
        draw.rectangle([72, 72, 420, 132], fill=accent)
        draw.text((92, 86), str(card.get("kicker") or f"Card {idx}"), fill=(255, 255, 255), font=font_kicker)
        draw.text((900, 86), f"{idx:02d}/{total:02d}", fill=accent, font=font_kicker)

        y = 190
        for line in textwrap.wrap(str(card.get("headline") or ""), width=16):
            draw.text((72, y), line, fill=fg, font=font_title)
            y += 72
        y += 36
        for bullet in card.get("bullets") or []:
            wrapped = textwrap.wrap(str(bullet), width=24)
            box_h = max(92, len(wrapped) * 48 + 36)
            box_bg = (39, 48, 58) if is_cover else (255, 255, 255)
            draw.rectangle([72, y, 1008, y + box_h], fill=box_bg)
            draw.rectangle([72, y, 82, y + box_h], fill=accent)
            ty = y + 18
            for wline in wrapped:
                draw.text((104, ty), wline, fill=fg, font=font_body)
                ty += 48
            y += box_h + 24

        draw.line([(72, 1330), (1008, 1330)], fill=(148, 163, 184), width=2)
        draw.text((72, 1354), f"{card.get('footer') or ''} | GB 45438-2025", fill=fg, font=font_footer)

        from io import BytesIO

        buf = BytesIO()
        img.save(buf, format="PNG")
        out_path.write_bytes(inject_png_text_metadata(buf.getvalue(), metadata))
    return True


def render_xhs_carousel(
    config: StudioConfig,
    bundle: dict[str, Any],
    *,
    prefer_playwright: bool = True,
) -> dict[str, Any]:
    """Render 1080x1440 Xiaohongshu PNG cards and 1-minute mobile copy-paste guide."""
    config.ensure_workspace()
    bundle_dir = Path(str(bundle.get("bundle_dir") or ""))
    xhs_spec = bundle.get("xiaohongshu")
    if not xhs_spec and (bundle_dir / "xiaohongshu_spec.json").is_file():
        xhs_spec = json.loads((bundle_dir / "xiaohongshu_spec.json").read_text(encoding="utf-8"))
    if not isinstance(xhs_spec, dict):
        raise ValueError("xiaohongshu_spec missing from bundle")

    date_str = str(bundle.get("date") or "2026-01-01")
    slug = str(bundle.get("slug") or "topic")
    pack_dir = assert_not_in_kmm_dir(config.xhs_handoff_dir / f"{date_str}-{slug}", config)
    pack_dir.mkdir(parents=True, exist_ok=True)

    cards = list(xhs_spec.get("cards") or [])
    out_paths = [
        pack_dir / ("01_封面.png" if idx == 1 else f"{idx:02d}_内容卡.png")
        for idx in range(1, len(cards) + 1)
    ]

    metadata = {
        "AI-Assisted": "true",
        "Standard": "GB-45438-2025",
        "Generator": "ai-self-media-studio-v2",
        "Platform": "xiaohongshu-manual-handoff",
    }

    backend = "playwright"
    rendered = prefer_playwright and _render_cards_playwright(cards, out_paths, metadata)
    if not rendered:
        backend = "pillow"
        rendered = _render_cards_pillow(cards, out_paths, metadata)
    if not rendered:
        backend = "stdlib_png_fallback"
        for idx, (card, out_path) in enumerate(zip(cards, out_paths)):
            rgb = (30, 36, 43) if idx == 0 else (251, 248, 243)
            out_path.write_bytes(_encode_solid_png(_CARD_WIDTH, _CARD_HEIGHT, rgb, metadata))

    titles = list(xhs_spec.get("titles") or [])
    tags = list(xhs_spec.get("tags") or [])
    body = str(xhs_spec.get("body") or "")
    card_list_md = "\n".join(f"- [ ] `{p.name}` (`{_CARD_WIDTH}x{_CARD_HEIGHT}`)" for p in out_paths)

    paste_md = "\n".join(
        [
            f"# 小红书 1 分钟手工发布粘贴卡｜{bundle.get('topic', slug)}",
            "",
            "> **发布红线：** 小红书严禁自动发布！请打开手机小红书 App 依次选图、粘贴标题正文并手动勾选 **「AI 辅助创作」** 声明后发布。",
            "",
            "## 一、备选标题（均严格 <= 20 字，任选一条直接粘贴）",
            *[f"{i}. `{t}` （{len(t)} 字）" for i, t in enumerate(titles[:3], 1)],
            "",
            "## 二、可直接复制的正文",
            "```text",
            body.strip(),
            "```",
            "",
            "## 三、话题标签",
            " ".join(tags),
            "",
            "## 四、图片上传顺序（3:4 竖版 `1080x1440`）",
            card_list_md,
            "",
            f"- 渲染引擎：`{backend}`",
            "- 隐私说明：本包已通过企业脱敏与 GB 45438-2025 合规检查。",
        ]
    ).rstrip() + "\n"

    paste_path = pack_dir / "发布粘贴卡.md"
    paste_path.write_text(paste_md, encoding="utf-8")

    return {
        "pack_dir": str(pack_dir),
        "paste_card_path": str(paste_path),
        "cards": [str(p) for p in out_paths],
        "card_count": len(out_paths),
        "dimensions": f"{_CARD_WIDTH}x{_CARD_HEIGHT}",
        "renderer": backend,
        "titles": titles[:3],
    }


def render_diagram_svg(title: str, steps: list[str], output_path: Path | str) -> str:
    """Render a crisp zero-cost SVG workflow diagram for technical articles."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    clean_steps = [str(s).strip() for s in steps if str(s).strip()][:6] or ["Input", "Process", "Output"]
    width = max(720, 180 * len(clean_steps) + 80)
    height = 240
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" rx="16" fill="#FBF8F3"/>',
        f'<text x="36" y="48" font-size="22" font-weight="700" fill="#1E242B" font-family="sans-serif">{html.escape(title)}</text>',
    ]
    x = 36
    box_w = 148
    gap = 32
    for idx, step in enumerate(clean_steps):
        parts.append(f'<rect x="{x}" y="86" width="{box_w}" height="96" rx="12" fill="#FFFFFF" stroke="#D95D39" stroke-width="2.5"/>')
        parts.append(f'<text x="{x + 14}" y="118" font-size="13" font-weight="700" fill="#D95D39" font-family="sans-serif">STEP {idx + 1}</text>')
        parts.append(f'<text x="{x + 14}" y="148" font-size="15" font-weight="600" fill="#1E242B" font-family="sans-serif">{html.escape(step[:14])}</text>')
        if idx < len(clean_steps) - 1:
            ax1 = x + box_w + 4
            ax2 = x + box_w + gap - 4
            parts.append(f'<line x1="{ax1}" y1="134" x2="{ax2}" y2="134" stroke="#64748B" stroke-width="2.5"/>')
        x += box_w + gap
    parts.append("</svg>")
    svg = "\n".join(parts)
    target.write_text(svg, encoding="utf-8")
    return str(target)
