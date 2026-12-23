"""Read-only KMM Obsidian scanner, resilient public trend radar, and HITL topic brief builder."""

from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import PILLAR_LABELS, StudioConfig, assert_not_in_kmm_dir

_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)

_PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "manufacturing_ai": (
        "制造",
        "工厂",
        "产线",
        "工业",
        "质检",
        "rag",
        "agent",
        "llm",
        "企业",
        "sop",
        "知识库",
        "排产",
        "设备",
        "vision",
        "qc",
    ),
    "enterprise_admin_ai": (
        "办公",
        "行政",
        "邮件",
        "日程",
        "周报",
        "纪要",
        "excel",
        "表格",
        "合同",
        "审批",
        "文档",
        "飞书",
        "企微",
        "workflow",
        "meeting",
        "office",
    ),
    "opensource_automation": (
        "github",
        "开源",
        "mcp",
        "cli",
        "python",
        "playwright",
        "docker",
        "automation",
        "claude",
        "codex",
        "obsidian",
        "workflow",
        "n8n",
        "hermes",
        "ffmpeg",
        "ocr",
    ),
    "douyin_pet": ("猫", "狗", "宠物", "萌宠", "养猫", "养狗", "pet", "cat", "dog"),
}

_DEFAULT_MOCK_TRENDS: list[dict[str, Any]] = [
    {
        "title": "MCP Server 工程化实践：用极简 Stdio-HTTP 代理隔离开源工具与生产密钥",
        "url": "https://modelcontextprotocol.io/docs/concepts/architecture",
        "source": "offline:curated_tech",
        "score": 92,
        "summary": "对比直接在主进程加载重型依赖与通过轻量本地 HTTP 服务 + Stdio 代理暴露 MCP 工具的稳定性、内存占用与故障隔离边界。",
        "tags": ["MCP", "Agent", "架构实践"],
    },
    {
        "title": "AI 辅助企业行政办公实战：周报自动汇总与邮件日程分级的零泄密 SOP",
        "url": "https://github.com/trending",
        "source": "offline:enterprise_admin",
        "score": 89,
        "summary": "拆解如何用规则预分类 + LLM 结构化摘要 + 前置脱敏网关，把每天 45 分钟的收件箱和周报整理压缩到 8 分钟。",
        "tags": ["企业办公", "SOP", "效率工具"],
    },
    {
        "title": "制造业视觉质检落地真相：为什么先上 CPU 规则预筛比盲目微调大模型更省钱",
        "url": "https://github.com/Breakthrough/PySceneDetect",
        "source": "offline:industry_case",
        "score": 86,
        "summary": "结合黑屏率、静帧率、OCR 文字检测等确定性前置过滤，减少 60%+ 无效多模态推理调用并提升召回稳定性。",
        "tags": ["视觉质检", "工程实践", "降本增效"],
    },
]


def scan_kmm_notes(
    kmm_dir: Path | str | None,
    *,
    limit: int = 25,
    query: str = "",
) -> list[dict[str, Any]]:
    """Strictly read-only scan of Obsidian KMM Markdown notes (`学习笔记/`)."""
    if not kmm_dir:
        return []
    root = Path(kmm_dir).expanduser()
    if not root.is_dir():
        return []

    query_cf = query.strip().casefold()
    candidates: list[tuple[float, Path]] = []
    for path in root.rglob("*.md"):
        if path.is_symlink() or any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    notes: list[dict[str, Any]] = []
    for mtime, path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(root)
        category = rel.parts[0] if len(rel.parts) > 1 else "未分类"
        headings = [m.group(2).strip() for m in _HEADING_RE.finditer(text)]
        title = headings[0] if headings else path.stem
        urls = list(dict.fromkeys(_URL_RE.findall(text)))[:8]
        lines = [ln.strip(" -*#>\t") for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        snippet = " ".join(lines[:4])[:220]
        if query_cf and query_cf not in (title + " " + category + " " + snippet).casefold():
            continue
        notes.append(
            {
                "title": title[:120],
                "category": category,
                "rel_path": rel.as_posix(),
                "headings": headings[:6],
                "urls": urls,
                "snippet": snippet,
                "chars": len(text),
                "updated_at": datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                "read_only_source": True,
            }
        )
        if len(notes) >= max(1, limit):
            break
    return notes


def _http_get(url: str, *, timeout: float = 10.0, max_bytes: int = 2 * 1024 * 1024) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"unsupported URL scheme: {parsed.scheme}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ai-self-media-studio/2.0 (+https://github.com/mage0535/ai-self-media-tools)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(max_bytes)


def _fetch_hackernews(*, timeout: float, limit: int) -> list[dict[str, Any]]:
    ids = json.loads(_http_get("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=timeout).decode("utf-8"))
    items: list[dict[str, Any]] = []
    for story_id in (ids or [])[: max(1, min(limit * 2, 20))]:
        raw = json.loads(
            _http_get(f"https://hacker-news.firebaseio.com/v0/item/{int(story_id)}.json", timeout=timeout).decode("utf-8")
        )
        if not isinstance(raw, dict) or not raw.get("title"):
            continue
        url = str(raw.get("url") or f"https://news.ycombinator.com/item?id={raw.get('id')}")
        items.append(
            {
                "title": str(raw["title"]).strip(),
                "url": url,
                "source": "public:hackernews",
                "score": min(100, int(raw.get("score") or 50)),
                "summary": f"HN 热度 {raw.get('score', 0)} 分，评论 {raw.get('descendants', 0)} 条。",
                "tags": ["HackerNews", "工程技术"],
            }
        )
        if len(items) >= limit:
            break
        time.sleep(random.uniform(0.02, 0.08))
    return items


def _fetch_github_ai(*, timeout: float, limit: int, query: str = "mcp+OR+ai-agent+OR+obsidian+stars:>200") -> list[dict[str, Any]]:
    encoded = urllib.parse.quote(query, safe=":+>")
    url = f"https://api.github.com/search/repositories?q={encoded}&sort=updated&order=desc&per_page={max(1, min(limit, 15))}"
    payload = json.loads(_http_get(url, timeout=timeout).decode("utf-8"))
    items: list[dict[str, Any]] = []
    for repo in payload.get("items") or []:
        if not isinstance(repo, dict):
            continue
        items.append(
            {
                "title": f"{repo.get('full_name')}: {(repo.get('description') or '').strip()[:80]}".strip(": "),
                "url": str(repo.get("html_url") or ""),
                "source": "public:github_search",
                "score": min(100, max(55, int((repo.get("stargazers_count") or 0) // 200))),
                "summary": (repo.get("description") or "开源项目更新").strip()[:200],
                "tags": ["GitHub", "开源工具"],
            }
        )
    return items[:limit]


def _fetch_rss_feed(feed_url: str, *, timeout: float, limit: int) -> list[dict[str, Any]]:
    raw = _http_get(feed_url, timeout=timeout)
    root = ET.fromstring(raw)
    items: list[dict[str, Any]] = []
    for entry in root.findall(".//item")[:limit]:
        title = (entry.findtext("title") or "").strip()
        link = (entry.findtext("link") or "").strip()
        desc = re.sub(r"<[^>]+>", " ", entry.findtext("description") or "").strip()
        if title and link:
            items.append(
                {
                    "title": title[:140],
                    "url": link,
                    "source": f"rss:{urllib.parse.urlparse(feed_url).hostname or 'feed'}",
                    "score": 72,
                    "summary": re.sub(r"\s+", " ", desc)[:200],
                    "tags": ["RSS"],
                }
            )
    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns)[:limit]:
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href") or "").strip() if link_el is not None else ""
            summary = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
            if title and link:
                items.append(
                    {
                        "title": title[:140],
                        "url": link,
                        "source": f"rss:{urllib.parse.urlparse(feed_url).hostname or 'atom'}",
                        "score": 72,
                        "summary": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", summary))[:200],
                        "tags": ["Atom"],
                    }
                )
    return items


def fetch_public_trends(
    *,
    sources: list[str] | tuple[str, ...] = ("hackernews", "github"),
    rss_urls: list[str] | tuple[str, ...] = (),
    timeout: float = 10.0,
    limit_per_source: int = 6,
    fixture_trends: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect public trend candidates resiliently, failing open per source."""
    if fixture_trends is not None:
        return {
            "items": list(fixture_trends),
            "source_status": [{"source": "fixture", "status": "ok", "count": len(fixture_trends)}],
        }
    if "offline" in {str(s).casefold() for s in sources}:
        return {
            "items": list(_DEFAULT_MOCK_TRENDS),
            "source_status": [{"source": "offline_curated", "status": "ok", "count": len(_DEFAULT_MOCK_TRENDS)}],
        }

    items: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(rows: list[dict[str, Any]]) -> int:
        added = 0
        for row in rows:
            url = str(row.get("url") or "").strip()
            key = url or row.get("title", "")
            if not key or key in seen_urls:
                continue
            seen_urls.add(key)
            items.append(row)
            added += 1
        return added

    for src in sources:
        name = str(src).strip().casefold()
        try:
            if name == "hackernews":
                rows = _fetch_hackernews(timeout=timeout, limit=limit_per_source)
            elif name == "github":
                rows = _fetch_github_ai(timeout=timeout, limit=limit_per_source)
            else:
                continue
            statuses.append({"source": name, "status": "ok", "count": _add(rows)})
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            statuses.append({"source": name, "status": "degraded", "count": 0, "error": str(exc)[:180]})

    for feed_url in rss_urls:
        try:
            rows = _fetch_rss_feed(feed_url, timeout=timeout, limit=limit_per_source)
            statuses.append({"source": feed_url, "status": "ok", "count": _add(rows)})
        except Exception as exc:
            statuses.append({"source": feed_url, "status": "degraded", "count": 0, "error": str(exc)[:180]})

    return {"items": items, "source_status": statuses}


def _infer_pillar(text: str, preferred_pillar: str = "") -> str:
    if preferred_pillar in PILLAR_LABELS:
        return preferred_pillar
    cf = text.casefold()
    best_pillar = "opensource_automation"
    best_hits = 0
    for pillar, keywords in _PILLAR_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in cf)
        if hits > best_hits:
            best_hits = hits
            best_pillar = pillar
    return best_pillar


def generate_topic_brief(
    config: StudioConfig,
    *,
    kmm_notes: list[dict[str, Any]],
    trends: list[dict[str, Any]],
    pillar_focus: str = "",
    top_n: int = 4,
    write_markdown: bool = True,
) -> dict[str, Any]:
    """Combine KMM notes + public trends into 3-5 HITL curated candidates."""
    pool: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for note in kmm_notes:
        title = str(note.get("title") or "").strip()
        if not title or title.casefold() in seen_titles:
            continue
        seen_titles.add(title.casefold())
        pillar = _infer_pillar(f"{title} {note.get('category', '')} {note.get('snippet', '')}", pillar_focus)
        urls = note.get("urls") or []
        pool.append(
            {
                "topic": title,
                "pillar": pillar,
                "pillar_label": PILLAR_LABELS.get(pillar, pillar),
                "origin": f"KMM知识库（{note.get('category', '笔记')} · 只读引用）",
                "evidence_urls": urls[:3],
                "kmm_rel_path": note.get("rel_path", ""),
                "summary": note.get("snippet") or "源自已沉淀个人知识笔记，可结合一线实践改写。",
                "score": 88 + (6 if urls else 0),
                "target_platforms": ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)"],
            }
        )

    for item in trends:
        title = str(item.get("title") or "").strip()
        if not title or title.casefold() in seen_titles:
            continue
        seen_titles.add(title.casefold())
        pillar = _infer_pillar(f"{title} {item.get('summary', '')}", pillar_focus)
        url = str(item.get("url") or "").strip()
        pool.append(
            {
                "topic": title,
                "pillar": pillar,
                "pillar_label": PILLAR_LABELS.get(pillar, pillar),
                "origin": str(item.get("source") or "public_trend"),
                "evidence_urls": [url] if url else [],
                "kmm_rel_path": "",
                "summary": str(item.get("summary") or "")[:220],
                "score": int(item.get("score") or 75),
                "target_platforms": ["douyin_pet"] if pillar == "douyin_pet" else ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)"],
            }
        )

    if not pool:
        for mock in _DEFAULT_MOCK_TRENDS:
            pillar = _infer_pillar(f"{mock['title']} {mock['summary']}", pillar_focus)
            pool.append(
                {
                    "topic": mock["title"],
                    "pillar": pillar,
                    "pillar_label": PILLAR_LABELS.get(pillar, pillar),
                    "origin": mock["source"],
                    "evidence_urls": [mock["url"]],
                    "kmm_rel_path": "",
                    "summary": mock["summary"],
                    "score": mock["score"],
                    "target_platforms": ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)"],
                }
            )

    pool.sort(key=lambda row: row["score"], reverse=True)
    selected = pool[: max(1, min(top_n, 6))]

    date_str = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"# 候选选题简报｜{date_str}",
        "",
        "> 人工拍板工作流（HITL）：以下候选均来自只读 KMM 知识库沉淀或公开一手来源，回复编号即可生成「1 篇母稿 + 4 端原生重构包」。",
        "",
    ]
    for idx, cand in enumerate(selected, 1):
        lines.append(f"## {idx}. {cand['topic']}")
        lines.append(f"- **所属主轴：** {cand['pillar_label']} (`{cand['pillar']}`)")
        lines.append(f"- **素材来源：** {cand['origin']}")
        if cand["kmm_rel_path"]:
            lines.append(f"- **KMM 笔记（只读）：** `{cand['kmm_rel_path']}`")
        if cand["evidence_urls"]:
            lines.append("- **可核验出处：** " + " | ".join(cand["evidence_urls"]))
        lines.append(f"- **切入角度：** {cand['summary']}")
        lines.append(f"- **分发目标：** {', '.join(cand['target_platforms'])}")
        lines.append("")

    markdown = "\n".join(lines).rstrip() + "\n"
    brief_path = ""
    if write_markdown:
        config.ensure_workspace()
        out_path = assert_not_in_kmm_dir(config.topics_dir / f"{date_str}-选题简报.md", config)
        out_path.write_text(markdown, encoding="utf-8")
        brief_path = str(out_path)

    return {
        "date": date_str,
        "brief_path": brief_path,
        "candidate_count": len(selected),
        "candidates": selected,
        "kmm_scanned": len(kmm_notes),
        "trends_scanned": len(trends),
        "markdown": markdown,
    }
