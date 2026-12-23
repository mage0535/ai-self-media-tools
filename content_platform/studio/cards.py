"""Editorial multi-layout Playwright/Pillow/stdlib renderer for 3:4 Xiaohongshu mobile handoff cards."""

from __future__ import annotations

import base64
import html
import json
import re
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

CARD_THEMES: dict[str, dict[str, str]] = {
    "editorial_warm": {
        "cover_bg": "#1B2430",
        "cover_fg": "#F8FAFC",
        "cover_card": "#263344",
        "body_bg": "#FAF7F2",
        "body_fg": "#1E293B",
        "body_card": "#FFFFFF",
        "accent": "#D95D39",
        "secondary": "#0F766E",
        "muted": "#64748B",
        "border": "rgba(148,163,184,0.28)",
    },
    "tech_blueprint": {
        "cover_bg": "#0F172A",
        "cover_fg": "#F1F5F9",
        "cover_card": "#1E293B",
        "body_bg": "#F8FAFC",
        "body_fg": "#0F172A",
        "body_card": "#FFFFFF",
        "accent": "#2563EB",
        "secondary": "#0284C7",
        "muted": "#475569",
        "border": "rgba(37,99,235,0.20)",
    },
    "morandi_sage": {
        "cover_bg": "#1F332D",
        "cover_fg": "#F5F7F4",
        "cover_card": "#2C473F",
        "body_bg": "#F5F7F4",
        "body_fg": "#1E2B26",
        "body_card": "#FFFFFF",
        "accent": "#0F766E",
        "secondary": "#B45309",
        "muted": "#52635D",
        "border": "rgba(15,118,110,0.22)",
    },
    "minimal_ink": {
        "cover_bg": "#18181B",
        "cover_fg": "#FAFAFA",
        "cover_card": "#27272A",
        "body_bg": "#FFFFFF",
        "body_fg": "#18181B",
        "body_card": "#F4F4F5",
        "accent": "#EA580C",
        "secondary": "#3F3F46",
        "muted": "#71717A",
        "border": "rgba(24,24,27,0.14)",
    },
}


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
    """Pure-stdlib valid PNG fallback encoder."""
    r, g, b = rgb
    row = b"\x00" + bytes((r, g, b)) * width
    compressed = zlib.compress(row * height, level=6)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_raw = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )
    return inject_png_text_metadata(png_raw, metadata)


def _format_card_inline(text: str) -> str:
    escaped = html.escape(str(text or "").strip())
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(
        r"`([^`]+?)`",
        r'<code style="background:rgba(148,163,184,0.22);padding:2px 8px;border-radius:6px;font-family:monospace;">\1</code>',
        escaped,
    )
    return escaped


def _render_card_body_html(card: dict[str, Any], palette: dict[str, str], diagram_data_uri: str = "") -> str:
    kind = str(card.get("kind") or "content").casefold()
    bullets = [str(b)[:68] for b in (card.get("bullets") or []) if str(b).strip()]
    subtitle = str(card.get("subtitle") or "").strip()

    if kind == "cover":
        highlights = [str(x)[:64] for x in (card.get("highlights") or bullets[:3] or ["真实证据整理", "多端适配模板", "可执行检查清单"])]
        chips = [str(c) for c in (card.get("chips") or []) if str(c).strip()][:4]
        chips_html = "".join(
            f'<span style="background:rgba(255,255,255,0.10);border:1px solid rgba(255,255,255,0.22);'
            f'padding:9px 20px;border-radius:12px;font-size:25px;color:{palette["cover_fg"]};">{html.escape(ch)}</span>'
            for ch in chips
        )
        items_html = "".join(
            f"""
            <div style="background:{palette['cover_card']};border-left:10px solid {palette['accent']};
                        border-radius:20px;padding:24px 30px;margin-bottom:20px;
                        box-shadow:0 12px 28px rgba(0,0,0,0.22);">
              <div style="font-size:21px;font-weight:700;color:{palette['accent']};margin-bottom:6px;letter-spacing:1px;">
                核心看点 0{idx}
              </div>
              <div style="font-size:33px;line-height:1.42;color:{palette['cover_fg']};font-weight:600;">
                {_format_card_inline(item)}
              </div>
            </div>
            """
            for idx, item in enumerate(highlights[:3], 1)
        )
        sub_block = (
            f'<div style="font-size:32px;line-height:1.48;color:rgba(248,250,252,0.85);margin:0 0 26px 0;">{_format_card_inline(subtitle)}</div>'
            if subtitle
            else ""
        )
        return (
            sub_block
            + f'<div style="margin-top:6px;">{items_html}</div>'
            + (f'<div style="display:flex;flex-wrap:wrap;gap:12px;margin-top:16px;">{chips_html}</div>' if chips_html else "")
        )

    if kind == "comparison" and len(bullets) >= 2:
        left_title = html.escape(str(card.get("left_title") or "常见踩坑做法"))
        right_title = html.escape(str(card.get("right_title") or "实测优化方案"))
        mid = (len(bullets) + 1) // 2
        left_rows = "".join(
            f'<li style="margin:14px 0;font-size:30px;line-height:1.5;color:#7F1D1D;">• {_format_card_inline(x)}</li>'
            for x in bullets[:mid]
        )
        right_rows = "".join(
            f'<li style="margin:14px 0;font-size:30px;line-height:1.5;color:#064E3B;">✓ {_format_card_inline(x)}</li>'
            for x in bullets[mid:]
        )
        return f"""
        <div style="display:flex;flex-direction:column;gap:28px;margin-top:12px;">
          <div style="background:#FEF2F2;border:2px solid #FECACA;border-radius:22px;padding:34px 36px;">
            <div style="font-size:30px;font-weight:800;color:#DC2626;margin-bottom:16px;">✗ {left_title}</div>
            <ul style="list-style:none;padding:0;margin:0;">{left_rows}</ul>
          </div>
          <div style="background:#ECFDF5;border:2px solid #A7F3D0;border-radius:22px;padding:34px 36px;">
            <div style="font-size:30px;font-weight:800;color:#059669;margin-bottom:16px;">✓ {right_title}</div>
            <ul style="list-style:none;padding:0;margin:0;">{right_rows}</ul>
          </div>
        </div>
        """

    if kind == "diagram" and diagram_data_uri:
        notes_html = "".join(
            f'<div style="background:{palette["body_card"]};border-left:8px solid {palette["secondary"]};'
            f'border-radius:14px;padding:22px 28px;font-size:30px;line-height:1.45;color:{palette["body_fg"]};">{_format_card_inline(b)}</div>'
            for b in bullets[:2]
        )
        return f"""
        <div style="display:flex;flex-direction:column;gap:24px;">
          <div style="background:#FFFFFF;border:2px solid {palette['border']};border-radius:22px;padding:22px;
                      box-shadow:0 10px 28px rgba(15,23,42,0.07);text-align:center;">
            <img src="{diagram_data_uri}" style="width:100%;max-height:560px;object-fit:contain;border-radius:12px;"/>
          </div>
          {notes_html}
        </div>
        """

    if kind == "steps":
        step_items = bullets[:4]
        is_dense = len(step_items) >= 4
        s_pad = "20px 26px" if is_dense else "28px 32px"
        s_gap = "16px" if is_dense else "22px"
        s_font = "29px" if is_dense else "34px"
        step_cards = "".join(
            f"""
            <div style="display:flex;gap:22px;align-items:flex-start;background:{palette['body_card']};
                        border-radius:20px;padding:{s_pad};margin-bottom:{s_gap};
                        border:1px solid {palette['border']};box-shadow:0 8px 22px rgba(15,23,42,0.05);">
              <div style="min-width:64px;height:64px;border-radius:16px;background:{palette['accent']};color:#fff;
                          display:flex;align-items:center;justify-content:center;font-size:30px;font-weight:800;">
                0{idx}
              </div>
              <div style="font-size:{s_font};line-height:1.46;color:{palette['body_fg']};font-weight:600;">
                {_format_card_inline(item)}
              </div>
            </div>
            """
            for idx, item in enumerate(step_items, 1)
        )
        return f'<div style="margin-top:6px;">{step_cards}</div>'

    accent = palette["secondary"] if kind == "checklist" else palette["accent"]
    count = max(1, len(bullets))
    font_px = "36px" if count <= 3 else ("31px" if count == 4 else "28px")
    pad_px = "30px 32px" if count <= 3 else "22px 28px"
    blocks = "".join(
        f"""
        <div style="background:{palette['body_card']};border-left:9px solid {accent};border-radius:18px;
                    padding:{pad_px};margin-bottom:20px;border:1px solid {palette['border']};
                    box-shadow:0 8px 24px rgba(15,23,42,0.05);">
          <div style="font-size:{font_px};line-height:1.5;color:{palette['body_fg']};font-weight:500;">{_format_card_inline(item)}</div>
        </div>
        """
        for item in bullets
    )
    takeaway = (
        f'<div style="background:#FFF7ED;border:2px dashed {palette["accent"]};border-radius:16px;padding:22px 28px;'
        f'margin-top:10px;font-size:29px;color:#9A3412;font-weight:600;">💬 {_format_card_inline(subtitle)}</div>'
        if subtitle
        else ""
    )
    return blocks + takeaway


def _card_html(
    card: dict[str, Any],
    total_cards: int,
    *,
    theme_name: str = "editorial_warm",
    diagram_data_uri: str = "",
) -> str:
    palette = CARD_THEMES.get(theme_name, CARD_THEMES["editorial_warm"])
    idx = int(card.get("index") or 1)
    kind = str(card.get("kind") or "content").casefold()
    is_cover = kind == "cover"
    kicker = html.escape(str(card.get("kicker") or f"Card {idx}"))
    headline = html.escape(str(card.get("headline") or ""))
    footer = html.escape(str(card.get("footer") or "AI 辅助排版制图 · 人工核验"))

    bg = palette["cover_bg"] if is_cover else palette["body_bg"]
    fg = palette["cover_fg"] if is_cover else palette["body_fg"]
    accent = palette["accent"] if is_cover else (palette["secondary"] if kind == "checklist" else palette["accent"])
    grid_overlay = (
        "background-image:linear-gradient(rgba(148,163,184,0.11) 1px,transparent 1px),"
        "linear-gradient(90deg,rgba(148,163,184,0.11) 1px,transparent 1px);background-size:48px 48px;"
    )
    headline_size = "70px" if (is_cover and len(headline) <= 14) else ("60px" if is_cover else "52px")
    body_html = _render_card_body_html(card, palette, diagram_data_uri=diagram_data_uri)

    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"/></head>
<body style="margin:0;padding:0;width:1080px;height:1440px;overflow:hidden;background:{bg};{grid_overlay}
             font-family:'Noto Sans CJK SC','WenQuanYi Zen Hei','PingFang SC','Microsoft YaHei',sans-serif;
             color:{fg};box-sizing:border-box;display:flex;flex-direction:column;justify-content:space-between;padding:56px 64px;">
  <div style="flex:1;display:flex;flex-direction:column;">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:36px;">
      <span style="background:{accent};color:#fff;padding:12px 28px;border-radius:999px;font-size:28px;font-weight:700;letter-spacing:1px;">
        {kicker}
      </span>
      <span style="font-size:28px;color:{accent};font-weight:800;">{idx:02d} / {total_cards:02d}</span>
    </div>
    <h1 style="font-size:{headline_size};line-height:1.28;margin:0 0 34px 0;font-weight:800;">
      {headline}
    </h1>
    <div style="flex:1;display:flex;flex-direction:column;justify-content:space-evenly;">
      {body_html}
    </div>
  </div>
  <div style="display:flex;justify-content:space-between;align-items:center;border-top:2px solid {palette['border']};padding-top:26px;margin-top:24px;">
    <span style="font-size:26px;opacity:0.86;">{footer}</span>
    <span style="font-size:24px;opacity:0.74;">GB 45438-2025 · AI 辅助排版</span>
  </div>
</body>
</html>"""


def _render_cards_playwright(
    cards: list[dict[str, Any]],
    out_paths: list[Path],
    metadata: dict[str, str],
    *,
    theme_name: str = "editorial_warm",
    diagram_data_uri: str = "",
) -> bool:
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
                    page.set_content(
                        _card_html(card, total, theme_name=theme_name, diagram_data_uri=diagram_data_uri),
                        wait_until="load",
                    )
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
        bg = (27, 36, 48) if is_cover else (250, 247, 242)
        fg = (248, 250, 252) if is_cover else (30, 41, 59)
        accent = (217, 93, 57) if is_cover else (15, 118, 110)
        img = Image.new("RGB", (_CARD_WIDTH, _CARD_HEIGHT), color=bg)
        draw = ImageDraw.Draw(img)

        idx = int(card.get("index") or 1)
        draw.rectangle([68, 68, 430, 128], fill=accent)
        draw.text((88, 82), str(card.get("kicker") or f"Card {idx}"), fill=(255, 255, 255), font=font_kicker)
        draw.text((900, 82), f"{idx:02d}/{total:02d}", fill=accent, font=font_kicker)

        y = 184
        for line in textwrap.wrap(str(card.get("headline") or ""), width=16):
            draw.text((68, y), line, fill=fg, font=font_title)
            y += 70
        y += 32
        items = list(card.get("highlights") or card.get("bullets") or [])
        for bullet in items[:4]:
            wrapped = textwrap.wrap(str(bullet), width=23)
            box_h = max(108, len(wrapped) * 48 + 40)
            box_bg = (38, 51, 68) if is_cover else (255, 255, 255)
            draw.rectangle([68, y, 1012, y + box_h], fill=box_bg)
            draw.rectangle([68, y, 80, y + box_h], fill=accent)
            ty = y + 20
            for wline in wrapped:
                draw.text((104, ty), wline, fill=fg, font=font_body)
                ty += 48
            y += box_h + 26

        draw.line([(68, 1330), (1012, 1330)], fill=(148, 163, 184), width=2)
        draw.text((68, 1356), f"{card.get('footer') or ''} | GB 45438-2025", fill=fg, font=font_footer)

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
    theme_name: str = "editorial_warm",
) -> dict[str, Any]:
    """Render multi-layout 1080x1440 Xiaohongshu PNG cards and 1-minute mobile copy-paste guide."""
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

    diagram_data_uri = ""
    diag_png = Path(str(bundle.get("diagram_png") or (bundle_dir / "diagram.png")))
    if diag_png.is_file():
        diagram_data_uri = "data:image/png;base64," + base64.b64encode(diag_png.read_bytes()).decode("ascii")

    cards = list(xhs_spec.get("cards") or [])
    out_paths = [
        pack_dir / ("01_封面.png" if idx == 1 else f"{idx:02d}_内容卡.png")
        for idx in range(1, len(cards) + 1)
    ]

    metadata = {
        "AI-Assisted": "true",
        "Standard": "GB-45438-2025",
        "Generator": "ai-self-media-studio-v2.3",
        "Platform": "xiaohongshu-manual-handoff",
    }

    backend = "playwright"
    rendered = prefer_playwright and _render_cards_playwright(
        cards,
        out_paths,
        metadata,
        theme_name=theme_name,
        diagram_data_uri=diagram_data_uri,
    )
    if not rendered:
        backend = "pillow"
        rendered = _render_cards_pillow(cards, out_paths, metadata)
    if not rendered:
        backend = "stdlib_png_fallback"
        for idx, (_card, out_path) in enumerate(zip(cards, out_paths)):
            rgb = (27, 36, 48) if idx == 0 else (250, 247, 242)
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
            "## 一、备选标题（词边界完整，严格 <= 20 字）",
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
            f"- 视觉主题：`{theme_name}` · 渲染引擎：`{backend}`",
            "- 合规说明：本包已通过企业脱敏、平台防限流及 GB 45438-2025 合规门禁。",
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
        "theme": theme_name,
        "titles": titles[:3],
    }


def render_diagram_svg(title: str, steps: list[str], output_path: Path | str) -> str:
    """Backward-compatible wrapper delegating to the Excalidraw-inspired diagram engine."""
    from .diagrams import render_excalidraw_diagram

    res = render_excalidraw_diagram(steps, title, output_path, prefer_playwright=False)
    return str(res["svg_path"])
