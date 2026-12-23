"""Pure-stdlib JSON-RPC 2.0 MCP server exposing Studio v2 workflows."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .composer import compose_master_and_adaptations
from .config import PolicyViolationError, StudioConfig, load_studio_config
from .garden import export_garden_article
from .gates import run_all_gates
from .ledger import StudioLedger, build_health_digest, sync_external_metrics
from .podcast import build_podcast_overview
from .publishers import check_wechat_token_health, push_platform_draft
from .sources import fetch_public_trends, generate_topic_brief, scan_kmm_notes
from .video import build_video_pack

SERVER_INFO = {"name": "ai-self-media-studio", "version": "2.3.1"}
PROTOCOL_VERSION = "2024-11-05"


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "studio_scan_topics",
            "description": "Read-only scan of KMM study notes plus resilient public trends to generate 3-5 HITL candidate topics.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional topic filter keyword."},
                    "pillar": {"type": "string", "description": "Optional pillar focus (manufacturing_ai, enterprise_admin_ai, opensource_automation, douyin_pet)."},
                    "top_n": {"type": "integer", "default": 4},
                    "offline_only": {"type": "boolean", "default": False},
                    "rss_urls": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        {
            "name": "studio_generate_bundle",
            "description": "Compose 1 evidence master draft and 4 platform-native adaptations (Juejin, Zhihu, WeChat HTML, Xiaohongshu 3:4 PNG pack) with enterprise PII, Anti-Slop, and GB 45438-2025 gates.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "pillar": {"type": "string", "default": "opensource_automation"},
                    "summary": {"type": "string", "default": ""},
                    "evidence_urls": {"type": "array", "items": {"type": "string"}},
                    "kmm_note_ref": {"type": "string", "default": ""},
                    "include_admin_template": {"type": "boolean"},
                    "render_xhs_pack": {"type": "boolean", "default": True},
                    "sync_xhs": {"type": "boolean", "default": True},
                    "xhs_theme": {"type": "string", "default": ""},
                    "use_llm": {"type": "boolean"},
                    "export_garden": {"type": "boolean", "default": False},
                    "build_podcast": {"type": "boolean", "default": False},
                },
                "required": ["topic"],
            },
        },
        {
            "name": "studio_push_draft",
            "description": "Push content to Juejin/Zhihu/WeChat draft box or build/sync strict manual-handoff Xiaohongshu mobile pack. Never auto-publishes.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "platform": {"type": "string", "enum": ["juejin", "zhihu", "wechat", "xiaohongshu"]},
                    "bundle_dir": {"type": "string"},
                    "dry_run": {"type": "boolean", "default": False},
                    "sync_xhs": {"type": "boolean", "default": True},
                    "xhs_theme": {"type": "string", "default": ""},
                },
                "required": ["platform", "bundle_dir"],
            },
        },
        {
            "name": "studio_check_gates",
            "description": "Run Enterprise PII redaction, Anti-Slop voice check, GB 45438-2025 AI compliance, and optional Pet Safety redline checks on text.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "platform": {"type": "string", "default": "juejin"},
                    "pillar": {"type": "string", "default": "opensource_automation"},
                    "auto_redact_pii": {"type": "boolean", "default": True},
                },
                "required": ["text"],
            },
        },
        {
            "name": "studio_health_digest",
            "description": "Return the 4-metric Studio health digest: 24h drafts created, Xiaohongshu manual packs ready, active blockers, and <7d cookie warnings.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "check_wechat_token": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "studio_record_metrics",
            "description": "Record or query post-publish performance metrics (views, likes, saves, comments, shares) in the local SQLite ledger.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["record", "list"], "default": "record"},
                    "platform": {"type": "string", "default": ""},
                    "title": {"type": "string", "default": ""},
                    "job_id": {"type": "string", "default": ""},
                    "views": {"type": "integer", "default": 0},
                    "likes": {"type": "integer", "default": 0},
                    "saves": {"type": "integer", "default": 0},
                    "comments": {"type": "integer", "default": 0},
                    "shares": {"type": "integer", "default": 0},
                    "limit": {"type": "integer", "default": 20},
                },
            },
        },
        {
            "name": "studio_build_video_pack",
            "description": "Build a 9:16 Pet Knowledge / Explainer short-video pack with fixed virtual IP anchor, Ken Burns motion, optional stock B-roll, JianYing draft export, local TTS, FFmpeg metadata preservation, Pet Safety gate, and CV QC.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "pet_profile_id": {"type": "string", "default": "tuanzi_orange_cat"},
                    "render_video": {"type": "boolean", "default": True},
                    "use_edge_tts": {"type": "boolean", "default": True},
                    "fetch_stock": {"type": "boolean", "default": False},
                    "export_jianying": {"type": "boolean", "default": True},
                    "run_qc": {"type": "boolean", "default": True},
                },
                "required": ["topic"],
            },
        },
        {
            "name": "studio_build_podcast",
            "description": "Generate a dual-host Chinese Audio Overview / mini-podcast MP3 and dialogue script from a bundle directory.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "bundle_dir": {"type": "string"},
                    "use_edge_tts": {"type": "boolean", "default": True},
                    "use_llm": {"type": "boolean"},
                },
                "required": ["bundle_dir"],
            },
        },
        {
            "name": "studio_export_garden",
            "description": "Export a Quartz/Astro Digital Garden article with Schema.org TechArticle JSON-LD, Excalidraw diagram, downloadable checklist kit, and optional English summary.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "bundle_dir": {"type": "string"},
                    "include_english": {"type": "boolean", "default": True},
                    "sync_onedrive": {"type": "boolean", "default": False},
                },
                "required": ["bundle_dir"],
            },
        },
        {
            "name": "studio_sync_metrics",
            "description": "Idempotently sync performance snapshots into the local SQLite ledger and compute pillar weights.",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]


TOOLS: dict[str, dict[str, Any]] = {spec["name"]: spec for spec in _tool_definitions()}


def call_tool(name: str, arguments: dict[str, Any], *, config: StudioConfig | None = None) -> dict[str, Any]:
    """Dispatch one Studio MCP tool call cleanly."""
    cfg = config or load_studio_config()
    args = arguments if isinstance(arguments, dict) else {}

    if name == "studio_scan_topics":
        store = StudioLedger(cfg.db_path)
        notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=20, query=str(args.get("query") or ""))
        sources = ("offline",) if args.get("offline_only") else ("chinese_tech", "github_issues", "github", "hackernews")
        rss_urls = tuple(args.get("rss_urls") or ()) or cfg.wechat_rss_urls
        trend_res = fetch_public_trends(
            sources=sources,
            rss_urls=rss_urls,
            dailyhot_base_url=cfg.dailyhot_base_url,
        )
        weights = store.compute_pillar_weights()
        brief = generate_topic_brief(
            cfg,
            kmm_notes=notes,
            trends=trend_res["items"],
            pillar_focus=str(args.get("pillar") or ""),
            pillar_weights=weights,
            top_n=int(args.get("top_n") or 4),
        )
        brief["trend_sources"] = trend_res["source_status"]
        brief["pillar_weights"] = weights
        return brief

    if name == "studio_generate_bundle":
        topic = str(args.get("topic") or "").strip()
        if not topic:
            raise ValueError("topic is required")
        raw_use_llm = args.get("use_llm")
        bundle = compose_master_and_adaptations(
            cfg,
            topic=topic,
            pillar=str(args.get("pillar") or "opensource_automation"),
            summary=str(args.get("summary") or ""),
            evidence_urls=list(args.get("evidence_urls") or ()),
            kmm_note_ref=str(args.get("kmm_note_ref") or ""),
            include_admin_template=args.get("include_admin_template"),
            use_llm=None if raw_use_llm is None else bool(raw_use_llm),
        )
        if args.get("render_xhs_pack", True):
            bundle["xiaohongshu_delivery"] = push_platform_draft(
                "xiaohongshu",
                bundle,
                cfg,
                dry_run=not bool(args.get("sync_xhs", True)),
                sync_xhs=bool(args.get("sync_xhs", True)),
                xhs_theme=str(args.get("xhs_theme") or ""),
            )
        if args.get("export_garden"):
            bundle["garden_export"] = export_garden_article(cfg, bundle)
        if args.get("build_podcast"):
            bundle["podcast_overview"] = build_podcast_overview(cfg, bundle, use_edge_tts=True, use_llm=None if raw_use_llm is None else bool(raw_use_llm))
        return bundle

    if name == "studio_push_draft":
        if args.get("auto_publish"):
            raise PolicyViolationError("Studio strictly operates in draft-only / manual-handoff mode")
        return push_platform_draft(
            str(args.get("platform") or ""),
            Path(str(args.get("bundle_dir") or "")),
            cfg,
            dry_run=bool(args.get("dry_run", False)),
            auto_publish=False,
            sync_xhs=bool(args.get("sync_xhs", True)),
            xhs_theme=str(args.get("xhs_theme") or ""),
        )

    if name == "studio_check_gates":
        report = run_all_gates(
            str(args.get("text") or ""),
            platform=str(args.get("platform") or "juejin"),
            pillar=str(args.get("pillar") or "opensource_automation"),
            blocklist_file=cfg.pii_blocklist_file,
            auto_redact_pii=bool(args.get("auto_redact_pii", True)),
            auto_fix_disclosures=True,
        )
        return report.to_dict()

    if name == "studio_health_digest":
        digest = build_health_digest(cfg)
        if args.get("check_wechat_token"):
            digest["wechat_token"] = check_wechat_token_health(cfg)
        return digest

    if name == "studio_record_metrics":
        ledger = StudioLedger(cfg.db_path)
        action = str(args.get("action") or "record").casefold()
        if action == "list":
            return {
                "ok": True,
                "items": ledger.list_metrics(platform=str(args.get("platform") or ""), limit=int(args.get("limit") or 20)),
            }
        return {
            "ok": True,
            "recorded": ledger.record_metrics(
                platform=str(args.get("platform") or "unknown"),
                title=str(args.get("title") or ""),
                job_id=str(args.get("job_id") or ""),
                views=int(args.get("views") or 0),
                likes=int(args.get("likes") or 0),
                saves=int(args.get("saves") or 0),
                comments=int(args.get("comments") or 0),
                shares=int(args.get("shares") or 0),
            ),
        }

    if name == "studio_build_video_pack":
        topic = str(args.get("topic") or "").strip()
        if not topic:
            raise ValueError("topic is required")
        return build_video_pack(
            cfg,
            topic=topic,
            pet_profile_id=str(args.get("pet_profile_id") or "tuanzi_orange_cat"),
            render_video=bool(args.get("render_video", True)),
            use_edge_tts=bool(args.get("use_edge_tts", True)),
            fetch_stock=bool(args.get("fetch_stock", False)),
            export_jianying=bool(args.get("export_jianying", True)),
            run_qc=bool(args.get("run_qc", True)),
        )

    if name == "studio_build_podcast":
        bundle_dir = str(args.get("bundle_dir") or "").strip()
        if not bundle_dir:
            raise ValueError("bundle_dir is required")
        raw_use_llm = args.get("use_llm")
        return build_podcast_overview(
            cfg,
            Path(bundle_dir),
            use_edge_tts=bool(args.get("use_edge_tts", True)),
            use_llm=None if raw_use_llm is None else bool(raw_use_llm),
        )

    if name == "studio_export_garden":
        bundle_dir = str(args.get("bundle_dir") or "").strip()
        if not bundle_dir:
            raise ValueError("bundle_dir is required")
        return export_garden_article(
            cfg,
            Path(bundle_dir),
            include_english=bool(args.get("include_english", True)),
            sync_onedrive=bool(args.get("sync_onedrive", False)),
        )

    if name == "studio_sync_metrics":
        return sync_external_metrics(cfg)

    raise KeyError(f"unknown tool: {name}")


def process_rpc_request(
    payload: dict[str, Any],
    *,
    config: StudioConfig | None = None,
    tool_caller: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method = str(payload.get("method") or "")
    rpc_id = payload.get("id")
    if method.startswith("notifications/") and rpc_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": _tool_definitions()}}
    if method == "tools/call":
        params = payload.get("params") or {}
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            caller = tool_caller or (lambda t, a: call_tool(t, a, config=config))
            res = caller(name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                    "structuredContent": res,
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": str(exc)}}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"method not found: {method}"}}


def run_stdio_server(config: StudioConfig | None = None) -> int:
    cfg = config or load_studio_config()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        resp = process_rpc_request(payload, config=cfg)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)
    return 0
