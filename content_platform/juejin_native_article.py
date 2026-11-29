"""Typed parser for public Juejin article pages (same-lane benchmark samples).

Only public pages from the AI hot ranking are read, without login, a few per
night.  The raw page is kept so the breakdown can be re-verified from bytes.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SOURCE = "native.juejin_article"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
_META = re.compile(r'<meta itemprop="(headline|datePublished|name)" content="([^"]*)"')


def parse_article_html(raw: bytes) -> dict[str, str]:
    text = raw.decode("utf-8", errors="replace")
    meta: dict[str, str] = {}
    for key, value in _META.findall(text):
        meta.setdefault(key, html.unescape(value))  # the first "name" is the author
    start = text.find("markdown-body")
    end = text.find("</article>", start)
    if start < 0 or end < 0:
        raise ValueError("juejin_article_body_missing")
    segment = re.sub(r"<style[^>]*>.*?</style>", "", text[text.rfind("<div", 0, start):end], flags=re.S)
    body = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", segment))).strip()
    if not body or not meta.get("headline") or not meta.get("datePublished") or not meta.get("name"):
        raise ValueError("juejin_article_fields_missing")
    published = datetime.fromisoformat(meta["datePublished"].replace("Z", "+00:00"))
    return {"title": meta["headline"], "author": meta["name"], "published_at": published.isoformat(), "body": body}


_PRACTICAL_WORKFLOW_RE = re.compile(
    r"实战|落地|工作流|智能体|知识库|代码审查|自动化|部署|踩坑|复盘|架构|教程|搭建|排错|系统|流程|Agent|RAG|MCP|Skill|Workflow|Pipeline",
    re.IGNORECASE,
)
_THEORY_OR_NEWS_RE = re.compile(
    r"模型蒸馏|蒸馏原理|预训练原理|参数量|榜单|融资|估值|财报|发布会|论文精读|源码解析.*transformer",
    re.IGNORECASE,
)


def _practical_rank_key(item: dict[str, Any]) -> tuple[int, int, int]:
    title = str(item.get("title") or "")
    is_theory = 1 if _THEORY_OR_NEWS_RE.search(title) else 0
    is_practical = 0 if _PRACTICAL_WORKFLOW_RE.search(title) else 1
    points = -int(item.get("points") or 0)
    return (is_theory, is_practical, points)


def collect_samples(hot_items: list[dict[str, Any]], out_dir: str | Path, *, limit: int = 3,
                    fetch=None) -> list[dict[str, Any]]:
    """Fetch up to ``limit`` public hot articles, prioritizing practical AI workflow/engineering implementations."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fetch = fetch or _fetch
    ordered = sorted(hot_items, key=_practical_rank_key)
    practical_rows: list[dict[str, Any]] = []
    fallback_rows: list[dict[str, Any]] = []
    for item in ordered:
        if len(practical_rows) >= limit:
            break
        match = re.fullmatch(r"https://juejin\.cn/post/(\d+)", str(item.get("url") or ""))
        if not match:
            continue
        try:
            raw = fetch(item["url"])
            parsed = parse_article_html(raw)
        except Exception:
            continue
        digest = hashlib.sha256(raw).hexdigest()
        path = directory / f"juejin-{match.group(1)}-{digest[:12]}.html"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        row = {
            "platform": "juejin", "source": SOURCE, "content_id": match.group(1),
            "canonical_url": item["url"], "url": item["url"], **parsed,
            "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "metrics": {"hot_rank": int(item.get("points") or 0)},
            "raw_response_path": str(path), "raw_response_hash": digest,
        }
        title_and_lead = f"{parsed['title']} {parsed['body'][:400]}"
        if _THEORY_OR_NEWS_RE.search(title_and_lead) and not _PRACTICAL_WORKFLOW_RE.search(parsed["title"]):
            fallback_rows.append(row)
        else:
            practical_rows.append(row)
    return (practical_rows + fallback_rows)[:limit]


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read(2_000_000)


def verify_sample(row: dict[str, Any], raw: bytes) -> bool:
    """The stored body must be exactly what the stored raw page yields."""
    parsed = parse_article_html(raw)
    return all(row.get(key) == parsed[key] for key in ("title", "author", "published_at", "body"))


if __name__ == "__main__":  # manual check: python -m content_platform.juejin_native_article URL
    import sys

    print(json.dumps({k: (v[:120] if isinstance(v, str) else v)
                      for k, v in parse_article_html(_fetch(sys.argv[1])).items()}, ensure_ascii=False))
