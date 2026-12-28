"""Typeset verbatim article evidence over the selected photograph."""
from __future__ import annotations

import base64
import html
import re

from .media import inject_png_text_metadata, render_html_batch
from .runtime import atomic_write_bytes


def _units(text):
    return sum(1 if ord(c) < 128 else 2 for c in text)


def extracts(text):
    """Return selectable source fragments. Code stays line-accurate, tables keep row order."""
    result = []
    fenced = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fenced = not fenced
            continue
        if not line or re.search(r"https?://", line):
            continue
        if fenced:
            kind, phrases = "代码", [line]
        elif line.startswith("|") and line.endswith("|"):
            if re.fullmatch(r"[\s|:-]+", line):
                continue
            kind, phrases = "表格", [line.strip("|").strip()]
        else:
            line = re.sub(r"^[-*]\s+", "", line.replace("`", "").replace("**", ""))
            kind, phrases = "原文", re.split(r"(?<=[。！？；])", line)
        for phrase in phrases:
            phrase = phrase.strip()
            if 4 <= _units(phrase) <= 108 and (kind, phrase) not in result:
                result.append((kind, phrase))
    return dict(enumerate(result, 1))


def select(entry, ids, comparison):
    options = entry["extracts"]
    if isinstance(ids, list) and all(type(i) is int and i in options for i in ids):
        selected = list(dict.fromkeys(ids))[:3]
        if len(selected) >= 2:
            return [options[i] for i in sorted(selected)]
    preferred = "表格" if comparison else "代码"
    selected = sorted(options, key=lambda i: options[i][0] != preferred)[:3]
    if len(selected) < 2:
        raise ValueError("section_evidence_insufficient")
    return [options[i] for i in sorted(selected)]


def render_panel(photo, path, heading, rows, comparison):
    image = base64.b64encode(photo.read_bytes()).decode("ascii")
    title = html.escape(heading)
    title_size = min(58, int(2700 / max(1, _units(heading))))
    if title_size < 28:
        raise ValueError("panel_title_too_long")
    panels = []
    cells = [[part.strip() for part in text.split("|")] for _, text in rows]
    columns = len(cells[0])
    tabular = (all(kind == "表格" for kind, _ in rows) and 2 <= columns <= 5
               and all(len(row) == columns and max(map(_units, row)) * columns <= 120 for row in cells))
    for i, (kind, text) in enumerate(rows):
        color = "#7df2db" if i != 1 else "#ffc278"
        size = 24 if _units(text) > 80 else 29 if _units(text) > 46 else 34
        if tabular:
            values = "".join(f"<b>{html.escape(cell)}</b>" for cell in cells[i])
            panels.append(f'<section class="table" style="--color:{color}">{values}</section>')
        else:
            panels.append(f'<section style="--color:{color}"><span>{kind}<br>0{i+1}</span>'
                          f'<div style="font-size:{size}px">{html.escape(text)}</div></section>')
    rubric = "对照阅读" if comparison else "技术拆解"
    page = f"""<!doctype html><meta charset="utf-8"><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#101a2a;color:white;
    font-family:"Noto Sans CJK SC",sans-serif}}
    main{{width:1600px;height:900px;padding:70px 75px;
    background:linear-gradient(90deg,#081828 0%,#0d2236ee 46%,#0d22361c 89%),
    url(data:image/png;base64,{image}) center/cover}}
    header{{font-size:24px;font-weight:700;color:#7df2db;letter-spacing:.12em}}
    h1{{font-size:{title_size}px;margin:24px 0 46px;line-height:1.25}}
    article{{display:grid;gap:24px;width:1010px}}
    section{{display:flex;align-items:center;gap:28px;min-height:154px;padding:16px 32px;
    background:#0d1f32ee;border-left:7px solid var(--color);border-radius:0 22px 22px 0}}
    span{{font:bold 22px/1.48 "Noto Sans CJK SC";color:var(--color);text-align:center;min-width:58px}}
    div{{font-family:"DejaVu Sans Mono","Noto Sans CJK SC",monospace;line-height:1.42;
    white-space:pre-wrap;overflow-wrap:anywhere;min-width:0}}
    .table{{gap:0;padding:16px 20px}} .table:first-child{{color:#7df2db}}
    .table b{{flex:1;min-width:0;padding:0 14px;font-size:24px;line-height:1.4;overflow-wrap:anywhere}}
    .table b+b{{border-left:1px solid #547889}}
    footer{{position:absolute;bottom:38px;left:75px;font-size:20px;letter-spacing:2px;color:#c1d0de}}
    </style><main><header>{rubric}　/　正文摘录</header><h1>{title}</h1>
    <article>{''.join(panels)}</article><footer>AI 辅助制图</footer></main>"""
    raw = render_html_batch([(page, 1600, 900, 1)])[0]
    atomic_write_bytes(path, inject_png_text_metadata(raw, {"AI-Assisted": "true", "Standard": "GB-45438-2025"}))
