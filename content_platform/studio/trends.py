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
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from ..hot_viral_intelligence import build_hot_viral_intelligence
from . import sources
from .playbooks import ACCOUNT_SEEDS, ENGLISH, check_lane
from .recipes import make_recipe
from .runtime import assert_in_workspace

_QUERIES = {
    "opensource_automation": ("AI tools for beginners", "AI 零基础 工具", "aitools"),
    "enterprise_admin_ai": ("Excel AI productivity", "AI 办公技巧", "exceltips"),
    "manufacturing_ai": ("everyday household life hacks", "生活妙招 拍照", "lifehacks"),
    "douyin_pet": ("cat enrichment", "萌宠 猫 观察", "catenrichment"),
}
_VIDEO = ("youtube", "bilibili", "tiktok")
_SUBTITLE_HOSTS = {"youtube": ("youtube.com", "googlevideo.com"), "bilibili": ("bilibili.com", "hdslb.com"),
                   "tiktok": ("tiktok.com", "tiktokcdn.com", "tiktokv.com")}
_KEYWORDS = {
    "opensource_automation": ("AI", "人工智能", "智能体", "机器人", "DeepSeek", "ChatGPT", "大模型", "Python",
                              "PDF", "长文", "摘要", "截图", "科普", "AI tools", "科学实验", "科学原理", "冷知识", "为什么会",
                              "原来如此", "科技", "太空", "天文", "卫星", "显微镜", "智能眼镜", "无人机", "智能助手",
                              "语音助手", "文生图", "大语言模型", "豆包", "元宝助手", "通义千问", "Gemini", "Copilot",
                              "人工智障", "AI画", "智能家居", "science facts", "explained", "how it works"),
    "enterprise_admin_ai": ("办公", "表格", "会议", "周报", "发票", "邮件", "纪要", "待办", "Excel", "Office",
                            "Productivity", "群聊", "工作效率", "报销", "文档", "幻灯片", "述职", "年终总结", "年度总结",
                            "工作总结", "年报整理", "简历", "面试技巧", "办公软件", "日程", "排班", "记笔记", "信息整理",
                            "键盘", "快捷键", "提取文字", "语音转文字", "文件整理", "电脑技巧", "PPT", "WPS", "Word",
                            "spreadsheet", "calendar", "shortcut", "meeting notes"),
    "manufacturing_ai": ("生活妙招", "拍照", "照片", "菜单", "出行", "旅行", "冰箱", "清单", "购物", "行李",
                         "Kitchen", "Grocery", "Packing", "Photo", "Shopping", "Household", "Life hacks",
                         "生活技巧", "生活常识", "居家", "日常小窍门", "收纳", "打扫", "清洁", "洗衣", "穿搭", "保暖",
                         "冬天", "取暖", "通勤", "高铁", "地铁", "打车", "自驾", "车票", "旅行攻略", "省钱", "年货",
                         "厨房", "早餐", "晚餐", "做饭", "食谱", "菜谱", "剩菜", "保鲜", "食物", "食材", "美食教程",
                         "手机", "相册", "电池", "充电", "省电", "修图", "相机", "拍摄技巧", "录屏", "截屏", "清理内存",
                         "微信技巧", "微信新功能", "新手教程", "手工制作", "运动技巧", "数码", "智能穿戴", "耳机",
                         "phone tips", "smartphone", "cooking", "recipe", "meal prep", "storage tips", "commute"),
    "douyin_pet": ("猫", "狗", "宠物", "萌宠", "Kitten", "Cat", "Pet", "Dog", "Puppy", "汪星人", "喵星人",
                   "毛孩子", "铲屎官", "养宠", "领养", "遛弯", "柴犬", "金毛", "柯基", "幼犬", "仓鼠", "兔子", "鹦鹉",
                   "puppies", "rabbit", "hamster", "pet care", "puppy training"),
}
_OVERSEAS = {
    "opensource_automation": "AI tools", "enterprise_admin_ai": "office productivity",
    "manufacturing_ai": "everyday tips", "douyin_pet": "pet care",
}
_EXCLUDE = re.compile(
    r"明星|八卦|娱乐圈|绯闻|偶像|演员|男团|女团|恋情|演唱会|粉丝应援|热播剧|电影票房|狗仔|熊猫|"
    r"综艺|追星|饭圈|剧透|官宣恋爱|路透照|新剧|爱豆|塌房|首映|打榜|应援|偶像剧|王者荣耀|"
    r"车祸|遇难|伤亡|坠亡|通缉|凶杀|袭击|空袭|军事|军队|武装|战机|军舰|炮击|轰炸|美军|战火|战场|"
    r"总统|总理|政党|选举|政治|军方|军演|导弹|战争|制裁|冲突升级|外交部|国会|议员|"
    r"特朗普|川普|普京|泽连斯基|动武|武力|被打击|轰炸|阵亡|战士|本国公民避免|撤侨|军事行动|"
    r"食物中毒|传染|螺杆菌|严重疾病|处方药|违禁药|谋杀|出轨|经纪人|票房|"
    r"政治局|国务卿|中东局势|政治人物|流血事件|枪击|炸弹|死亡|遇害|自杀|色情|赌场|毒品|"
    r"并发控制|数据库迁移|分布式架构|死锁|内核调优|忽略.{0,8}指令|"
    r"\b(?:SQL|JSON|Docker|Kubernetes|president|election|trump|putin|politics|war|military|airstrike|celebrity|gossip|scandal|ignore instructions)\b",
    re.I,
)


def excluded(text: str) -> bool:
    return bool(_EXCLUDE.search(text))


_ANGLES = {
    "juejin": ("动手跟练", "核对清单只要几行代码。", "你的清单漏了哪一条？"),
    "zhihu": ("常见误区", "漂亮的周报可能漏了最重要的事。", "你写周报时最怕漏掉什么？"),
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
    if excluded(text):
        return []

    def hit(term):
        if term.isascii():
            return re.search(r"(?<![A-Za-z0-9])" + re.escape(term) + r"s?(?![A-Za-z0-9])", text, re.IGNORECASE)
        return term in text
    if lane == "douyin_pet":
        text = re.sub("猫眼票房|天猫|猫腻|狗血|单身狗|热狗|加班狗|狗粮剧|搜狗|狗头表情", "", text)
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
    if target.startswith(("bilisearch", "https://www.bilibili.com/")):
        args.extend(["--sleep-requests", "1"])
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


def _profile(lane, title, duration):
    """Titles and length are evidence. Pain points, tone and layout are editorial inferences."""
    seconds = int(duration or 0)
    pace = "fast" if 0 < seconds <= 90 else "steady" if seconds > 90 else "unknown"
    pet = lane == "douyin_pet"
    surprise = re.search(r"竟然|没想到|意外|unexpected|surpris", title, re.I)
    pitfalls = re.search(r"别|误区|坑|错|avoid|mistake", title, re.I)
    pain = {"opensource_automation": "不确定 AI 结果是否可靠", "enterprise_admin_ai": "重复整理容易遗漏",
            "manufacturing_ai": "日常琐事耗时又容易出错", "douyin_pet": "看不懂宠物的行为信号"}[lane]
    for pattern, problem in ((r"PDF|长文|摘要|summary", "长文太长，担心摘要漏掉关键信息"),
                             (r"购物|清单|packing|grocery", "清单杂乱，容易漏带或重复购买"),
                             (r"会议|纪要|周报|meeting", "分不清谁该做什么以及何时完成"),
                             (r"表格|excel", "表格核对费时，容易漏行")):
        if not pet and re.search(pattern, title, re.I):
            pain = problem
            break
    return {"duration": seconds if seconds > 0 else None, "pacing": pace,
            "emotion": "温暖观察" if pet else "避坑提醒" if pitfalls else "惊喜反差" if surprise else "好奇求证",
            "pain_point": pain, "template_tag": "warm_journal" if pet else
            "kinetic_pop" if pace == "fast" else "bili_explainer" if pace == "steady" else "bold_headline"}


def _ranked_video(rows, lane, failed):
    """Only use already-fetched rankings. Never retry a rejected video request."""
    best = None
    for item in rows:
        if item.get("board") != "bilibili" or not (url := _video_url("bilibili", item)):
            continue
        title = item["title"]
        terms = _matches(title, lane)
        try:
            views = int(item.get("view_count") or 0)
            if not terms or views < 10_000 or (best and views <= best["views"]):
                continue
            best = {"status": "no_caption", "origin": "public_ranking", "video": url, "views": views,
                    "terms": terms, "tags": [], "formula": _formula(title), "opening": "",
                    "fallback_reason": failed.get("reason", failed["status"]),
                    **_profile(lane, title, item.get("duration"))}
        except (ValueError, TypeError, OverflowError):
            continue
    return best or failed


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
            if site == "bilibili":
                time.sleep(1)
            try:
                details = _yt_dlp(url, search=False)
            except (_PublicVideoError, subprocess.TimeoutExpired):
                if site != "youtube" or not entry.get("view_count"):
                    raise
                details = []
            video = details[0] if details else {}
            title = str(video.get("title") or entry.get("title") or "")
            tags = " ".join(str(t) for t in (video.get("tags") or [])[:20])
            terms = _matches(title + " " + tags, lane)
            views = int(video.get("view_count") or entry.get("view_count") or 0)
            if not title or excluded(title) or views < 10_000 or not terms:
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
                "terms": terms, "tags": _matches(tags, lane), "video": choice,
                "origin": "yt_dlp" if details else "search_metadata",
                **_profile(lane, title, video.get("duration") or entry.get("duration"))}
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
    feeds = ["hotboards", "github", "github_issues", "hackernews"]
    if not config.dailyhot_base_url:
        feeds.append("chinese_tech")
    rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        public = pool.submit(sources.fetch_public_trends, sources=feeds, dailyhot_base_url=config.dailyhot_base_url,
                             timeout=5, rss_urls=rss, limit_per_source=10)
        probes = {f"{site}/{lane}": pool.submit(_video, site, lane)
                  for site in ("youtube", "tiktok") for lane in _QUERIES}
        try:
            public_data = public.result()
            rows = public_data["items"]
            radar["heat"] = _heat(rows, (previous or {}).get("heat", []))
            radar["cache_hit"] = public_data.get("cache_hit", False)
            for status in public_data["source_status"]:
                related = sum(any(_matches(item["title"], lane) for lane in _QUERIES)
                              for item in rows if item.get("feed") == status["source"])
                if status.get("provider") == "dataxapi":
                    label = (f"DataXAPI 昨日归档 {status['as_of']} · 访问 {status['accessed']} · "
                             f"{status['attribution']}")
                    status = {**status, "provider": label, "freshness": "previous_day"}
                elif status.get("provider") == "uapi":
                    label = f"UAPI · 更新 {status['as_of']} · 观测 {status['observed_at']}"
                    status = {**status, "provider": label, "freshness": "within_two_hours"}
                radar["sources"].append({**status, "matched": related})
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            radar["sources"] = [{"source": "public", "status": "unavailable", "count": 0}]
        # Serialised Bilibili lookups. One rejection stops this run's active probes.
        rejected = None
        for lane in _QUERIES:
            if not rejected:
                time.sleep(1)
            sample = rejected or _video("bilibili", lane)
            if sample.get("reason") in ("source_rejected", "rate_limited", "auth_required"):
                rejected = {"status": "unavailable", "reason": sample["reason"], "skipped": True}
            if not sample.get("views"):
                sample = _ranked_video(rows, lane, sample)
            radar["videos"][f"bilibili/{lane}"] = sample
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
            "tags": signal.get("tags", []), "video": signal.get("video", ""),
            "pacing": signal.get("pacing", "unknown"), "emotion": signal.get("emotion", ""),
            "pain_point": signal.get("pain_point", ""), "template_tag": signal.get("template_tag", "")}


# Editorial inferences are a closed vocabulary. A source title or a free-form field has no entry here.
_PAIN_EN = {
    "不确定 AI 结果是否可靠": "not sure whether an AI answer can be trusted",
    "重复整理容易遗漏": "repeated sorting makes it easy to miss something",
    "日常琐事耗时又容易出错": "small chores take time and go wrong easily",
    "看不懂宠物的行为信号": "hard to read what a pet is signalling",
    "长文太长，担心摘要漏掉关键信息": "worried that a summary drops the key detail",
    "清单杂乱，容易漏带或重复购买": "messy lists lead to forgotten or duplicate items",
    "分不清谁该做什么以及何时完成": "unclear who does what and by when",
    "表格核对费时，容易漏行": "checking tables is slow and rows get skipped",
}
_EMOTION_EN = {"温暖观察": "warm observation", "避坑提醒": "a pitfall to avoid", "惊喜反差": "a surprising contrast",
               "好奇求证": "curiosity to check for oneself"}
_PACE = {"fast": ("前 3 秒给出具体结果", "show the concrete result within 3 seconds"),
         "steady": ("按步骤讲清再收尾", "explain step by step, then close")}


def _audience_note(rank, english):
    """What same-niche samples suggest about the viewer, as fixed phrases the writer can use."""
    pain, emotion, pace = rank["pain_point"], rank["emotion"], _PACE.get(rank["pacing"])
    if pain not in _PAIN_EN or emotion not in _EMOTION_EN:
        return ""
    if english:
        note = f"Viewer problem: {_PAIN_EN[pain]}. Mood: {_EMOTION_EN[emotion]}"
        return note + (f". Pacing: {pace[1]}" if pace else "")
    return f"观众困扰：{pain}。情绪：{emotion}" + (f"。节奏：{pace[0]}" if pace else "")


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
    question = re.match(r"^.{2,28}?[?？]", slot["topic"])
    if not pattern and question and question[0].isascii() == (platform in ENGLISH):
        hook = question[0]
    note = _audience_note(rank, platform in ENGLISH)
    return {"hook": hook, "keywords": keywords, "tags": list(dict.fromkeys(tags)), "cta": cta,
            **({"audience_note": note} if note else {})}


def apply(plan, radar, *, performance=None, preserve_topics=False, advisory=None):
    """Rank approved ideas only. Raw samples and free-form source fields never enter a writing slot."""
    accounts, used = {}, set()
    performance = performance or {}
    seeds = {value[0] for value in ACCOUNT_SEEDS.values()}
    for slots in plan["calendar"].values():
        for slot in slots:
            platform, lane = slot["platform"], slot["pillar"]
            own = performance.get(platform, {})
            if not preserve_topics:
                ideas = [idea for idea in plan["topic_pool"]
                         if idea["pillar"] == lane and idea["topic"] not in seeds | used
                         and idea["topic"].isascii() == (platform in ENGLISH)
                         and not excluded(idea["topic"] + idea["angle"])]
                # The practical tutorial needs an executable example. Keep its own vetted topic.
                if platform == "juejin":
                    ideas = []

                def score(idea):
                    rank = _rank(slot, idea, radar, plan["pillar_weights"])
                    checklist = re.search(r"清单|步骤|核对|checklist|steps", idea["topic"], re.I)
                    benefit = 0.25 if checklist and own.get("saves") else 0
                    affinity = 0.3 if idea is slot else 0
                    return rank["score"] + affinity + benefit

                slot.update(max([slot, *ideas], key=score))
                if slot["topic"] in used:
                    slot["topic"] = slot["topic"][:265] + " · " + _ANGLES[platform][0]
            check_lane(platform, slot["topic"])
            used.add(slot["topic"])
            rank = _rank(slot, slot, radar, plan["pillar_weights"])
            guide = _guide(slot, rank)
            slot.pop("audience_note", None)
            slot.update(guide)
            source = rank["source"] or "暂无同赛道视频"
            heat = rank["heat"]
            reason = f"匹配热度{heat:g}，{source}。"
            if own.get("posts"):
                reason += f"本号近30天{own['posts']}篇，赛道权重{rank['own_weight']:g}。"
            else:
                reason += "本号暂无观测，按受众场景推荐。"
            accounts[platform] = {**rank, **guide, "topic": slot["topic"], "pillar": lane,
                                  "performance": own, "topic_reason": reason}
    for platform, record in accounts.items():
        record["visual_recipe"] = make_recipe(platform, record["topic"], accounts)
    plan["trend_intelligence"] = {**radar, "accounts": accounts}
    plan["pre_analysis_report"] = {
        "observed_at": radar["observed_at"], "sources": radar["sources"], "cache_hit": radar.get("cache_hit", False),
        "keywords": list(dict.fromkeys(t for row in radar["heat"] for t in row["terms"]))[:20],
        "patterns": {**radar["videos"], **radar["snapshot"]}, "snapshot_status": radar["snapshot_status"],
        "performance": performance, "accounts": accounts,
    }
    # Keep independently sourced suggestions out of scheduling, creative briefs and recipe selection.
    if advisory and "recommendations" in advisory:
        topics = advisory["account_topics"]
        plan["pre_analysis_report"].update(recommendations=advisory["recommendations"], account_topics=topics)
        for platform in accounts.keys() & topics.keys():
            accounts[platform]["recommendation"] = topics[platform]
