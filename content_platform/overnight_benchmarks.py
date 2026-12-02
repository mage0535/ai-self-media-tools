"""Attach a same-lane breakdown (viral_breakdown) to ready overnight tasks.

Generation requires a breakdown observed within 24 h on the task's own
platform.  Only platforms with a typed public full-text collector get one;
other ready rows are blocked with the reason instead of failing later.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from typing import Any


def _juejin(items: list[dict[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
    from .juejin_native_article import collect_samples

    hot = [item for item in items if item.get("source") == "juejin"]
    return collect_samples(hot, out_dir / "juejin")


def _zhihu_mediacrawler(items: list[dict[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
    from . import mediacrawler_collector as mc

    return mc.zhihu_samples(mc.search("zhihu", out_dir / "zhihu_mc"))


def _videos(name: str, feed):
    def collect(items: list[dict[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
        from . import video_sample_collector as videos

        return videos.collect_samples(feed(videos), out_dir / name)
    return collect


COLLECTORS = {
    "juejin": _juejin,
    "zhihu_mc": _zhihu_mediacrawler,
    "bilibili_ai": _videos("bilibili_ai", lambda videos: videos.bilibili_candidates("ai")),
    "bilibili_pet": _videos("bilibili_pet", lambda videos: videos.bilibili_candidates("pet")),
    "tiktok_ai": _videos("tiktok_ai", lambda videos: videos.tiktok_candidates()),
    "tiktok_pet": _videos("tiktok_pet", lambda videos: videos.tiktok_candidates(pet=True)),
    "youtube_ai": _videos("youtube_ai", lambda videos: videos.youtube_candidates()),
    "youtube_pet": _videos("youtube_pet", lambda videos: videos.youtube_candidates(pet=True)),
    "youtube_ai_scenario": _videos("youtube_ai_scenario", lambda videos: videos.youtube_candidates(scenario=True)),
}
# Owner 11-02: a lane's own platform data (MediaCrawler) comes first; LANE_COLLECTORS is the labelled fallback.
NATIVE_COLLECTORS = {"zhihu": ("zhihu_mc", "zhihu")}
# Owner 10-28: lanes without their own typed collector use another platform's real public samples.
# lane -> (collector, platform the samples were observed on); the breakdown keeps that platform
# and is marked cross_platform_source.
LANE_COLLECTORS = {
    "juejin": ("juejin", "juejin"), "zhihu": ("juejin", "juejin"), "wechat": ("juejin", "juejin"),
    # Xiaohongshu is never read automatically (owner rule). 11-03: the Juejin hot list (model news) was off-lane
    # for its AI-scenario notes; Zhihu's upvote-sorted "AI 落地 案例" answers are the closer reference.
    "xiaohongshu": ("zhihu_mc", "zhihu"),
    **{lane: ("bilibili_ai", "bilibili") for lane in ("bilibili", "douyin", "douyin_ai", "kuaishou", "shipinhao")},
    "douyin_pet": ("bilibili_pet", "bilibili"),
    "tiktok": ("tiktok_ai", "tiktok"),
    "youtube": ("youtube_ai", "youtube"),
    "twitter": ("youtube_ai_scenario", "youtube"),
    "x": ("youtube_ai_scenario", "youtube"),
}
# 11-03: Bilibili answered -352 (risk control; never worked around), which blocked douyin_pet outright.
# Further same-genre sources are tried in order before a lane is blocked (extended across all 12 accounts in d89).
FALLBACK_COLLECTORS = {
    "douyin_pet": (("youtube_pet", "youtube"), ("tiktok_pet", "tiktok")),
    "xiaohongshu": (("juejin", "juejin"),),
    "douyin_ai": (("tiktok_ai", "tiktok"), ("youtube_ai_scenario", "youtube")),
    "kuaishou": (("tiktok_ai", "tiktok"), ("youtube_ai_scenario", "youtube")),
    "shipinhao": (("tiktok_ai", "tiktok"), ("youtube_ai_scenario", "youtube")),
    "bilibili": (("youtube_ai_scenario", "youtube"), ("tiktok_ai", "tiktok")),
    "youtube": (("tiktok_ai", "tiktok"), ("bilibili_ai", "bilibili")),
    "tiktok": (("youtube_ai_scenario", "youtube"), ("bilibili_ai", "bilibili")),
    "twitter": (("juejin", "juejin"),),
    "x": (("juejin", "juejin"),),
}


# Owner 10-31: other platforms' pet videos are analysed for learning only; our videos are original.
# Lanes whose video plan needs cross-platform reference works from >= 2 sources (all 7 video lanes in d89).
REFERENCE_COLLECTORS = {
    "douyin_pet": ("bilibili_pet", "youtube_pet", "tiktok_pet"),
    "kuaishou": ("tiktok_ai", "youtube_ai_scenario"),
    "douyin_ai": ("bilibili_ai", "tiktok_ai", "youtube_ai_scenario"),
    "shipinhao": ("bilibili_ai", "tiktok_ai", "youtube_ai_scenario"),
    "bilibili": ("bilibili_ai", "youtube_ai_scenario", "tiktok_ai"),
    "youtube": ("youtube_ai_scenario", "tiktok_ai", "bilibili_ai"),
    "tiktok": ("tiktok_ai", "youtube_ai_scenario", "bilibili_ai"),
}


# Collector metric names -> the names hot_viral_intelligence reads; values are copied unchanged.
METRIC_NAMES = {"view": "view_count", "like": "like_count", "comment": "comment_count", "reply": "comment_count",
                "share": "share_count", "repost": "repost_count", "favorite": "favorite_count", "danmaku": "danmaku"}


def _metrics(observed: Any) -> dict[str, Any]:
    observed = observed if isinstance(observed, dict) else {}
    named = {METRIC_NAMES[key]: value for key, value in observed.items() if key in METRIC_NAMES and value is not None}
    return {**observed, **named}


def _dimension(observed: Any, field: str) -> dict[str, Any] | None:
    return {"observed": observed, "field": field} if observed not in (None, "", [], {}) else None


def reference_samples(rows: list[dict[str, Any]], lane: str) -> list[dict[str, Any]]:
    """Hot/viral reference samples whose nine dimensions cite observed collector fields only.

    A row missing any dimension is left out; nothing is inferred from a title.
    """
    samples = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        frames = [frame.get("description") for frame in row.get("visual_evidence") or [] if frame.get("description")]
        segments = [seg.get("text") for seg in (row.get("voiceover") or {}).get("segments") or [] if seg.get("text")]
        structure = row.get("content_structure") or {}
        transition = row.get("transition_combination") or {}
        breakdown = {
            "copy": _dimension(str(row.get("copy_or_script") or "")[:300], "copy_or_script"),
            "hook": _dimension(segments[0] if segments else (frames[0] if frames else ""),
                               "voiceover.segments[0]" if segments else "visual_evidence[0].description"),
            "writing_style": _dimension((row.get("writing_style") or {}).get("observed") or (row.get("writing_style") or {}).get("patterns"), "writing_style"),
            "illustration": _dimension(frames[:3], "visual_evidence[:3].description"),
            "cover": _dimension(frames[0] if frames else "", "visual_evidence[0].description"),
            "video_structure": _dimension(structure.get("observed") or structure.get("patterns"), "content_structure"),
            "motion": _dimension((row.get("motion_combination") or {}).get("observed"), "motion_combination.observed"),
            "transition": _dimension({"cuts_per_minute": transition.get("cuts_per_minute"), "observed": transition.get("observed")}
                                     if transition.get("cuts_per_minute") is not None else None, "transition_combination"),
            # The observed ending; it records what the work did, not a claimed CTA effect.
            "CTA": _dimension(segments[-1] if segments else (frames[-1] if frames else ""),
                              "voiceover.segments[-1]" if segments else "visual_evidence[-1].description"),
        }
        if any(value is None for value in breakdown.values()):
            continue
        samples.append({
            **{key: row.get(key) for key in ("platform", "source", "content_id", "canonical_url", "author", "published_at",
                                             "observed_at", "raw_response_hash")},
            "metrics": _metrics(row.get("metrics")),
            "lane": lane, "signal_type": "reference_work", "reference_use": "analysis_only_no_reuse",
            "content_evidence": {key: row.get(key) for key in ("title", "copy_or_script", "visual_evidence", "voiceover",
                                                               "content_structure", "motion_combination", "transition_combination")},
            "breakdown": breakdown,
        })
    return samples


_AI_REPO_RE = None


def _get_ai_repo_regex():
    global _AI_REPO_RE
    if _AI_REPO_RE is None:
        import re

        _AI_REPO_RE = re.compile(
            r"\b(ai|agent|llm|gpt|claude|copilot|rag|mcp|workflow|skill|skills|prompt|codex|openai|anthropic|cursor|gemini|deepseek|ollama|vllm|langchain|autogen|crewai|hermes|claw)\b|人工智能|大模型|智能体",
            re.IGNORECASE,
        )
    return _AI_REPO_RE


def _fetch_github_repo_metadata(url: str) -> dict[str, str]:
    """Fetch a GitHub repo's observed og:image and meta description (bounded timeout, proxy-aware, never fabricated)."""
    import html
    import re
    import urllib.error
    import urllib.request
    from urllib.parse import urlparse

    empty = {"og_image": "", "description": ""}
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        return empty
    proxy = str(os.environ.get("US_PROXY") or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "").strip()
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy, "http": proxy}))
        if proxy
        else urllib.request.build_opener()
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with opener.open(req, timeout=10) as resp:
            page = resp.read(160_000).decode("utf-8", errors="ignore")
    except (OSError, urllib.error.URLError, ValueError):
        return empty

    og_image = ""
    for pattern in (
        r'<meta\b[^>]*property=["\']og:image["\'][^>]*content=["\']([^"\']+)',
        r'<meta\b[^>]*content=["\']([^"\']+)["\'][^>]*property=["\']og:image["\']',
        r'<meta\b[^>]*name=["\']twitter:image(?::src)?["\'][^>]*content=["\']([^"\']+)',
        r'<meta\b[^>]*content=["\']([^"\']+)["\'][^>]*name=["\']twitter:image(?::src)?["\']',
    ):
        match = re.search(pattern, page, re.IGNORECASE)
        if match and match.group(1).strip().startswith(("https://", "http://")):
            og_image = match.group(1).strip()
            break

    description = ""
    for pattern in (
        r'<meta\b[^>]*name=["\']description["\'][^>]*content=["\']([^"\']+)',
        r'<meta\b[^>]*content=["\']([^"\']+)["\'][^>]*name=["\']description["\']',
        r'<meta\b[^>]*property=["\']og:description["\'][^>]*content=["\']([^"\']+)',
        r'<meta\b[^>]*content=["\']([^"\']+)["\'][^>]*property=["\']og:description["\']',
    ):
        match = re.search(pattern, page, re.IGNORECASE)
        if match:
            candidate = " ".join(html.unescape(match.group(1)).split()).strip()
            if (
                candidate
                and not candidate.startswith("Contribute to ")
                and "creating an account on GitHub." not in candidate
            ):
                description = candidate[:240]
                break

    return {"og_image": og_image, "description": description}


def _fetch_github_og_image(url: str) -> str:
    """Fetch a GitHub repo's real og:image meta URL (bounded timeout, proxy-aware, never fabricated)."""
    return _fetch_github_repo_metadata(url).get("og_image", "")


def _repo_description(row: dict[str, Any]) -> str:
    """Return observed repository summary/description text without inventing unverified claims."""
    for key in ("description", "summary"):
        val = str(row.get(key) or "").strip()
        if val:
            return val[:240]
    repo = str(row.get("repo") or "").strip()
    title = str(row.get("title") or "").strip()
    if repo and title.casefold().startswith(f"{repo.casefold()}:"):
        suffix = title[len(repo) + 1 :].strip()
        if suffix:
            return suffix[:240]
    return ""


def _attach_wechat_observed_inputs(task: dict[str, Any], items: list[dict[str, Any]]) -> None:
    """Populate WeChat overnight packet inputs strictly from observed trends & benchmark samples."""
    from urllib.parse import urlparse

    brief = task.setdefault("brief", {})
    breakdown = brief.get("viral_breakdown") if isinstance(brief.get("viral_breakdown"), dict) else {}
    observed_samples = [
        row for row in (breakdown.get("samples") or [])
        if isinstance(row, dict) and row.get("canonical_url")
    ]
    external_samples = [
        {
            "source": str(item.get("source") or ""),
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
        }
        for item in items
        if isinstance(item, dict)
        and str(item.get("source") or "").casefold() not in {"wechat", "weixin", "wechat_official"}
        and str(item.get("url") or "").startswith("http")
        and str(item.get("title") or "").strip()
    ]
    repositories: list[dict[str, Any]] = []
    seen_repos: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        parsed = urlparse(str(item.get("url") or ""))
        parts = parsed.path.strip("/").split("/")
        if parsed.scheme == "https" and parsed.hostname == "github.com" and len(parts) == 2:
            repo = "/".join(parts)
            if repo.casefold() in seen_repos:
                continue
            seen_repos.add(repo.casefold())
            row = {**item, "repo": repo}
            desc = _repo_description(row)
            if desc:
                row.setdefault("description", desc)
                row.setdefault("summary", desc)
            repositories.append(row)

    # Prefer repositories that already carry observed descriptions and direct source=='github' rows over bare external links.
    repositories.sort(
        key=lambda row: (
            0 if _repo_description(row) else 1,
            0 if str(row.get("source") or "").casefold() == "github" else 1,
        )
    )
    ai_pattern = _get_ai_repo_regex()

    def _is_ai_repo(row: dict[str, Any]) -> bool:
        blob = " ".join(
            str(row.get(k) or "") for k in ("title", "description", "summary", "repo")
        )
        return bool(ai_pattern.search(blob))

    # If candidate non-AI repos lack observed descriptions (e.g., HN submission link), enrich up to 3 via real GitHub meta tags
    # so AI repos disguised behind bare titles (e.g. 'heretic') are reclassified accurately instead of failing dual_content_channels.
    undescribed_candidates = [
        row for row in repositories
        if not _repo_description(row) and not _is_ai_repo(row)
    ]
    has_described_non_ai = any(_repo_description(row) and not _is_ai_repo(row) for row in repositories)
    if undescribed_candidates and not has_described_non_ai:
        for row in undescribed_candidates[:3]:
            meta = _fetch_github_repo_metadata(str(row.get("url") or ""))
            if meta.get("description"):
                row["description"] = meta["description"]
                row["summary"] = meta["description"]
            if meta.get("og_image") and not (row.get("og_image") or row.get("image_url")):
                row["og_image"] = meta["og_image"]

    ai_repos = [row for row in repositories if _is_ai_repo(row)]
    non_ai_repos = [row for row in repositories if row not in ai_repos]
    non_ai_repos.sort(key=lambda row: 0 if _repo_description(row) else 1)

    selected_project: dict[str, Any] = {}
    for candidate in ai_repos[:3]:
        og_image = str(candidate.get("og_image") or candidate.get("image_url") or "").strip()
        if not og_image:
            og_image = _fetch_github_og_image(str(candidate.get("url") or ""))
        if og_image:
            selected_project = {**candidate, "og_image": og_image}
            break
    if selected_project:
        brief.setdefault("selected_project", selected_project)
    brief.setdefault("source_data", {
        "github_projects": repositories,
        "github_ai_projects": ai_repos,
        "github_non_ai_projects": non_ai_repos,
        "hot_content_items": external_samples[:20],
    })
    weekly_pair = {
        "ai_candidate": str((ai_repos[0] if ai_repos else {}).get("repo") or ""),
        "ai_url": str((ai_repos[0] if ai_repos else {}).get("url") or ""),
        "ai_description": _repo_description(ai_repos[0]) if ai_repos else "",
        "non_ai_candidate": str((non_ai_repos[0] if non_ai_repos else {}).get("repo") or ""),
        "non_ai_url": str((non_ai_repos[0] if non_ai_repos else {}).get("url") or ""),
        "non_ai_description": _repo_description(non_ai_repos[0]) if non_ai_repos else "",
    }
    brief.setdefault("content_channels", {
        "github_selection": bool(selected_project and ai_repos and non_ai_repos),
        "hot_content_generation": len(external_samples) >= 3,
        "active_slot_channel": "hot_content_generation",
        "weekly_github_pair": weekly_pair,
        "slot_channel_rationale": (
            "Current WeChat long_article slot executes a real-world scenario case from live trend collection; "
            "weekly AI + non-AI GitHub showcase pairing is tracked separately in weekly_github_pair for the open-source column."
        ),
    })
    ref_plat = str(brief.get("cross_platform_source") or "juejin")
    brief.setdefault("cross_platform_trend_analysis", {
        "source": "overnight_trend_collector",
        "wechat_same_lane_samples": observed_samples,
        "wechat_same_lane_samples_origin": "declared_cross_platform_reference",
        "wechat_same_lane_reference_platform": ref_plat,
        "wechat_native_hot_scrape_available": False,
        "sample_platform_note": (
            f"Samples in wechat_same_lane_samples are declared sibling-platform references from {ref_plat} "
            "(not native WeChat MP scrape); kept under this key for schema compatibility."
        ),
        "external_platform_samples": external_samples[:20],
        "hot_topics": [row["title"] for row in external_samples[:10]],
        "hot_content_items": external_samples[:20],
        **({"cross_platform_source": str(brief.get("cross_platform_source") or "")} if brief.get("cross_platform_source") else {}),
    })
    brief.setdefault("publishing_plan", {
        "postcheck": "wechat_draft_batchget",
        "mode": "draft_requires_explicit_review",
    })


def attach_breakdowns(prepared: dict[str, Any], items: list[dict[str, Any]], out_dir: str | Path) -> dict[str, Any]:
    from .task_source_inputs import _observed_strategy_inputs

    out_path = Path(out_dir)
    cache: dict[str, Any] = {}
    rows_by_collector: dict[str, Any] = {}
    failed: dict[str, str] = {}  # A collector that failed is not asked again in the same batch.
    prefetch_errors: dict[str, str] = {}

    # d98: In multi-platform overnight batches, pre-collect distinct primary & reference collectors concurrently
    # (bounded to 2 workers so combined concurrency with video_sample_collector's 3 workers stays gentle, while
    # _ASR_LOCK serializes local CPU Whisper). Never prefetch fallback collectors until primary fails.
    ready_platforms: list[str] = []
    prefetch_names: list[str] = []
    for task in prepared.get("tasks") or []:
        if task.get("state") != "ready_for_plan":
            continue
        platform = str(task.get("platform") or "")
        if platform and platform not in ready_platforms:
            ready_platforms.append(platform)
            primary = NATIVE_COLLECTORS.get(platform) or LANE_COLLECTORS.get(platform, (platform, platform))
            if primary[0] in COLLECTORS and primary[0] not in prefetch_names:
                prefetch_names.append(primary[0])
            for ref_name in REFERENCE_COLLECTORS.get(platform, ()):
                if ref_name in COLLECTORS and ref_name not in prefetch_names:
                    prefetch_names.append(ref_name)

    env_workers = os.environ.get("BENCHMARK_COLLECTOR_WORKERS")
    if env_workers is not None:
        try:
            collector_workers = max(1, int(env_workers))
        except ValueError:
            collector_workers = 1
    elif len(ready_platforms) >= 2 and len(prefetch_names) >= 2:
        collector_workers = min(2, len(prefetch_names))
    else:
        collector_workers = 1

    if collector_workers > 1 and len(prefetch_names) >= 2:
        def _run_collector(cname: str):
            return COLLECTORS[cname](items, out_path)

        with ThreadPoolExecutor(max_workers=min(collector_workers, len(prefetch_names))) as pool:
            futures = {cname: pool.submit(_run_collector, cname) for cname in prefetch_names}
            for cname, fut in futures.items():
                try:
                    rows_by_collector[cname] = fut.result()
                except Exception as exc:
                    prefetch_errors[cname] = str(exc)[:200]

    for task in prepared.get("tasks") or []:
        platform = str(task.get("platform") or "")
        if task.get("state") != "ready_for_plan":
            continue
        if platform not in cache:
            errors = []
            for name, source_platform in [*filter(None, [NATIVE_COLLECTORS.get(platform)]),
                                          LANE_COLLECTORS.get(platform, (platform, platform)),
                                          *FALLBACK_COLLECTORS.get(platform, ())]:
                try:
                    if name not in COLLECTORS:
                        raise ValueError("no typed public same-lane collector for this platform")
                    if name in failed:
                        raise ValueError(failed[name])
                    if name not in rows_by_collector:  # Lanes sharing a collector observe once.
                        if name in prefetch_errors:
                            failed[name] = prefetch_errors[name]
                            raise ValueError(failed[name])
                        try:
                            rows_by_collector[name] = COLLECTORS[name](items, out_path)
                        except Exception as exc:
                            failed[name] = str(exc)[:200]
                            raise
                    cache[platform] = _observed_strategy_inputs(source_platform, {"items": rows_by_collector[name]})
                except Exception as exc:  # One platform's benchmark must not abort the batch.
                    errors.append(f"{name}: {str(exc)[:200]}")
                    continue
                if source_platform != platform:
                    cache[platform]["cross_platform_source"] = source_platform
                if errors:
                    cache[platform]["native_source_error"] = errors[0]
                break
            else:
                cache[platform] = {"error": "same-lane breakdown unavailable: " + "; ".join(errors)}
        strategy = cache[platform]
        if "error" in strategy:
            task.update(state="blocked", reason=strategy["error"])
            continue
        task.setdefault("brief", {}).update(strategy)
        if platform == "wechat":
            _attach_wechat_observed_inputs(task, items)
        if platform in REFERENCE_COLLECTORS:
            samples = []
            for name in REFERENCE_COLLECTORS[platform]:
                if name not in rows_by_collector:
                    if name in failed:
                        continue
                    if name in prefetch_errors:
                        rows_by_collector[name] = []
                    else:
                        try:
                            rows_by_collector[name] = COLLECTORS[name](items, out_path)
                        except Exception:  # A missing reference source shows up as fewer sources, not a crash.
                            rows_by_collector[name] = []
                samples += reference_samples(rows_by_collector[name], str(task["brief"].get("lane") or ""))
            # MED72 (11-10 CST): TikTok and YouTube share one media egress; when it stalled both came back empty and
            # douyin_pet had one source (needs two). Empty sources are read once more before the lane is left short.
            if len({sample["source"] for sample in samples}) < 2:
                for name in REFERENCE_COLLECTORS[platform]:
                    if rows_by_collector.get(name) == [] and name not in failed:
                        try:
                            rows_by_collector[name] = COLLECTORS[name](items, out_path)
                        except Exception:
                            continue
                        samples += reference_samples(rows_by_collector[name], str(task["brief"].get("lane") or ""))
            task["brief"].update(hot_viral_samples=samples,
                                 hot_viral_source_statuses={sample["source"]: "ready" for sample in samples})
            if samples:
                from .video_gpu_motion import compile_motion_blueprint_md
                blueprint = compile_motion_blueprint_md(
                    samples,
                    lane=str(task["brief"].get("lane") or ""),
                    target_platform=platform,
                )
                bp_path = Path(out_dir) / f"{platform}_motion_blueprint.md"
                bp_path.parent.mkdir(parents=True, exist_ok=True)
                bp_path.write_text(blueprint["markdown"], encoding="utf-8")
                task["brief"]["motion_blueprint"] = {
                    k: v for k, v in blueprint.items() if k != "markdown"
                } | {"path": str(bp_path)}
    return prepared


def attach_account_snapshots(prepared: dict[str, Any], cycle_path: str | Path) -> dict[str, Any]:
    """Give each task its own account's collected metrics, or the stated reason they are unavailable (MED28b)."""
    try:
        cycle = json.loads(Path(cycle_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cycle = {}
    platforms = ((cycle.get("collection") or {}).get("platforms") or {}) if isinstance(cycle, dict) else {}
    for task in prepared.get("tasks") or []:
        platform = str(task.get("platform") or "")
        row = platforms.get(platform.split("_")[0]) if isinstance(platforms, dict) else None
        if not isinstance(row, dict) or "brief" not in task:
            continue
        task["brief"]["account_snapshot"] = {
            "platform": platform.split("_")[0], "status": str(row.get("status") or ""),
            "collected_at": str((cycle.get("collection") or {}).get("collected_at") or ""),
            "source_url": str(row.get("source_url") or ""),
            "account_metrics": {k: v for k, v in (row.get("account_metrics") or {}).items() if k != "extra_metrics"},
            "reason": str(row.get("reason") or "")[:200],
        }
    return prepared

