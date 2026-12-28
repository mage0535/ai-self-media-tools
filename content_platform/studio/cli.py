"""Unified CLI entrypoint for Studio v4.0 (`content-platform studio ...` or `python -m content_platform.studio.cli`)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import jobs, metrics, strategy
from .composer import compose_master_and_adaptations
from .config import PolicyViolationError, load_studio_config
from .garden import export_garden_article
from .gates import run_all_gates
from .http_service import main as serve_http_main
from .ledger import StudioLedger, build_health_digest
from .mcp_server import run_stdio_server
from .operations import video_delivery
from .podcast import build_podcast_overview
from .publishers import check_wechat_token_health, push_platform_draft
from .runtime import assert_in_workspace, atomic_write_text
from .sources import fetch_public_trends, generate_topic_brief, scan_kmm_notes
from .playbooks import ACCOUNT_SEEDS
from .video import VIDEO_PLATFORMS, build_video_pack


def _demo_paths(output_dir, kmm_dir):
    """Validate both output trees before creating the sample note or opening SQLite."""
    target = Path(output_dir).expanduser().absolute()
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise PolicyViolationError("linked_demo_output")
    out = target.resolve()
    roots = (out / "_sample_readonly_kmm", out / "workspace")
    # The CLI override must not turn off protection for the configured notes.
    paths = ("STUDIO_KMM_NOTES_DIR", "STUDIO_DB_PATH", "STUDIO_WORKSPACE")
    live = load_studio_config(env={k: os.environ[k] for k in paths if k in os.environ})
    reserved = [live.kmm_notes_dir, kmm_dir, live.db_path, live.workspace_dir]
    protected = [Path(p).expanduser().resolve() for p in reserved if p]
    for root in roots:
        if any(root.is_relative_to(p) or p.is_relative_to(root) for p in protected):
            raise PolicyViolationError("demo_overlaps_protected_data")
        # Repeated demos reuse ordinary files only. A nested link can otherwise redirect a writer.
        if root.is_symlink():
            raise PolicyViolationError("linked_demo_output")
        for node in root.rglob("*"):
            if node.is_symlink() or (node.is_file() and node.stat().st_nlink > 1):
                raise PolicyViolationError("linked_demo_output")
    return roots


def run_demo(output_dir: Path | str, *, render_video: bool = True, kmm_dir: Path | str | None = None) -> dict[str, Any]:
    """Zero-cookie, zero-API-key end-to-end demo producing full 4-platform + XHS PNG + video QC bundle."""
    sample_kmm, ws = _demo_paths(output_dir, kmm_dir)
    sample_note = sample_kmm / "专业技术" / "周报核对" / "周报核对.md"
    sample_note.parent.mkdir(parents=True, exist_ok=True)
    if not sample_note.exists():
        with sample_note.open("x", encoding="utf-8") as stream:
            stream.write(
                "# 周报怎么区分已完成和待确认？\n\n"
                "- 模拟便签：海报已交付，文案还在改，场地等回复。\n"
                "- 先圈出每一条记录的动词，再把任务分到已完成、进行中和待确认。\n"
            )

    cfg = load_studio_config(workspace_dir=ws, kmm_notes_dir=sample_kmm, env={"STUDIO_LLM_ENABLED": "false"})
    ledger = StudioLedger(cfg.db_path, persistent=True)
    try:
        notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=10)
        trends = fetch_public_trends(sources=("offline",))
        brief = generate_topic_brief(cfg, kmm_notes=notes, trends=trends["items"], pillar_focus="enterprise_admin_ai", top_n=3)
        chosen = brief["candidates"][0]
        bundle = compose_master_and_adaptations(
            cfg, topic=chosen["topic"], pillar="enterprise_admin_ai", summary=chosen["summary"],
            evidence_urls=chosen["evidence_urls"], kmm_note_ref=chosen["kmm_rel_path"],
            include_admin_template=True, use_llm=False, ledger=ledger, offline_only=True,
        )
        deliveries = {plat: push_platform_draft(plat, bundle, cfg, dry_run=True, sync_xhs=False, ledger=ledger, offline_only=True) for plat in ("juejin", "zhihu", "wechat", "xiaohongshu")}
        video = build_video_pack(
            cfg, topic=ACCOUNT_SEEDS["douyin_pet"][0], pet_profile_id="tuanzi_orange_cat",
            render_video=render_video, use_edge_tts=False, offline_only=True, fetch_stock=False, export_jianying=True, run_qc=False,
        )
        # A script-timing preview only. No synthetic media may enter the live handoff.
        if video.get("error") == "preview_only":
            subtitles = assert_in_workspace(Path(video["pack_dir"]) / "preview.srt", cfg)
            atomic_write_text(subtitles, "\n\n".join(
                f"{i+1}\n00:00:{i*6:02d},000 --> 00:00:{i*6+6:02d},000\n{shot['narration']}"
                for i, shot in enumerate(video["scenes"])))
            video["captions_path"] = str(subtitles)
        garden = export_garden_article(cfg, bundle, include_english=True, sync_onedrive=False)
        podcast = build_podcast_overview(cfg, bundle, use_edge_tts=False, use_llm=False)
        health = build_health_digest(cfg, ledger=ledger, cookie_warnings_override=[])
        return {
            "ok": True,
            "mode": "offline_mock_demo",
            "workspace": str(ws),
            "brief_path": brief["brief_path"],
            "bundle_dir": bundle["bundle_dir"],
            "diagram_svg": bundle.get("diagram_svg", ""),
            "gate_passed": bundle["gate_passed"],
            "gate_score": bundle["gate_score"],
            "deliveries": deliveries,
            "garden": garden,
            "podcast": podcast,
            "video": video,
            "health_digest": health,
        }
    finally:
        ledger.close()


def build_studio_parser(subparsers: Any = None) -> argparse.ArgumentParser:
    parser = (
        argparse.ArgumentParser(prog="content-platform studio", description="Studio v3 AI self-media workflow")
        if subparsers is None
        else subparsers.add_parser("studio", help="Studio v3 decoupled workflow, MCP service, and visual packs")
    )
    parser.add_argument("--workspace", help="Override Studio workspace directory")
    parser.add_argument("--kmm-dir", help="Override read-only KMM study notes directory")
    sub = parser.add_subparsers(dest="studio_command", required=True)

    demo_p = sub.add_parser("demo", help="Run zero-cookie end-to-end offline demo")
    demo_p.add_argument("--output", default="./studio_demo_out")
    demo_p.add_argument("--no-video", action="store_true")

    scan_p = sub.add_parser("scan", help="Scan read-only KMM notes + public trends and write HITL topic brief")
    scan_p.add_argument("--query", default="")
    scan_p.add_argument("--pillar", default="")
    scan_p.add_argument("--top-n", type=int, default=4)
    scan_p.add_argument("--offline", action="store_true")
    scan_p.add_argument("--rss", action="append", default=[])

    gen_p = sub.add_parser("generate", help="Generate 1 master draft + 4 platform adaptations + XHS PNG cards")
    gen_p.add_argument("--topic", required=True)
    gen_p.add_argument("--pillar", default="opensource_automation")
    gen_p.add_argument("--summary", default="")
    gen_p.add_argument("--kmm-note-ref", default="")
    gen_p.add_argument("--url", action="append", required=True)
    gen_p.add_argument("--topic-version", required=True, help="Production-approved topic revision")
    gen_p.add_argument("--admin-template", action="store_true")
    gen_p.add_argument("--no-xhs-sync", action="store_true")
    gen_p.add_argument("--xhs-theme", default="")
    gen_p.add_argument("--use-llm", dest="use_llm", action="store_true", default=None)
    gen_p.add_argument("--no-llm", dest="use_llm", action="store_false")
    gen_p.add_argument("--export-garden", action="store_true")
    gen_p.add_argument("--build-podcast", action="store_true")

    push_p = sub.add_parser("push-draft", help="Push one bundle to Juejin/Zhihu/WeChat draft box or XHS manual pack")
    push_p.add_argument("--platform", required=True, choices=["juejin", "zhihu", "wechat", "xiaohongshu"])
    push_p.add_argument("--bundle-dir", required=True)
    push_p.add_argument("--dry-run", action="store_true")
    push_p.add_argument("--xhs-theme", default="")

    gate_p = sub.add_parser("check-gates", help="Check text against PII, Anti-Slop, GB 45438-2025, and Pet Safety gates")
    gate_p.add_argument("--file", required=True)
    gate_p.add_argument("--platform", default="juejin")
    gate_p.add_argument("--pillar", default="opensource_automation")
    gate_p.add_argument("--redact", action="store_true")

    sub.add_parser("health", help="Print 4-metric Studio health digest")
    sub.add_parser("wechat-health", help="Check WeChat Official Account token health via configured proxy")
    sub.add_parser("sync-metrics", help="Import external metrics snapshot into local SQLite and compute pillar weights")

    flow = sub.add_parser("run", help="开始今日自媒体或开始全平台自媒体")
    flow.add_argument("scope", choices=["today", "all", "开始今日自媒体", "开始全平台自媒体"])
    flow.add_argument("--topic", default="")
    flow.add_argument("--topic-version", default="", help="Approved revision for an explicit topic")
    flow.add_argument("--evidence-url", action="append", default=[], help="Approved source URL, repeat in handoff order")
    flow.add_argument("--no-llm", action="store_true")
    review = sub.add_parser("review-week")
    review.add_argument("--automatic", action="store_true")
    review.add_argument("--no-llm", action="store_true")
    plan = sub.add_parser("strategy")
    plan.add_argument("--history", action="store_true")
    plan.add_argument("--save", type=Path)
    sub.add_parser("import-metrics").add_argument("file", type=Path)
    sub.add_parser("job-status").add_argument("job_id")

    vid_p = sub.add_parser("video-pack", help="Build 9:16 Pet Knowledge short-video pack")
    vid_p.add_argument("--platform", choices=VIDEO_PLATFORMS, default="douyin_pet")
    vid_p.add_argument("--no-sync", action="store_true")
    vid_p.add_argument("--topic", required=True)
    vid_p.add_argument("--pet-ip", default="tuanzi_orange_cat")
    vid_p.add_argument("--no-tts", action="store_true")
    vid_p.add_argument("--no-render", action="store_true")
    vid_p.add_argument("--fetch-stock", action="store_true")
    vid_p.add_argument("--no-jianying", action="store_true")
    vid_p.add_argument("--no-qc", action="store_true")

    pod_p = sub.add_parser("podcast", help="Build dual-host Chinese Audio Overview MP3 + script for a bundle")
    pod_p.add_argument("--bundle-dir", required=True)
    pod_p.add_argument("--no-tts", action="store_true")
    pod_p.add_argument("--no-llm", action="store_true")

    gar_p = sub.add_parser("garden", help="Export Quartz/Astro Digital Garden GEO page + kit for a bundle")
    gar_p.add_argument("--bundle-dir", required=True)
    gar_p.add_argument("--no-english", action="store_true")
    gar_p.add_argument("--sync-onedrive", action="store_true")

    sub.add_parser("serve", help="Run authenticated localhost HTTP/MCP service")
    sub.add_parser("mcp-stdio", help="Run stdio JSON-RPC 2.0 MCP server")
    return parser


def dispatch_studio_cli(args: argparse.Namespace) -> dict[str, Any] | int:
    cmd = getattr(args, "studio_command", "")
    if cmd == "serve":
        return serve_http_main()
    if cmd == "demo":
        return run_demo(args.output, render_video=not args.no_video, kmm_dir=getattr(args, "kmm_dir", None))

    cfg = load_studio_config(workspace_dir=getattr(args, "workspace", None), kmm_notes_dir=getattr(args, "kmm_dir", None))
    if cmd == "mcp-stdio":
        return run_stdio_server(cfg)
    if cmd == "scan":
        notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=20, query=args.query)
        trends = fetch_public_trends(
            sources=("offline",) if args.offline else ("chinese_tech", "github_issues", "github", "hackernews"),
            rss_urls=tuple(args.rss or ()) or cfg.wechat_rss_urls,
            dailyhot_base_url=cfg.dailyhot_base_url,
        )
        weights = StudioLedger(cfg.db_path).compute_pillar_weights()
        brief = generate_topic_brief(cfg, kmm_notes=notes, trends=trends["items"], pillar_focus=args.pillar, pillar_weights=weights, top_n=args.top_n)
        brief["trend_sources"] = trends["source_status"]
        brief["pillar_weights"] = weights
        return brief
    if cmd == "generate":
        ledger = StudioLedger(cfg.db_path, persistent=True)
        try:
            bundle = compose_master_and_adaptations(
                cfg, topic=args.topic, pillar=args.pillar, summary=args.summary, evidence_urls=args.url,
                kmm_note_ref=args.kmm_note_ref, include_admin_template=(True if args.admin_template else None),
                use_llm=args.use_llm, ledger=ledger, topic_version=args.topic_version,
            )
            if bundle.get("gate_passed") is not True:
                return bundle
            with ThreadPoolExecutor(max_workers=3) as ex:
                f_xhs = ex.submit(push_platform_draft, "xiaohongshu", bundle, cfg, dry_run=bool(args.no_xhs_sync), sync_xhs=not args.no_xhs_sync, xhs_theme=args.xhs_theme, ledger=ledger)
                f_gar = ex.submit(export_garden_article, cfg, bundle) if args.export_garden else None
                f_pod = ex.submit(build_podcast_overview, cfg, bundle, use_edge_tts=True, use_llm=args.use_llm) if args.build_podcast else None
                bundle["xiaohongshu_delivery"] = f_xhs.result()
                if f_gar is not None:
                    bundle["garden_export"] = f_gar.result()
                if f_pod is not None:
                    bundle["podcast_overview"] = f_pod.result()
            return bundle
        finally:
            ledger.close()
    if cmd == "push-draft":
        return push_platform_draft(args.platform, args.bundle_dir, cfg, dry_run=args.dry_run, xhs_theme=args.xhs_theme)
    if cmd == "check-gates":
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        return run_all_gates(text, platform=args.platform, pillar=args.pillar, blocklist_file=cfg.pii_blocklist_file, auto_redact_pii=args.redact).to_dict()
    if cmd == "health":
        return build_health_digest(cfg)
    if cmd == "wechat-health":
        return check_wechat_token_health(cfg)
    if cmd in {"run", "review-week", "job-status", "strategy", "import-metrics", "sync-metrics"}:
        store = StudioLedger(cfg.db_path)
        if cmd == "job-status":
            return jobs.job_status(store, args.job_id)
        if cmd == "strategy":
            if args.save:
                return strategy.save_strategy(cfg, store, json.loads(args.save.read_text(encoding="utf-8")))
            if args.history:
                return {"items": strategy.strategy_history(cfg, store)}
            return strategy.current_strategy(cfg, store)
        if cmd == "import-metrics":
            return metrics.import_metrics(store, json.loads(args.file.read_text(encoding="utf-8")))
        if cmd == "sync-metrics":
            return metrics.sync_metrics(cfg, store)
        if cmd == "run":
            scope = {"开始今日自媒体": "today", "开始全平台自媒体": "all"}.get(args.scope, args.scope)
            job = jobs.enqueue(cfg, store, scope, {"topic": args.topic, "use_llm": not args.no_llm,
                                                   "topic_version": args.topic_version, "evidence_urls": args.evidence_url})
        else:
            job = jobs.enqueue(cfg, store, "review", {"automatic": args.automatic, "use_llm": not args.no_llm})
        jobs.drain()
        return jobs.job_status(store, job["job_id"])
    if cmd == "video-pack":
        return video_delivery(cfg, StudioLedger(cfg.db_path), platform=args.platform, sync_onedrive=not args.no_sync, topic=args.topic, pet_profile_id=args.pet_ip, render_video=not args.no_render, use_edge_tts=not args.no_tts, fetch_stock=bool(args.fetch_stock), export_jianying=not args.no_jianying, run_qc=not args.no_qc)
    if cmd == "podcast":
        return build_podcast_overview(cfg, args.bundle_dir, use_edge_tts=not args.no_tts, use_llm=(False if args.no_llm else None))
    if cmd == "garden":
        return export_garden_article(cfg, args.bundle_dir, include_english=not args.no_english, sync_onedrive=args.sync_onedrive)
    raise ValueError(f"unsupported studio command: {cmd}")


def main(argv: list[str] | None = None) -> int:
    res = dispatch_studio_cli(build_studio_parser().parse_args(argv))
    if isinstance(res, int):
        return res
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 1 if res.get("status") in ("failed", "interrupted") else 0


if __name__ == "__main__":
    raise SystemExit(main())
