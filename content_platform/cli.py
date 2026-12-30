from ipaddress import IPv4Address
from socket import INADDR_LOOPBACK
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .admin_server import make_admin_server
from .fusion import fusion_pipeline, format_content, format_for_channel, fetch_trends, council_review
from .intelligence import build_generation_context
from .niche_analysis import analyze_niche
from .seo import search as _seo_search, analyze as _seo_analyze, geo_checklist
from .same_lane_intelligence import build_same_lane_report, load_samples_file
from .viral_breakdown import build_breakdown_report
from .paths import project_home, trend_cache_dir
from .project_audit import audit_project
from .profiles import resolve_profile
from .readiness import inspect_delivery_readiness
from .skills_adapter import fetch_hot_data, generate_content, get_status as skills_status
from .store import Store
from .trends import DirectTrendSource, TrendCollector, rank_trends
try:
    from .metrics import render_metrics
    from .pipeline import Pipeline
    from .task_market import TaskMarketRunner
except ModuleNotFoundError:
    render_metrics = None  # type: ignore[assignment]
    Pipeline = None  # type: ignore[assignment]
    TaskMarketRunner = None  # type: ignore[assignment]
from .hot_work_intelligence import (
    collect_douyin_shipin,
    collect_logged_short_video_search,
    collect_wechat,
    import_platform_hot_evidence_bundle,
    load_samples,
    save_collection,
    write_playwright_state,
)


# MED62: Bilibili searches for the douyin_pet lane (most-viewed pet videos as same-lane topic evidence).
PET_BILIBILI_QUERIES = ("猫咪 日常 搞笑", "狗狗 日常 治愈", "猫狗 同居 日常", "萌宠 搞笑 合集", "猫咪 拆家", "狗狗 聪明 训练")


def _load_env_defaults(path: str | Path | None = None) -> str:
    """Load private KEY=VALUE defaults without overriding the process env."""
    candidates: list[Path] = []
    if path:
        candidates.append(Path(path))
    env_override = os.environ.get("CONTENT_PLATFORM_PROXY_ENV_FILE", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    home = project_home()
    candidates.extend(
        [
            home / "secrets" / "proxy.env",
            Path("secrets") / "proxy.env",
            Path("config") / "private" / "proxy.env",
        ]
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        for raw_line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().removeprefix("export ").strip()
            value = value.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = value
        return str(candidate)
    return ""


def _load_collector_config(path: str | Path | None = None) -> tuple[dict, str]:
    """Load private performance collector settings from explicit or default paths."""
    candidates: list[Path] = []
    if path:
        candidates.append(Path(path))
    env_override = os.environ.get("CONTENT_PLATFORM_PERFORMANCE_COLLECTOR_CONFIG", "").strip()
    if env_override:
        candidates.append(Path(env_override))
    home = project_home()
    candidates.extend(
        [
            home / "secrets" / "performance-collector.json",
            Path("secrets") / "performance-collector.json",
            Path("config") / "private" / "performance_collectors.json",
            Path("config") / "performance_collectors.json",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8")), str(candidate)
    return {}, ""


def load_config(path, db_path):
    config = {}
    if path and Path(path).is_file():
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    config.setdefault("data_dir", str(Path(db_path).parent))
    config.setdefault("generator", {"allow_fallback": True})
    config.setdefault("publishers", {"default": {"type": "file"}})
    return config


def _text_route_probe(config_path):
    """MED92(c): the worker sets OVERNIGHT_ROUTE_GUARD=1; then a failed lane re-checks the night's text model with the
    same provider smoke as the batch start. Three tries a minute apart, so a short provider blip is not a dead model."""
    if os.environ.get("OVERNIGHT_ROUTE_GUARD") != "1":
        return None
    script = project_home() / "scripts" / "smoke_provider.sh"

    def probe():
        import subprocess
        import time
        for attempt in range(3):
            if attempt:
                time.sleep(60)
            try:
                if subprocess.run(["/bin/bash", str(script), str(config_path)], capture_output=True, timeout=150).returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
        return False
    return probe


def parser():
    default_root = project_home()
    p = argparse.ArgumentParser(prog="content-platform", description="Hermes AI content workflow")
    p.add_argument("--db", default=str(default_root / "data" / "state.db"))
    p.add_argument("--config", default=str(default_root / "config.json"))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init")
    create = sub.add_parser("create")
    create.add_argument("--topic", required=True)
    create.add_argument("--platform", action="append", required=True)
    create.add_argument("--brief", default="{}", help="JSON object")
    create.add_argument("--profile", default="default")
    create.add_argument("--request-id", default="", help="Stable controller request ID for routed old-node jobs")
    create.add_argument("--quality-revision-request", help="Root private normal quality revision request")
    create.add_argument("--quality-revision-sha256", help="SHA256 of the original private quality request")
    run = sub.add_parser("run")
    run.add_argument("job_id")
    run.add_argument("--force", action="store_true")
    resume_media = sub.add_parser("resume-media", help="Resume verified unencoded media work on the same native entity")
    resume_media.add_argument("job_id")
    resume_media.add_argument("--evidence", required=True)
    resume_media.add_argument("--evidence-sha256", required=True)
    approve = sub.add_parser("approve")
    approve.add_argument("job_id")
    approve.add_argument("--actor", required=True)
    approve.add_argument("--note", default="")
    reject = sub.add_parser("reject")
    reject.add_argument("job_id")
    reject.add_argument("--actor", required=True)
    reject.add_argument("--note", default="")
    publish = sub.add_parser("publish")
    publish.add_argument("job_id")
    publish.add_argument("--platform", help="Required for a multi-platform job")
    publish.add_argument("--expected-content-revision", help="Current platform output revision; required for a multi-platform job")
    status = sub.add_parser("status")
    status.add_argument("job_id")
    listing = sub.add_parser("list")
    listing.add_argument("--state")
    listing.add_argument("--limit", type=int, default=50)
    trends = sub.add_parser("trends")
    trends.add_argument("--refresh", action="store_true")
    trends.add_argument("--profile", default="default")
    trends.add_argument("--limit", type=int, default=20)
    trends.add_argument("--diagnostics", action="store_true", help="Include per-source trend collection status")
    auto = sub.add_parser("auto")
    auto.add_argument("--limit", type=int, default=3)
    auto.add_argument("--platform", action="append", help="目标平台（多次使用），不指定时用 --region 替代")
    auto.add_argument("--region", choices=["domestic", "international"], help="按地区选择平台，替代 --platform")
    auto.add_argument("--refresh", action="store_true")
    auto.add_argument("--profile", default="default")
    overnight_plan = sub.add_parser("overnight-plan", help="Build a serial, recoverable overnight batch plan")
    overnight_plan.add_argument("--tasks", required=True, help="JSON file containing a task list or {tasks: [...]} object")
    overnight_plan.add_argument("--output", required=True, help="Output JSON plan path")
    overnight_plan.add_argument("--start-minute", type=int, default=0)
    overnight_plan.add_argument("--deadline-minute", type=int, default=280)
    overnight_plan.add_argument("--finalization-minutes", type=int, default=20)
    overnight_prepare = sub.add_parser("overnight-prepare", help="Select one source-evidenced topic for each due channel slot")
    overnight_prepare.add_argument("--slots", required=True, help="Private JSON due-channel slot list")
    overnight_prepare.add_argument("--output", required=True, help="Prepared task JSON path")
    overnight_prepare.add_argument("--refresh", action="store_true")
    overnight_prepare.add_argument("--profile", default="default")
    overnight_prepare.add_argument("--trend-evidence-mode", choices=["off", "shadow", "enforce"], default="")
    overnight_prepare.add_argument("--weekday", type=int, choices=range(7), help="Optional Monday=0 schedule simulation; never used by the timer")
    overnight_run = sub.add_parser("overnight-run", help="Resume a planned overnight batch without implicit live publishing")
    overnight_run.add_argument("--plan", required=True, help="JSON plan created by overnight-plan")
    overnight_run.add_argument("--state", required=True, help="Persistent batch state path")
    overnight_run.add_argument("--events", required=True, help="Append-only JSONL event path")
    overnight_sync = sub.add_parser("overnight-sync-state", help="Reconcile a batch checkpoint from existing job records")
    overnight_sync.add_argument("--state", required=True, help="Batch state JSON path")
    overnight_sync.add_argument("--output", required=True, help="Acceptance summary JSON path")
    overnight_acceptance = sub.add_parser("overnight-acceptance", help="Validate overnight result artifacts before reporting completion")
    overnight_acceptance.add_argument("--result", required=True, help="Batch result JSON path")
    overnight_acceptance.add_argument("--state", required=True, help="Batch state JSON path")
    overnight_acceptance.add_argument("--output", required=True, help="Acceptance report JSON path")
    overnight_supervise = sub.add_parser("overnight-supervise", help="Inspect one batch heartbeat without mutating it")
    overnight_supervise.add_argument("--state", required=True, help="Persistent batch state path")
    overnight_supervise.add_argument("--heartbeat", required=True, help="Heartbeat JSON path")
    overnight_supervise.add_argument("--stale-after-seconds", type=int, default=1800)
    manual_publication = sub.add_parser("record-manual-publication", help="Record a manual delivery in the global topic ledger")
    manual_publication.add_argument("--platform", required=True)
    manual_publication.add_argument("--topic", required=True)
    manual_publication.add_argument("--topic-fingerprint", default="")
    manual_publication.add_argument("--external-id", default="")
    manual_publication.add_argument("--source", default="manual_publish")
    notification_redact = sub.add_parser("notification-redact", help="Remove credential-like fields from notification logs")
    notification_redact.add_argument("--path", default="")
    review_token = sub.add_parser("review-token")
    review_token.add_argument("job_id")
    review_token.add_argument("--action", choices=["approve", "reject"], required=True)
    review_action = sub.add_parser("review-action")
    review_action.add_argument("token")
    review_action.add_argument("--action", choices=["approve", "reject"], required=True)
    review_action.add_argument("--actor", required=True)
    review_action.add_argument("--note", default="")
    revision = sub.add_parser("revise-media", help="Create an explicit media-only revision from verified failed-job inputs")
    revision.add_argument("parent_job_id")
    revision.add_argument("--manifest", required=True)
    revision.add_argument("--manifest-sha256", required=True)
    sub.add_parser("recover")
    maintenance = sub.add_parser("maintenance")
    maintenance.add_argument("--retention-days", type=int, default=14)
    metrics = sub.add_parser("metrics")
    metrics.add_argument("--output")
    performance = sub.add_parser("record-performance")
    performance.add_argument("job_id")
    performance.add_argument("--platform", required=True)
    performance.add_argument("--views", type=int, default=0)
    performance.add_argument("--likes", type=int, default=0)
    performance.add_argument("--comments", type=int, default=0)
    performance.add_argument("--shares", type=int, default=0)
    performance.add_argument("--saves", type=int, default=0)
    performance.add_argument("--follows", type=int, default=0)
    performance.add_argument("--completion-rate", type=float, default=0.0)
    performance.add_argument("--three-second-view-rate", type=float, default=0.0)
    performance.add_argument("--avg-watch-seconds", type=float, default=0.0)
    performance.add_argument("--metric", action="append", default=[], help="Extra platform metric as key=value, for example coin_rate=0.08")
    task_scan = sub.add_parser("task-market-scan")
    task_scan.add_argument("--env", choices=["cn", "intl"], default="cn")
    task_scan.add_argument("--page-size", type=int, default=20)
    task_auto = sub.add_parser("task-market-auto")
    task_auto.add_argument("--env", choices=["cn", "intl"], default="cn")
    task_auto.add_argument("--page-size", type=int, default=20)
    sub.add_parser("delivery-readiness")
    health_refresh = sub.add_parser("health-refresh")
    health_refresh.add_argument("--output", default="")
    health_refresh.add_argument("--platform", action="append")
    analyze = sub.add_parser("analyze-topic")
    analyze.add_argument("--topic", required=True)
    analyze.add_argument("--brief", default="{}", help="JSON object")
    account_report = sub.add_parser("account-report")
    account_report.add_argument("--topic", required=True)
    account_report.add_argument("--brief", default="{}", help="JSON object")
    sub.add_parser("content-readiness")
    cookie_inv = sub.add_parser("cookie-inventory")
    cookie_inv.add_argument("--platform", action="append")
    cookie_inv.add_argument("--account", default="main")
    cookie_inv.add_argument("--cookie-dir", default="")
    sub.add_parser("feedback-summary")
    perf_import = sub.add_parser("performance-import")
    perf_import.add_argument("file", help="JSON/JSONL metrics file with job_id, platform, and metric fields")
    perf_import.add_argument("--allow-unknown-job", action="store_true", help="Import records even when the job is not in this database")
    perf_review = sub.add_parser("performance-review")
    perf_review.add_argument("--output", default="", help="Optional JSON report output path")
    perf_review.add_argument("--platform", action="append", help="Expected platform to include even when metrics are missing")
    perf_collect = sub.add_parser("performance-collect")
    perf_collect.add_argument("--platform", action="append", required=True)
    perf_collect.add_argument("--collector-config", default="", help="JSON file with collector settings, for example YouTube channel_url or Bilibili mid")
    perf_collect.add_argument("--output", default="", help="Optional JSON collection report path")
    perf_collect.add_argument("--hermes-platform-scraper", action="store_true", help="Use the script configured by HERMES_PLATFORM_SCRAPER when available")
    perf_cycle = sub.add_parser("performance-cycle")
    perf_cycle.add_argument("--platform", action="append", help="Platform to include; defaults to growth-policy platforms")
    perf_cycle.add_argument("--collector-config", default="", help="Private JSON collector settings")
    perf_cycle.add_argument("--output-dir", default="", help="Directory for raw collection and review reports")
    perf_cycle.add_argument("--hermes-platform-scraper", action="store_true", help="Use HERMES_PLATFORM_SCRAPER bridge for the collection step")
    perf_source_audit = sub.add_parser("performance-source-audit")
    perf_source_audit.add_argument("--platform", action="append", required=True)
    perf_source_audit.add_argument("--collector-config", default="", help="Private JSON collector settings")
    perf_source_audit.add_argument("--output", default="", help="Optional JSON source coverage report path")
    metrics_readiness = sub.add_parser("metrics-readiness")
    metrics_readiness.add_argument("--platform", action="append", help="Platform to inspect; defaults to growth-policy platforms")
    metrics_readiness.add_argument("--collector-config", default="", help="Private JSON collector settings")
    metrics_readiness.add_argument("--output", default="", help="Optional JSON readiness report path")
    sub.add_parser("project-audit")
    sub.add_parser("health")
    admin = sub.add_parser("admin-serve")
    admin.add_argument("--password", required=True)
    admin.add_argument("--host", default=str(IPv4Address(INADDR_LOOPBACK)))
    admin.add_argument("--port", type=int, default=0)
    worker = sub.add_parser("delivery-worker")
    worker.add_argument("--poll-interval", type=int, default=3)
    worker.add_argument("--batch-size", type=int, default=20)
    worker.add_argument("--once", action="store_true")
    gen_worker = sub.add_parser("generation-worker")
    gen_worker.add_argument("--poll-interval", type=int, default=3)
    gen_worker.add_argument("--batch-size", type=int, default=20)
    gen_worker.add_argument("--include-failed", action="store_true")
    gen_worker.add_argument("--once", action="store_true")
    seo_search = sub.add_parser("seo-search")
    seo_search.add_argument("--query", required=True)
    seo_search.add_argument("--engine", choices=["google", "bing", "duck", "baidu", "yandex", "ecosia"], default="duck")
    seo_search.add_argument("--limit", type=int, default=5)
    seo_analyze = sub.add_parser("seo-analyze")
    seo_analyze.add_argument("url")
    demo = sub.add_parser("demo")
    demo.add_argument("--actor", default="demo-operator")

    # v3.1 — SEO/GEO commands
    geo = sub.add_parser("seo-geo-check")
    geo.add_argument("file", help="Path to markdown content file, or '-' for stdin")
    kw = sub.add_parser("keyword-research")
    kw.add_argument("query", help="Search query for OpenSERP")
    kw.add_argument("--engine", default="duck", help="Search engine (duck, google, bing)")
    kw.add_argument("--limit", type=int, default=10)
    kw.add_argument("--endpoint", default="", help="OpenSERP instance URL")

    # v3.1 — Publish matrix command
    pub_matrix = sub.add_parser("publish-matrix")
    pub_matrix.add_argument("--matrix", default="", help="Matrix directory path")
    pub_matrix.add_argument("--platform", action="append", help="Target platform(s)")
    pub_matrix.add_argument("--dry-run", action="store_true", help="Show what would be published without sending")
        # v0.2 — RSS Ingest
    rss = sub.add_parser("rss-ingest")
    rss.add_argument("feed", nargs="+", help="RSS feed URLs")
    rss.add_argument("--topic", default="", help="Optional topic tag")
    # v0.2 — Schedule
    sub.add_parser("schedule-list")
    sc = sub.add_parser("schedule-create")
    sc.add_argument("--topic", required=True)
    sc.add_argument("--platform", action="append", required=True)
    sc.add_argument("--cron", default="@daily")
    sc.add_argument("--label", default="")
    # v0.2 — Newsletter
    nl = sub.add_parser("newsletter")
    nl.add_argument("feeds", nargs="+", help="RSS feed URLs")
    nl.add_argument("--keywords", nargs="*", default=[])
    nl.add_argument("--max", type=int, default=10)

    # v4.0 — WeWrite integration
    ww = sub.add_parser("wewrite", help="Run WeWrite workflow for WeChat article")
    ww.add_argument("action", choices=["hotspots", "topic", "article", "full"],
                    help="Action: hotspots=topic discovery, topic=scored topics, article=write draft, full=complete pipeline")
    ww.add_argument("--topic", default="", help="Topic for article action")
    ww.add_argument("--output", default="", help="Output path for generated article")
    explainer = sub.add_parser("article-video", help="Build an article-to-explainer-video package")
    explainer.add_argument("--input", required=True, help="Markdown article path")
    explainer.add_argument("--output-dir", required=True, help="Output directory for storyboard and plans")
    explainer.add_argument("--title", default="")
    explainer.add_argument("--pages", type=int, default=8)
    explainer.add_argument("--aspect-ratio", default="16:9")
    explainer.add_argument("--presenter-side", choices=["left", "right", "none"], default="right")
    viral = sub.add_parser("viral-monitor", help="Score collected platform works for growth decisions")
    viral.add_argument("--input", required=True, help="JSON file containing posts or {posts,recent_by_account}")
    viral.add_argument("--output", default="")
    wechat_blowup = sub.add_parser("wechat-blowup-ingest", help="Build auditable WeChat breakout intelligence from authorized or vendor exports")
    wechat_blowup.add_argument("--input", required=True, help="JSON export containing articles/items/rows/samples")
    wechat_blowup.add_argument("--output", default="", help="Defaults to data/intel/wechat_blowup_intelligence_latest.json")
    wechat_blowup_refresh = sub.add_parser("wechat-blowup-refresh", help="Refresh auditable WeChat breakout intelligence from configured legal exports")
    wechat_blowup_refresh.add_argument("--sources", required=True, help="JSON source config; each source is an explicit authorized local export")
    wechat_blowup_refresh.add_argument("--output", default="", help="Defaults to data/intel/wechat_blowup_intelligence_latest.json")
    same_lane = sub.add_parser("same-lane-intel", help="Distill same-lane account and work samples into generation rules")
    same_lane.add_argument("--platform", action="append", required=True)
    same_lane.add_argument("--sample-file", required=True, help="JSON samples collected from native platform tools")
    same_lane.add_argument("--readiness-file", default="", help="Optional metrics-readiness JSON used only for claim boundaries")
    same_lane.add_argument("--output", default="", help="Optional JSON report path")
    hot_works = sub.add_parser("hot-works-collect", help="Collect same-lane hot works and build a generation parameter pack")
    hot_works.add_argument("--platform", action="append", default=[], help="Live platform collector to run; defaults to wechat,douyin_ai,douyin_pet")
    hot_works.add_argument("--query", action="append", default=[], help="Query or platform=query")
    hot_works.add_argument("--sample-file", action="append", default=[], help="JSON sample file from logged browser collectors")
    hot_works.add_argument("--hot-evidence-file", action="append", default=[], help="Audited public hot-evidence bundle to compile into generation-only context")
    hot_works.add_argument("--output-dir", default="", help="Output directory for raw data, parameter pack, and report")
    hot_works.add_argument("--skip-live", action="store_true", help="Only import sample files and cookie states")
    hot_works.add_argument("--cookie-file", action="append", default=[], help="platform=/private/raw-cookie-export.json")
    hot_works.add_argument("--state-file", action="append", default=[], help="platform=/private/playwright-storage-state.json for logged short-video search")
    hot_works.add_argument("--state-output-dir", default="", help="Private output directory for generated Playwright storage_state files")
    hot_evidence = sub.add_parser("hot-evidence-collect", help="Collect configured public platform hot evidence into a redacted audit bundle")
    hot_evidence.add_argument("--source-config", required=True, help="JSON provider config; research imports must set research_only=true")
    hot_evidence.add_argument("--output", required=True, help="Auditable evidence bundle JSON output")
    hot_evidence.add_argument("--research-output", default="", help="Optional generated redacted research JSON; defaults beside --output")
    breakdown = sub.add_parser("viral-breakdown", help="Validate and cache full-media same-lane viral work breakdowns")
    breakdown.add_argument("--platform", action="append", required=True)
    breakdown.add_argument("--sample-file", required=True, help="JSON samples collected from native platform tools")
    breakdown.add_argument("--output", default="", help="Output JSON path")
    breakdown.add_argument("--ttl-days", type=int, default=7)
    from .studio.cli import build_studio_parser
    build_studio_parser(sub)
    return p


def _exec_wewrite(args, config):
    """Execute WeWrite workflow actions via CLI wrapper.

    Delegates to the wewrite CLI tool installed at ~/.local/bin/wewrite.
    """
    import subprocess, json
    wewrite_bin = os.path.expanduser("~/.local/bin/wewrite")
    if not os.path.exists(wewrite_bin):
        return {"ok": False, "error": "wewrite CLI not found at " + wewrite_bin}

    try:
        if args.action == "hotspots":
            r = subprocess.run([wewrite_bin, "hotspots", "--limit", "15"],
                              capture_output=True, text=True, timeout=45)
            if r.returncode != 0:
                return {"ok": False, "error": r.stderr[:300]}
            return {"ok": True, "hotspots": json.loads(r.stdout)}

        elif args.action == "topic":
            if not args.topic:
                return {"ok": False, "error": "wewrite topic requires --topic"}
            r = subprocess.run([wewrite_bin, "run", "start", "--topic", args.topic,
                               "--mode", "draft", "--visual-mode", "prompts", "--max-images", "3"],
                              capture_output=True, text=True, timeout=15)
            return {"ok": r.returncode == 0, "output": r.stdout[:500], "run_id": json.loads(r.stdout).get("run_id") if r.stdout and r.returncode == 0 else ""}

        elif args.action == "article":
            topic = args.topic or "今日热点"
            r = subprocess.run([wewrite_bin, "run", "start", "--topic", topic,
                               "--mode", "draft", "--visual-mode", "prompts", "--max-images", "3"],
                              capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                return {"ok": False, "error": r.stderr[:300]}
            data = json.loads(r.stdout)
            return {"ok": True, "run_id": data.get("run_id"), "status": "draft_created"}

        elif args.action == "full":
            topic = args.topic or "今日热点"
            r = subprocess.run([wewrite_bin, "run", "start", "--topic", topic,
                               "--mode", "complete", "--visual-mode", "prompts", "--max-images", "3"],
                              capture_output=True, text=True, timeout=15)
            if r.returncode != 0:
                return {"ok": False, "error": r.stderr[:300]}
            data = json.loads(r.stdout)
            return {"ok": True, "run_id": data.get("run_id"), "status": "full_pipeline_started"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "wewrite command timed out"}
    except json.JSONDecodeError:
        return {"ok": True, "note": "wewrite executed but response not JSON"}


_ENGLISH_FALLBACK_LANES = {"twitter", "youtube", "tiktok"}


def _select_platform_candidates(
    ranked,
    platform,
    keywords,
    *,
    matcher,
    lang_matcher,
    fit_checker,
    min_english_pool: int = 12,
):
    """Select topic candidates for a lane; prioritize English headlines for international lanes and
    supplement with topic-fit real-world candidates when native English headlines are scarce (d123)."""
    matching = [
        candidate
        for candidate in ranked
        if matcher(candidate, keywords) and fit_checker(platform, candidate)
    ]
    en_first = [c for c in matching if lang_matcher(platform, c)]
    if str(platform).casefold() in _ENGLISH_FALLBACK_LANES and len(en_first) < min_english_pool:
        return en_first + [c for c in matching if not lang_matcher(platform, c)]
    return en_first


class _RoutedResult(dict):
    """Mark old-controller dispatch results without changing their JSON shape."""


def execute(args):
    import time
    from .formatters import format_for_platform
    from .native_layout import controller_overlay

    overlay = controller_overlay()
    if overlay is not None:
        if args.command == "publish" and args.platform:
            raise PermissionError("scoped publishing is restricted to the new worker")
        from importlib.util import module_from_spec, spec_from_file_location

        spec = spec_from_file_location("legacy_cli_overlay", overlay)
        if spec is None or spec.loader is None:
            raise PermissionError("native_overlay_unavailable")
        adapter = module_from_spec(spec)
        spec.loader.exec_module(adapter)
        routed = adapter.route_parsed(args)
        if routed is not None:
            return _RoutedResult(routed)
    if args.command == "studio":
        from .studio.cli import dispatch_studio_cli
        return dispatch_studio_cli(args)
    if Pipeline is None:
        from .pipeline import Pipeline as _Pipeline
        globals()["Pipeline"] = _Pipeline
    if render_metrics is None:
        from .metrics import render_metrics as _render_metrics
        globals()["render_metrics"] = _render_metrics
    if TaskMarketRunner is None:
        from .task_market import TaskMarketRunner as _TaskMarketRunner
        globals()["TaskMarketRunner"] = _TaskMarketRunner
    store = Store(args.db)
    store.init()
    config = load_config(args.config, args.db)
    pipeline = Pipeline(store, config)
    if args.command == "init":
        return {"ok": True, "db": str(store.path), "version": __version__}
    if args.command == "seo-search":
        return _seo_search(args.query, args.engine, args.limit)
    if args.command == "seo-analyze":
        return _seo_analyze(args.url)
    if args.command == "create":
        if args.request_id:
            raise ValueError("request ID requires the old controller route")
        brief = json.loads(args.brief)
        if not isinstance(brief, dict):
            raise ValueError("brief must be a JSON object")
        quality_path=getattr(args,'quality_revision_request',None)
        quality_sha=getattr(args,'quality_revision_sha256',None)
        if bool(quality_path)!=bool(quality_sha):
            raise ValueError('normal_quality_revision_request_and_sha_required_together')
        if quality_path:
            from .quality_revision import read_request,create_quality_revision
            request=read_request(quality_path,quality_sha)
            parent=store.get_job(request['parent_job_id'])
            editorial=request.get('editorial_input')or{}
            if (args.topic!=parent['topic'] or args.platform!=parent['platforms']
                    or args.profile!=(parent.get('profile')or'default')
                    or not set(brief)<={'audience','language','tone','content_form'}
                    or any(value!=editorial.get(key,(parent.get('brief')or{}).get(key))for key,value in brief.items())):
                raise ValueError('normal_quality_revision_editorial_scope_changed')
            return create_quality_revision(pipeline,parent['id'],quality_path,quality_sha)
        from .topic_request_contract import manual_request_brief
        brief = manual_request_brief(args.topic, brief)
        return pipeline.create(args.topic, args.platform, brief, args.profile)
    if args.command == "revise-media":
        return pipeline.create_media_revision(args.parent_job_id, args.manifest, args.manifest_sha256)
    if args.command == "run":
        return pipeline.run(args.job_id, args.force)
    if args.command == "resume-media":
        from .media_revision import resume_media_action
        return resume_media_action(pipeline, args.job_id, args.evidence, args.evidence_sha256)
    if args.command == "approve":
        return pipeline.approve(args.job_id, args.actor, args.note)
    if args.command == "reject":
        return pipeline.reject(args.job_id, args.actor, args.note)
    if args.command == "publish":
        if args.platform is None and args.expected_content_revision is None:
            return pipeline.publish(args.job_id)
        return pipeline.publish(args.job_id, platform=args.platform,
                                expected_content_revision=args.expected_content_revision)
    if args.command == "status":
        return pipeline.status(args.job_id)
    if args.command == "list":
        return store.list_jobs(args.limit, args.state)
    if args.command == "hot-evidence-collect":
        from .platform_hot_adapters import collect_platform_hot_evidence, write_hot_evidence_snapshot, write_platform_research_export

        source_config = json.loads(Path(args.source_config).read_text(encoding="utf-8"))
        if not isinstance(source_config, dict):
            raise ValueError("hot evidence source config must be a JSON object")
        report = collect_platform_hot_evidence(source_config)
        output = write_hot_evidence_snapshot(report, args.output)
        research_path = Path(args.research_output) if args.research_output else output.with_name(output.stem + "_research_export.json")
        research_output = write_platform_research_export(report, research_path)
        return {
            "status": "collected",
            "output": str(output),
            "research_export": str(research_output),
            "item_count": len(report.get("items") or []),
            "source_count": len(report.get("sources") or []),
            "auto_selection_eligible": False,
            "research_only_items": sum(1 for row in report.get("items") or [] if row.get("research_only")),
        }
    if args.command == "review-token":
        job = store.get_job(args.job_id)
        if job["state"] != "review_required":
            raise ValueError("review tokens require a review_required job")
        return {"job_id": args.job_id, "action": args.action, "token": pipeline.review_tokens.issue(args.job_id, args.action)}
    if args.command == "review-action":
        with store.authorized_migration_review(pipeline.review_tokens, args.token, args.action) as job_id:
            if args.action == "approve":
                return pipeline.approve(job_id, args.actor, args.note)
            return pipeline.reject(job_id, args.actor, args.note)
    if args.command == "recover":
        return {"recovered": store.recover_stale()}
    if args.command == "maintenance":
        recovered = store.recover_stale()
        cleanup = pipeline.guard.cleanup(store.protected_paths(), args.retention_days)
        return {"recovered": recovered, **cleanup}
    if args.command == "metrics":
        content = render_metrics(store)
        output = Path(args.output) if args.output else Path(config["data_dir"]) / "metrics.prom"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8")
        return {"output": str(output), "bytes": len(content.encode())}
    if args.command == "record-performance":
        store.get_job(args.job_id)
        extra_metrics = {}
        for item in args.metric:
            key, separator, value = str(item).partition("=")
            if not separator or not key.strip():
                raise ValueError("--metric must use key=value")
            try:
                extra_metrics[key.strip()] = float(value)
            except ValueError:
                extra_metrics[key.strip()] = value
        store.record_performance(
            args.job_id,
            args.platform,
            args.views,
            args.likes,
            args.comments,
            args.shares,
            saves=args.saves,
            follows=args.follows,
            completion_rate=args.completion_rate,
            three_second_view_rate=args.three_second_view_rate,
            avg_watch_seconds=args.avg_watch_seconds,
            extra_metrics=extra_metrics,
        )
        return {
            "job_id": args.job_id,
            "platform": args.platform,
            "views": args.views,
            "likes": args.likes,
            "comments": args.comments,
            "shares": args.shares,
            "saves": args.saves,
            "follows": args.follows,
            "completion_rate": args.completion_rate,
            "three_second_view_rate": args.three_second_view_rate,
            "avg_watch_seconds": args.avg_watch_seconds,
            "extra_metrics": extra_metrics,
        }
    if args.command == "task-market-scan":
        return TaskMarketRunner(args.db, config).scan(args.env, args.page_size)
    if args.command == "task-market-auto":
        return TaskMarketRunner(args.db, config).auto_run(args.env, args.page_size)
    if args.command == "delivery-readiness":
        return inspect_delivery_readiness(config)
    if args.command == "health-refresh":
        from .health_refresh import refresh_delivery_health
        output = args.output or str(Path(config.get("data_dir", Path(args.db).parent)) / "delivery_health_state.json")
        return refresh_delivery_health(config, output, args.platform)
    if args.command == "content-readiness":
        result = inspect_delivery_readiness(config)
        store.save_tool_inventory("content-tools", result.get("tools", {}).get("content_tools", {}))
        return result
    if args.command == "cookie-inventory":
        from .auth_registry import cookie_inventory
        platforms = args.platform or sorted((config.get("publishers") or {}).get("platforms") or {})
        return cookie_inventory(platforms, args.account, args.cookie_dir)
    if args.command == "feedback-summary":
        return store.feedback_summary()
    if args.command == "performance-import":
        from .performance_ingest import import_performance_file
        return import_performance_file(store, args.file, allow_unknown_job=args.allow_unknown_job)
    if args.command == "performance-review":
        from .performance_ingest import review_performance
        report = review_performance(store, expected_platforms=args.platform)
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            report["output"] = str(output)
        return report
    if args.command == "performance-collect":
        from .performance_collectors import collect_platform_metrics, collect_with_hermes_platform_scraper
        if args.hermes_platform_scraper:
            return collect_with_hermes_platform_scraper(args.platform, output=args.output or None)
        _load_env_defaults()
        collector_config, _collector_config_path = _load_collector_config(args.collector_config)
        return collect_platform_metrics(args.platform, collector_config, output=args.output or None)
    if args.command == "performance-cycle":
        from .performance_cycle import run_performance_cycle
        _load_env_defaults()
        collector_config, _collector_config_path = _load_collector_config(args.collector_config)
        return run_performance_cycle(
            store,
            platforms=args.platform,
            collector_config=collector_config,
            use_hermes_scraper=args.hermes_platform_scraper,
            output_dir=args.output_dir or None,
        )
    if args.command == "performance-source-audit":
        from .performance_cycle import _source_coverage
        _load_env_defaults()
        collector_config, _collector_config_path = _load_collector_config(args.collector_config)
        report = {"status": "ok", "source_coverage": _source_coverage(args.platform, collector_config)}
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            report["output"] = str(output)
        return report
    if args.command == "metrics-readiness":
        from .performance_cycle import DEFAULT_GROWTH_PLATFORMS, metrics_readiness_report
        _load_env_defaults()
        collector_config, _collector_config_path = _load_collector_config(args.collector_config)
        report = metrics_readiness_report(args.platform or DEFAULT_GROWTH_PLATFORMS, collector_config)
        if args.output:
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            report["output"] = str(output)
        return report
    if args.command == "project-audit":
        return audit_project(Path.cwd())
    if args.command == "wewrite":
        return _exec_wewrite(args, config)
    if args.command == "article-video":
        from .explainer_video import write_explainer_package
        return write_explainer_package(args.input, args.output_dir, args.title, args.pages, args.aspect_ratio, args.presenter_side)
    if args.command == "viral-monitor":
        from .viral_monitor import score_posts_file
        return score_posts_file(args.input, args.output)
    if args.command == "wechat-blowup-ingest":
        from .wechat_blowup_intelligence import ingest_authorized_backend_export, load_wechat_blowup_rows, write_wechat_blowup_report

        output = Path(args.output) if args.output else Path(config.get("data_dir", Path(args.db).parent)) / "intel" / "wechat_blowup_intelligence_latest.json"
        raw_input = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
        if isinstance(raw_input, dict) and isinstance(raw_input.get("article_observations"), list):
            return ingest_authorized_backend_export(args.input, output)
        return write_wechat_blowup_report(load_wechat_blowup_rows(args.input), output)
    if args.command == "wechat-blowup-refresh":
        from .wechat_blowup_intelligence import collect_wechat_blowup_sources

        output = Path(args.output) if args.output else Path(config.get("data_dir", Path(args.db).parent)) / "intel" / "wechat_blowup_intelligence_latest.json"
        report = collect_wechat_blowup_sources(args.sources)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["output"] = str(output)
        return report
    if args.command == "same-lane-intel":
        samples_by_platform = load_samples_file(args.sample_file)
        readiness = {}
        if args.readiness_file:
            readiness_payload = json.loads(Path(args.readiness_file).read_text(encoding="utf-8"))
            readiness = readiness_payload.get("platforms") if isinstance(readiness_payload.get("platforms"), dict) else readiness_payload
        report = build_same_lane_report(samples_by_platform, args.platform, readiness)
        report["viral_breakdown"] = {
            platform: build_breakdown_report(platform, samples_by_platform.get(platform, []), ttl_days=7)
            for platform in args.platform
        }
        if args.output:
            output = Path(args.output)
        else:
            output = Path(config.get("data_dir", Path(args.db).parent)) / "same_lane_intelligence_latest.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["output"] = str(output)
        store.save_tool_inventory(
            "same_lane_intelligence:latest",
            {
                "report_path": str(output),
                "platforms": report["platforms"],
                "generated_at": report["generated_at"],
                "summary": {
                    platform: {
                        "accepted_sample_count": data.get("accepted_sample_count", 0),
                        "rejected_sample_count": data.get("rejected_sample_count", 0),
                        "own_data_status": data.get("own_data_status", "unknown"),
                        "topic_patterns": data.get("topic_patterns", []),
                    }
                    for platform, data in report.get("reports", {}).items()
                },
            },
        )
        return report
    if args.command == "viral-breakdown":
        samples_by_platform = load_samples_file(args.sample_file)
        report = {
            "version": "viral_breakdown_batch_v2",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "platforms": {
                platform: build_breakdown_report(
                    platform,
                    samples_by_platform.get(platform, []),
                    ttl_days=args.ttl_days,
                )
                for platform in args.platform
            },
        }
        output = Path(args.output) if args.output else Path(config.get("data_dir", Path(args.db).parent)) / "intel" / "viral_breakdown_latest.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["output"] = str(output)
        return report
    if args.command == "hot-works-collect":
        from collections import defaultdict

        data_dir = Path(config.get("data_dir", Path(args.db).parent))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        output_dir = Path(args.output_dir) if args.output_dir else data_dir / "intel" / f"hot_works_{stamp}"
        items = []
        statuses = []

        for entry in args.cookie_file or []:
            platform, separator, cookie_path = str(entry).partition("=")
            if not separator or not platform.strip() or not cookie_path.strip():
                statuses.append({"source": "cookie_state", "status": "failed", "reason": "cookie-file must use platform=path"})
                continue
            state_dir = Path(args.state_output_dir) if args.state_output_dir else output_dir / "cookie_states"
            target = state_dir / f"{platform.strip().casefold()}_playwright_state.json"
            try:
                written = write_playwright_state(cookie_path.strip(), target)
                statuses.append({"source": f"{platform}:cookie_state", "status": "ok", "state_file": str(written)})
            except Exception as exc:
                statuses.append({"source": f"{platform}:cookie_state", "status": "failed", "error": str(exc)[:240]})

        state_files = {}
        for entry in args.state_file or []:
            platform, separator, state_path = str(entry).partition("=")
            if separator and platform.strip() and state_path.strip():
                state_files[platform.casefold().strip()] = state_path.strip()

        for sample_file in args.sample_file or []:
            try:
                loaded = load_samples(sample_file)
                items.extend(loaded)
                statuses.append({"source": f"sample_file:{Path(sample_file).name}", "status": "ok", "count": len(loaded)})
            except Exception as exc:
                statuses.append({"source": f"sample_file:{Path(sample_file).name}", "status": "failed", "count": 0, "error": str(exc)[:240]})

        for evidence_file in args.hot_evidence_file or []:
            try:
                loaded, evidence_statuses = import_platform_hot_evidence_bundle(evidence_file)
                items.extend(loaded)
                statuses.extend(evidence_statuses)
            except Exception as exc:
                statuses.append({"source": f"platform_hot_evidence:{Path(evidence_file).name}", "status": "failed", "count": 0, "error": str(exc)[:240]})

        query_map: dict[str, list[str]] = defaultdict(list)
        for entry in args.query or []:
            platform, separator, query = str(entry).partition("=")
            if separator:
                query_map[platform.casefold().strip()].append(query.strip())
            else:
                query_map["all"].append(str(entry).strip())

        live_platforms = {str(platform).casefold().strip() for platform in (args.platform or []) if str(platform).strip()}
        if not args.skip_live:
            if not live_platforms:
                live_platforms = {"wechat", "douyin_ai", "douyin_pet"}
            if "wechat" in live_platforms:
                for query in query_map.get("wechat") or query_map.get("all") or ["Claude Code Skills MCP AI效率 工作流", "AI工具 自动化 工作流 效率 公众号"]:
                    started = datetime.now()
                    try:
                        rows = collect_wechat(query)
                        items.extend(rows)
                        statuses.append({"source": "wechat:sogou_weixin", "query": query, "status": "ok", "count": len(rows), "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000)})
                    except Exception as exc:
                        statuses.append({"source": "wechat:sogou_weixin", "query": query, "status": "failed", "count": 0, "error": str(exc)[:240]})
            if live_platforms.intersection({"douyin", "douyin_ai"}):
                for query in query_map.get("douyin_ai") or query_map.get("douyin") or query_map.get("all") or ["AI工具", "Claude Code Codex"]:
                    started = datetime.now()
                    try:
                        rows = collect_douyin_shipin(query, "douyin_ai")
                        items.extend(rows)
                        statuses.append({"source": "douyin_ai:public_shipin", "query": query, "status": "ok", "count": len(rows), "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000)})
                    except Exception as exc:
                        statuses.append({"source": "douyin_ai:public_shipin", "query": query, "status": "failed", "count": 0, "error": str(exc)[:240]})
            if "douyin_pet" in live_platforms:
                for query in query_map.get("douyin_pet") or ["猫咪治愈", "猫狗日常"]:
                    started = datetime.now()
                    try:
                        rows = collect_douyin_shipin(query, "douyin_pet")
                        items.extend(rows)
                        statuses.append({"source": "douyin_pet:public_shipin", "query": query, "status": "ok", "count": len(rows), "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000)})
                    except Exception as exc:
                        statuses.append({"source": "douyin_pet:public_shipin", "query": query, "status": "failed", "count": 0, "error": str(exc)[:240]})
            for platform in sorted(live_platforms.intersection({"douyin", "douyin_ai", "douyin_pet", "kuaishou"})):
                state_file = state_files.get(platform) or state_files.get("douyin" if platform.startswith("douyin") else platform)
                if not state_file:
                    continue
                queries = query_map.get(platform) or query_map.get("douyin" if platform.startswith("douyin") else platform) or query_map.get("all")
                if not queries:
                    queries = ["AI工具", "Claude Code Codex"] if platform in {"douyin", "douyin_ai", "kuaishou"} else ["猫咪治愈", "猫狗日常"]
                for query in queries:
                    started = datetime.now()
                    try:
                        rows, status = collect_logged_short_video_search(platform, query, state_file=state_file, output_dir=output_dir / "logged_search")
                        items.extend(rows)
                        status.setdefault("elapsed_ms", int((datetime.now() - started).total_seconds() * 1000))
                        statuses.append(status)
                    except Exception as exc:
                        statuses.append({"source": f"{platform}:logged_search", "query": query, "status": "failed", "count": 0, "error": str(exc)[:240]})

        paths = save_collection(items, statuses, output_dir)
        grouped = defaultdict(list)
        for item in items:
            if isinstance(item, dict):
                grouped[str(item.get("platform") or "unknown")].append(item)
        viral_breakdown = {
            platform: build_breakdown_report(platform, rows, ttl_days=7)
            for platform, rows in grouped.items()
        }
        breakdown_path = output_dir / "viral_breakdown.json"
        breakdown_path.write_text(json.dumps(viral_breakdown, ensure_ascii=False, indent=2), encoding="utf-8")
        paths["viral_breakdown"] = str(breakdown_path)
        result = {"ok": True, "items": len(items), "collection_status": statuses, "paths": paths, "viral_breakdown": viral_breakdown}
        store.save_tool_inventory("hot_work_parameter_pack:latest", result)
        return result
    if args.command == "analyze-topic":
        brief = json.loads(args.brief)
        if not isinstance(brief, dict):
            raise ValueError("brief must be a JSON object")
        return build_generation_context(args.topic, brief)
    if args.command == "account-report":
        brief = json.loads(args.brief)
        if not isinstance(brief, dict):
            raise ValueError("brief must be a JSON object")
        return analyze_niche(args.topic, brief.get("reference_posts", []))
    if args.command == "overnight-plan":
        from .overnight_batch import build_batch_plan
        source = json.loads(Path(args.tasks).read_text(encoding="utf-8"))
        tasks = source.get("tasks", []) if isinstance(source, dict) else source
        if not isinstance(tasks, list):
            raise ValueError("overnight task file must contain a list or a tasks list")
        plan = build_batch_plan(
            tasks,
            start_minute=args.start_minute,
            deadline_minute=args.deadline_minute,
            finalization_minutes=args.finalization_minutes,
        )
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return {"status": plan["status"], "output": str(output), "tasks": len(plan["tasks"])}
    if args.command == "overnight-prepare":
        from .overnight_batch import (
            build_due_tasks,
            candidate_matches_topic_keywords,
            candidate_matches_platform_language,
            ai_topic_case_first,
            candidate_fits_lane,
            growth_strategy_snapshot_status,
            prefer_platform_source_candidates,
            topic_keywords_for_slot,
        )
        from .overnight_topic_analysis import analyze_topic
        raw_slots = json.loads(Path(args.slots).read_text(encoding="utf-8"))
        slots = raw_slots.get("slots", raw_slots.get("tasks", [])) if isinstance(raw_slots, dict) else raw_slots
        if not isinstance(slots, list):
            raise ValueError("overnight slots file must contain a list or slots list")
        collector = TrendCollector(config.get("trends", {}))
        report = collector.collect_with_report(args.refresh)
        collected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for source in report.get("sources", []):
            if isinstance(source, dict):
                source.setdefault("collected_at", collected_at)
        snapshot_path = trend_cache_dir() / f"trend_snapshot_{datetime.now().date().isoformat()}.json"
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        profile = resolve_profile(config.get("profiles", {}), args.profile)
        if args.weekday is not None:
            weekday = args.weekday
        else:
            weekday = datetime.now().weekday()
            env_run_date = str(os.environ.get("OVERNIGHT_RUN_DATE") or "").strip()
            if env_run_date:
                try:
                    weekday = datetime.strptime(env_run_date, "%Y-%m-%d").weekday()
                except ValueError:
                    pass
        # Pet transport requires its own verified source.  A generic AI trend
        # feed must never be repurposed into a pet-account assignment.
        for slot in slots:
            platform = str(slot.get("platform") or "").casefold() if isinstance(slot, dict) else ""
            due_days = slot.get("weekdays") if isinstance(slot, dict) else None
            if platform != "douyin_pet" or (isinstance(due_days, list) and due_days and weekday not in {int(day) for day in due_days}):
                continue
            started = datetime.now()
            try:
                targeted = []
                pet_queries = [
                    str((slot.get("pet_query") or "") if isinstance(slot, dict) else "") or "宠物 猫 狗 萌宠 治愈 热门 短视频",
                    "猫咪 狗狗 宠物 热门 治愈",
                    "萌宠 猫咪 可爱 短视频 热门",
                ]
                for pet_query in pet_queries:
                    pet_cfg = {"enabled": True, "limit": 12, "timeout": 8, "query": pet_query}
                    pet_cfg["searxng_url"] = (
                        str((config.get("trends") or {}).get("searxng_url") or "")
                        or os.environ.get("SEARXNG_URL")
                        or os.environ.get("SEARXNG_BASE_URL")
                        or ""
                    ).rstrip("/")
                    pet_source = DirectTrendSource("douyin", pet_cfg)
                    targeted = pet_source.collect()
                    if targeted and not all(item.get("source_unavailable") for item in targeted):
                        break
                report.setdefault("items", []).extend(targeted)
                status = "ok" if targeted and not all(item.get("source_unavailable") for item in targeted) else "unavailable"
                # r45: without collected_at no pet candidate could pass the evidence matrix.
                captured = pet_source.fetch_provenance.get("captured_at")
                report.setdefault("sources", []).append({"source": "douyin_pet_targeted", "status": status, "count": len(targeted), "elapsed_ms": int((datetime.now() - started).total_seconds() * 1000),
                                                         **({"collected_at": captured} if captured else {})})
            except Exception as exc:  # Preserve failed evidence; selection remains fail-closed.
                report.setdefault("sources", []).append({"source": "douyin_pet_targeted", "status": "failed", "count": 0, "error": str(exc)[:240]})
            # MED62: the douyin source ignores the pet query and returns the general hot board (11-08: 12 sports and
            # news titles, 0 pets), so the pet lane repeated one cat topic and then had none. Search Bilibili for pets.
            try:
                from .platform_hot_adapters import BilibiliSearchAdapter
                from .video_sample_collector import _get_json

                found = BilibiliSearchAdapter(fetch_json=lambda url: _get_json(url)[1]).collect(
                    queries=PET_BILIBILI_QUERIES, limit=10)
                pet_items = [{"title": row["title"], "source": "bilibili:pet", "url": row["canonical_url"],
                              "summary": row.get("excerpt", ""), "points": (row.get("metrics") or {}).get("views", 0),
                              "query": row.get("query", ""), "metrics": row.get("metrics") or {}} for row in found["items"]]
                report.setdefault("items", []).extend(pet_items)
                report.setdefault("sources", []).append({"source": "bilibili:pet", "status": "ok" if pet_items else "unavailable",
                                                         "count": len(pet_items),
                                                         **({"collected_at": datetime.now(timezone.utc).isoformat()} if pet_items else {})})
            except Exception as exc:
                report.setdefault("sources", []).append({"source": "bilibili:pet", "status": "failed", "count": 0, "error": str(exc)[:240]})
        strategy_status = growth_strategy_snapshot_status(
            store,
            [str(slot.get("platform") or "").casefold() for slot in slots if isinstance(slot, dict)],
        )

        def rank_for_platform(platform, items, slot):
            # Keep a candidate pool so the batch builder can reserve a unique
            # topic for each channel instead of duplicating the first trend.
            keywords = topic_keywords_for_slot(platform, slot, profile)
            lane_profile = {**profile, "keywords": keywords, "source_weights": {**profile.get("source_weights", {}), "douyin:web_search": 2}}
            # Filter after ranking against the full bounded collection.  A
            # small pre-filter pool can be filled by irrelevant high-score
            # headlines and hide valid lane-specific candidates.
            ranked = rank_trends(items, lane_profile, store.used_topics(lookback_days=7), max(200, len(items)), store.learned_ranking_context(args.profile))
            candidates = _select_platform_candidates(
                ranked,
                platform,
                keywords,
                matcher=candidate_matches_topic_keywords,
                lang_matcher=candidate_matches_platform_language,
                fit_checker=candidate_fits_lane,
            )
            return ai_topic_case_first(platform, prefer_platform_source_candidates(platform, candidates, report.get("sources", [])))

        def candidate_filter(platform, candidate, slot):
            keywords = topic_keywords_for_slot(platform, slot, profile)
            if not (candidate_matches_topic_keywords(candidate, keywords) and candidate_fits_lane(platform, candidate)):
                return False
            if str(platform).casefold() in _ENGLISH_FALLBACK_LANES:
                return True
            return candidate_matches_platform_language(platform, candidate)

        from .creative_strategy import recent_combinations
        from .ops_run import _recent_records as _ops_recent_records
        from .overnight_batch import _topic_identity as _overnight_topic_identity

        ops_date_raw = str(os.environ.get("OVERNIGHT_RUN_DATE") or "").strip() or datetime.now().date().isoformat()
        ops_date_compact = ops_date_raw.replace("-", "")
        ops_root = Path(config.get("data_dir", Path(args.db).parent)).resolve().parent
        try:
            ops_recent = _ops_recent_records(ops_root, ops_date_compact, 14, include_date=True)
        except (OSError, ValueError):
            ops_recent = []
        try:
            ops_target_ordinal = datetime.strptime(ops_date_compact, "%Y%m%d").date().toordinal()
        except ValueError:
            ops_target_ordinal = datetime.now().date().toordinal()
        reserved_topics = set(store.used_topics(lookback_days=14))
        reserved_directions = set()
        same_day_records: list[tuple[str, str, str]] = []
        wechat_extended_topics: set[str] = set()
        wechat_extended_dirs: set[str] = set()
        for rec in ops_recent:
            if rec.get("accepted") is False:
                continue
            rec_topic = str(rec.get("topic") or "").strip()
            rec_dir = str(rec.get("direction") or "").strip()
            rec_date = str(rec.get("_run_date") or "").strip()
            rec_plat = str(rec.get("platform") or "").strip().casefold()
            if rec_date == ops_date_compact and rec_plat:
                # Match ops_run.record_topic(allow_same_platform_retry=True): a same-day
                # record blocks OTHER platforms, not the same platform's own retry.
                same_day_records.append((rec_plat, rec_dir, rec_topic))
                continue
            age_days = 0
            if rec_date:
                try:
                    age_days = ops_target_ordinal - datetime.strptime(rec_date, "%Y%m%d").date().toordinal()
                except ValueError:
                    age_days = 0
            if age_days > 7:
                # Days 8..14 apply specifically to WeChat's 14-day topic dedup window (d111).
                if rec_topic:
                    wechat_extended_topics.add(_overnight_topic_identity({"title": rec_topic}))
                if rec_dir:
                    wechat_extended_dirs.add(rec_dir)
                continue
            if rec_topic:
                reserved_topics.add(_overnight_topic_identity({"title": rec_topic}))
            if rec_dir:
                reserved_directions.add(rec_dir)
        all_slot_platforms = {str(slot.get("platform") or "").casefold() for slot in slots if isinstance(slot, dict)}
        reserved_topics_by_platform: dict[str, set[str]] = {}
        reserved_directions_by_platform: dict[str, set[str]] = {}
        for slot_plat in all_slot_platforms:
            other_topics = {
                _overnight_topic_identity({"title": t})
                for p, _, t in same_day_records
                if t and p != slot_plat
            }
            other_dirs = {d for p, d, _ in same_day_records if d and p != slot_plat}
            if slot_plat in {"wechat", "weixin", "wechat_official"}:
                other_topics |= wechat_extended_topics
                other_dirs |= wechat_extended_dirs
            if other_topics:
                reserved_topics_by_platform[slot_plat] = other_topics
            if other_dirs:
                reserved_directions_by_platform[slot_plat] = other_dirs

        prepared = build_due_tasks(
            slots,
            items=report.get("items", []),
            source_report=report.get("sources", []),
            rank_for_platform=rank_for_platform,
            candidate_filter=candidate_filter,
            growth_strategy_status=strategy_status,
            weekday=weekday,
            strict_trend_evidence=(
                (args.trend_evidence_mode or str(config.get("feature_flags", {}).get("real_platform_trend_evidence_mode", "shadow"))).casefold()
                == "enforce"
            ),
            trend_evidence_mode=(args.trend_evidence_mode or str(config.get("feature_flags", {}).get("real_platform_trend_evidence_mode", "shadow"))).casefold(),
            report_path=str(snapshot_path),
            reserved_topic_fingerprints=reserved_topics,
            reserved_topics_by_platform=reserved_topics_by_platform,
            reserved_directions=reserved_directions,
            reserved_directions_by_platform=reserved_directions_by_platform,
            topic_analyzer=lambda platform, candidate, slot: analyze_topic(config.get("generator", {}), platform, candidate, slot),
            topic_analysis_workers=3,
            creative_history={platform: recent_combinations(store, platform)
                              for platform in {str(slot.get("platform") or "").casefold() for slot in slots if isinstance(slot, dict)}},
        )
        from .overnight_benchmarks import attach_account_snapshots, attach_breakdowns
        attach_breakdowns(prepared, report.get("items", []), Path(args.output).parent / "same-lane-benchmarks")
        attach_account_snapshots(prepared, Path(args.output).parent / "performance-cycle-result.json")
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(prepared, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return {
            "status": "prepared",
            "output": str(output),
            "tasks": len(prepared["tasks"]),
            "source_summary": report.get("summary", {}),
            "growth_strategy_status": strategy_status,
        }
    if args.command == "overnight-run":
        from .overnight_batch import BatchEventJournal, execute_batch
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        return execute_batch(pipeline, plan, state_path=args.state, journal=BatchEventJournal(args.events), store=store, require_acceptance=True,
                             route_probe=_text_route_probe(args.config))
    if args.command == "overnight-sync-state":
        from .overnight_batch import sync_batch_state
        state_path = Path(args.state)
        state = json.loads(state_path.read_text(encoding="utf-8"))
        report = sync_batch_state(state, store, summary_path=args.output)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return report
    if args.command == "overnight-acceptance":
        from .overnight_acceptance import validate_overnight_result
        report = validate_overnight_result(args.result, args.state)
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        if not report["passed"]:
            raise RuntimeError("overnight acceptance failed: " + ", ".join(report["failures"]))
        return report
    if args.command == "overnight-supervise":
        from .overnight_supervisor import inspect_batch_health
        return inspect_batch_health(args.state, args.heartbeat, stale_after_seconds=args.stale_after_seconds)
    if args.command == "record-manual-publication":
        return store.record_manual_publication(
            args.platform,
            args.topic,
            topic_fingerprint=args.topic_fingerprint,
            external_id=args.external_id,
            source=args.source,
        )
    if args.command == "notification-redact":
        from .notify import Notifier
        path = args.path or str(config.get("notifications", {}).get("log_path") or Path(config.get("data_dir", Path(args.db).parent)) / "notifications.jsonl")
        return Notifier.redact_log(path)
    if args.command in {"trends", "auto"}:
        collector = TrendCollector(config.get("trends", {}))
        report = collector.collect_with_report(args.refresh)
        collection_time = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for source in report.get("sources", []):
            if isinstance(source, dict):
                source.setdefault("collected_at", collection_time)
        items = report["items"]
        profile = resolve_profile(config.get("profiles", {}), args.profile)
        platforms = list(getattr(args, "platform", None) or [])
        if args.command == "auto" and args.region:
            from .publishers import domestic_platforms, international_platforms
            region_platforms = domestic_platforms() if args.region == "domestic" else international_platforms()
            existing = set(platforms)
            for p in region_platforms:
                if p not in existing:
                    platforms.append(p)
        if args.command == "auto" and not platforms:
            raise ValueError("must specify --platform or --region")
        if args.command == "trends":
            items = rank_trends(items, profile, set(), args.limit, store.learned_ranking_context(args.profile))
            if args.diagnostics:
                return {**report, "ranked": items}
            return items
        from .overnight_batch import growth_strategy_snapshot_status
        from .trend_intelligence import build_platform_matrix
        from .growth_recipe import derive_topic_growth_signals
        strategy_status = growth_strategy_snapshot_status(store, platforms)
        jobs = []
        # A platform is a separate operating decision, not a bulk destination
        # for one trend.  Keep independent topic history and the raw source
        # collection result in every generated job.
        for platform in platforms:
            strategy = strategy_status.get(str(platform).casefold()) or {}
            if strategy.get("status") in {"missing", "stale"}:
                jobs.append(
                    {
                        "platform": platform,
                        "state": "blocked",
                        "last_error": f"growth strategy snapshot {strategy['status']}",
                        "growth_strategy_key": strategy.get("key", ""),
                    }
                )
                continue
            ranked = rank_trends(
                items,
                profile,
                store.used_topics(platform),
                200,
                store.learned_ranking_context(args.profile),
            )
            created_for_platform = False
            created_count = 0
            for item in ranked:
                source_matrix = build_platform_matrix(
                    platform,
                    {**report, "collected_at": collection_time, "snapshot_path": "runtime:trend_collection_report"},
                    item,
                    platform_keywords=profile.get("keywords") or [],
                    strategy_status=strategy,
                )
                if not source_matrix["real_platform_collection_verified"]:
                    continue
                sources = [item["url"]] if item.get("url") else []
                brief = {
                    "source": item.get("source"),
                    "sources": sources,
                    "platform_source_matrix": source_matrix,
                    "topic_decision": {
                        "score": item.get("score", 0),
                        "signals": derive_topic_growth_signals(item),
                    },
                }
                job = pipeline.create(item["title"], [platform], brief, args.profile, item["fingerprint"])
                result = pipeline.run(job["id"])
                if result.get("state") not in {"blocked", "failed", "rejected"}:
                    store.mark_topic_used(item["fingerprint"], item["title"], item.get("source", ""), job["id"], platform=platform)
                jobs.append(result)
                created_for_platform = True
                created_count += 1
                if created_count >= args.limit:
                    break
            if not created_for_platform:
                aliases = {str(platform).casefold()}
                if str(platform).casefold().startswith("douyin_"):
                    aliases.add("douyin")
                native_source_seen = any(
                    str(row.get("status") or "").casefold() in {"ok", "success", "saved", "usable"}
                    and any(alias in str(row.get("source") or "").casefold() for alias in aliases)
                    for row in (report.get("sources") or [])
                    if isinstance(row, dict)
                )
                jobs.append(
                    {
                        "platform": platform,
                        "state": "blocked",
                        "last_error": (
                            "no eligible native topic candidate for configured lane"
                            if native_source_seen
                            else "platform-specific real trend collection missing"
                        ),
                    }
                )
        return jobs
    if args.command == "health":
        with store.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {
            "ok": True,
            "version": __version__,
            "db": str(store.path),
            "live_publish": os.environ.get("CONTENT_PLATFORM_ENABLE_LIVE_PUBLISH") == "1",
            "resources": pipeline.guard.probe(),
        }
    if args.command == "admin-serve":
        server = make_admin_server(store.path, args.password, args.host, args.port, config=config)
        print(json.dumps({"ok": True, "access_url": server.launch_url, "host": args.host, "port": server.server_port}, ensure_ascii=False))
        try:
            server.serve_forever()
        finally:
            server.server_close()
        return {"ok": True, "stopped": True}
    if args.command == "delivery-worker":
        processed = pipeline.process_delivery_queue(args.batch_size) if args.once else pipeline.process_delivery_queue_forever(args.poll_interval, args.batch_size)
        return {"ok": True, "processed": processed}
    if args.command == "generation-worker":
        processed = (
            pipeline.process_generation_queue(args.batch_size, args.include_failed)
            if args.once
            else pipeline.process_generation_queue_forever(args.poll_interval, args.batch_size, args.include_failed)
        )
        return {"ok": True, "processed": processed}
    if args.command == "demo":
        job = pipeline.create("Hermes content platform offline acceptance", ["demo"], {"audience": "Hermes operator"})
        pipeline.run(job["id"])
        pipeline.approve(job["id"], args.actor, "offline acceptance")
        return pipeline.publish(job["id"])

    # ── v3.1: SEO/GEO commands ──
    if args.command == "seo-geo-check":
        from .seo import geo_check, format_geo_report
        if args.file == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.file).read_text(encoding="utf-8")
        # Strip YAML frontmatter
        if text.startswith("---"):
            end = text.find("---", 3)
            if end != -1:
                text = text[end+3:].strip()
        result = geo_check(text)
        report = format_geo_report(text, Path(args.file).name if args.file != "-" else "stdin")
        print(report)
        return result

    if args.command == "keyword-research":
        from .seo import openserp_search
        result = openserp_search(args.query, args.engine, args.limit, args.endpoint)
        if "error" in result:
            return {"ok": False, "error": result["error"]}
        print(f"\n## 关键词: {result['query']}")
        print(f"引擎: {result['engine']}  |  结果数: {result['result_count']}")
        print(f"SERP类型: {result['serp_types']}")
        print()
        for r in result.get("results", []):
            print(f"  • [{r['title']}]({r['url']})")
            if r.get("snippet"):
                print(f"    {r['snippet'][:100]}")
        if result.get("people_also_ask"):
            print(f"\n**People Also Ask ({len(result['people_also_ask'])}):**")
            for q in result["people_also_ask"]:
                print(f"  - {q}")
        if result.get("content_gaps"):
            print(f"\n**内容空白 ({len(result['content_gaps'])}):**")
            for g in result["content_gaps"]:
                print(f"  ⚠️ {g}")
        return result

    # ── v3.1: Publish matrix ──
    if args.command == "publish-matrix":
        from .copy_manager import CopyMatrix

        matrix_dir = args.matrix or os.environ.get("CONTENT_PLATFORM_MATRIX", "")
        if not matrix_dir:
            # Fall back to default matrix path
            matrix_dir = str(Path(config.get("data_dir", "/tmp")) / "matrix")
            Path(matrix_dir).mkdir(parents=True, exist_ok=True)

        matrix = CopyMatrix(matrix_dir)
        copies = matrix.load_all_copies()
        if not copies:
            return {"ok": False, "error": f"no copy files found in {matrix_dir}/copy/"}

        platforms = args.platform if args.platform else list(matrix.load_content_rules().get("channel_rules", {}).keys())
        if not platforms:
            # Default platform list for matrix publishing
            platforms = ["devto", "mastodon", "bluesky", "telegraph", "nostr", "writeas"]

        results = []
        for fname, content in copies.items():
            for plat in platforms:
                if args.dry_run:
                    results.append({"platform": plat, "copy": fname, "action": "dry-run", "ok": True})
                    continue
                error = "publish-matrix live publishing is disabled; create a Pipeline job so workflow locks, gates, receipts, postchecks, and reports run"
                results.append({"platform": plat, "copy": fname, "ok": False, "status": "blocked", "error": error})
                matrix.log_publish(plat, False, "", error)

        success = sum(1 for r in results if r.get("ok"))
        print(f"publish results: {success}/{len(results)}")
        for r in results:
            icon = "OK" if r.get("ok") else "FAIL"
            print(f"  {icon} {r['platform']} | {r.get('copy','')}")
        return {"success": success, "total": len(results), "results": results}

    if args.command == "rss-ingest":
        from .rss_ingest import ingest_multi
        return ingest_multi(args.feed, store)
    if args.command == "schedule-list":
        from .scheduler import list_schedules
        return {"schedules": list_schedules(store)}
    if args.command == "schedule-create":
        from .scheduler import schedule_job
        return schedule_job(store, args.topic, args.platform, cron=args.cron, label=args.label or args.topic)
    if args.command == "newsletter":
        from .newsletter import pipeline as newsletter_pipeline
        from .paths import project_home
        return newsletter_pipeline(args.feeds, keywords=args.keywords, max_selected=args.max,
                                   config={"data_dir": str(project_home() / "data")})
    raise ValueError(f"unsupported command: {args.command}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass
    try:
        raw_argv = tuple(sys.argv[1:] if argv is None else argv)
        args = parser().parse_args(raw_argv)
        args._raw_argv = raw_argv
        if getattr(args, "config", None):
            # Pixel review reads its pinned route from the trusted task config this command runs with.
            os.environ.setdefault("CONTENT_PLATFORM_CONFIG", str(Path(args.config).resolve()))
        result = execute(args)
        if isinstance(result, int):
            return result
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if isinstance(result, _RoutedResult) and result.get('ok') is False else 0
    except (ValueError, KeyError, PermissionError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
