"""Unified CLI entrypoint for Studio v2 (`content-platform studio ...` or `python -m content_platform.studio.cli`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .composer import compose_master_and_adaptations
from .config import StudioConfig, load_studio_config
from .gates import run_all_gates
from .http_service import main as serve_http_main
from .ledger import StudioLedger, build_health_digest
from .mcp_server import run_stdio_server
from .publishers import push_platform_draft
from .sources import fetch_public_trends, generate_topic_brief, scan_kmm_notes
from .video import build_video_pack


def run_demo(output_dir: Path | str, *, render_video: bool = True) -> dict[str, Any]:
    """Zero-cookie, zero-API-key end-to-end demo producing full 4-platform + XHS PNG + video QC bundle."""
    out = Path(output_dir).expanduser().resolve()
    sample_kmm = out / "_sample_readonly_kmm"
    sample_kmm.mkdir(parents=True, exist_ok=True)
    sample_note = sample_kmm / "专业技术" / "MCP代理架构笔记" / "MCP代理架构笔记.md"
    sample_note.parent.mkdir(parents=True, exist_ok=True)
    if not sample_note.exists():
        sample_note.write_text(
            "# MCP Stdio-HTTP 代理架构笔记\n\n"
            "- 核心出处：https://modelcontextprotocol.io/docs/concepts/architecture\n"
            "- 要点：用 localhost HTTP 守护进程托管重逻辑，再用 50 行纯标准库 Stdio 代理接入多宿主客户端。\n",
            encoding="utf-8",
        )

    ws = out / "workspace"
    cfg = load_studio_config(workspace_dir=ws, kmm_notes_dir=sample_kmm)
    ledger = StudioLedger(cfg.db_path)

    notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=10)
    trends = fetch_public_trends(sources=("offline",))
    brief = generate_topic_brief(cfg, kmm_notes=notes, trends=trends["items"], pillar_focus="enterprise_admin_ai", top_n=3)

    chosen = brief["candidates"][0]
    bundle = compose_master_and_adaptations(
        cfg,
        topic=chosen["topic"],
        pillar="enterprise_admin_ai",
        summary=chosen["summary"],
        evidence_urls=chosen["evidence_urls"],
        kmm_note_ref=chosen["kmm_rel_path"],
        include_admin_template=True,
        use_llm=False,
        ledger=ledger,
    )

    deliveries = {}
    for plat in ("juejin", "zhihu", "wechat", "xiaohongshu"):
        deliveries[plat] = push_platform_draft(plat, bundle, cfg, dry_run=True, sync_xhs=False, ledger=ledger)

    video = build_video_pack(
        cfg,
        topic="猫咪不能碰的 3 种日常食物与观察红线",
        pet_profile_id="tuanzi_orange_cat",
        render_video=render_video,
        use_edge_tts=False,
        run_qc=False,
    )
    health = build_health_digest(cfg, ledger=ledger, cookie_warnings_override=[])

    return {
        "ok": True,
        "mode": "offline_mock_demo",
        "workspace": str(ws),
        "brief_path": brief["brief_path"],
        "bundle_dir": bundle["bundle_dir"],
        "gate_passed": bundle["gate_passed"],
        "gate_score": bundle["gate_score"],
        "deliveries": deliveries,
        "video": video,
        "health_digest": health,
    }


def build_studio_parser(subparsers: Any = None) -> argparse.ArgumentParser:
    if subparsers is None:
        parser = argparse.ArgumentParser(prog="content-platform studio", description="Studio v2 AI self-media workflow")
    else:
        parser = subparsers.add_parser("studio", help="Studio v2 decoupled workflow, MCP service, and visual packs")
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

    gen_p = sub.add_parser("generate", help="Generate 1 master draft + 4 platform adaptations + XHS PNG cards")
    gen_p.add_argument("--topic", required=True)
    gen_p.add_argument("--pillar", default="opensource_automation")
    gen_p.add_argument("--summary", default="")
    gen_p.add_argument("--url", action="append", default=[])
    gen_p.add_argument("--admin-template", action="store_true")
    gen_p.add_argument("--no-xhs-sync", action="store_true")
    gen_p.add_argument("--use-llm", action="store_true")

    push_p = sub.add_parser("push-draft", help="Push one bundle to Juejin/Zhihu/WeChat draft box or XHS manual pack")
    push_p.add_argument("--platform", required=True, choices=["juejin", "zhihu", "wechat", "xiaohongshu"])
    push_p.add_argument("--bundle-dir", required=True)
    push_p.add_argument("--dry-run", action="store_true")

    gate_p = sub.add_parser("check-gates", help="Check text against PII, Anti-Slop, GB 45438-2025, and Pet Safety gates")
    gate_p.add_argument("--file", required=True)
    gate_p.add_argument("--platform", default="juejin")
    gate_p.add_argument("--pillar", default="opensource_automation")
    gate_p.add_argument("--redact", action="store_true")

    sub.add_parser("health", help="Print 4-metric Studio health digest")

    vid_p = sub.add_parser("video-pack", help="Build 9:16 Pet Knowledge short-video pack")
    vid_p.add_argument("--topic", required=True)
    vid_p.add_argument("--pet-ip", default="tuanzi_orange_cat")
    vid_p.add_argument("--no-tts", action="store_true")
    vid_p.add_argument("--no-render", action="store_true")

    sub.add_parser("serve", help="Run authenticated localhost HTTP/MCP service")
    sub.add_parser("mcp-stdio", help="Run stdio JSON-RPC 2.0 MCP server")
    return parser


def dispatch_studio_cli(args: argparse.Namespace) -> dict[str, Any] | int:
    cmd = getattr(args, "studio_command", "")
    if cmd == "serve":
        return serve_http_main()
    if cmd == "mcp-stdio":
        cfg = load_studio_config(workspace_dir=getattr(args, "workspace", None), kmm_notes_dir=getattr(args, "kmm_dir", None))
        return run_stdio_server(cfg)
    if cmd == "demo":
        return run_demo(args.output, render_video=not args.no_video)

    cfg = load_studio_config(workspace_dir=getattr(args, "workspace", None), kmm_notes_dir=getattr(args, "kmm_dir", None))
    if cmd == "scan":
        notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=20, query=args.query)
        trends = fetch_public_trends(sources=("offline",) if args.offline else ("hackernews", "github"))
        brief = generate_topic_brief(cfg, kmm_notes=notes, trends=trends["items"], pillar_focus=args.pillar, top_n=args.top_n)
        brief["trend_sources"] = trends["source_status"]
        return brief
    if cmd == "generate":
        bundle = compose_master_and_adaptations(
            cfg,
            topic=args.topic,
            pillar=args.pillar,
            summary=args.summary,
            evidence_urls=args.url,
            include_admin_template=(True if args.admin_template else None),
            use_llm=args.use_llm,
        )
        bundle["xiaohongshu_delivery"] = push_platform_draft(
            "xiaohongshu",
            bundle,
            cfg,
            dry_run=bool(args.no_xhs_sync),
            sync_xhs=not args.no_xhs_sync,
        )
        return bundle
    if cmd == "push-draft":
        return push_platform_draft(args.platform, args.bundle_dir, cfg, dry_run=args.dry_run)
    if cmd == "check-gates":
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        return run_all_gates(
            text,
            platform=args.platform,
            pillar=args.pillar,
            blocklist_file=cfg.pii_blocklist_file,
            auto_redact_pii=args.redact,
        ).to_dict()
    if cmd == "health":
        return build_health_digest(cfg)
    if cmd == "video-pack":
        return build_video_pack(
            cfg,
            topic=args.topic,
            pet_profile_id=args.pet_ip,
            render_video=not args.no_render,
            use_edge_tts=not args.no_tts,
        )
    raise ValueError(f"unsupported studio command: {cmd}")


def main(argv: list[str] | None = None) -> int:
    parser = build_studio_parser()
    args = parser.parse_args(argv)
    res = dispatch_studio_cli(args)
    if isinstance(res, int):
        return res
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
