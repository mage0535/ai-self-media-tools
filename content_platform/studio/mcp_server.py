"""Pure-stdlib JSON-RPC 2.0 MCP server exposing Studio workflows."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import __version__, jobs, metrics, strategy
from .composer import compose_master_and_adaptations
from .config import PolicyViolationError, StudioConfig, load_studio_config
from .garden import export_garden_article
from .gates import run_all_gates
from .ledger import StudioLedger, build_health_digest
from .operations import delivery_queue, mark_published, video_delivery
from .podcast import build_podcast_overview
from .publishers import check_wechat_token_health, push_platform_draft
from .sources import fetch_public_trends, generate_topic_brief, scan_kmm_notes
from .video import VIDEO_PLATFORMS

SERVER_INFO = {"name": "ai-self-media-studio", "version": __version__}
PROTOCOL_VERSION = "2024-11-05"


def _spec(name, description, properties, required=()):
    return {"name": "studio_" + name, "description": description, "inputSchema": {
        "type": "object", "properties": properties, "required": list(required), "additionalProperties": False}}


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
                    "platforms": {"type": "array", "minItems": 1, "uniqueItems": True,
                                  "items": {"enum": ["juejin", "zhihu", "wechat", "xiaohongshu"]}},
                    "evidence_urls": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8},
                    "topic_version": {"type": "string", "description": "Current production-approved topic revision."},
                    "kmm_note_ref": {"type": "string", "default": ""},
                    "include_admin_template": {"type": "boolean"},
                    "render_xhs_pack": {"type": "boolean", "default": True},
                    "sync_xhs": {"type": "boolean", "default": True},
                    "xhs_theme": {"type": "string", "default": ""},
                    "use_llm": {"type": "boolean"},
                    "export_garden": {"type": "boolean", "default": False},
                    "build_podcast": {"type": "boolean", "default": False},
                },
                "required": ["topic", "topic_version", "evidence_urls"],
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
            "inputSchema": {"type": "object", "properties": {"check_wechat_token": {"type": "boolean", "default": False}}},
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
                    "pillar": {"type": "string"},
                    "content_style": {"type": "string"},
                    "title_pattern": {"type": "string"},
                    "recorded_at": {"type": "string"},
                    "external_id": {"type": "string"},
                    "completion_rate": {"type": "number", "minimum": 0, "maximum": 100},
                    "views": {"type": "integer", "minimum": 0},
                    "likes": {"type": "integer", "minimum": 0},
                    "saves": {"type": "integer", "minimum": 0},
                    "comments": {"type": "integer", "minimum": 0},
                    "shares": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "default": 20},
                },
            },
        },
        {
            "name": "studio_build_video_pack",
            "description": "Build a manual video package. Knowledge demos use Remotion without Wan; approved narrative shots require Wan. Visual review, safety checks and editable tracks are required for delivery.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "platform": {"type": "string", "enum": list(VIDEO_PLATFORMS), "default": "douyin_pet"},
                    "sync_onedrive": {"type": "boolean", "default": True},
                    "pet_profile_id": {"type": "string", "default": "tuanzi_orange_cat"},
                    "render_video": {"type": "boolean", "default": True},
                    "use_llm": {"type": "boolean", "default": True,
                                "description": "Required for production. Disable only for a local script preview."},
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
                "properties": {"bundle_dir": {"type": "string"}, "use_edge_tts": {"type": "boolean", "default": True}, "use_llm": {"type": "boolean"}},
                "required": ["bundle_dir"],
            },
        },
        {
            "name": "studio_export_garden",
            "description": "Export a Quartz/Astro Digital Garden article with Schema.org TechArticle JSON-LD, Excalidraw diagram, downloadable checklist kit, and optional English summary.",
            "inputSchema": {
                "type": "object",
                "properties": {"bundle_dir": {"type": "string"}, "include_english": {"type": "boolean", "default": True}, "sync_onedrive": {"type": "boolean", "default": False}},
                "required": ["bundle_dir"],
            },
        },
        {
            "name": "studio_sync_metrics",
            "description": "Collect read-only performance data and snapshots, update daily observations and pillar weights.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        _spec("run_workflow", "Only after explicit production confirmation. For 开始全平台自媒体 (all) or "
              "开始今日自媒体 (today), first show studio_strategy(action=preview) and wait for confirmation. "
              "Submit once with that plan_digest, then poll the returned 32-hex workflow_id. "
              "Only article drafts and manual handoff. Never publish.", {
            "scope": {"type": "string", "enum": ["today", "all"]},
            "mode": {"type": "string", "enum": ["acceptance", "daily"],
                     "description": "all defaults to strict acceptance, today only supports daily"},
            "plan_digest": {"type": "string", "pattern": "^[0-9a-f]{64}$",
                            "description": "Bind an explicit confirmation to today's preview of this scope and mode."},
            "production_part": {"type": "string", "enum": ["articles", "videos"],
                                "description": "Private scheduler only. Day and night share one approved preview."},
            "plan_date": {"type": "string", "format": "date"},
            "schedule_policy": {"type": "string", "enum": ["split", "night"],
                                "description": "Authorized scheduler only. Start CPU now or at the confirmed time."},
            "schedule_gpu": {"type": "array", "items": {"enum": list(VIDEO_PLATFORMS)},
                             "uniqueItems": True, "maxItems": len(VIDEO_PLATFORMS)},
            "schedule_due": {"type": "integer", "description": "Private scheduler only. Confirmed Unix seconds."},
            "schedule_timezone": {"type": "string", "enum": ["America/Los_Angeles", "Asia/Shanghai"]},
            "schedule_id": {"type": "string", "pattern": "^night-[0-9a-f]{32}$"},
            "account_overrides": {"type": "object", "minProperties": 1, "maxProperties": 10,
                                  "additionalProperties": {"type": "string",
                                                           "pattern": "^topic-[1-9][0-9]{0,17}-v[1-9][0-9]{0,17}$"},
                                  "description": "Approved topic revisions by account. Requires plan_digest. No pets."},
            "resume_from": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
            "accounts": {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                         "description": "Explicit repair targets of an approved resume only"},
            "topic": {"type": "string", "maxLength": 200},
            "topic_version": {"type": "string", "maxLength": 80},
            "evidence_urls": {"type": "array", "items": {"type": "string", "maxLength": 1200}, "maxItems": 8},
            "client_request_id": {"type": "string", "minLength": 1, "maxLength": 160,
                                  "description": "Stable originating message id. Reuse it for recovery."},
            "use_llm": {"type": "boolean", "default": True}}, ["scope"]),
        _spec("job_status", "Read only. Supply one selector: workflow_id (32 hex), legacy job_id, "
              "client_request_id, active=true or recent=true. A 12-hex content_id or external_id is not a workflow. "
              "Report only the returned status, progress events and results. Never resubmit on lookup errors.", {
            "workflow_id": {"type": "string"}, "job_id": {"type": "string"},
            "client_request_id": {"type": "string"}, "active": {"type": "boolean"}, "recent": {"type": "boolean"}}),
        _spec("strategy", "Read today's local preview before confirmation, read the active plan, list history, "
              "request read-only topic recommendations "
              "(recommend, offline_only=true disables network access), or save a validated override.",
              {"action": {"type": "string", "enum": ["current", "history", "recommend", "preview", "save"]},
               "scope": {"type": "string", "enum": ["today", "all"]},
               "mode": {"type": "string", "enum": ["daily", "acceptance"]},
               "offline_only": {"type": "boolean", "description": "For recommend only. Defaults to false."},
               "strategy": {"type": "object"}}),
        _spec("review_week", "Review accumulated metrics and activate a new strategy asynchronously.",
              {"use_llm": {"type": "boolean"}}),
        _spec("import_metrics", "Batch import cumulative measurements, including manual channels.",
              {"records": {"type": "array", "items": {"type": "object"}, "maxItems": 5000}}, ["records"]),
        _spec("deliveries", "List by content_id (12 hex; legacy job_id), or record local confirmation only. Never publishes.",
              {"action": {"type": "string", "enum": ["list", "mark_published"]}, "job_id": {"type": "string"},
               "content_id": {"type": "string"},
               "platform": {"type": "string"}, "metrics": {"type": "object"}}),
    ]


TOOLS: dict[str, dict[str, Any]] = {spec["name"]: spec for spec in _tool_definitions()}


def _require_str(args: dict[str, Any], key: str) -> str:
    val = str(args.get(key) or "").strip()
    if not val:
        raise ValueError(f"{key} is required")
    return val


def call_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    config: StudioConfig | None = None,
    ledger: StudioLedger | None = None,
) -> dict[str, Any]:
    """Dispatch one Studio MCP tool call cleanly."""
    cfg = config or load_studio_config()
    args = arguments if isinstance(arguments, dict) else {}
    if name == "studio_job_status":
        # Do not construct a ledger for a read: initialization writes database schema.
        if "content_id" in args or "external_id" in args:
            return jobs._missing("wrong_id_type")
        if not set(args) <= TOOLS[name]["inputSchema"]["properties"].keys():
            return jobs._missing("invalid_selector")
        return jobs.job_status(ledger or cfg, **args)
    if name == "studio_strategy" and args.get("action") == "preview":
        from .topic_selection import preview

        if set(args) - {"action", "scope", "mode"}:
            raise ValueError("invalid preview parameters")
        scope = args.get("scope")
        return preview(cfg, scope, args.get("mode", "acceptance" if scope == "all" else "daily"))
    if name == "studio_strategy" and {"scope", "mode"} & args.keys():
        raise ValueError("scope and mode require preview")
    if name == "studio_strategy" and args.get("action") == "recommend":
        from . import recommendations

        offline = args.get("offline_only", False)
        if type(offline) is not bool or set(args) - {"action", "offline_only"}:
            raise ValueError("invalid recommendation parameters")
        return recommendations.strategy_report(cfg, offline_only=offline)
    if name == "studio_strategy" and "offline_only" in args:
        raise ValueError("offline_only requires recommend")
    store = ledger or StudioLedger(cfg.db_path)

    if name == "studio_scan_topics":
        notes = scan_kmm_notes(cfg.kmm_notes_dir, limit=20, query=str(args.get("query") or ""))
        sources = ("offline",) if args.get("offline_only") else ("chinese_tech", "github_issues", "github", "hackernews")
        trend_res = fetch_public_trends(
            sources=sources,
            rss_urls=tuple(args.get("rss_urls") or ()) or cfg.wechat_rss_urls,
            dailyhot_base_url=cfg.dailyhot_base_url,
        )
        weights = store.compute_pillar_weights()
        brief = generate_topic_brief(
            cfg, kmm_notes=notes, trends=trend_res["items"],
            pillar_focus=str(args.get("pillar") or ""), pillar_weights=weights, top_n=int(args.get("top_n") or 4),
        )
        brief["trend_sources"] = trend_res["source_status"]
        brief["pillar_weights"] = weights
        return brief

    if name == "studio_generate_bundle":
        raw_use_llm = args.get("use_llm")
        use_llm = None if raw_use_llm is None else bool(raw_use_llm)
        bundle = compose_master_and_adaptations(
            cfg,
            topic=_require_str(args, "topic"),
            pillar=str(args.get("pillar") or "opensource_automation"),
            summary=str(args.get("summary") or ""),
            platforms=args.get("platforms"),
            evidence_urls=list(args.get("evidence_urls") or ()),
            topic_version=args.get("topic_version", ""),
            kmm_note_ref=str(args.get("kmm_note_ref") or ""),
            include_admin_template=args.get("include_admin_template"),
            use_llm=use_llm,
            ledger=store,
        )
        if bundle.get("gate_passed") is not True:
            return bundle
        with ThreadPoolExecutor(max_workers=3) as ex:
            futures: dict[str, Any] = {}
            if args.get("render_xhs_pack", True) and "xiaohongshu" in bundle.get("platforms", ["xiaohongshu"]):
                futures["xiaohongshu_delivery"] = ex.submit(
                    push_platform_draft, "xiaohongshu", bundle, cfg,
                    dry_run=not bool(args.get("sync_xhs", True)), sync_xhs=bool(args.get("sync_xhs", True)),
                    xhs_theme=str(args.get("xhs_theme") or ""), ledger=store,
                )
            if args.get("export_garden"):
                futures["garden_export"] = ex.submit(export_garden_article, cfg, bundle)
            if args.get("build_podcast"):
                futures["podcast_overview"] = ex.submit(build_podcast_overview, cfg, bundle, use_edge_tts=True, use_llm=use_llm)
            for key, fut in futures.items():
                bundle[key] = fut.result()
        if bundle.get("job_id"):
            bundle["content_id"] = bundle["job_id"]
        return bundle

    if name == "studio_push_draft":
        if args.get("auto_publish"):
            raise PolicyViolationError("Studio strictly operates in draft-only / manual-handoff mode")
        return push_platform_draft(
            str(args.get("platform") or ""), Path(str(args.get("bundle_dir") or "")), cfg,
            dry_run=bool(args.get("dry_run", False)), auto_publish=False,
            sync_xhs=bool(args.get("sync_xhs", True)), xhs_theme=str(args.get("xhs_theme") or ""), ledger=store,
        )

    if name == "studio_check_gates":
        return run_all_gates(
            str(args.get("text") or ""), platform=str(args.get("platform") or "juejin"),
            pillar=str(args.get("pillar") or "opensource_automation"), blocklist_file=cfg.pii_blocklist_file,
            auto_redact_pii=bool(args.get("auto_redact_pii", True)), auto_fix_disclosures=True,
        ).to_dict()

    if name == "studio_health_digest":
        digest = build_health_digest(cfg, ledger=store)
        if args.get("check_wechat_token"):
            digest["wechat_token"] = check_wechat_token_health(cfg)
        return digest

    if name == "studio_record_metrics":
        if str(args.get("action") or "record").casefold() == "list":
            return {"ok": True, "items": store.list_metrics(platform=str(args.get("platform") or ""), limit=int(args.get("limit") or 20))}
        fields = {k: args[k] for k in TOOLS[name]["inputSchema"]["properties"] if k in args and k not in {"action", "limit"}}
        return {"ok": True, "recorded": store.record_metrics(**fields)}

    if name == "studio_build_video_pack":
        result = video_delivery(
            cfg, store, platform=str(args.get("platform") or "douyin_pet"),
            sync_onedrive=bool(args.get("sync_onedrive", True)),
            topic=_require_str(args, "topic"), pet_profile_id=str(args.get("pet_profile_id") or "tuanzi_orange_cat"),
            render_video=bool(args.get("render_video", True)), use_edge_tts=bool(args.get("use_edge_tts", True)),
            fetch_stock=bool(args.get("fetch_stock", False)), export_jianying=bool(args.get("export_jianying", True)),
            run_qc=bool(args.get("run_qc", True)), use_llm=args.get("use_llm", True),
        )
        if result.get("job_id"):
            result["content_id"] = result["job_id"]
        return result

    if name == "studio_build_podcast":
        raw_use_llm = args.get("use_llm")
        return build_podcast_overview(cfg, Path(_require_str(args, "bundle_dir")), use_edge_tts=bool(args.get("use_edge_tts", True)), use_llm=None if raw_use_llm is None else bool(raw_use_llm))

    if name == "studio_export_garden":
        return export_garden_article(cfg, Path(_require_str(args, "bundle_dir")), include_english=bool(args.get("include_english", True)), sync_onedrive=bool(args.get("sync_onedrive", False)))

    if name == "studio_sync_metrics":
        return metrics.sync_metrics(cfg, store)
    if name == "studio_import_metrics":
        return metrics.import_metrics(store, args["records"])
    if name == "studio_strategy":
        action = args.get("action", "current")
        if action == "history":
            return {"items": strategy.strategy_history(cfg, store)}
        if action == "save":
            return strategy.save_strategy(cfg, store, args["strategy"])
        if action == "current":
            return strategy.current_strategy(cfg, store)
        raise ValueError("unknown strategy action")
    if name == "studio_run_workflow":
        scope = args.get("scope")
        if scope not in ("today", "all") or set(args) - TOOLS[name]["inputSchema"]["properties"].keys():
            raise ValueError("invalid workflow parameters")
        return jobs.enqueue(cfg, store, scope, {k: v for k, v in args.items() if k != "scope"})
    if name == "studio_review_week":
        return jobs.enqueue(cfg, store, "review", {"use_llm": args.get("use_llm", True)})
    if name == "studio_deliveries":
        if "job_id" in args and "content_id" in args and args["job_id"] != args["content_id"]:
            raise ValueError("conflicting content ids")
        content_id = args.get("content_id", args.get("job_id"))
        if args.get("action", "list") == "list":
            platform = args.get("platform")
            identity = (content_id, platform) if content_id and platform else None
            rows = delivery_queue(cfg, store, identity=identity)["items"]
            return {"items": [item for item in rows if (not content_id or item["job_id"] == content_id)
                             and (not platform or item["platform"] == platform)]}
        if args.get("action") == "mark_published":
            if not isinstance(content_id, str) or not content_id.strip():
                raise ValueError("content_id required")
            return mark_published(cfg, store, content_id, _require_str(args, "platform"), args.get("metrics"))
        raise ValueError("unknown delivery action")

    raise KeyError(f"unknown tool: {name}")


def process_rpc_request(
    payload: dict[str, Any],
    *,
    config: StudioConfig | None = None,
    tool_caller: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ledger: StudioLedger | None = None,
) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method, rpc_id = str(payload.get("method") or ""), payload.get("id")
    if method.startswith("notifications/") and rpc_id is None:
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": _tool_definitions()}}
    if method == "tools/call":
        params = payload.get("params") or {}
        name, arguments = str(params.get("name") or ""), params.get("arguments") or {}
        try:
            res = tool_caller(name, arguments) if tool_caller else call_tool(name, arguments, config=config, ledger=ledger)
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}], "structuredContent": res, "isError": False}}
        except KeyError:
            return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": "unknown tool or record"}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": type(exc).__name__}, ensure_ascii=False)}], "isError": True}}
    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"method not found: {method}"}}


def run_stdio_server(config: StudioConfig | None = None) -> int:
    cfg = config or load_studio_config()
    ledger = StudioLedger(cfg.db_path, persistent=True)
    try:
        for line in sys.stdin:
            if not (raw := line.strip()):
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if (resp := process_rpc_request(payload, config=cfg, ledger=ledger)) is not None:
                print(json.dumps(resp, ensure_ascii=False), flush=True)
    finally:
        jobs.drain()
        ledger.close()
    return 0
