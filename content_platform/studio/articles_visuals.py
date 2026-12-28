"""Bind editorial art direction, the exact reviewed image and the article section."""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image, ImageStat

from content_platform import article_illustrator, asset_cache, asset_semantic_review
from . import poster
from .diagrams import render_excalidraw_diagram
from .gates import AIComplianceGate, EnterprisePIIGate, PlatformComplianceGate
from .playbooks import get_playbook
from .runtime import assert_in_workspace, atomic_write_bytes, extract_json_object, get_logger

_LOG = get_logger("studio.articles_visuals")
_DIGEST = asset_semantic_review.digest
_ART = "16:9 editorial illustration. Tangible objects, directional light, precise detail. Zero text, letters, watermarks or logos."


def _sections(text):
    # Ignore headings inside fenced examples and do not insert into code or tables.
    matches = re.finditer(r"(?ms)^```[^\n]*\n.*?^```[ \t]*$|^##[ \t]+([^\n]+)$", text)
    points = [(m.start(), m[1].strip()) for m in matches if m[1]]
    sections = {}
    for i, (start, heading) in enumerate(points):
        end = points[i + 1][0] if i + 1 < len(points) else len(text)
        marker = text.find("\n---\n", start, end)
        if marker >= 0:
            end = marker
        excerpt = text[start:end].split("\n", 1)[-1].strip()
        if len(excerpt) >= 50 and not re.search("参考来源|参考文献|参考链接", heading):
            sections[i + 1] = {"heading": heading, "excerpt": excerpt[:650], "end": end}
    return sections


def _direction(request, config, title, text):
    sections = _sections(text)
    if len(sections) < 3:
        raise ValueError("insufficient_illustratable_sections")
    analysis = article_illustrator.analyze_article(title, text)
    anchors = [(s["section"], s["structure_type"], s["purpose"]) for s in analysis["section_image_map"]]
    source = {i: (s["heading"], s["excerpt"]) for i, s in sections.items()}
    prompt = (
        "根据文章的关键段落选择三个不同小节。用 JSON 返回一幅架构图和两幅英文插图指令。"
        "architecture 是适合画流程的小节编号，steps 是3至5个有具体技术含义的中文节点。"
        "pictures 第一个小节用实物解释概念，第二个小节画前后差异或两种实现路径对照。"
        "每个 prompt 用30至70个英文单词，清楚指定主体、位置关系、该小节独有的可视证据和光线。"
        "不要画文字、数字、标签、可读屏幕、水印或无关装饰。caption 为准确概括图意的中文短句。"
        '结构 {"architecture":1,"steps":["...","...","..."],'
        '"pictures":[{"section":2,"prompt":"...","caption":"..."},{"section":3,"prompt":"...","caption":"..."}]}。'
        f"\n标题：{title}\n小节：{json.dumps(source, ensure_ascii=False)}\n认知锚点：{json.dumps(anchors, ensure_ascii=False)}"
    )
    for _ in range(2):
        spec = extract_json_object(request(prompt, structured=True)) or {}
        idx, steps, pics = (spec.get(k) for k in ("architecture", "steps", "pictures"))
        if type(idx) is not int or idx not in sections or not isinstance(steps, list) or not 3 <= len(steps) <= 5:
            continue
        if not all(isinstance(s, str) and 1 <= len(s.strip()) <= 18 for s in steps):
            continue
        if not isinstance(pics, list) or len(pics) != 2 or not all(isinstance(p, dict) for p in pics):
            continue
        ids = [idx, *[p.get("section") for p in pics]]
        if not all(type(i) is int and i in sections for i in ids) or len(set(ids)) < 3:
            continue
        for pic in pics:
            if isinstance(pic.get("prompt"), str):
                pic["prompt"] = pic["prompt"].translate(str.maketrans("’‘“”–—", "''\x22\x22--"))
        if not all(isinstance(p.get("prompt"), str) and p["prompt"].isascii()
                   and 12 <= len(p["prompt"].split()) <= 120 and isinstance(p.get("caption"), str)
                   and re.fullmatch(r"[^\[\]\n<>]{3,70}", p["caption"]) for p in pics):
            continue
        visual = json.dumps(spec, ensure_ascii=False)
        if EnterprisePIIGate(config.pii_blocklist_file).audit(visual).passed and PlatformComplianceGate().audit(visual).passed:
            return sections, idx, steps, pics
    raise ValueError("invalid_illustration_plan")


def _pixels(path: Path, size=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing_artwork")
    with Image.open(path) as image:
        if image.format != "PNG" or (size and image.size != size):
            raise ValueError("unexpected_art_format")
        rgb = image.convert("RGB")
        if max(ImageStat.Stat(rgb).stddev) < 5:
            raise ValueError("flat_artwork")
        return _DIGEST(rgb.tobytes())


def _background(config, platform, topic, caption, prompt, path, reuse):
    key = asset_cache.build_cache_key("asset", {
        "platform": platform, "topic": topic, "section": caption, "prompt": prompt, "pipeline": "article-v4",
    })
    cache = assert_in_workspace(asset_cache.cache_path(config.workspace_dir / "illustration-cache", "asset", key, ".png"), config)
    if reuse and cache.is_file():
        atomic_write_bytes(path, cache.read_bytes())
        return cache, "cache"
    result = poster.background(config, platform, topic, prompt, path, skip_stock=not reuse)
    if not result.get("path") or Path(result["path"]).resolve() != path or path.is_symlink():
        raise ValueError("background_output_mismatch")
    return cache, str(result["source"])


def _semantic(config, path, topic, context, seen):
    pixels = _pixels(path)
    if pixels in seen:
        raise ValueError("duplicate_artwork")
    digest = _DIGEST(path.read_bytes())
    review = poster.review_relevance(config, path, topic, context)
    judgment = asset_semantic_review.validate(review)
    if (review.get("model") != "gpt-6.2-sol" or review.get("passed") is not True
            or judgment["score"] < 0.72 or _DIGEST(path.read_bytes()) != digest):
        raise ValueError("semantic_review_rejected")
    if not AIComplianceGate.verify_media_metadata_preserved(path)["ok"]:
        raise ValueError("missing_art_disclosure")
    seen.add(pixels)
    pii = EnterprisePIIGate(config.pii_blocklist_file)
    return {
        "path": str(path), "sha256": digest, "passed": True, "model": review.get("model", ""),
        **{k: pii.redact(v) if isinstance(v, str) else v for k, v in judgment.items()},
    }


def _prepare_diagram(request, config, folder, topic, steps, section, seen):
    path = folder / "diagram.png"
    context = "手绘架构图，应包含与小节相关、可辨认的中文流程节点和箭头。\n" + section["heading"] + "\n" + section["excerpt"]
    for attempt in range(2):
        render_excalidraw_diagram(steps, topic, path.with_suffix(".svg"), png_path=path)
        try:
            review = _semantic(config, path, topic, context, seen)
            break
        except ValueError:
            if attempt:
                raise
            feedback = ("先前的流程图未通过语义审核。按指定小节重新提炼3至5个清晰的短节点，"
                        "每个不超过16个汉字。仅返回 JSON，键名 steps，值为字符串数组。\n" + context)
            spec = extract_json_object(request(feedback, structured=True)) or {}
            revised = spec.get("steps")
            if (not isinstance(revised, list) or not 3 <= len(revised) <= 5 or revised == steps
                    or not all(isinstance(s, str) and 1 <= len(s.strip()) <= 16 for s in revised)
                    or not EnterprisePIIGate(config.pii_blocklist_file).audit(" ".join(revised)).passed
                    or not PlatformComplianceGate().audit(" ".join(revised)).passed):
                raise ValueError("diagram_revision_unusable") from None
            steps[:] = revised
    return dict(review, kind="architecture", section=section["heading"], source="diagram", caption="流程图 · " + steps[0] + "到" + steps[-1])


def illustrate(request, config, root, platform, title, topic, body):
    folder = assert_in_workspace(root / platform, config)
    folder.mkdir(exist_ok=False)
    book = get_playbook(platform)
    xhs = platform == "xiaohongshu"
    if xhs:
        steps = body["steps"]
        section = {"heading": body["cards"][2]["headline"], "excerpt": body["body"]}
        headline, subtitle = body["cards"][0]["headline"], body["cards"][0]["subtitle"]
    else:
        sections, idx, steps, pictures = _direction(request, config, title, body)
        section = sections[idx]
        headline = title
        subtitle = section["heading"][:24]
    cover = folder / "cover.png"
    receipt = poster.create_poster(config, platform, headline, subtitle, topic, cover)
    proof = cover.with_suffix(".review.json")
    if (not proof.is_file() or proof.is_symlink() or receipt.get("sha256") != _DIGEST(cover.read_bytes())
            or json.loads(proof.read_bytes()).get("sha256") != receipt.get("sha256")
            or receipt.get("passed") is not True or not 8.5 <= float(receipt.get("score") or 0) <= 10
            or Path(receipt["path"]).resolve() != cover or not AIComplianceGate.verify_media_metadata_preserved(cover)["ok"]):
        raise ValueError("cover_rejected")
    seen = {_pixels(cover, (book["width"], book["height"]))}
    evidence = {"cover": dict(receipt, path=str(cover), sha256=_DIGEST(cover.read_bytes())), "illustrations": []}
    diagram = _prepare_diagram(request, config, folder, topic, steps, section, seen)
    if xhs:
        evidence["illustrations"].append(diagram)
        return json.dumps(body, ensure_ascii=False, indent=2), evidence

    reviewed = {idx: diagram}
    for i, picture in enumerate(pictures, 1):
        entry = sections[picture["section"]]
        context = entry["heading"] + "\n" + entry["excerpt"] + "\n图意：" + picture["caption"]
        role = "A focused section illustration." if i == 1 else "Two contrasting states, split horizontally across the frame."
        prompt = f"{picture['prompt']}, {role} {_ART}"
        path = folder / f"section-{i:02}.png"
        for attempt in range(2):
            try:
                cached, source = _background(config, platform, topic, entry["heading"], prompt, path, not attempt)
                review = _semantic(config, path, topic, context, seen)
                reviewed[picture["section"]] = dict(review, kind="section" if i == 1 else "comparison",
                                                   source=source, section=entry["heading"], caption=picture["caption"])
                if source != "cache":
                    atomic_write_bytes(cached, path.read_bytes())
                break
            except (ValueError, OSError, RuntimeError) as exc:
                _LOG.warning("illustration rejected platform=%s ordinal=%d attempt=%d error=%s",
                             platform, i, attempt + 1, type(exc).__name__)
                if attempt:
                    raise
                prompt += " Recompose from a distinct angle. Make the requested objects and their relationship unambiguous."

    if len(reviewed) < max(3, book["min_images"]):
        raise ValueError("too_few_illustrations")
    chunks = []
    cursor = 0
    for index in sorted(reviewed):
        end, review = sections[index]["end"], reviewed[index]
        filename = Path(review["path"]).name
        chunks.append(body[cursor:end].rstrip() + f"\n\n![{review['caption']}](./{platform}/{filename})\n\n")
        cursor = end
        evidence["illustrations"].append(review)
    return ("".join(chunks) + body[cursor:]).rstrip(), evidence
