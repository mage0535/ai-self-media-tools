"""Read-only KMM Obsidian scanner/reader, concurrent TTL-cached Chinese/English trend radar, and brief builder."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import PILLAR_LABELS, StudioConfig, assert_not_in_kmm_dir
from .runtime import assert_public_http_url, atomic_write_text, get_logger

_LOG = get_logger("studio.sources")
_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)
_YAML_FRONTMATTER_RE = re.compile(r"\A\ufeff?\s*---\s*\r?\n.*?\r?\n---\s*(?:\r?\n|$)", re.DOTALL)

_TREND_CACHE_LOCK = threading.Lock()
_TREND_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_TREND_TTL_S = 600.0

# A topical search, not the front page.
HN_SEARCH = "https://hn.algolia.com/api/v1/search?tags=story&query=open%20source%20AI%20tool&hitsPerPage=40"

_PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "manufacturing_ai": ("生活", "拍照", "清单", "整理", "冰箱", "菜单", "扫码", "图片", "识别", "收纳", "旅行"),
    "enterprise_admin_ai": ("办公", "行政", "邮件", "日程", "周报", "纪要", "excel", "表格", "合同", "审批", "文档", "飞书", "企微", "meeting", "office", "发票"),
    "opensource_automation": ("ai", "智能助手", "开源", "python", "automation", "claude", "deepseek", "chatgpt", "摘要", "pdf", "ocr", "机器人"),
    "douyin_pet": ("猫", "狗", "宠物", "萌宠", "养猫", "养狗", "pet", "cat", "dog"),
}

_DEFAULT_MOCK_TRENDS: list[dict[str, Any]] = [
    {"title": "想查一份长文档，怎样让 AI 列出原文页码", "url": "", "source": "offline:curated_tech", "score": 92, "summary": "用两页模拟通知演示如何核对原话。", "tags": ["AI", "文档"]},
    {"title": "开完会总漏掉下一步？用一张表记清三件事", "url": "", "source": "offline:enterprise_admin", "score": 89, "summary": "从三条虚构发言整理任务和日期。", "tags": ["会议", "办公"]},
    {"title": "出门怕忘带东西？拍张照片请 AI 帮你列清单", "url": "", "source": "offline:daily_life", "score": 86, "summary": "拍好桌面，再手动补上镜头外的物品。", "tags": ["生活", "清单"]},
]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Site-wide hot lists carry whatever is loud today. Only lane feeds and lane searches may be read.
_BROAD_LISTS = (
    ("uapis.cn", r"/api/v1/misc/hotboard"),
    ("v2ex.com", r"/api/topics/(?:hot|latest)|/\?tab=hot"),
    ("firebaseio.com", r"/v0/(?:top|best|new)stories"),
    ("hn.algolia.com", r"[?&]tags=[^&]*front_page"),
    ("news.ycombinator.com", r"/(?:news|best|newest|front)?(?:\?|$)"),
    ("hnrss.org", r"/(?:frontpage|best|newest(?!\?q=))"),
    ("raw.githubusercontent.com", r"/hot-search-archive/"),
    ("iesdouyin.com", r"hotsearch|billboard"),
    ("douyin.com", r"/hot|billboard|hotsearch"),
    ("toutiao.com", r"/hot-event/|hot-board"),
    ("weibo.com", r"/hot|hotsearch|hotband|/top/"),
    ("zhihu.com", r"/hot|hot-list|topstory"),
    ("baidu.com", r"/board"),
    ("bilibili.com", r"/popular|/ranking/v2\?(?!.*\brid=[1-9])|/ranking/v2$"),
    ("rsshub.app", r"/(?:juejin/trending/all|weibo/search/hot|zhihu/hot|douyin/hot|toutiao/hot|36kr/hot-list|v2ex/topics/hot"
                   r"|hackernews(?:/|$)|baidu/top|bilibili/(?:popular|ranking/0))"),
)


def is_broad_list(url: str) -> bool:
    parsed = urllib.parse.urlsplit(str(url))
    host, path = (parsed.hostname or "").rstrip("."), urllib.parse.unquote(parsed.path)
    path = re.sub("/{2,}", "/", path) + ("?" + urllib.parse.unquote(parsed.query) if parsed.query else "")
    if re.search(r"daily-?hot", host):
        return True
    return any((host == domain or host.endswith("." + domain)) and re.search(pattern, path, re.I)
               for domain, pattern in _BROAD_LISTS)


def http_fetch(url: str, *, timeout: float, allow_loopback: bool = False,
               max_bytes: int = 2_000_000, headers: dict | None = None) -> bytes:
    """Only public GETs, without shared browser state, environment proxies or unchecked redirects."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("authenticated feed rejected")
    if is_broad_list(url):
        raise ValueError("broad_trending_blocked")
    safe = assert_public_http_url(url, allow_loopback=allow_loopback)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(safe, headers={"User-Agent": "StudioPublicReader/4", **(headers or {})})
    try:
        with opener.open(request, timeout=timeout) as result:
            payload = result.read(max_bytes + 1)
    except urllib.error.HTTPError as error:
        error.close()
        raise OSError(error.code, "public source unavailable") from None
    if len(payload) > max_bytes:
        raise ValueError("public response too large")
    return payload


def clear_trend_cache() -> None:
    """Clear in-memory trend radar cache (primarily for tests)."""
    with _TREND_CACHE_LOCK:
        _TREND_CACHE.clear()


def strip_yaml_frontmatter(text: str) -> str:
    cleaned = _YAML_FRONTMATTER_RE.sub("", text, count=1)
    lines = cleaned.splitlines()
    if lines and re.match(r"^(?:title|topic|category|tags|date|source)\s*:", lines[0]):
        idx = 0
        while idx < min(8, len(lines)) and (re.match(r"^[A-Za-z0-9_-]+\s*:", lines[idx]) or not lines[idx].strip()):
            idx += 1
        cleaned = "\n".join(lines[idx:])
    return cleaned.strip()


def scan_kmm_notes(kmm_dir: Path | str | None, *, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
    if not kmm_dir:
        return []
    root = Path(kmm_dir).expanduser()
    if not root.is_dir():
        return []
    query_cf = query.strip().casefold()
    candidates: list[tuple[float, Path]] = []
    for path in root.rglob("*.md"):
        if path.is_symlink() or any(part.startswith(".") for part in path.relative_to(root).parts) or path.name.casefold() in {"source.md", "readme.md"}:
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
        body_lines = [ln.strip(" -*#>\t") for ln in text.splitlines() if ln.strip() and not ln.strip().startswith(("#", "```"))]
        snippet = " ".join(body_lines[:5])[:260]
        if query_cf and query_cf not in (title + " " + category + " " + snippet).casefold():
            continue
        notes.append({
            "title": title[:120],
            "category": category,
            "rel_path": rel.as_posix(),
            "headings": headings[:8],
            "urls": urls,
            "snippet": snippet,
            "chars": len(text),
            "updated_at": datetime.fromtimestamp(mtime, tz=UTC).isoformat(timespec="seconds"),
            "read_only_source": True,
        })
        if len(notes) >= max(1, limit):
            break
    return notes


def read_kmm_note_full(kmm_dir: Path | str | None, rel_path: str, *, max_chars: int = 10000) -> dict[str, Any]:
    if not kmm_dir or not rel_path:
        return {"ok": False, "content": "", "headings": [], "urls": []}
    root = Path(kmm_dir).expanduser().resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.is_symlink():
        return {"ok": False, "content": "", "headings": [], "urls": []}
    raw = target.read_text(encoding="utf-8", errors="replace")
    cleaned = strip_yaml_frontmatter(raw)
    return {
        "ok": True,
        "rel_path": rel_path,
        "headings": [m.group(2).strip() for m in _HEADING_RE.finditer(cleaned)][:16],
        "urls": list(dict.fromkeys(_URL_RE.findall(raw)))[:12],
        "content": cleaned[:max_chars],
        "chars": len(cleaned),
    }


def _fetch_hackernews(*, timeout: float, limit: int) -> list[dict[str, Any]]:
    data = json.loads(http_fetch(HN_SEARCH, timeout=timeout))
    return [{"title": str(row["title"]).strip(), "url": str(row.get("url") or f"https://news.ycombinator.com/item?id={row['objectID']}"),
             "source": "public:hackernews", "score": min(100, int(row.get("points") or 50)), "lane": "opensource_automation",
             "summary": f"HN {row.get('points', 0)} 分，评论 {row.get('num_comments', 0)} 条。", "tags": ["HackerNews"]}
            for row in data["hits"] if isinstance(row, dict) and row.get("title") and row.get("objectID")][:limit]


def _fetch_github_ai(*, timeout: float, limit: int, query: str = "ocr+OR+pdf+OR+productivity") -> list[dict[str, Any]]:
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(query, safe='+')}&sort=stars&order=desc&per_page={max(1, min(limit, 10))}"
    payload = json.loads(http_fetch(url, timeout=timeout).decode("utf-8"))
    return [
        {
            "title": f"{repo['full_name']} — {str(repo.get('description') or 'GitHub 开源项目')[:70]}",
            "url": str(repo.get("html_url") or ""),
            "source": "public:github",
            "lane": "opensource_automation",
            "score": min(98, 60 + int(repo.get("stargazers_count", 0) > 1000) * 20),
            "summary": str(repo.get("description") or "")[:180],
            "tags": ["GitHub", "开源工具"],
        }
        for repo in (payload.get("items") or [])
        if isinstance(repo, dict) and repo.get("full_name")
    ][:limit]


def fetch_github_pain_points(*, timeout: float = 15.0, limit: int = 5, query: str = "is:issue is:open comments:>8 (pdf OR ocr OR spreadsheet)") -> list[dict[str, Any]]:
    url = f"https://api.github.com/search/issues?q={urllib.parse.quote(query, safe=':><()')}&sort=comments&order=desc&per_page={max(1, min(limit, 10))}"
    payload = json.loads(http_fetch(url, timeout=timeout).decode("utf-8"))
    return [
        {
            "title": f"痛点拆解｜{str(issue['title']).strip()[:75]}",
            "url": str(issue.get("html_url") or ""),
            "source": "pain_radar:github_issues",
            "lane": "opensource_automation",
            "score": min(96, 65 + min(30, int(issue.get("comments") or 0))),
            "summary": f"GitHub Issue 热议（{int(issue.get('comments') or 0)} 条评论）：{' '.join(str(issue.get('body') or '').split())[:160] or '一线工程高频问题排查'}",
            "tags": ["痛点挖掘", "GitHubIssues"],
        }
        for issue in (payload.get("items") or [])
        if isinstance(issue, dict) and issue.get("title")
    ][:limit]


def _fetch_rss_feed(feed_url: str, *, timeout: float, limit: int) -> list[dict[str, Any]]:
    safe_url = assert_public_http_url(feed_url, allow_loopback=False)
    root = ET.fromstring(http_fetch(safe_url, timeout=timeout))
    host = urllib.parse.urlparse(safe_url).hostname or "feed"
    items: list[dict[str, Any]] = []
    for node in root.findall("./channel/item")[:limit]:
        title = (node.findtext("title") or "").strip()
        if title:
            desc = re.sub(r"<[^>]+>", " ", (node.findtext("description") or "").strip())
            items.append({"title": title[:140], "url": (node.findtext("link") or "").strip(), "source": f"rss:{host}", "score": 78, "summary": re.sub(r"\s+", " ", desc)[:200], "tags": ["RSS"]})
    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("atom:entry", ns)[:limit]:
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            link_el = entry.find("atom:link", ns)
            if title:
                summary = re.sub(r"<[^>]+>", " ", (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip())
                items.append({"title": title[:140], "url": link_el.attrib.get("href", "") if link_el is not None else "", "source": f"rss:{host}", "score": 78, "summary": re.sub(r"\s+", " ", summary)[:200], "tags": ["Atom"]})
    return items


_TECH_FEEDS = {"sspai": "https://sspai.com/feed", "qbitai": "https://www.qbitai.com/feed", "ithome": "https://www.ithome.com/rss/"}


def fetch_public_trends(
    *,
    sources: list[str] | tuple[str, ...] = ("chinese_tech", "github_issues", "github", "hackernews"),
    rss_urls: list[str] | tuple[str, ...] = (),
    timeout: float = 15.0,
    limit_per_source: int = 5,
    fixture_trends: list[dict[str, Any]] | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Collect public trends concurrently with SSRF URL enforcement and 10m TTL caching."""
    if fixture_trends is not None:
        return {"items": list(fixture_trends), "source_status": [{"source": "fixture", "status": "ok", "count": len(fixture_trends)}], "cache_hit": False}
    if "offline" in sources:
        return {"items": list(_DEFAULT_MOCK_TRENDS), "source_status": [{"source": "offline", "status": "ok", "count": len(_DEFAULT_MOCK_TRENDS)}], "cache_hit": False}

    cache_key = (tuple(str(s).strip().casefold() for s in sources), tuple(rss_urls), int(limit_per_source))
    now = time.monotonic()
    if use_cache:
        with _TREND_CACHE_LOCK:
            hit = _TREND_CACHE.get(cache_key)
            if hit and (now - hit[0]) < _TREND_TTL_S:
                return {**hit[1], "cache_hit": True}

    # Validate RSS URLs upfront so SSRF attempts fail explicitly instead of silently degrading
    validated_rss = [assert_public_http_url(u, allow_loopback=False) for u in rss_urls]

    fetchers = {
        "hackernews": lambda: _fetch_hackernews(timeout=timeout, limit=limit_per_source),
        "github": lambda: _fetch_github_ai(timeout=timeout, limit=limit_per_source),
        "github_issues": lambda: fetch_github_pain_points(timeout=timeout, limit=limit_per_source),
    }

    raw_results: list[tuple[str, list[dict[str, Any]] | None, str]] = []
    tasks: list[tuple[str, Any]] = [(str(s).strip().casefold(), fetchers[str(s).strip().casefold()]) for s in sources if str(s).strip().casefold() in fetchers]
    if "chinese_tech" in sources:
        tasks.extend((name, lambda u=u: _fetch_rss_feed(u, timeout=timeout, limit=limit_per_source)) for name, u in _TECH_FEEDS.items())
    tasks.extend((f"rss_{i}", (lambda u=u: _fetch_rss_feed(u, timeout=timeout, limit=limit_per_source)))
                 for i, u in enumerate(validated_rss, start=1))

    with ThreadPoolExecutor(max_workers=max(1, min(8, len(tasks)))) as pool:
        fut_map = {pool.submit(fn): name for name, fn in tasks}
        for fut in as_completed(fut_map):
            name = fut_map[fut]
            try:
                rows = fut.result()
                raw_results.append((name, rows, ""))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError) as exc:
                _LOG.warning("trend source %s degraded: %s", name, type(exc).__name__)
                code = getattr(exc, "errno", None)
                reason = (f"http_{code}" if code in (401, 403, 412, 429)
                          else "broad_trending_blocked" if str(exc) == "broad_trending_blocked" else type(exc).__name__)
                raw_results.append((name, None, reason))

    from .trends import lanes_of

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    statuses: list[dict[str, Any]] = []
    for name, rows, err in raw_results:
        if rows is None:
            statuses.append({"source": name, "status": "degraded", "count": 0, "error": err})
            continue
        added = 0
        for row in rows:
            # Keep only work that names something one of the four lanes is about.
            lanes = lanes_of(row["title"], row.get("lane", ""))
            key = str(row.get("url") or "").strip() or row["title"]
            if lanes and key not in seen_urls:
                seen_urls.add(key)
                items.append({**row, "feed": name, "lanes": lanes})
                added += 1
        statuses.append({"source": name, "status": "ok" if added else "empty", "count": added, "read": len(rows),
                         "provider": rows[0]["source"].split(":")[0] if rows else ""})

    out = {"items": items, "source_status": sorted(statuses, key=lambda row: row["source"]), "cache_hit": False}
    if use_cache and any(s["status"] == "ok" for s in statuses):
        with _TREND_CACHE_LOCK:
            _TREND_CACHE[cache_key] = (time.monotonic(), out)
    return out


def _infer_pillar(text: str, preferred_pillar: str = "") -> str:
    if preferred_pillar in PILLAR_LABELS:
        return preferred_pillar
    cf = text.casefold()
    best, best_hits = "opensource_automation", 0
    for pillar, kws in _PILLAR_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in cf)
        if hits > best_hits:
            best, best_hits = pillar, hits
    return best


def suggest_search_queries(topic: str, pillar: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9._+-]{1,}|[\u4e00-\u9fff]{2,8}", topic)
    core = " ".join(tokens[:4]) if tokens else topic[:16]
    extras = {
        "manufacturing_ai": ["拍照识别漏项", "生活清单核对"],
        "enterprise_admin_ai": ["企业办公AI模板", "周报纪要脱敏"],
        "opensource_automation": ["AI 工具实测", "新手常见错误"],
        "douyin_pet": ["科学养宠避坑", "猫狗日常护理"],
    }.get(pillar, ["实操复盘", "避坑清单"])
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
        pool.append({
            "topic": title,
            "pillar": pillar,
            "pillar_label": PILLAR_LABELS.get(pillar, pillar),
            "origin": f"KMM知识库（{note.get('category', '笔记')} · 只读引用）",
            "evidence_urls": urls[:5],
            "kmm_rel_path": note.get("rel_path", ""),
            "summary": note.get("snippet") or "源自已沉淀个人知识笔记，可结合一线实践改写。",
            "search_queries": suggest_search_queries(title, pillar),
            "score": 86 + (6 if urls else 0) + round(weights.get(pillar, 0.0)),
            "target_platforms": ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)", "garden(GEO)"],
        })

    for item in trends:
        title = str(item.get("title") or "").strip()
        if not title or title.casefold() in seen_titles:
            continue
        seen_titles.add(title.casefold())
        lanes = item.get("lanes") or []
        pillar = _infer_pillar(f"{title} {item.get('summary', '')}", pillar_focus or (lanes[0] if len(lanes) == 1 else ""))
        url = str(item.get("url") or "").strip()
        pool.append({
            "topic": title,
            "pillar": pillar,
            "pillar_label": PILLAR_LABELS.get(pillar, pillar),
            "origin": str(item.get("source") or "public_trend"),
            "evidence_urls": [url] if url else [],
            "kmm_rel_path": "",
            "summary": str(item.get("summary") or "")[:220],
            "search_queries": suggest_search_queries(title, pillar),
            "score": int(item.get("score") or 75) + round(weights.get(pillar, 0.0)),
            "target_platforms": ["douyin_pet", "jianying"] if pillar == "douyin_pet" else ["juejin", "zhihu", "wechat", "xiaohongshu(手工包)", "garden(GEO)"],
        })

    pool.sort(key=lambda row: row["score"], reverse=True)
    selected = pool[: max(1, min(top_n, 6))]
    date_str = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"# 候选选题简报｜{date_str}",
        "",
        "> 人工拍板工作流（HITL）：候选融合只读 KMM 知识库、赛道订阅、GitHub Issues 痛点挖掘与历史数据权重；回复编号即可生成「1 篇母稿 + 4 端原生重构 + 个人数字花园 + 可选音频播客」。",
        "",
    ]
    for idx, c in enumerate(selected, 1):
        lines.extend([
            f"## {idx}. {c['topic']}",
            f"- **所属主轴：** {c['pillar_label']} (`{c['pillar']}`)",
            f"- **素材来源：** {c['origin']}",
            *([f"- **KMM 笔记（只读）：** `{c['kmm_rel_path']}`"] if c["kmm_rel_path"] else []),
            *([f"- **可核验出处：** {' | '.join(c['evidence_urls'][:3])}"] if c["evidence_urls"] else []),
            f"- **搜索长尾词建议：** `{'` · `'.join(c['search_queries'])}`",
            f"- **切入角度：** {c['summary']}",
            f"- **分发目标：** {', '.join(c['target_platforms'])}",
            "",
        ])
    markdown = "\n".join(lines).rstrip() + "\n"
    brief_path = ""
    if write_markdown:
        config.ensure_workspace()
        out_path = assert_not_in_kmm_dir(config.topics_dir / f"{date_str}-选题简报.md", config)
        atomic_write_text(out_path, markdown)
        brief_path = str(out_path)
    return {"date": date_str, "brief_path": brief_path, "candidate_count": len(selected), "candidates": selected, "kmm_scanned": len(kmm_notes), "trends_scanned": len(trends), "markdown": markdown}
