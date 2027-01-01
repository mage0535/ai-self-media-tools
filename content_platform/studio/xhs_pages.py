"""Xiaohongshu pages built from whole blocks. The content decides whether there are 5, 6 or 7 cards.

Two pilot skeletons: `qa_checklist` (questions with an answer and a check) and `diptych` (two real
photographs side by side). Nothing here adds a flowchart or repeats the cover. The browser measures
every block after its fonts have loaded, and a block is never split, shrunk or cut to fit.

An operator supplies photographs for a diptych in `<workspace>/scene_media/xiaohongshu/<topic slug>/media.json`:

    {"schema_version": 2, "pairs": [{"shows": "整理前后的同一张桌面",
      "photos": [{"file": "a.jpg", "label": "整理前", "rights": {...}}, {"file": "b.jpg", "label": "整理后", "rights": {...}}]}]}
"""
from __future__ import annotations

import base64
import html
import json
from io import BytesIO
from pathlib import Path

from .runtime import assert_in_workspace, atomic_write_bytes, slugify

QA, DIPTYCH = "qa_checklist", "diptych"
SKELETONS = (QA, DIPTYCH)
WIDTH, HEIGHT = 1080, 1440
PHOTO = (952, 600)
MIN_CARDS, MAX_CARDS = 5, 7
_GAP = 30
_QUESTIONS, _CHECKS = 6, 4
# What a reader sees, block by block. File names and numbers are not copy.
_TEXT = {"qa": ("question", "answer", "check"), "pair": ("title", "left", "right", "note"), "checks": ("title", "items")}
_BASE = {"body": 650, "cover_headline": 16, "cover_subtitle": 22, "cover_kicker": 12, "cover_footer": 16,
         **{f"{key}_{i}": limit for key, limit in (("title", 20), ("tag", 30)) for i in range(1, 4)},
         "checklist_title": 16, **{f"checklist_{i}": 30 for i in range(1, _CHECKS + 1)}}


def load_pairs(config, topic):
    """Operator photographs with their rights, in order. Empty when there are none."""
    from .scene_media import SCHEMA, rights
    from PIL import Image
    from . import art_pixels

    folder = config.workspace_dir / "scene_media" / "xiaohongshu" / slugify(topic)
    manifest = folder / "media.json"
    if not manifest.exists():
        return []
    if manifest.is_symlink() or folder.is_symlink() or assert_in_workspace(manifest, config).stat().st_size > 200_000:
        raise ValueError("scene_media_invalid")
    try:
        data = json.loads(manifest.read_bytes())
        pairs = data["pairs"]
        if data["schema_version"] != SCHEMA or not isinstance(pairs, list) or not 3 <= len(pairs) <= 5:
            raise ValueError
        found, seen = [], set()
        for pair in pairs:
            photos = pair["photos"]
            if not _valid(pair["shows"], 60) or len(photos) != 2 or not all(_valid(p["label"], 12) for p in photos):
                raise ValueError
            row = dict(shows=pair["shows"].strip(), photos=[])
            for item in photos:
                if Path(item["file"]).name != item["file"]:
                    raise ValueError
                path = folder / item["file"]
                if path.is_symlink() or not assert_in_workspace(path, config).is_file():
                    raise ValueError
                with Image.open(path) as image:
                    art_pixels.photo(image.convert("RGB"))
                raw = path.read_bytes()
                if raw in seen:
                    raise ValueError
                seen.add(raw)
                row["photos"].append(dict(path=str(path), label=item["label"].strip(),
                                          rights=rights("real_photo", item.get("rights"))))
            found.append(row)
    except (KeyError, TypeError, OSError) as exc:
        raise ValueError("scene_media_invalid") from exc
    return found


def slots(pairs=()):
    """The flat fields a writer fills, each with its length limit."""
    if pairs:
        return {**_BASE, **{f"pair_{i}_{k}": n for i in range(1, len(pairs) + 1) for k, n in (("title", 18), ("note", 84))}}
    return {**_BASE, **{f"qa_{i}_{k}": n for i in range(1, _QUESTIONS + 1)
                        for k, n in (("question", 24), ("answer", 84), ("check", 34))}}


def brief(pairs=()):
    shared = "cover 是封面：headline 写核心标题，subtitle 补充具体价值，kicker 写栏目，footer 写简短提示。"
    closing = "checklist 是最后的核查清单，title 写清单名，每条是读者能立刻照做的一个动作。"
    if pairs:
        rows = "；".join(f"第{i}组：{p['shows']}（左图 {p['photos'][0]['label']}，右图 {p['photos'][1]['label']}）"
                        for i, p in enumerate(pairs, 1))
        return (shared + "每组实拍对照配一个 title 和一段 note，note 用45到84字说清两张照片的差别和判断办法。"
                "只写照片里确实看得到的内容。" + rows + "。" + closing)
    return (shared + "qa 是读者真会问的六个小问题：question 用读者的口气提问，answer 用45到84字直接回答并给出做法，"
            "check 写一句怎么核对结果。六个问题各讲一件事，不要重复。" + closing)


def assemble(filled, pairs=()):
    """Blocks in reading order. Pages are decided later by measurement, not by the writer."""
    def series(name, n):
        return [filled[f"{name}_{i}"] for i in range(1, n + 1)]
    if pairs:
        blocks = [dict(type="pair", title=filled[f"pair_{i}_title"], note=filled[f"pair_{i}_note"],
                       left=p["photos"][0]["label"], right=p["photos"][1]["label"], photo=f"pair-{i:02}.png")
                  for i, p in enumerate(pairs, 1)]
    else:
        blocks = [dict(type="qa", **{k: filled[f"qa_{i}_{k}"] for k in _TEXT["qa"]}) for i in range(1, _QUESTIONS + 1)]
    blocks.append(dict(type="checks", title=filled["checklist_title"], items=series("checklist", _CHECKS)))
    cover = dict(kind="cover", index=1, **{k: filled[f"cover_{k}"] for k in ("headline", "subtitle", "kicker", "footer")})
    return dict(titles=series("title", 3), body=filled["body"], tags=series("tag", 3),
                skeleton=DIPTYCH if pairs else QA, cards=[cover], blocks=blocks)


def _valid(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and "\n" not in value.strip()


def _valid_block(block):
    if not isinstance(block, dict):
        return False
    limits = {"qa": dict(question=24, answer=84, check=34), "pair": dict(title=18, note=84, left=12, right=12),
              "checks": dict(title=16)}.get(block.get("type"))
    if limits is None or not all(_valid(block.get(k), n) for k, n in limits.items()):
        return False
    if block["type"] == "pair":
        return isinstance(block.get("photo"), str) and Path(block["photo"]).name == block["photo"]
    if block["type"] == "checks":
        items = block.get("items")
        return isinstance(items, list) and 3 <= len(items) <= 6 and all(_valid(v, 30) for v in items)
    return True


def valid(data):
    """Either unpaginated blocks beside a cover, or finished pages. Never both."""
    cards, skeleton = data.get("cards"), data.get("skeleton")
    if skeleton not in SKELETONS or not isinstance(cards, list) or not cards or not isinstance(cards[0], dict):
        return False
    cover = cards[0]
    if cover.get("kind") != "cover" or not all(
            _valid(cover.get(k), n) for k, n in (("headline", 20), ("subtitle", 28), ("kicker", 20), ("footer", 20))):
        return False
    if "blocks" in data:
        blocks = data["blocks"]
        if len(cards) != 1 or not isinstance(blocks, list):
            return False
    else:
        if not MIN_CARDS <= len(cards) <= MAX_CARDS:
            return False
        blocks = []
        for i, card in enumerate(cards[1:], 2):
            if (not isinstance(card, dict) or card.get("kind") != "page" or card.get("index") != i
                    or not isinstance(card.get("blocks"), list) or not card["blocks"]):
                return False
            blocks += card["blocks"]
    if not all(map(_valid_block, blocks)):
        return False
    kinds = {b["type"] for b in blocks}
    return kinds <= ({"pair", "checks"} if skeleton == DIPTYCH else {"qa", "checks"}) and len(kinds) == 2


def copy(block):
    """Every string of one block that a reader sees."""
    return [part for key in _TEXT[block["type"]]
            for part in (block[key] if isinstance(block[key], list) else [block[key]])]


_CSS = """
*{box-sizing:border-box;margin:0}
body{width:1080px;height:1440px;padding:56px 64px;overflow:hidden;
background:linear-gradient(155deg,var(--bg) 8%,color-mix(in srgb,var(--bg) 72%,var(--acc)) 100%);color:var(--fg);position:relative;
font-family:'Noto Sans CJK SC','WenQuanYi Zen Hei','PingFang SC','Microsoft YaHei',sans-serif;overflow-wrap:anywhere}
.top{height:64px;display:flex;align-items:center;font-size:28px;font-weight:700;color:var(--acc)}
main{height:1156px;margin-top:22px;display:flex;flex-direction:column;gap:30px;justify-content:space-evenly}
.blk{width:952px;flex:none}
.badges{position:absolute;right:64px;bottom:44px;display:flex;gap:18px;align-items:center;font-size:24px}
.badges b{background:var(--acc);color:#fff;border-radius:10px;padding:7px 16px;font-size:26px}
.qa{background:var(--card);border:1px solid var(--bdr);border-radius:24px;padding:36px 40px}
.qa h2{font-size:42px;line-height:1.36;padding-left:64px;position:relative}
.qa h2:before{content:"问";position:absolute;left:0;top:4px;width:48px;height:48px;border-radius:12px;background:var(--acc);color:#fff;font-size:28px;line-height:48px;text-align:center}
.qa p{font-size:34px;line-height:1.62;margin-top:20px}
.qa .ck{font-size:30px;line-height:1.5;margin-top:22px;padding-top:20px;border-top:2px dashed var(--bdr);color:var(--sec);font-weight:700}
.pair{padding:10px 0}.pair h2{font-size:46px;line-height:1.34;margin-bottom:24px}.pair img{display:block;width:952px;height:600px}
.lb{display:flex;gap:24px;margin-top:16px;font-size:30px;font-weight:700;color:var(--acc)}.lb span{width:464px;text-align:center}
.pair p{font-size:34px;line-height:1.6;margin-top:22px}
.checks{border:3px solid var(--acc);border-radius:24px;padding:34px 40px}
.checks h2{font-size:42px;line-height:1.34;margin-bottom:10px}
.checks li{list-style:none;font-size:34px;line-height:1.5;padding:16px 0 16px 62px;position:relative}
.checks li:before{content:"";position:absolute;left:4px;top:24px;width:32px;height:32px;border:4px solid var(--acc);border-radius:8px}
"""


def _block(block, photos):
    def text(key):
        return html.escape(block[key])
    if block["type"] == "qa":
        return (f'<section class="blk qa"><h2>{text("question")}</h2><p>{text("answer")}</p>'
                f'<div class="ck">核对：{text("check")}</div></section>')
    if block["type"] == "pair":
        uri = "data:image/png;base64," + base64.b64encode(photos[block["photo"]]).decode("ascii")
        return (f'<section class="blk pair"><h2>{text("title")}</h2><img src="{uri}"/>'
                f'<div class="lb"><span>{text("left")}</span><span>{text("right")}</span></div><p>{text("note")}</p></section>')
    items = "".join(f"<li>{html.escape(item)}</li>" for item in block["items"])
    return f'<section class="blk checks"><h2>{text("title")}</h2><ul style="padding:0">{items}</ul></section>'


def page_html(blocks, index, total, *, kicker="", theme_name="editorial_warm", photos=None):
    from .cards import CARD_THEMES

    pal = CARD_THEMES.get(theme_name, CARD_THEMES["editorial_warm"])
    css = (f":root{{--bg:{pal['body_bg']};--fg:{pal['body_fg']};--card:{pal['body_card']};--acc:{pal['accent']};"
           f"--sec:{pal['secondary']};--bdr:{pal['border']}}}" + _CSS)
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/><style>{css}</style></head><body>'
            f'<div class="top">{html.escape(kicker)}</div><main>{"".join(_block(b, photos or {}) for b in blocks)}</main>'
            f'<div class="badges"><span>AI 辅助排版</span><b>{index:02d}/{total:02d}</b></div></body></html>')


def _open(page, text):
    page.set_content(text, wait_until="load")
    page.evaluate("async()=>{await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode()))}")


def split(heights, limit, low=MIN_CARDS - 1, high=MAX_CARDS - 1):
    """Consecutive groups that fit, in as few pages as allowed, as even as they can be."""
    from functools import lru_cache

    if any(h > limit for h in heights):
        raise ValueError("xhs_block_too_tall")

    @lru_cache(None)
    def best(start, pages):
        if not pages:
            return (0, ()) if start == len(heights) else None
        found = None
        for end in range(start + 1, len(heights) + 1):
            used = sum(heights[start:end]) + _GAP * (end - start - 1)
            if used > limit:
                break
            rest = best(end, pages - 1)
            if rest and (found is None or (rest[0] + (limit - used) ** 2) <= found[0]):  # On a tie, fill earlier pages.
                found = (rest[0] + (limit - used) ** 2, (end - start, *rest[1]))
        return found

    for pages in range(low, high + 1):
        answer = best(0, pages)
        if answer:
            return list(answer[1])
    raise ValueError("xhs_page_count")


def paginate(data, photos=None):
    """Measure the real blocks, then replace them with whole pages."""
    from .media import run_in_browser

    blocks = data["blocks"]

    def measure(browser):
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        try:
            _open(page, page_html(blocks, 2, 5, photos=photos))
            return page.evaluate("()=>[[...document.querySelectorAll('.blk')].map(b=>b.getBoundingClientRect().height),"
                                 "document.querySelector('main').getBoundingClientRect().height]")
        finally:
            page.close()
    heights, room = run_in_browser(measure)
    if len(heights) != len(blocks):
        raise ValueError("xhs_page_count")
    cards, at = [data["cards"][0]], 0
    for count in split(tuple(heights), room):
        cards.append(dict(kind="page", index=len(cards) + 1, blocks=blocks[at:at + count]))
        at += count
    return {**{k: v for k, v in data.items() if k != "blocks"}, "cards": cards}


# Cut text, text outside its block, a block outside the page, and anything on the badges.
_AUDIT = """()=>{
 const r=e=>e.getBoundingClientRect(), out=(a,b)=>a.left<b.left-1||a.right>b.right+1||a.top<b.top-1||a.bottom>b.bottom+1;
 const main=r(document.querySelector('main')), bad=r(document.querySelector('.badges')), paper={left:0,top:0,right:1080,bottom:1440};
 const faults=[]; if(out(bad,paper)) faults.push('xhs_badge_cut');
 for(const b of document.querySelectorAll('.blk')){
  const box=r(b); if(out(box,main)) faults.push('xhs_block_cut');
  const walk=document.createTreeWalker(b,NodeFilter.SHOW_TEXT);
  const parts=[...b.querySelectorAll('img')].map(r);
  while(walk.nextNode()){const range=document.createRange(); range.selectNodeContents(walk.currentNode); parts.push(...range.getClientRects());}
  for(const p of parts){ if(out(p,box)) faults.push('xhs_text_cut');
   if(p.left<bad.right&&p.right>bad.left&&p.top<bad.bottom&&p.bottom>bad.top) faults.push('xhs_badge_overlap'); }
 }
 return [...new Set(faults)];}"""


def render(data, theme_name, photos=None):
    """Finished PNG bytes of every page after the cover. Any cut text or covered badge stops the pack."""
    from .media import run_in_browser

    cards = data["cards"]

    def draw(browser):
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        try:
            done = []
            for card in cards[1:]:
                _open(page, page_html(card["blocks"], card["index"], len(cards), kicker=cards[0]["kicker"],
                                      theme_name=theme_name, photos=photos))
                faults = page.evaluate(_AUDIT)
                if faults:
                    raise ValueError(faults[0])
                done.append(page.screenshot(type="png"))
            return done
        finally:
            page.close()
    return run_in_browser(draw)


def compose_pair(pair, output):
    """Both photographs in one picture, cropped but never retouched."""
    from PIL import Image, ImageOps
    from .media import inject_png_text_metadata
    from .poster import _picture_tag

    canvas, side = Image.new("RGB", PHOTO, "white"), (PHOTO[0] - 24) // 2
    for i, photo in enumerate(pair["photos"]):
        with Image.open(photo["path"]) as image:
            canvas.paste(ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), (side, PHOTO[1]),
                                      Image.Resampling.LANCZOS), (i * (side + 24), 0))
    raw = BytesIO()
    canvas.save(raw, "PNG")
    atomic_write_bytes(output, inject_png_text_metadata(
        raw.getvalue(), _picture_tag("real_photo", " and ".join(p["rights"]["author"] for p in pair["photos"]))))


def unread(image, blocks):
    """Blocks whose words cannot be read back from the finished picture. None when no reader is installed."""
    import re
    from ..cover_quality import _run_ocr

    words = "".join(part for block in blocks for part in copy(block))
    seen = _run_ocr(image, expected_text=words, page_mode=6)
    if not seen["available"]:
        return None
    clean = lambda text: re.sub(r"[\W_]+", "", text).casefold()
    page = clean("".join(w["text"] for w in seen["words"]))
    pairs = {page[i:i + 2] for i in range(len(page) - 1)}
    missing = []
    for block in blocks:
        for part in map(clean, copy(block)):
            # Two-character pieces survive a misread glyph. A cut line loses a whole run of them, always at the end.
            tail = part[-10:]
            want = [tail[i:i + 2] for i in range(len(tail) - 1)]
            if want and sum(w in pairs for w in want) < .5 * len(want):
                missing.append(part)
    return missing
