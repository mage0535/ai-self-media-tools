"""Read-only KMM Obsidian scanner/reader, Chinese/English trend & pain-point radar, and HITL brief builder."""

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
_YAML_FRONTMATTER_RE = re.compile(r"\A\ufeff?\s*---\s*\r?\n.*?\r?\n---\s*(?:\r?\n|$)", re.DOTALL)

_PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "manufacturing_ai": (
        "制造",
        "工厂",
        "产线",
        "工业",
        "质检",
        "rag",
        "排产",
        "设备",
        "vision",
        "qc",
        "plc",
        "mes",
        "erp",
        "预测性维护",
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
        "meeting",
        "office",
        "sop",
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
        "esp32",
        "rk3576",
        "agent",
        "llm",
        "hermes",
        "ffmpeg",
        "ocr",
        "机器人",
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
        "summary": "拆解如何用规则预分类 + LLM 结构化摘要 + 前置脱敏网关，稳定处理企业日常收件箱与周报整理流程。",
        "tags": ["企业办公", "SOP", "效率工具"],
    },
    {
        "title": "制造业视觉质检落地真相：为什么先上 CPU 规则预筛比盲目微调大模型更省钱",
        "url": "https://github.com/Breakthrough/PySceneDetect",
        "source": "offline:industry_case",
        "score": 86,
        "summary": "结合黑屏率、静帧率、OCR 文字检测等确定性前置过滤，减少无效多模态推理调用并提升召回稳定性。",
        "tags": ["视觉质检", "工程实践", "降本增效"],
    },
]


def strip_yaml_frontmatter(text: str) -> str:
    """Remove leading YAML frontmatter cleanly without corrupting body headings or code blocks."""
    cleaned = _YAML_FRONTMATTER_RE.sub("", text, count=1)
    # Also strip bare leading key: value metadata block if written without dashes
    lines = cleaned.splitlines()
    if lines and re.match(r"^(?:title|topic|category|tags|date|source)\s*:", lines[0]):
        idx = 0
        while idx < min(8, len(lines)) and (
            re.match(r"^[A-Za-z0-9_-]+\s*:", lines[idx]) or not lines[idx].strip()
        ):
            idx += 1
        cleaned = "\n".join(lines[idx:])
    return cleaned.strip()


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
        if path.name.casefold() in {"source.md", "readme.md"}:
            continue
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    notes: list[dict[str, Any]] = []
    for mtime, path in candidates:
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = strip_yaml_frontmatter(raw_text)
        rel = path.relative_to(root)
        category = rel.parts[0] if len(rel.parts) > 1 else "未分类"
        headings = [m.group(2).strip() for m in _HEADING_RE.finditer(text)]
        title = headings[0] if headings else path.stem
        urls = list(dict.fromkeys(_URL_RE.findall(raw_text)))[:10]
        body_lines = [
            ln.strip(" -*#>\t")
            for ln in text.splitlines()
            if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("```")
        ]
        snippet = " ".join(body_lines[:5])[:260]
        if query_cf and query_cf not in (title + " " + category + " " + snippet).casefold():
            continue
        notes.append(
            {
                "title": title[:120],
                "category": category,
                "rel_path": rel.as_posix(),
                "headings": headings[:8],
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


def read_kmm_note_full(
    kmm_dir: Path | str | None,
    rel_path: str,
    *,
    max_chars: int = 10000,
) -> dict[str, Any]:
    """Read full cleaned Markdown body of one KMM note safely (strictly read-only)."""
    if not kmm_dir or not rel_path:
        return {"ok": False, "content": "", "headings": [], "urls": []}
    root = Path(kmm_dir).expanduser().resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.is_symlink():
        return {"ok": False, "content": "", "headings": [], "urls": []}
    raw = target.read_text(encoding="utf-8", errors="replace")
    cleaned = strip_yaml_frontmatter(raw)
    headings = [m.group(2).strip() for m in _HEADING_RE.finditer(cleaned)]
    urls = list(dict.fromkeys(_URL_RE.findall(raw)))[:12]
    return {
        "ok": True,
        "rel_path": rel_path,
        "headings": headings[:16],
        "urls": urls,
        "content": cleaned[:max_chars],
        "chars": len(cleaned),
    }


def _http_get(url: str, *, timeout: float = 15.0, max_bytes: int = 2 * 1024 * 1024, bypass_proxy: bool = False) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"unsupported URL scheme: {parsed.scheme}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ai-self-media-studio/2.3 (+https://github.com/mage0535/ai-self-media-tools)"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if bypass_proxy else urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(max_bytes)


def _fetch_hackernews(*, timeout: float, limit: int) -> list[dict[str, Any]]:
    ids = json.loads(_http_get("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=timeout).decode("utf-8"))
    items: list[dict[str, Any]] = []
    for story_id in (ids or [])[: max(1, min(limit * 2, 16))]:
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
        time.sleep(random.uniform(0.01, 0.05))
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


def fetch_github_pain_points(
    *,
    timeout: float = 15.0,
    limit: int = 5,
    query: str = "is:issue is:open comments:>8 (mcp OR rag OR workflow OR obsidian)",
) -> list[dict[str, Any]]:
    """Mine active high-comment GitHub Issues for real-world developer & workflow pain points."""
    encoded = urllib.parse.quote(query, safe=":><()")
    url = f"https://api.github.com/search/issues?q={encoded}&sort=comments&order=desc&per_page={max(1, min(limit, 10))}"
    payload = json.loads(_http_get(url, timeout=timeout).decode("utf-8"))
    items: list[dict[str, Any]] = []
    for issue in payload.get("items") or []:
        if not isinstance(issue, dict) or not issue.get("title"):
            continue
        comments = int(issue.get("comments") or 0)
        body = re.sub(r"\s+", " ", str(issue.get("body") or "")).strip()[:160]
        items.append(
            {
                "title": f"痛点拆解｜{str(issue['title']).strip()[:75]}",
                "url": str(issue.get("html_url") or ""),
                "source": "pain_radar:github_issues",
                "score": min(96, 65 + min(30, comments)),
                "summary": f"GitHub Issue 热议（{comments} 条评论）：{body or '一线工程高频问题排查'}",
                "tags": ["痛点挖掘", "GitHubIssues"],
            }
        )
    return items[:limit]


def fetch_dailyhot_chinese(*, timeout: float = 15.0, limit: int = 5, dailyhot_base_url: str = "") -> list[dict[str, Any]]:
    """Fetch Chinese tech & industry hotspots from configurable DailyHotApi/TrendRadar or public V2EX JSON."""
    items: list[dict[str, Any]] = []
    if dailyhot_base_url:
        for slug, label in (("zhihu", "知乎热榜"), ("juejin", "掘金热榜"), ("36kr", "36氪")):
            try:
                data = json.loads(_http_get(f"{dailyhot_base_url.rstrip('/')}/{slug}", timeout=timeout).decode("utf-8"))
                for row in (data.get("data") or [])[:limit]:
                    if isinstance(row, dict) and row.get("title"):
                        items.append(
                            {
                                "title": str(row["title"]).strip()[:120],
                                "url": str(row.get("url") or row.get("mobileUrl") or ""),
                                "source": f"dailyhot:{slug}",
                                "score": 82,
                                "summary": f"{label} 实时热点：{str(row.get('desc') or row['title'])[:160]}",
                                "tags": [label, "中文热点"],
                            }
                        )
            except Exception:
                continue
        if items:
            return items[:limit]

    # Built-in zero-key public Chinese tech community JSON fallback (V2EX hot topics)
    try:
        rows = json.loads(_http_get("https://www.v2ex.com/api/topics/hot.json", timeout=timeout).decode("utf-8"))
        for row in (rows if isinstance(rows, list) else [])[:limit]:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            replies = int(row.get("replies") or 0)
            items.append(
                {
                    "title": str(row["title"]).strip()[:120],
                    "url": str(row.get("url") or ""),
                    "source": "public:v2ex_hot",
                    "score": min(92, 68 + min(24, replies // 3)),
                    "summary": re.sub(r"\s+", " ", str(row.get("content") or row["title"]))[:180],
                    "tags": ["V2EX", "中文社区"],
                }
            )
    except Exception:
        pass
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
                    "score": 78,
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
                        "score": 78,
                        "summary": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", summary))[:200],
                        "tags": ["Atom"],
                    }
                )
    return items


def fetch_public_trends(
    *,
    sources: list[str] | tuple[str, ...] = ("chinese_tech", "github_issues", "github", "hackernews"),
    rss_urls: list[str] | tuple[str, ...] = (),
    dailyhot_base_url: str = "",
    timeout: float = 15.0,
    limit_per_source: int = 5,
    fixture_trends: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Collect public English/Chinese trends and pain points resiliently, failing open per source."""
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
            elif name == "github_issues":
                rows = fetch_github_pain_points(timeout=timeout, limit=limit_per_source)
            elif name == "chinese_tech":
                rows = fetch_dailyhot_chinese(timeout=timeout, limit=limit_per_source, dailyhot_base_url=dailyhot_base_url)
            else:
                continue
            statuses.append({"source": name, "status": "ok" if rows else "empty", "count": _add(rows)})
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


def suggest_search_queries(topic: str, pillar: str) -> list[str]:
    """Derive 3 clean platform search queries for Xiaohongshu/Zhihu/WeChat SEO without broken words."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9._+-]{1,}|[\u4e00-\u9fff]{2,8}", topic)
    core = " ".join(tokens[:4]) if tokens else topic[:16]
    suffix_map = {
        "manufacturing_ai": ["产线落地避坑", "AI质检成本"],
        "enterprise_admin_ai": ["企业办公AI模板", "周报纪要脱敏"],
        "opensource_automation": ["开源工具实测", "配置避坑清单"],
        "douyin_pet": ["科学养宠避坑", "猫狗日常护理"],
    }
    extras = suffix_map.get(pillar, ["实操复盘", "避坑清单"])
    return [core[:24], f"{tokens[0]} {extras[0]}" if tokens else extras[0], f"{tokens[0]} {extras[1]}" if tokens else extras[1]]


def generate_topic_brief(
    config: StudioConfig,
    *,
    kmm_notes: list[dict[str, Any]],
    trends: list[dict[str, Any]],
    pillar_focus: str = "",
    pillar_weights: dict[str, float] | None = None,
    top_n: int = 5,
    write_markdown: bool = True,
) -> dict[str, Any]:
    """Combine KMM notes + public/pain-point trends + feedback weights into 3-5 HITL candidate pitches."""
    pool: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    weights = pillar_weights or {}

    for note in kmm_notes:
        title = str(note.get("title") or "").strip()
        if not title or title.casefold() in seen_titles:
            continue
        seen_titles.add(title.casefold())
        pillar = _infer_pillar(f"{title} {note.get('category', '')} {note.get('snippet', '')}", pillar_focus)
        urls = note.get("urls") or []
        base_score = 86 + (6 if urls else 0) + round(weights.get(pillar, 0.0))
        pool.append(
            {
                "topic": title,
                "pillar": pillar,
                "pillar_label": PILLAR_LABELS.get(pillar, pillar),
                "origin": f"KMM知识库（{note.get('category', '笔记')} · 只读引用）",
                "evidence_urls": urls[:5],
                "kmm_rel_path": note.get("rel_path", ""),
                "summary": note.get("snippet") or "源自已沉淀个人知识笔记，可结合一线实践改写。",
                "search_queries": suggest_search_queries(title, pillar),
                "score": base_score,
                "target_platforms": ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)", "garden(GEO)"],
            }
        )

    for item in trends:
        title = str(item.get("title") or "").strip()
        if not title or title.casefold() in seen_titles:
            continue
        seen_titles.add(title.casefold())
        pillar = _infer_pillar(f"{title} {item.get('summary', '')}", pillar_focus)
        url = str(item.get("url") or "").strip()
        base_score = int(item.get("score") or 75) + round(weights.get(pillar, 0.0))
        pool.append(
            {
                "topic": title,
                "pillar": pillar,
                "pillar_label": PILLAR_LABELS.get(pillar, pillar),
                "origin": str(item.get("source") or "public_trend"),
                "evidence_urls": [url] if url else [],
                "kmm_rel_path": "",
                "summary": str(item.get("summary") or "")[:220],
                "search_queries": suggest_search_queries(title, pillar),
                "score": base_score,
                "target_platforms": ["douyin_pet", "jianying"] if pillar == "douyin_pet" else ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)", "garden(GEO)"],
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
                    "search_queries": suggest_search_queries(mock["title"], pillar),
                    "score": mock["score"],
                    "target_platforms": ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)", "garden(GEO)"],
                }
            )

    pool.sort(key=lambda row: row["score"], reverse=True)
    selected = pool[: max(1, min(top_n, 6))]

    date_str = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"# 候选选题简报｜{date_str}",
        "",
        "> 人工拍板工作流（HITL）：候选融合只读 KMM 知识库、中文热榜、GitHub Issues 痛点挖掘与历史数据权重；回复编号即可生成「1 篇母稿 + 4 端原生重构 + 个人数字花园 + 可选音频播客」。",
        "",
    ]
    for idx, cand in enumerate(selected, 1):
        lines.append(f"## {idx}. {cand['topic']}")
        lines.append(f"- **所属主轴：** {cand['pillar_label']} (`{cand['pillar']}`)")
        lines.append(f"- **素材来源：** {cand['origin']}")
        if cand["kmm_rel_path"]:
            lines.append(f"- **KMM 笔记（只读）：** `{cand['kmm_rel_path']}`")
        if cand["evidence_urls"]:
            lines.append("- **可核验出处：** " + " | ".join(cand["evidence_urls"][:3]))
        lines.append(f"- **搜索长尾词建议：** `{'` · `'.join(cand['search_queries'])}`")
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
