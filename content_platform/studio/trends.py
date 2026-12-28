"""Public-only weekly trends. Never put raw titles, transcripts or user profile state into prompts."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from ..hot_viral_intelligence import build_hot_viral_intelligence
from . import sources
from .playbooks import ENGLISH, check_lane
from .runtime import assert_in_workspace

_QUERIES = {
    "opensource_automation": ("Python workflow automation", "Python 自动化实战", "pythonautomation"),
    "enterprise_admin_ai": ("Excel AI productivity", "AI 办公技巧", "exceltips"),
    "manufacturing_ai": ("machine vision inspection", "工业视觉质检", "machinevision"),
    "douyin_pet": ("cat enrichment", "萌宠 猫 观察", "catenrichment"),
}
_VIDEO = ("youtube", "bilibili", "tiktok")
_SUBTITLE_HOSTS = {"youtube": ("youtube.com", "googlevideo.com"), "bilibili": ("bilibili.com", "hdslb.com"),
                   "tiktok": ("tiktok.com", "tiktokcdn.com", "tiktokv.com")}
_KEYWORDS = {
    "opensource_automation": ("SQL", "JSON", "开源", "Python", "MCP", "CLI", "数据库", "自动化", "GitHub", "AI Agent", "Docker", "LLM"),
    "enterprise_admin_ai": ("办公", "表格", "会议", "周报", "采购", "邮件", "脱敏", "Excel", "Office", "Productivity"),
    "manufacturing_ai": ("制造", "巡检", "工单", "产线", "设备", "质检", "机器视觉", "Machine Vision", "Inspection"),
    "douyin_pet": ("猫", "狗", "宠物", "萌宠", "陪伴", "Kitten", "Cat", "Pet", "Dog", "Puppy"),
}
_OVERSEAS = {
    "opensource_automation": "automation", "enterprise_admin_ai": "office productivity",
    "manufacturing_ai": "quality inspection", "douyin_pet": "pet care",
}
_ANGLES = {
    "juejin": ("命令与输出", "哪一步最容易出错？", "你的测试环境得到什么输出？"),
    "zhihu": ("反例和边界", "这个结论在哪会失效？", "换个场景，你会选哪一项？"),
    "wechat": ("案例复盘", "先核对这项差异。", "你的团队会把复核放在哪一步？"),
    "xiaohongshu": ("分步图解", "这一步别跳过。", "哪一步最值得做成图解？"),
    "douyin_ai": ("现场演示", "先看错误结果。", "你还想试哪个输入？"),
    "douyin_pet": ("日常观察", "看它先去哪儿。", "你家小动物最喜欢待在哪儿？"),
    "bilibili": ("分镜实测", "两组结果差在哪？", "把对照结果发在弹幕里，喜欢这次拆解可以三连。"),
    "shipinhao": ("办公清单", "先看交接要点。", "你会在交接清单里加哪一项？"),
    "kuaishou": ("动手验证", "先动手试一次。", "试过后，你卡在了哪一步？"),
    "tiktok": ("quick demo", "Watch the last step.", "What would you try next?"),
    "youtube_shorts": ("worked example", "Spot the difference.", "Which example should I test next?"),
}


def _matches(text: str, lane: str) -> list[str]:
    def hit(term):
        if term.isascii():
            return re.search(r"(?<![A-Za-z0-9])" + re.escape(term) + r"s?(?![A-Za-z0-9])", text, re.IGNORECASE)
        return term in text
    return [word for word in _KEYWORDS[lane] if hit(word)]


def _formula(text: str) -> str:
    if re.search(r"[?？]|如何|为什么|\b(?:how|why)\b", text, re.IGNORECASE):
        return "question"
    if re.search(r"对比|区别|\b(?:vs|versus)\b", text, re.IGNORECASE):
        return "contrast"
    if re.search(r"\d+\s*(?:个|步|条|ways|steps|tips)", text, re.IGNORECASE):
        return "steps"
    return "demo"


def _public_proxy() -> dict[str, str]:
    """Forward only a password-free local egress listener, never the parent environment."""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        url = os.environ.get(key, "")
        try:
            parsed = urlsplit(url)
            if (parsed.scheme not in {"http", "https"} or parsed.username is not None
                    or parsed.password is not None or not parsed.port or parsed.query or parsed.fragment
                    or parsed.path not in ("", "/") or not parsed.hostname):
                continue
            if parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback:
                return {"HTTP_PROXY": url, "HTTPS_PROXY": url}
        except ValueError:
            continue
    return {}


class _PublicVideoError(RuntimeError):
    """Only fixed diagnostics. Do not propagate command output or media addresses."""


def _yt_dlp(target: str, *, search: bool) -> list[dict]:
    """Skip user configuration, plugins, profiles, media downloads and stderr."""
    installed = Path(sys.executable).with_name("yt-dlp")
    binary = str(installed) if installed.is_file() else shutil.which("yt-dlp")
    if not binary:
        raise FileNotFoundError("yt-dlp")
    args = [binary, "--ignore-config", "--no-plugin-dirs", "--no-cookies", "--no-cookies-from-browser",
            "--no-cache-dir", "--skip-download", "--ignore-no-formats-error", "--quiet", "--dump-json",
            "--socket-timeout", "5", "--retries", "0", "--extractor-retries", "0"]
    args.extend(["--flat-playlist", "--playlist-end", "5"] if search else ["--no-playlist"])
    with tempfile.TemporaryDirectory() as home:
        env = {"PATH": os.defpath, "HOME": home, "LANG": "C.UTF-8"}
        if target.startswith(("ytsearch", "https://www.youtube.com/", "https://www.tiktok.com/")):
            env.update(_public_proxy())
        proc = subprocess.run([*args, "--", target], cwd=home, timeout=15, capture_output=True,
                              env=env, check=False)
    if proc.returncode and not proc.stdout:
        error = (proc.stderr or b"").lower()
        for marker, code in ((b"http error 412", "source_rejected"), (b"http error 429", "rate_limited"),
                             (b"unable to extract tag id", "tag_extractor_unavailable"),
                             (b"certificate verify failed", "tls_error"), (b"sign in", "auth_required"),
                             (b"connection reset", "connection_reset"), (b"network is unreachable", "network_unreachable")):
            if marker in error:
                raise _PublicVideoError(code)
        if target.startswith("https://www.tiktok.com/tag/") and b"unable to extract" in error:
            raise _PublicVideoError("tag_extractor_unavailable")
        raise _PublicVideoError("public_video_unavailable")
    return [row for line in proc.stdout.splitlines() if line.strip() and isinstance(row := json.loads(line), dict)]


def _video_url(site: str, video: dict) -> str:
    identity = str(video.get("id", ""))
    if site == "youtube" and re.fullmatch(r"[-\w]{11}", identity, re.ASCII):
        return "https://www.youtube.com/watch?v=" + identity
    if site == "bilibili" and re.fullmatch(r"[0-9]{1,20}", identity):
        return "https://www.bilibili.com/video/av" + identity
    if site == "bilibili" and re.fullmatch(r"BV[A-Za-z0-9]{10}|av\d+", identity):
        return "https://www.bilibili.com/video/" + identity
    if site == "tiktok":
        url = str(video.get("url") or video.get("webpage_url") or "").split("?")[0]
        if re.fullmatch(r"https://www\.tiktok\.com/@[\w.-]+/video/\d+", url, flags=re.ASCII):
            return url
    return ""


def caption_hook(text: str) -> str:
    """Read only cues that start within the first three seconds."""
    if text.lstrip().startswith("{"):
        data = json.loads(text)
        cues = [(float(c["from"]), c["content"]) for c in data.get("body", [])]
        cues += [(float(c["tStartMs"]) / 1000, "".join(s.get("utf8", "") for s in c.get("segs", [])))
                 for c in data.get("events", [])]
    else:
        cues = []
        for block in re.split(r"\n\s*\n", text.replace("\r", "")):
            match = re.search(r"(?m)^(?:(\d+):)?(\d+):(\d+[.,]\d+)\s+-->[^\n]*\n([\s\S]+)", block)
            if match:
                seconds = int(match[1] or 0) * 3600 + int(match[2]) * 60 + float(match[3].replace(",", "."))
                cues.append((seconds, match[4]))
    raw = " ".join(dict.fromkeys(str(t) for when, t in cues if 0 <= when < 3))
    return " ".join(re.sub("<[^>]+>", "", raw).split())[:160]


def _opening(site: str, data: dict) -> str:
    for group in ("subtitles", "automatic_captions"):
        tracks = data.get(group) or {}
        for lang, entries in tracks.items():
            if not lang.startswith(("en", "zh", "ai-zh")):
                continue
            for track in entries:
                if track.get("ext") not in {"json", "json3", "vtt", "srt"}:
                    continue
                url = track.get("url", "")
                parsed = urlsplit(url)
                if (parsed.scheme != "https" or parsed.username or parsed.port
                        or not any(parsed.hostname == h or (parsed.hostname or "").endswith("." + h)
                                   for h in _SUBTITLE_HOSTS[site])):
                    continue
                return caption_hook(sources.http_fetch(url, timeout=5, max_bytes=800_000).decode())
    return ""


def _video(site: str, lane: str) -> dict:
    en, zh, tag = _QUERIES[lane]
    query = {"youtube": f"ytsearch5:{en}", "bilibili": f"bilisearch5:{zh}",
             "tiktok": "https://www.tiktok.com/tag/" + tag}[site]
    try:
        entries = _yt_dlp(query, search=True)
        entries.sort(key=lambda v: int(v.get("view_count") or 0), reverse=True)
        # Bilibili's flat search records contain only numeric aid and URL. Resolve metadata
        # before filtering by lane. Cap detail lookups, and never retry a rejected request.
        candidates = [(url, entry) for entry in entries
                      if (url := _video_url(site, entry)) and
                      (not entry.get("title") or _matches(str(entry["title"]), lane))]
        for url, entry in candidates[:3]:
            details = _yt_dlp(url, search=False)
            video = details[0] if details else {}
            title = str(video.get("title") or entry.get("title") or "")
            tags = " ".join(str(t) for t in (video.get("tags") or [])[:20])
            terms = _matches(title + " " + tags, lane)
            views = int(video.get("view_count") or entry.get("view_count") or 0)
            if not title or views < 10_000 or not terms:
                continue
            choice = url
            break
        else:
            return {"status": "below_threshold" if candidates else "no_match"}
        try:
            opening = _opening(site, video)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            opening = ""
        return {"status": "ok" if opening else "no_caption", "views": views,
                "formula": _formula(title), "opening": _formula(opening) if opening else "",
                "terms": terms, "tags": _matches(tags, lane), "video": choice}
    except _PublicVideoError as exc:
        return {"status": "unavailable", "reason": str(exc)}
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, AttributeError, OverflowError,
            subprocess.TimeoutExpired) as exc:
        return {"status": "unavailable", "reason": type(exc).__name__}


def _snapshot(config, now: datetime) -> tuple[dict, str]:
    """Only accept fresh, attributed samples that satisfy the repository's native evidence contract."""
    target = config.workspace_dir / "viral-snapshot.json"
    if target.is_symlink():
        return {}, "invalid"
    path = assert_in_workspace(target, config)
    if not path.is_file():
        return {}, "missing"
    if path.stat().st_size > 3_000_000:
        return {}, "invalid"
    data = json.loads(path.read_bytes())
    samples = []
    for sample in data["samples"][:500]:
        if not isinstance(sample, dict) or sample.get("platform") not in {"douyin", "xiaohongshu"}:
            continue
        try:
            observed = datetime.fromisoformat(sample["observed_at"])
            released = datetime.fromisoformat(sample["published_at"])
            if released <= observed <= now and now - observed < timedelta(days=7):
                samples.append(sample)
        except (TypeError, ValueError, KeyError):
            continue
    signals = {}
    for target in ("douyin", "xiaohongshu"):
        for lane in _QUERIES:
            evidence = build_hot_viral_intelligence(target_platform=target, lane=lane, samples=samples,
                                                    source_statuses=data["source_statuses"])
            if not evidence["native_verified"]:
                continue
            breakdown = evidence["strategy_context"]["breakdown"]
            signals[f"{target}/{lane}"] = {"status": "native_ready", "formula": _formula(str(breakdown["copy"])),
                                          "opening": _formula(str(breakdown["hook"]))}
    return signals, "ready" if signals else "insufficient"


def _heat(rows: list[dict], history: list[dict]) -> list[dict]:
    previous = {row["id"]: row for row in history}
    found = {}
    for item in rows:
        title = str(item.get("title") or "")[:150]
        source = str(item.get("source") or "")
        if source.startswith("offline") or not title:
            continue
        for lane in _QUERIES:
            terms = _matches(title, lane)
            if not terms:
                continue
            identity = hashlib.sha256((lane + re.sub(r"\W", "", title).casefold()).encode()).hexdigest()[:20]
            try:
                score = min(100, max(0, int(item.get("score") or 0)))
            except (ValueError, TypeError, OverflowError):
                continue
            signal = found.setdefault(identity, {"id": identity, "terms": terms, "lane": lane, "score": score, "sources": set()})
            signal["sources"].add(source)
            signal["score"] = max(signal["score"], score)
    for key, signal in found.items():
        count = len(signal.pop("sources"))
        signal["source_count"] = count
        score = signal["score"] = min(100, signal["score"] + 5 * (count - 1))
        prev = previous.get(key, {}).get("score")
        signal["stage"] = ("new" if prev is None else "rising" if score > prev
                           else "cooling" if score < prev else "steady")
    return sorted(found.values(), key=lambda s: (-s["score"], s["id"]))[:64]


def collect(config, previous=None, *, offline_only=False) -> dict:
    now = datetime.now(UTC)
    radar = {"observed_at": now.isoformat(timespec="seconds"), "heat": [], "sources": [],
             "videos": {}, "snapshot": {}, "snapshot_status": "offline" if offline_only else "missing"}
    if offline_only:
        return radar
    rss = (*config.wechat_rss_urls[:4], "https://rsshub.app/juejin/trending/all/weekly", "https://hnrss.org/frontpage")
    with ThreadPoolExecutor(max_workers=6) as pool:
        public = pool.submit(sources.fetch_public_trends, dailyhot_base_url=config.dailyhot_base_url,
                             timeout=5, rss_urls=rss, limit_per_source=10)
        probes = {f"{site}/{lane}": pool.submit(_video, site, lane) for site in _VIDEO for lane in _QUERIES}
        try:
            public_data = public.result()
            radar["heat"] = _heat(public_data["items"], (previous or {}).get("heat", []))
            radar["sources"] = list(public_data["source_status"])
            if not config.dailyhot_base_url:
                radar["sources"].append({"source": "dailyhot", "status": "not_configured", "count": 0})
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            radar["sources"] = [{"source": "public", "status": "unavailable", "count": 0}]
        for key, future in probes.items():
            radar["videos"][key] = future.result()
    try:
        radar["snapshot"], radar["snapshot_status"] = _snapshot(config, now)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        radar["snapshot_status"] = "invalid"
    return radar


def _rank(slot, idea, radar, weights):
    lane, platform = slot["pillar"], slot["platform"]
    terms = set(_matches(idea["topic"] + " " + idea["angle"], lane))
    matched = [signal for signal in radar["heat"] if signal["lane"] == lane and terms.intersection(signal["terms"])]
    heat = max((item["score"] * (0.7 if item["stage"] == "cooling" else 1) for item in matched), default=0)
    native = "douyin" if platform.startswith("douyin_") else platform
    snap_key = f"{native}/{lane}"
    signal = radar["snapshot"].get(snap_key)
    factor = 1.0 if signal else 0.0
    source = native if signal else ""
    if not signal:
        for site in _VIDEO:
            sample = radar["videos"].get(f"{site}/{lane}", {})
            if not sample.get("views"):
                continue
            strength = min(1, math.log10(sample["views"]) / 7)
            if platform == site or (site == "youtube" and platform == "youtube_shorts"):
                strength *= 1.1
            if not terms.intersection(sample["terms"]):
                strength *= 0.5
            if strength > factor:
                factor, source, signal = strength, site, sample
    personal = 1 + weights.get(lane, 0) / 10
    score = round(personal * (1 + factor) * (1 + heat / 100), 3)
    signal = signal or {}
    return {"score": score, "own_weight": round(personal, 3), "heat": heat, "source": source,
            "formula": signal.get("formula", ""), "opening": signal.get("opening", ""),
            "tags": signal.get("tags", []), "video": signal.get("video", "")}


def _guide(slot, rank):
    platform, lane = slot["platform"], slot["pillar"]
    focus, hook, cta = _ANGLES[platform]
    pattern = rank["opening"] or rank["formula"]
    terms = _matches(slot["topic"] + " " + slot["angle"], lane)
    if platform in ENGLISH:
        subject = _OVERSEAS[lane]
        hint = next((term for term in terms if term.isascii()), subject)
        if pattern:
            hook = {"question": f"What breaks {hint}?", "contrast": f"Compare these {hint} results.",
                    "steps": f"Try this {hint} check.", "demo": f"Watch this {hint} test."}[pattern]
        keywords = [f"{hint} {focus}", f"{subject} troubleshooting"]
        tags = ["#" + value.replace(" ", "") for value in (hint, subject, focus)]
    else:
        subject = (terms or list(_KEYWORDS[lane]))[0]
        if pattern and lane != "douyin_pet":
            hook = {"question": f"{subject}哪里容易出错？", "contrast": f"{subject}的差别在哪？",
                    "steps": f"{subject}，先核对这一步。", "demo": f"现场试试{subject}。"}[pattern]
        keywords = [slot["topic"] + focus, f"{subject} {slot['content_style']}"]
        tags = ["#" + value.replace(" ", "") for value in (subject, focus, *rank["tags"][:2])]
    return {"hook": hook, "keywords": keywords, "tags": list(dict.fromkeys(tags)), "cta": cta}


def apply(plan, radar, *, preserve_topics=False):
    """Reorder only approved topic candidates. No scraped prompt, name or URL enters a writing slot."""
    accounts, used = {}, set()
    for slots in plan["calendar"].values():
        for slot in slots:
            platform, lane = slot["platform"], slot["pillar"]
            if not preserve_topics:
                ideas = [idea for idea in plan["topic_pool"] if idea["pillar"] == lane and idea["topic"] not in used]
                if ideas:
                    ranked = sorted(ideas, key=lambda idea: _rank(slot, idea, radar, plan["pillar_weights"])["score"],
                                    reverse=True)
                    slot.update(ranked[0])
                if slot["topic"] in used:
                    slot["topic"] = slot["topic"][:265] + " · " + _ANGLES[platform][0]
            check_lane(platform, slot["topic"])
            used.add(slot["topic"])
            rank = _rank(slot, slot, radar, plan["pillar_weights"])
            guide = _guide(slot, rank)
            slot.update(guide)
            accounts[platform] = {**rank, **guide, "topic": slot["topic"], "pillar": lane}
    plan["trend_intelligence"] = {**radar, "accounts": accounts}
