"""Bounded, read-only vertical discovery. No browser state or external writes.

Return source measurements separately from scores. Keep raw headlines in memory
for classification only. Never put provider responses or exception text in logs.
"""
from __future__ import annotations

import html
import json
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit, urlunsplit

from . import sources

_REDDIT = {
    "ChatGPT": "enterprise_admin_ai", "Productivity": "enterprise_admin_ai",
    "LifeProTips": "manufacturing_ai", "cats": "douyin_pet", "CatAdvice": "douyin_pet",
    "dogs": "douyin_pet", "Puppy101": "douyin_pet",
}
_BILI = {"bilibili_knowledge": 36, "bilibili_tech": 188, "bilibili_animals": 217}
_RSS = {
    "sspai": ("https://sspai.com/feed", "sspai.com"),
    "qbitai": ("https://www.qbitai.com/feed", "qbitai.com"),
    "36kr_ai": ("https://www.36kr.com/feed-article", "36kr.com"),
    "jiqizhixin": ("", "jiqizhixin.com"),
}
# Forums and libraries below publish a date and a real count with every item, so heat is measured, not assumed.
_COMMENT_RSS = {
    "appinn": ("https://www.appinn.com/feed/", "appinn.com", "opensource_automation"),
    "mrexcel": ("https://www.mrexcel.com/board/forums/excel-questions.10/index.rss", "mrexcel.com", "enterprise_admin_ai"),
    "whole_dog_journal": ("https://www.whole-dog-journal.com/feed/", "whole-dog-journal.com", "douyin_pet"),
}
_LEMMY = {
    "lemmy_opensource": ("lemmy.ml", "opensource", "opensource_automation"),
    "lemmy_selfhosted": ("lemmy.world", "selfhosted", "opensource_automation"),
    "lemmy_android": ("lemmy.world", "android", "manufacturing_ai"),
    "lemmy_cat": ("lemmy.world", "cat", "douyin_pet"),
    "lemmy_dogs": ("lemmy.world", "dogs", "douyin_pet"),
}
_STACK = {
    "stack_webapps": ("webapps", "enterprise_admin_ai"), "stack_android": ("android", "manufacturing_ai"),
    "stack_apple": ("apple", "manufacturing_ai"),
    "stack_diy": ("diy", "manufacturing_ai"), "stack_lifehacks": ("lifehacks", "manufacturing_ai"),
    "stack_pets": ("pets", "douyin_pet"),
}
_DEV = {"dev_opensource": ("opensource", "opensource_automation"), "dev_productivity": ("productivity", "enterprise_admin_ai")}
_HN = {"hackernews": ("open source AI tool", "opensource_automation"), "hackernews_opensource": ("open source", "opensource_automation"),
       "hackernews_office": ("ChatGPT", "enterprise_admin_ai"), "hackernews_battery": ("battery life", "manufacturing_ai")}
DATED = {*_RSS, *_COMMENT_RSS, *_LEMMY, *_STACK, *_DEV, *_HN, "github_new", "openai_forum"}
_YT = {
    "enterprise_admin_ai": "AI office productivity tutorial",
    "opensource_automation": "open source tools beginner tutorial",
    "manufacturing_ai": "everyday household tips",
    "douyin_pet": "cat dog care tips",
}
_NOISE = re.compile(r"融资|融得|募资|估值超|领投|跟投|A轮|B轮|独角兽|明星|娱乐圈|绯闻|恋情|八卦|票房|"
                    r"\b(?:celebrity|gossip|funding round|raises? \$|series [A-F] funding)\b", re.I)
_AI = re.compile(r"人工智能|大模型|智能体|机器学习|深度学习|生成式|机器人|智能助手|豆包|通义千问|"
                 r"(?<![a-z])(?:AI|LLM|Copilot|Kimi)(?![a-z])|OpenAI|GPT|DeepSeek|Claude|Gemini", re.I)


class _Skip(Exception):
    """Only fixed local status labels may be passed here."""


def _count(value):
    text = str(value)
    return int(text) if re.fullmatch("[0-9]{1,18}", text) else None


def _time(value):
    try:
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, UTC)
        if isinstance(value, str):
            try:
                stamp = datetime.fromisoformat(value.replace("  +", " +"))
            except ValueError:
                stamp = parsedate_to_datetime(value)
            if stamp.tzinfo:
                return stamp.astimezone(UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def _link(value, domain):
    if not isinstance(value, str) or re.search(r"[\s\\<>]", value) or len(value) > 1200:
        return ""
    try:
        p = urlsplit(value)
    except ValueError:
        return ""
    if p.scheme not in ("https", "http") or not re.fullmatch(
            r"(?:[a-zA-Z0-9-]+\.)*" + re.escape(domain), p.netloc, re.I):
        return ""
    if not p.path.strip("/"):
        return ""
    return urlunsplit(("https", p.netloc, p.path, "", ""))


def _row(title, url, *, date=None, lane="", views=None, likes=None, comments=None, score=None, rank=None, **extra):
    return dict(title=title, url=url, lane=lane, published_at=date.isoformat() if date else "",
                views=_count(views), likes=_count(likes), comments=_count(comments),
                score=_count(score), rank=_count(rank), **extra)


def _reddit(get, sub, now):
    # Reddit requires explicit approval and a registered OAuth client, even for
    # public subreddits. Do not switch to anonymous HTML or unofficial mirrors.
    access = os.getenv("STUDIO_REDDIT_ACCESS_TOKEN", "").strip()
    agent = os.getenv("STUDIO_REDDIT_USER_AGENT", "").strip()
    if not (access and agent and os.getenv("STUDIO_REDDIT_APPROVED") == "1"):
        raise _Skip("approval_required")
    headers = {"User-Agent": agent, "Authorization": "Bearer " + access}
    body = json.loads(get(f"https://oauth.reddit.com/r/{sub}/top?t=week&limit=50&raw_json=1", headers=headers))
    posts = body["data"]["children"]
    rows = []
    for rank, obj in enumerate(posts[:50], 1):
        post = obj.get("data", {})
        date = _time(post.get("created_utc"))
        title = post.get("title")
        identity = post.get("id")
        if (not date or not now - timedelta(days=7) <= date <= now or post.get("over_18")
                or post.get("stickied") or post.get("removed_by_category") or post.get("promoted")
                or str(post.get("subreddit", "")).lower() != sub.lower()
                or not isinstance(title, str) or not re.search(r"[?？]|\b(?:how|why|what|advice|help)\b", title, re.I)
                or not isinstance(identity, str) or not re.fullmatch("[a-z0-9]{2,18}", identity)):
            continue
        score, comments = _count(post.get("score")), _count(post.get("num_comments"))
        if (score or 0) < 50 and (comments or 0) < 20:
            continue
        ratio = post.get("upvote_ratio")
        if type(ratio) not in (float, int) or not 0 <= ratio <= 1:
            ratio = None
        # Reddit scores are not exact upvote counts.
        rows.append(_row(title, f"https://www.reddit.com/r/{sub}/comments/{identity}/", date=date,
                         lane=_REDDIT[sub], score=score, comments=comments, rank=rank, upvote_ratio=ratio,
                         comments_per_score=comments / score if score and comments is not None else None))
    return len(posts), rows


def _bilibili(get, name):
    raw = json.loads(get(f"https://api.bilibili.com/x/web-interface/ranking/v2?rid={_BILI[name]}&type=all"))
    code = raw.get("code")
    if type(code) is not int:
        raise _Skip("invalid_response")
    if code:
        blocked = abs(code) in (101, 102, 104, 111, 352, 401, 403, 412, 429, 509, 799)
        raise _Skip("provider_rejected" if blocked else "board_unavailable", 0, code)
    entries = raw["data"]["list"]
    rows = []
    for rank, entry in enumerate(entries[:100], 1):
        code = entry.get("bvid")
        if isinstance(code, str) and re.fullmatch("BV[A-Za-z0-9]{10}", code):
            stat = entry.get("stat") or {}
            rows.append(_row(entry.get("title"), "https://www.bilibili.com/video/" + code,
                             date=_time(entry.get("pubdate")), views=stat.get("view"), likes=stat.get("like"),
                             comments=stat.get("reply"), rank=rank))
    return len(entries), rows


def _feed(get, url):
    raw = get(url)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise _Skip("invalid_feed")
    root = ET.fromstring(raw)
    if root.tag != "rss":
        raise _Skip("invalid_feed")
    return root.findall("./channel/item")


def _rss(get, name):
    url, domain, lane = (*_RSS[name], "") if name in _RSS else _COMMENT_RSS[name]
    if name == "jiqizhixin":
        # The free reader subscription does not authorize agent integration.
        url = os.getenv("STUDIO_JIQIZHIXIN_RSS_URL", "")
        if not url.startswith("https://") or not _link(url, domain):
            raise _Skip("approval_required")
    entries = _feed(get, url)
    rows = []
    for item in entries[:100]:
        title = unicodedata.normalize("NFKC", item.findtext("title") or "")
        if name == "36kr_ai" and not _AI.search(title):
            continue
        url = _link((item.findtext("link") or "").strip(), domain)
        # A chronological feed position and the RSS <comments> *link* are not popularity.
        # The optional slash:comments element is an actual count.
        comments = item.findtext("{http://purl.org/rss/1.0/modules/slash/}comments")
        rows.append(_row(title, url, date=_time(item.findtext("pubDate")), lane=lane, comments=comments))
    return len(entries), rows


def _lemmy(get, name):
    host, community, lane = _LEMMY[name]
    posts = json.loads(get(f"https://{host}/api/v3/post/list?community_name={community}&sort=TopWeek&limit=40"))["posts"]
    rows = []
    for entry in posts[:40]:
        post, counts = entry["post"], entry["counts"]
        if post.get("nsfw") or post.get("removed") or post.get("deleted") or not _count(post.get("id")):
            continue
        rows.append(_row(post.get("name"), f"https://{host}/post/{post['id']}", date=_time(post.get("published")), lane=lane,
                         score=counts.get("score"), comments=counts.get("comments")))
    return len(posts), rows


def _stack(get, name, now):
    site, lane = _STACK[name]
    since = int((now - timedelta(days=7)).timestamp())
    items = json.loads(get("https://api.stackexchange.com/2.3/questions?" + urlencode(
        dict(site=site, sort="creation", order="desc", pagesize=50, fromdate=since))))["items"]
    return len(items), [_row(html.unescape(str(item.get("title") or "")),
                             f"https://{site}.stackexchange.com/questions/{item['question_id']}",
                             date=_time(item.get("creation_date")), lane=lane, views=item.get("view_count"),
                             score=item.get("score"), comments=item.get("answer_count"))
                        for item in items[:50] if _count(item.get("question_id"))]


def _dev(get, name):
    tag, lane = _DEV[name]
    items = json.loads(get(f"https://dev.to/api/articles?tag={tag}&top=7&per_page=50"))
    return len(items), [_row(item.get("title"), _link(item.get("url"), "dev.to"), date=_time(item.get("published_at")), lane=lane,
                             likes=item.get("positive_reactions_count"), comments=item.get("comments_count"))
                        for item in items[:50]]


def _openai_forum(get):
    """ChatGPT users' own problems. One product's forum, not a general board."""
    topics = json.loads(get("https://community.openai.com/top.json?period=weekly"))["topic_list"]["topics"]
    return len(topics), [_row(t.get("title"), f"https://community.openai.com/t/{t['id']}", date=_time(t.get("created_at")),
                              lane="enterprise_admin_ai", views=t.get("views"), likes=t.get("like_count"),
                              comments=t.get("reply_count"))
                         for t in topics[:50] if _count(t.get("id")) and not t.get("pinned")]


def _github_new(get, now):
    """Projects created this week, with the stars they earned since."""
    since = (now - timedelta(days=7)).date().isoformat()
    items = json.loads(get("https://api.github.com/search/repositories?" + urlencode(
        dict(q=f"topic:self-hosted created:>={since}", sort="stars", order="desc", per_page=30)), timeout=10))["items"]
    return len(items), [_row(f"{item['full_name']} {item.get('description') or ''}", _link(item.get("html_url"), "github.com"),
                             date=_time(item.get("created_at")), lane="opensource_automation", score=item.get("stargazers_count"))
                        for item in items[:30]]


def _github(get):
    page = get("https://github.com/trending?since=weekly", timeout=10).decode()
    rows = []
    cards = re.findall(r"<article\b[^>]*>(.*?)</article>", page, re.S)
    if not cards:
        raise _Skip("missing_trending_list")
    for rank, card in enumerate(cards[:50], 1):
        heading = re.search(r"<h2\b[^>]*>(.*?)</h2>", card, re.S)
        repo = re.search(r'href="/([\w.-]+/[\w.-]+)"', heading[1], re.ASCII) if heading else None
        if not repo or any(part in (".", "..") for part in repo[1].split("/")):
            continue
        desc = re.search(r"<p\b[^>]*>(.*?)</p>", card, re.S)
        title = repo[1] + (" " + html.unescape(re.sub(r"<[^>]+>", "", desc[1])) if desc else "")
        stars = re.search(r"([\d,]{1,18})\s+stars? this week", card)
        rows.append(_row(title, "https://github.com/" + repo[1], lane="opensource_automation",
                         score=stars[1].replace(",", "") if stars else None, rank=rank))
    return len(cards), rows


def _hackernews(get, name, now):
    """A topical search limited to this week. Without the limit it returns the best stories of all time."""
    query, lane = _HN[name]
    since = int((now - timedelta(days=7)).timestamp())
    data = json.loads(get("https://hn.algolia.com/api/v1/search?" + urlencode(
        dict(tags="story", query=query, numericFilters=f"created_at_i>{since}", hitsPerPage=50))))
    entries = data["hits"]
    rows = [_row(item.get("title"), "https://news.ycombinator.com/item?id=" + str(item["objectID"]),
                 lane=lane, date=_time(item.get("created_at_i")), score=item.get("points"), comments=item.get("num_comments"))
            for item in entries[:50] if _count(item.get("objectID"))]
    return len(entries), rows


def _youtube(get, now):
    key = os.getenv("STUDIO_YOUTUBE_API_KEY", "").strip()
    if not key:
        raise _Skip("not_configured")
    if os.getenv("STUDIO_YOUTUBE_DERIVED_METRICS_APPROVED") != "1":
        raise _Skip("derived_metrics_approval_required")

    def request(endpoint, **params):
        url = "https://youtube.googleapis.com/youtube/v3/" + endpoint + "?" + urlencode(params)
        return json.loads(get(url, headers={"X-Goog-Api-Key": key}))["items"]

    since = now - timedelta(days=7)
    chosen = {}
    # At most four searches and two batched metadata calls. All IDs are public.
    for lane, term in _YT.items():
        hits = request("search", part="snippet", q=term, order="viewCount", type="video",
                       publishedAfter=since.isoformat(timespec="seconds"), maxResults=10, safeSearch="strict")
        for item in hits[:10]:
            video = item["id"].get("videoId")
            if isinstance(video, str) and re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
                chosen.setdefault(video, lane)
    if not chosen:
        return 0, []
    videos = request("videos", part="snippet,statistics", id=",".join(chosen))
    channel_ids = {v["snippet"]["channelId"] for v in videos if v.get("id") in chosen}
    if not channel_ids:
        raise _Skip("missing_video_statistics", len(chosen))
    channels = request("channels", part="statistics", id=",".join(sorted(channel_ids)))
    visible = {c["id"]: _count(c["statistics"].get("subscriberCount"))
               for c in channels if c["statistics"].get("hiddenSubscriberCount") is False}
    rows = []
    for item in videos:
        snippet, stats = item["snippet"], item["statistics"]
        stamp, vid = _time(snippet.get("publishedAt")), item.get("id")
        if vid not in chosen or not stamp or not since <= stamp <= now:
            continue
        views = _count(stats.get("viewCount"))
        subscribers = visible.get(snippet["channelId"])
        outlier = views / subscribers if views is not None and subscribers else None
        rows.append(_row(snippet.get("title"), "https://www.youtube.com/watch?v=" + vid, date=stamp,
                         lane=chosen[vid], views=views, likes=stats.get("likeCount"), comments=stats.get("commentCount"),
                         subscriber_count=subscribers, outlier=outlier,
                         low_follower_breakout=outlier >= 3 if outlier is not None else None))
    return len(chosen), rows


def collect(*, now: datetime, timeout=6, fetch=None):
    """Return public evidence and one independent status for each provider/board."""
    if now.utcoffset() is None:
        raise ValueError("timezone_required")
    now = now.astimezone(UTC)
    stamp = now.isoformat(timespec="seconds")
    read = fetch or sources.http_fetch

    def get(url, **kwargs):
        if sources.is_broad_list(url):
            raise _Skip("broad_trending_blocked")
        kwargs.setdefault("timeout", timeout)
        try:
            return read(url, **kwargs)
        except OSError as exc:
            # One more try for a dropped connection. Never after a refusal or a full timeout.
            if isinstance(exc, TimeoutError) or isinstance(exc.errno, int) and 300 <= exc.errno <= 599:
                raise
            return read(url, **kwargs)

    jobs = [("A", "reddit_" + sub.lower(), _reddit, (sub, now)) for sub in _REDDIT]
    jobs.extend(("B", name, _rss, (name,)) for name in (*_RSS, *_COMMENT_RSS))
    jobs.extend(("B", name, _lemmy, (name,)) for name in _LEMMY)
    jobs.extend(("B", name, _stack, (name, now)) for name in _STACK)
    jobs.extend(("B", name, _dev, (name,)) for name in _DEV)
    jobs.extend(("B", name, _hackernews, (name, now)) for name in _HN)
    jobs.extend([("B", "github_trending", _github, ()), ("B", "github_new", _github_new, (now,)),
                 ("B", "openai_forum", _openai_forum, ())])
    jobs.append(("D", "youtube", _youtube, (now,)))

    def probe(job):
        group, source, load, args = job
        status = dict(group=group, source=source, status="unavailable", count=0,
                      eligible=0, observed_at=stamp, reason="")
        rows = []
        try:
            count, items = load(get, *args)
            status["count"] = count
            for item in items:
                if not isinstance(item["title"], str) or not item["url"]:
                    continue
                title = " ".join(item["title"].split())
                if not title or _NOISE.search(title):
                    continue
                item.update(source=source, title=title[:240], observed_at=stamp)
                rows.append(item)
            status.update(status="ok" if rows else "empty", eligible=len(rows))
            if count and not rows:
                status["reason"] = "no_eligible_rows"
        except _Skip as exc:
            status["reason"] = exc.args[0]
            if len(exc.args) >= 2:
                status["count"] = exc.args[1]
            if len(exc.args) == 3:
                status["provider_code"] = exc.args[2]
            if status["reason"] == "not_configured":
                status["status"] = "not_configured"
        except TimeoutError:
            status["reason"] = "timeout"
        except OSError as exc:
            status["reason"] = f"http_{exc.errno}" if isinstance(exc.errno, int) and 300 <= exc.errno <= 599 else "network"
        except Exception:  # isolate provider schema changes and never expose request headers or URLs
            status["reason"] = "invalid_response"
        return status, rows

    def boards():
        # Serial access: never retry another category after an explicit refusal.
        results, rejected = [], False
        for name in _BILI:
            if rejected:
                results.append((dict(group="B", source=name, status="skipped", count=0, eligible=0,
                                     observed_at=stamp, reason="board_access_rejected"), []))
                continue
            result = probe(("B", name, _bilibili, (name,)))
            results.append(result)
            rejected = result[0]["reason"] in ("http_401", "http_403", "http_412", "http_429", "provider_rejected")
        return results

    with ThreadPoolExecutor(max_workers=12) as pool:
        bilibili = pool.submit(boards)
        results = list(pool.map(probe, jobs)) + bilibili.result()
    return {"sources": [s for s, _ in results], "items": [item for _, rows in results for item in rows]}
