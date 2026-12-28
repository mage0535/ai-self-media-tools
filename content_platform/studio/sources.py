"""Read-only KMM Obsidian scanner/reader, concurrent TTL-cached Chinese/English trend radar, and brief builder."""

from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta, timezone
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


def http_fetch(url: str, *, timeout: float, allow_loopback: bool = False,
               max_bytes: int = 2_000_000, headers: dict | None = None) -> bytes:
    """Only public GETs, without shared browser state, environment proxies or unchecked redirects."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("authenticated feed rejected")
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
    ids = json.loads(http_fetch("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=timeout).decode("utf-8"))
    story_ids = [int(sid) for sid in (ids or [])[: max(1, min(limit * 2, 12))]]
    if not story_ids:
        return []

    def _get_story(sid: int) -> dict[str, Any] | None:
        try:
            raw = json.loads(http_fetch(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json", timeout=timeout).decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return None
        if not isinstance(raw, dict) or not raw.get("title"):
            return None
        return {
            "title": str(raw["title"]).strip(),
            "url": str(raw.get("url") or f"https://news.ycombinator.com/item?id={raw.get('id')}"),
            "source": "public:hackernews",
            "score": min(100, int(raw.get("score") or 50)),
            "summary": f"HN 热度 {raw.get('score', 0)} 分，评论 {raw.get('descendants', 0)} 条。",
            "tags": ["HackerNews", "工程技术"],
        }

    items: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(6, len(story_ids))) as pool:
        for res in pool.map(_get_story, story_ids):
            if res:
                items.append(res)
                if len(items) >= limit:
                    break
    return items


def _fetch_github_ai(*, timeout: float, limit: int, query: str = "ocr+OR+pdf+OR+productivity") -> list[dict[str, Any]]:
    url = f"https://api.github.com/search/repositories?q={urllib.parse.quote(query, safe='+')}&sort=stars&order=desc&per_page={max(1, min(limit, 10))}"
    payload = json.loads(http_fetch(url, timeout=timeout).decode("utf-8"))
    return [
        {
            "title": f"{repo['full_name']} — {str(repo.get('description') or 'GitHub 开源项目')[:70]}",
            "url": str(repo.get("html_url") or ""),
            "source": "public:github",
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
            "score": min(96, 65 + min(30, int(issue.get("comments") or 0))),
            "summary": f"GitHub Issue 热议（{int(issue.get('comments') or 0)} 条评论）：{' '.join(str(issue.get('body') or '').split())[:160] or '一线工程高频问题排查'}",
            "tags": ["痛点挖掘", "GitHubIssues"],
        }
        for issue in (payload.get("items") or [])
        if isinstance(issue, dict) and issue.get("title")
    ][:limit]


def fetch_dailyhot_chinese(*, timeout: float = 15.0, limit: int = 5, dailyhot_base_url: str = "") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if dailyhot_base_url:
        for slug, label in (("zhihu", "知乎热榜"), ("juejin", "掘金热榜"), ("36kr", "36氪")):
            try:
                data = json.loads(http_fetch(f"{dailyhot_base_url.rstrip('/')}/{slug}", timeout=timeout, allow_loopback=True).decode("utf-8"))
                for rank, row in enumerate((data.get("data") or [])[:limit], 1):
                    if isinstance(row, dict) and row.get("title"):
                        items.append({"title": str(row["title"]).strip()[:120], "url": str(row.get("url") or row.get("mobileUrl") or ""), "source": f"dailyhot:{slug}", "score": max(35, 100 - (rank - 1) * 5), "summary": f"{label} 实时热点：{str(row.get('desc') or row['title'])[:160]}", "tags": [label, "中文热点"]})
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                _LOG.debug("dailyhot %s skipped: %s", slug, type(exc).__name__)
        if items:
            return sorted(items, key=lambda row: -row["score"])[:limit]
    rows = json.loads(http_fetch("https://www.v2ex.com/api/topics/hot.json", timeout=timeout).decode("utf-8"))
    return [
        {"title": str(row["title"]).strip()[:120], "url": str(row.get("url") or ""), "source": "public:v2ex_hot", "score": min(92, 68 + min(24, int(row.get("replies") or 0) // 3)), "summary": re.sub(r"\s+", " ", str(row.get("content") or row["title"]))[:180], "tags": ["V2EX", "中文社区"]}
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and row.get("title")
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


# These public feeds are independent. A failed site must never poison another site.
_BOARDS = {
    "zhihu": "https://raw.githubusercontent.com/data-x-api/hot-search-archive/main/data/zhihu/{month}.csv",
    "bilibili": "https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all",
    "douyin": "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/",
    "weibo": "https://raw.githubusercontent.com/data-x-api/hot-search-archive/main/data/weibo/{month}.csv",
    "toutiao": "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc",
    "ithome": "https://www.ithome.com/rss/",
}


def _archived_board(name, timeout, reason=""):
    """Only yesterday's Beijing-day archive, with required attribution. Never label it real time."""
    today = datetime.now(timezone(timedelta(hours=8))).date()
    day = today - timedelta(days=1)
    url = _BOARDS[name].format(month=day.strftime("%Y-%m"))
    text = http_fetch(url, timeout=timeout).decode("utf-8-sig")
    records = []
    try:
        for row in csv.DictReader(io.StringIO(text)):
            if row.get("date") != day.isoformat():
                continue
            rank, title = row.get("best_rank") or "", (row.get("topic") or "").strip()
            if title and re.fullmatch(r"[1-9][0-9]{0,3}", rank):
                records.append({"title": title[:150], "score": max(1, 101 - int(rank)),
                                "source": f"dataxapi:{name}", "board": name,
                                "as_of": day.isoformat(), "accessed": today.isoformat(),
                                "fallback_reason": reason})
    except csv.Error:
        raise ValueError("invalid_board_archive") from None
    return sorted(records, key=lambda r: -r["score"])


_UAPI_BOARDS = {"zhihu", "weibo"}


def _uapi_fresh(stamp, now):
    try:
        observed = datetime.fromisoformat(stamp)
        return observed.tzinfo is not None and timedelta(0) <= now - observed <= timedelta(hours=2)
    except (ValueError, TypeError, OverflowError):
        return False


def _uapi_or_archive(name, timeout, reason=""):
    """Read a named public aggregate only. Never propagate free-form upstream diagnostics."""
    if name not in _UAPI_BOARDS:
        raise ValueError("unsupported_uapi_board")
    try:
        raw = http_fetch("https://uapis.cn/api/v1/misc/hotboard?type=" + name, timeout=timeout)
        data = json.loads(raw)
        now = datetime.now(UTC)
        if data["type"] != name or not isinstance(data["list"], list):
            issue = "uapi_invalid_board"
        elif not _uapi_fresh(data.get("update_time"), now):
            issue = "uapi_invalid_time"
        else:
            rows = []
            for rank, entry in enumerate(data["list"][:100], 1):
                title = entry.get("title") if isinstance(entry, dict) else None
                if isinstance(title, str) and title.strip():
                    rows.append({"title": title.strip()[:150], "score": 101 - rank,
                                 "source": f"uapi:{name}", "board": name, "fallback_reason": reason,
                                 "as_of": data["update_time"], "observed_at": now.isoformat(timespec="seconds")})
            if rows:
                return rows
            issue = "uapi_empty"
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        issue = "uapi_unavailable"
    return _archived_board(name, timeout, ", ".join(filter(None, (reason, issue))))


def _board(name, timeout, dailyhot_base_url):
    """Use configured DailyHot or approved public feeds. Never request login-restricted pages."""
    if name in _UAPI_BOARDS and not dailyhot_base_url:
        return _uapi_or_archive(name, timeout)
    if dailyhot_base_url and name != "bilibili":
        try:
            data = json.loads(http_fetch(dailyhot_base_url.rstrip("/") + "/" + name,
                                         timeout=timeout, allow_loopback=True))
            rows = data["data"]
            if not isinstance(rows, list) or not rows:
                raise ValueError("dailyhot_empty")
        except (OSError, ValueError, KeyError, TypeError):
            if name in _UAPI_BOARDS:
                return _uapi_or_archive(name, timeout, "dailyhot_unavailable")
            raise
        provider = "dailyhot"
    elif name == "ithome":
        rows = _fetch_rss_feed(_BOARDS[name], timeout=timeout, limit=100)
        provider = "rss"
    else:
        data = json.loads(http_fetch(_BOARDS[name], timeout=timeout))
        if name == "bilibili":
            rows = data["data"]["list"]
        elif name == "douyin":
            rows = data["word_list"]
        else:
            rows = data["data"]
        provider = "public"
    if not isinstance(rows, list):
        raise ValueError("invalid_board")
    results = []
    for rank, entry in enumerate(rows[:100], 1):
        if not isinstance(entry, dict):
            continue
        target = entry.get("target")
        title = (entry.get("title") or entry.get("Title") or entry.get("word")
                 or (target.get("title") if isinstance(target, dict) else None))
        if not isinstance(title, str) or not title.strip():
            continue
        item = {"title": title.strip()[:150], "score": max(20, 100 - rank + 1),
                "source": f"{provider}:{name}", "board": name}
        if name == "bilibili":
            stat = entry.get("stat")
            item.update(id=entry.get("bvid"), view_count=stat.get("view") if isinstance(stat, dict) else None,
                        duration=entry.get("duration"))
        results.append(item)
    if not results and name in _UAPI_BOARDS:
        return _uapi_or_archive(name, timeout, "dailyhot_unavailable")
    return results


def fetch_public_trends(
    *,
    sources: list[str] | tuple[str, ...] = ("chinese_tech", "github_issues", "github", "hackernews"),
    rss_urls: list[str] | tuple[str, ...] = (),
    dailyhot_base_url: str = "",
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

    cache_key = (tuple(str(s).strip().casefold() for s in sources), tuple(rss_urls), dailyhot_base_url, int(limit_per_source))
    now = time.monotonic()
    if use_cache:
        with _TREND_CACHE_LOCK:
            hit = _TREND_CACHE.get(cache_key)
            if hit and (now - hit[0]) < _TREND_TTL_S:
                observed = datetime.now(UTC)
                today = observed.astimezone(timezone(timedelta(hours=8))).date().isoformat()
                if all(item.get("accessed", today) == today
                       and (item.get("provider") != "uapi" or _uapi_fresh(item["as_of"], observed))
                       for item in hit[1]["source_status"]):
                    return {**hit[1], "cache_hit": True}

    # Validate RSS URLs upfront so SSRF attempts fail explicitly instead of silently degrading
    validated_rss = [assert_public_http_url(u, allow_loopback=False) for u in rss_urls]

    fetchers = {
        "hackernews": lambda: _fetch_hackernews(timeout=timeout, limit=limit_per_source),
        "github": lambda: _fetch_github_ai(timeout=timeout, limit=limit_per_source),
        "github_issues": lambda: fetch_github_pain_points(timeout=timeout, limit=limit_per_source),
        "chinese_tech": lambda: fetch_dailyhot_chinese(timeout=timeout, limit=limit_per_source, dailyhot_base_url=dailyhot_base_url),
    }

    raw_results: list[tuple[str, list[dict[str, Any]] | None, str]] = []
    tasks: list[tuple[str, Any]] = [(str(s).strip().casefold(), fetchers[str(s).strip().casefold()]) for s in sources if str(s).strip().casefold() in fetchers]
    if "hotboards" in sources:
        tasks.extend((name, lambda n=name: _board(n, timeout, dailyhot_base_url)) for name in _BOARDS)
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
                reason = f"http_{code}" if code in (401, 403, 412, 429) else type(exc).__name__
                raw_results.append((name, None, reason))

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    statuses: list[dict[str, Any]] = []
    for name, rows, err in raw_results:
        if rows is None:
            statuses.append({"source": name, "status": "degraded", "count": 0, "error": err})
            continue
        added = 0
        for row in rows:
            key = str(row.get("url") or "").strip() or row.get("title", "")
            if key and (name in _BOARDS or key not in seen_urls):
                seen_urls.add(key)
                feed = name
                if name == "chinese_tech":
                    feed = "dailyhot" if row["source"].startswith("dailyhot:") else "v2ex"
                items.append({**row, "feed": feed})
                added += 1
        if name == "chinese_tech":
            if dailyhot_base_url and not any(item.get("source", "").startswith("dailyhot:") for item in rows):
                statuses.append({"source": "dailyhot", "status": "degraded", "count": 0})
            name = "dailyhot" if any(item.get("source", "").startswith("dailyhot:") for item in rows) else "v2ex"
        status = {"source": name, "status": "ok" if rows else "empty", "count": added,
                  "provider": rows[0]["source"].split(":")[0] if rows else ""}
        if rows and status["provider"] == "dataxapi":
            status.update(as_of=rows[0]["as_of"], accessed=rows[0]["accessed"],
                          attribution="https://github.com/data-x-api/hot-search-archive")
        elif rows and status["provider"] == "uapi":
            status.update(as_of=rows[0]["as_of"], observed_at=rows[0]["observed_at"],
                          attribution="https://uapis.cn/docs/api-reference/get-misc-hotboard")
        if rows and rows[0].get("fallback_reason"):
            status["error"] = rows[0]["fallback_reason"]
        statuses.append(status)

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
        pillar = _infer_pillar(f"{title} {item.get('summary', '')}", pillar_focus)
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
        "> 人工拍板工作流（HITL）：候选融合只读 KMM 知识库、中文热榜、GitHub Issues 痛点挖掘与历史数据权重；回复编号即可生成「1 篇母稿 + 4 端原生重构 + 个人数字花园 + 可选音频播客」。",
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
