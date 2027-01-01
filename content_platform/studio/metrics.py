"""Read-only article counters, batch imports and trend reporting for Studio."""

from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Any

from content_platform.auth_registry import REQUIRED_COOKIE_NAMES, extract_cookies

from .config import StudioConfig, load_env_key_values
from .ledger import (
    _COUNTS, _CST, _DIMENSIONS, _extract_metric_records, StudioLedger,
    collect_cookie_warnings, metric_score, metric_time, pillar_weights,
)
from .runtime import assert_public_http_url

_ALIASES = {
    "views": ("views", "impressions", "exposure", "read_count", "view_count", "play_count", "曝光", "阅读", "播放"),
    "likes": ("likes", "like_count", "digg_count", "voteup_count", "点赞"),
    "comments": ("comments", "comment_count", "评论"),
    "saves": ("saves", "collect_count", "favorite_count", "收藏"),
    "shares": ("shares", "share_count", "转发", "分享"),
    "completion_rate": ("completion_rate", "finish_rate", "完播率", "完播"),
}
_ALLOWED_HOSTS = {"api.juejin.cn", "www.zhihu.com", "api.weixin.qq.com"}


def _completion(value, unit, *, undeclared) -> float:
    """Return 0-100. The size of a number never decides its unit."""
    text = str(value).strip()
    unit = unit or ("percent_string" if text.endswith("%") else "percent")
    if unit not in ("ratio", "percent", "percent_string") or text.endswith("%") != (unit == "percent_string"):
        raise ValueError("invalid_completion_rate_unit")
    number = float(text.removesuffix("%"))
    if undeclared and number <= 1:
        raise ValueError("completion_rate_unit_required")
    number = round(number * 100, 4) if unit == "ratio" else number
    if not math.isfinite(number) or not 0 <= number <= 100:
        raise ValueError("invalid_completion_rate")
    return number


def _counters(row: dict[str, Any], source: str = "") -> dict[str, Any]:
    result = {}
    for name, aliases in _ALIASES.items():
        value = next((row[k] for k in aliases if row.get(k) not in (None, "")), None)
        if value is None:
            continue
        if isinstance(value, bool):
            raise ValueError("invalid_counter")
        text = str(value).strip()
        if name == "completion_rate":
            unit = row.get("completion_rate_unit")
            # Forms and MCP document 0-100. A collector export has no such contract, so 0.8 needs a unit.
            result[name] = _completion(value, unit, undeclared=source == "snapshot" and not unit and not text.endswith("%"))
        else:
            if not re.fullmatch(r"\d{1,18}|\d{1,3}(,\d{3}){1,5}", text):
                raise ValueError("invalid_counter")
            result[name] = int(text.replace(",", ""))
    return result


def _record(ledger: StudioLedger, row: dict[str, Any], source: str) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError("expected_record")
    data = dict(row.get("metrics") or {}) if isinstance(row.get("metrics"), dict) else {}
    data.update(row)
    platform = str(data.get("platform") or data.get("channel") or "").strip().casefold()
    platform = {"xhs": "xiaohongshu", "wxgzh": "wechat"}.get(platform, platform)
    if not re.fullmatch("[a-z][a-z0-9_-]{0,39}", platform):
        raise ValueError("invalid_platform")
    fields = {k: str(data.get(k) or "").strip() for k in ("job_id", "title", *_DIMENSIONS)}
    fields["title"] = fields["title"] or str(data.get("article_title") or data.get("work_title") or "").strip()
    if any(len(v) > 512 or re.search(r"[\x00-\x1f]|(?i:bearer\s+|(?:cookie|authorization|token|secret|password|api[_-]?key)\s*[:=])", v)
           for v in fields.values()):
        raise ValueError("invalid_metadata")
    identifier = str(data.get("external_id") or data.get("article_id") or data.get("content_id") or "").strip()
    if identifier and not re.fullmatch(r"[a-zA-Z0-9_:.-]{1,160}", identifier):
        raise ValueError("invalid_work_id")
    if not any((fields["title"], identifier, fields["job_id"])):
        raise ValueError("missing_work_identity")
    at = data.get("recorded_at") or data.get("collected_at") or data.get("date") or ""
    if not isinstance(at, str) or (at and metric_time(at) > metric_time() + timedelta(minutes=10)):
        raise ValueError("invalid_date")
    return ledger.record_metrics(platform=platform, recorded_at=at, source=source,
                                 external_id=identifier, **fields, **_counters(data, source))


def import_metrics(ledger: StudioLedger, records: list[dict[str, Any]], *, source: str = "manual") -> dict[str, Any]:
    """Use explicit totals, never invented zero snapshots. Partial failures report row numbers only."""
    if not isinstance(records, list) or len(records) > 5000:
        raise ValueError("expected_at_most_5000_records")
    inserted = skipped = 0
    rejected = []
    for index, item in enumerate(records):
        try:
            result = _record(ledger, item, source)
        except (TypeError, ValueError, OverflowError):
            rejected.append(index)
            continue
        if result["changed"]:
            inserted += 1
        else:
            skipped += 1
    return {
        "ok": not rejected, "records_seen": len(records), "inserted": inserted, "skipped": skipped,
        "rejected": len(rejected), "rejected_indices": rejected, "pillar_weights": ledger.compute_pillar_weights(),
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url: str, *, params=None, payload=None, cookie: str = "", proxy: str = "") -> dict:
    """Only call fixed statistics endpoints. Never follow credential-bearing redirects."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in _ALLOWED_HOSTS:
        raise ValueError("unapproved_metrics_origin")
    assert_public_http_url(url)
    query = "?" + urllib.parse.urlencode(params) if params else ""
    body = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url + query, data=body, headers={
        "User-Agent": "Mozilla/5.0", "Accept": "application/json", "Content-Type": "application/json",
    })
    if parsed.netloc == "www.zhihu.com":
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
        req.add_header("Referer", "https://www.zhihu.com/")
        req.remove_header("Content-type")
    if cookie:
        req.add_unredirected_header("Cookie", cookie)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy} if proxy else {}), _NoRedirect())
    try:
        with opener.open(req, timeout=4) as response:
            data = json.loads(response.read(4 * 1024 * 1024))
    except urllib.error.HTTPError as exc:
        exc.close()
        raise ValueError("http_unavailable") from None
    if not isinstance(data, dict):
        raise ValueError("invalid_response")
    return data


def _session(config: StudioConfig, platform: str) -> tuple[str, str]:
    from .publishers import _resolve_cookie_storage

    meta = {}
    if config.legacy_config_path and config.legacy_config_path.is_file():
        legacy = json.loads(config.legacy_config_path.read_bytes())
        meta = legacy.get("publishers", {}).get("platforms", {}).get(platform, {})
    user_id = os.environ.get(f"STUDIO_{platform.upper()}_USER_ID") or meta.get("user_id") or ""
    health = collect_cookie_warnings(config, include_all=True)
    if any(r["platform"] == platform and r["days_left"] <= 0 for r in health["items"]):
        return "", str(user_id)
    _, storage = _resolve_cookie_storage(config, platform)
    host = "api.juejin.cn" if platform == "juejin" else "www.zhihu.com"
    values = {}
    for entry in extract_cookies(storage):
        if not isinstance(entry, dict):
            continue
        domain = str(entry.get("domain") or host).lstrip(".").lower()
        if "." not in domain or (domain != host and not host.endswith("." + domain)):
            continue
        expiry = float(entry.get("expires") or entry.get("expirationDate") or -1)
        if expiry > 0 and expiry <= time.time():
            continue
        name, value = str(entry.get("name") or ""), str(entry.get("value") or "")
        if re.fullmatch(r"[a-zA-Z0-9_.-]+", name) and value and not re.search(r"[\x00-\x1f;\x7f]", value):
            values[name] = value
    if not REQUIRED_COOKIE_NAMES[platform].intersection(values):
        return "", str(user_id)
    return "; ".join(f"{k}={v}" for k, v in values.items()), str(user_id)


def _articles(config: StudioConfig, platform: str) -> tuple[str, list[dict]]:
    cookie, profile = _session(config, platform)
    if not cookie and not profile:
        return "missing_profile_or_session", []
    if platform == "juejin":
        if not profile:
            me = _read("https://api.juejin.cn/user_api/v1/user/get", cookie=cookie)
            profile = str((me.get("data") or {}).get("user_id") or "")
        if not profile.isdigit():
            return "profile_unavailable", []
        page = _read("https://api.juejin.cn/content_api/v1/article/query_list", cookie=cookie,
                     payload={"user_id": profile, "sort_type": 2, "cursor": "0", "limit": 30})
    else:
        if not profile:
            me = _read("https://www.zhihu.com/api/v4/me", cookie=cookie)
            profile = str(me.get("url_token") or me.get("id") or "")
        if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", profile):
            return "profile_unavailable", []
        page = _read(f"https://www.zhihu.com/api/v4/members/{profile}/articles", cookie=cookie,
                     params={"offset": 0, "limit": 20, "include": "data[*].comment_count,voteup_count,read_count"})
    if page.get("err_no") or page.get("error") or not isinstance(page.get("data"), list):
        return "articles_unavailable", []
    rows = []
    for entry in page["data"]:
        if not isinstance(entry, dict):
            continue
        obj = entry.get("article_info") or entry
        if not isinstance(obj, dict):
            continue
        if platform == "juejin" and obj.get("user_id") and str(obj["user_id"]) != profile:
            continue
        if platform == "zhihu" and isinstance(obj.get("author"), dict):
            authors = {str(obj["author"][k]) for k in ("url_token", "id") if obj["author"].get(k)}
            if authors and profile not in authors:
                continue
        try:
            counts = _counters(obj)
        except ValueError:
            continue
        if obj.get("title") and counts:
            rows.append({"platform": platform, "title": obj["title"],
                         "external_id": str(obj.get("article_id") or obj.get("id") or ""), **counts})
    return ("ok" if rows else "no_reported_counters"), rows


_WECHAT_DAYS = 14  # Most reading happens in the first two weeks.


def _wechat_identity(entry) -> str:
    """msg_data_id plus article index, for example 12003_3."""
    message, index = str(entry.get("msg_data_id") or entry.get("msgid") or ""), entry.get("idx", entry.get("index"))
    if re.fullmatch(r"\d+_\d+", message):
        return message
    return f"{message}_{index}" if message.isdigit() and re.fullmatch(r"\d+", str(index)) else ""


def _wechat(config: StudioConfig) -> tuple[str, list[dict]]:
    creds = load_env_key_values(config.wechat_env_file)
    aid = creds.get("WECHAT_APP_ID") or creds.get("WECHAT_APPID")
    secret = creds.get("WECHAT_APP_SECRET") or creds.get("WECHAT_SECRET")
    if not (aid and secret):
        return "missing_credentials", []
    token = _read("https://api.weixin.qq.com/cgi-bin/token",
                  params={"grant_type": "client_credential", "appid": aid, "secret": secret}, proxy=config.wechat_proxy)
    if not token.get("access_token"):
        return ("whitelist_required" if token.get("errcode") == 40164 else "authorization_unavailable"), []
    # This endpoint takes a single publication date, up to yesterday. Each detail is cumulative.
    rows = []
    delayed = unidentified = False
    deadline = time.monotonic() + 11
    for offset in range(1, _WECHAT_DAYS + 1):
        if time.monotonic() >= deadline:
            return "partial_timeout", rows
        day = (datetime.now(_CST).date() - timedelta(days=offset)).isoformat()
        try:
            page = _read("https://api.weixin.qq.com/datacube/getarticletotaldetail",
                         params={"access_token": token["access_token"]}, payload={"begin_date": day, "end_date": day},
                         proxy=config.wechat_proxy)
        except (OSError, ValueError):
            return "statistics_unavailable", rows
        if page.get("errcode") == 48001:
            return "statistics_permission_required_48001", rows
        if page.get("errcode") or not isinstance(page.get("list"), list):
            return ("whitelist_required" if page.get("errcode") == 40164 else "statistics_unavailable"), rows
        delayed |= bool(page.get("is_delay"))
        for entry in page["list"]:
            latest = max(entry.get("detail_list") or [], key=lambda d: d.get("stat_date", ""), default={})
            details = latest.get("detail") or latest
            counts = {key: details[field] for field, key in (
                ("read_user", "views"), ("like_user", "likes"), ("collection_user", "saves"),
                ("comment_count", "comments"), ("share_user", "shares"),
            ) if details.get(field) is not None}
            if details.get("read_finish_rate") is not None:
                try:
                    counts["completion_rate"] = _completion(details["read_finish_rate"], "ratio", undeclared=False)
                except (ValueError, TypeError):
                    continue
            if entry.get("title") and counts:
                identity = _wechat_identity(entry)
                if not identity:
                    unidentified = True  # One message can hold eight articles. Never guess which.
                    continue
                rows.append({"platform": "wechat", "title": entry["title"], "external_id": identity,
                             "recorded_at": latest.get("stat_date") or day, "completion_rate_unit": "percent", **counts})
    return ("delayed" if delayed else "ok" if rows else
            "article_identity_missing" if unidentified else "no_reported_counters"), rows


def _snapshot(config: StudioConfig) -> tuple[str, list[dict]]:
    path = config.perf_snapshot_path
    if not path or not path.is_file():
        return "perf_snapshot_not_found", []
    if path.stat().st_size > 16 * 1024 * 1024:
        return "snapshot_too_large", []
    payload = json.loads(path.read_bytes())
    records = _extract_metric_records(payload)
    # Legacy collectors may nest article exports below a platform envelope.
    if isinstance(payload, dict):
        for platform, blob in (payload.get("platforms") or {}).items():
            for article in _extract_metric_records(blob):
                records.append({**article, "platform": platform})
    captured = payload.get("collected_at") if isinstance(payload, dict) else ""
    captured = captured or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    for row in records:
        if not any(row.get(k) for k in ("recorded_at", "collected_at", "date")):
            row["recorded_at"] = captured
    return "ok", records


def sync_metrics(config: StudioConfig, ledger: StudioLedger) -> dict[str, Any]:
    """Read independent sources under a shared budget. Only the caller writes observations."""
    result: dict[str, Any] = {
        "ok": True, "source_path": str(config.perf_snapshot_path or ""), "collectors": {},
        "records_seen": 0, "inserted": 0, "skipped": 0, "rejected": 0,
    }
    sources = {"snapshot": (_snapshot, config), "wechat": (_wechat, config),
               "juejin": (_articles, config, "juejin"), "zhihu": (_articles, config, "zhihu")}
    pool = ThreadPoolExecutor(max_workers=len(sources))
    try:
        tasks = {key: pool.submit(fn, *args) for key, (fn, *args) in sources.items()}
        done, _ = wait(tasks.values(), timeout=15)
        for key, future in tasks.items():
            status, rows = "timeout", []
            if future in done:
                try:
                    status, rows = future.result()
                except Exception as exc:
                    status = "unavailable:" + type(exc).__name__
            if key == "snapshot" and status != "ok":
                result["note"] = status
            details = result["collectors"][key] = {"status": status, "records_seen": len(rows)}
            if key == "wechat":
                # An export saying "wechat" is not the official statistics interface.
                details["verified"] = status in ("ok", "delayed", "no_reported_counters")
            if rows:
                if len(rows) > 5000:
                    details["status"] = "too_many_records"
                    continue
                imported = import_metrics(ledger, rows, source=key)
                for name in ("records_seen", "inserted", "skipped", "rejected"):
                    details[name] = imported[name]
                    result[name] += imported[name]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    result["pillar_weights"] = ledger.compute_pillar_weights()
    with ledger._tx() as db:
        recent = db.execute("""SELECT job_id,platform,MAX(created_at) AS saved_at FROM studio_deliveries
                               WHERE status='draft_saved' GROUP BY job_id,platform
                               ORDER BY saved_at DESC LIMIT 50""").fetchall()
    result["drafts"] = {"status": "unpublished_no_public_counters", "items": [dict(row) for row in recent],
                        "remote_last_24h": ledger.summary_counts()["remote_by_platform"]}
    return result


def _group(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple, list] = defaultdict(list)
    names = ("platform", *_DIMENSIONS)
    for row in rows:
        groups[tuple(row[k] for k in names)].append(row)
    result = []
    for dims, items in groups.items():
        counts = {}
        for k in _COUNTS:
            measured = [r[k] for r in items if k in r["observed"].split(",")]
            counts[k] = sum(measured) if measured else None
        rates = [r["completion_rate"] for r in items if r.get("completion_rate") is not None]
        result.append({**dict(zip(names, dims)), **counts, "posts": len(items),
                       "completion_rate": round(sum(rates) / len(rates), 2) if rates else None,
                       "score": round(sum(metric_score(r) for r in items) / len(items), 2)})
    return sorted(result, key=lambda item: item["score"], reverse=True)


def metrics_dashboard(ledger: StudioLedger) -> dict[str, Any]:
    """A daily trend uses each work's last observed total that day, never summed across days."""
    cutoff = (datetime.now(_CST).date() - timedelta(days=29)).isoformat()
    by_day: dict[str, list[dict]] = defaultdict(list)
    with ledger._tx() as conn:
        for sample in conn.execute("SELECT day,snapshot FROM studio_metric_daily WHERE day>=? ORDER BY day", (cutoff,)):
            by_day[sample["day"]].append(json.loads(sample["snapshot"]))
    latest = {}
    trend, weights = [], []
    for day, items in by_day.items():
        latest.update({row["id"]: row for row in items})
        trend.extend({"date": day, **group} for group in _group(items))
        weights.append({"date": day, "pillar_weights": pillar_weights(list(latest.values()))})
    rows = list(latest.values())
    ranked = sorted(({**r, "score": metric_score(r)} for r in rows), key=lambda r: r["score"], reverse=True)
    for row in ranked:
        for key in _COUNTS:
            if key not in row["observed"].split(","):
                row[key] = None
    return {
        "ok": True, "groups": _group(rows), "trend": trend, "weights": weights,
        "top": ranked[:5], "bottom": ranked[::-1][:5], "pillar_weights": pillar_weights(rows),
        "posts": len(rows),
    }
