"""Orchestrate strategy-driven work. No live-publish operations are available."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path

from .composer import compose_master_and_adaptations
from .delivery import (
    CST,
    DRAFTS,
    XHS,
    LocalApproval,
    archive,
    draft_link,
    gate_summary,
    prepare,
    remember,
)
from .metrics import import_metrics
from .preparation import fallback_reason, with_failure_cards
from . import accounts as registry, checkpoints, control, gates, gpu_worker, production, progress, topic_selection
from .accounts import is_pet
from .runtime import assert_in_workspace, get_logger

_LOG = get_logger("studio.operations")
from .publishers import _valid_draft_id, push_platform_draft
from .strategy import DAYS, current_strategy
from .video import VIDEO_PLATFORMS, build_video_pack


def _external_id(platform, identifier):
    if platform in DRAFTS and _valid_draft_id(platform, identifier):
        return identifier
    return ""


def delivery_queue(config, ledger, *, limit=500, identity=None) -> dict:
    """Keep the bounded tool response. The panel needs the full history or one thumbnail."""
    args = (*identity, limit) if identity else (limit,)
    where = "WHERE a.job_id=? AND a.platform=?" if identity else ""
    with ledger._tx() as db:
        prepare(db)
        items = []
        for row in db.execute(f"""SELECT a.*,j.created_at AS job_created FROM studio_archives a
                LEFT JOIN studio_jobs j ON j.id=a.job_id {where} ORDER BY a.rowid DESC LIMIT ?""", args):
            item = dict(json.loads(row["detail"]), published=bool(row["published"]))
            item["created_at"] = item.get("created_at") or row["job_created"] or ""
            item.update(content_id=item["job_id"], external_id=_external_id(item["platform"], item.get("draft_id")))
            items.append(item)
        # Keep v3.0 receipts visible without asserting that the new remote tree exists.
        known = {(i["job_id"], i["platform"]) for i in items}
        rows = db.execute(f"""SELECT a.job_id,a.platform,a.status,a.external_id,j.topic,
                                   coalesce(nullif(a.created_at,''),j.created_at,'') AS created_at
                            FROM studio_deliveries a LEFT JOIN studio_jobs j ON a.job_id=j.id
                            {where + ' AND' if where else 'WHERE'} a.status IN ('draft_saved','manual_pack_ready','blocked')
                            ORDER BY a.rowid DESC LIMIT ?""", args)
        for row in rows:
            key = row["job_id"], row["platform"]
            if key[0] and key in known:
                continue
            known.add(key)
            items.append(dict(job_id=key[0], content_id=key[0], platform=key[1], title=row["topic"], status=row["status"],
                              external_id=_external_id(key[1], row["external_id"]),
                              draft_url=draft_link(key[1], row["external_id"]), archive_status="unverified",
                              archive_path="", cover_path="", paste_card="", jianying_ready=False,
                              created_at=row["created_at"], published=False, gates=[]))
    return {"items": items}


def delivery_history_reason(config, item) -> str:
    """Recheck local identity on every read, including after a directory is moved or reused."""
    status = item.get("archive_status")
    if status == "retired" or item.get("retired_at") or item.get("replacement_job_id"):
        return "已退役"
    if status == "unverified":
        return "旧版未核验"
    if (status not in {"verified", "local", "pending"} or not item.get("job_id")
            or item.get("status") not in {"draft_saved", "manual_pack_ready"}):
        return "交付未就绪"
    return archive_problem(config, item)


def archive_problem(config, item) -> str:
    if item.get("archive_path"):
        try:
            path = archive_folder(config, item) / "receipt.json"
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
                return "本地归档或回执已移出"
            receipt = json.loads(path.read_bytes())
            if any(receipt.get(k) != item[k] for k in ("job_id", "platform")):
                return "归档回执不匹配"
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
            return "归档回执不可用"
    return ""


def archive_folder(config, item) -> Path:
    # Remote paths can have an extra prefix. Only map the final platform/name pair.
    parts = Path(item["archive_path"]).parts
    if len(parts) < 2 or parts[-2] != item["platform"] or ".." in parts[-2:]:
        raise ValueError("invalid archive location")
    folder = config.workspace_dir.expanduser().resolve() / "deliveries" / parts[-2] / parts[-1]
    if assert_in_workspace(folder, config) != folder:
        raise ValueError("linked archive")
    return folder


def mark_published(config, ledger, job_id, platform, metrics=None) -> dict:
    """Only record a publisher's confirmation. Never invoke a network publisher."""
    with ledger._tx() as db:
        prepare(db)
        row = db.execute("SELECT detail FROM studio_archives WHERE job_id=? AND platform=?", (job_id, platform)).fetchone()
        if not row:
            raise KeyError("unknown delivery")
        detail = json.loads(row[0])
    if detail["archive_status"] != "verified" or delivery_history_reason(config, detail):
        raise ValueError("delivery not verified")
    if metrics:
        fields = {k: metrics[k] for k in ("views", "likes", "comments", "shares", "saves", "completion_rate") if k in metrics}
        result = import_metrics(ledger, [dict(fields, job_id=job_id, platform=platform, title=detail["title"])])
        if not result["ok"]:
            raise ValueError("invalid metrics")
    with ledger._tx() as db:
        db.execute("UPDATE studio_archives SET published=1 WHERE job_id=? AND platform=?", (job_id, platform))
    return {"ok": True, "published": True, "local_only": True}


def _footage_instead(config, platform, topic):
    """Where the GPU is off or not allowed, a pet film can still be made from real footage."""
    from . import budget, scene_media
    return ((config.gpu_mode != "auto" or budget.enabled(config))
            and scene_media.obtainable(config, platform, " ".join(topic.split())))


def video_delivery(config, ledger, *, topic, platform="douyin_pet", sync_onedrive=True, **kwargs) -> dict:
    from dataclasses import replace
    preview = kwargs.get("offline_only") or not all(kwargs.get(key, True) for key in (
        "render_video", "use_edge_tts", "export_jianying", "run_qc"))
    problem = ""
    if not preview:
        config = replace(config, require_wan_motion=True)
        kwargs["compute"] = kwargs.get("compute") or topic_selection.compute(config, platform, " ".join(topic.split()), kwargs.get("guidance", ""))
        needs_wan = kwargs["compute"] == "gpu" and not _footage_instead(config, platform, topic)
        if needs_wan and config.gpu_mode != "auto":
            problem = "wan_motion_required"
        elif sync_onedrive:
            problem = _preflight(config, {platform}, wan_accounts={platform} if needs_wan else set())
    if problem:
        pack = dict(platform=platform, ok=False, gate_passed=False, status="blocked", error=problem)
    else:
        pack = build_video_pack(config, topic=topic, platform=platform, **kwargs)
    return _deliver_video(config, ledger, pack, topic, platform, sync_onedrive,
                          _motion_mode=kwargs.get("_motion_mode", "acceptance"))


def _deliver_video(config, ledger, pack, topic, platform, sync_onedrive, *, _defer_send=False, _motion_mode="acceptance"):
    from .motion_review import required_shots
    from .visual_sync import demo_metrics, verified
    if (pack.get("ok")
            and not (demo_metrics(platform, pack) and pack["motion_mode"] == _motion_mode and verified(platform, pack))
            and (pack.get("render_backend") != "digital_24g_wan22"
                 or type(pack.get("i2v_shots_count")) is not int or pack["i2v_shots_count"] != required_shots(platform, _motion_mode)
                 or pack.get("motion_mode", "acceptance") != _motion_mode
                 or type(pack.get("vlm_motion_score")) not in (int, float)
                 or not 8.5 <= pack["vlm_motion_score"] <= 10)):
        pack.update(ok=False, gate_passed=False, gate_score=0, status="blocked", error="wan_motion_required",
                    render_backend=None, i2v_shots_count=0, vlm_motion_score=None)
    if pack.get("ok") and pack.get("platform") != platform:
        pack.update(ok=False, gate_passed=False, gate_score=0, status="blocked", error="video_account_mismatch")
    if pack.get("ok"):
        progress.emit("cinema_final", state="started", platform=platform)
        try:
            verdict = gates.final_video_check(config, pack)
            passed = verdict["passed"] is True
        except Exception:
            progress.emit("cinema_final", state="failed", platform=platform)
            raise
        progress.emit("cinema_final", state="passed" if passed else "rejected", platform=platform)
        if not passed:
            _LOG.warning("final video review failed platform=%s", platform)
            pack.update(ok=False, gate_passed=False, status="blocked", error="video_final_review", final=verdict)
    score = gate_summary(pack.get("gates", {}))
    jid = ledger.record_job(topic=topic if pack.get("gate_passed") else "内容拦截",
                            pillar=registry.pillar(platform),
                            status=pack["status"], bundle_dir=pack.get("pack_dir", ""),
                            gate_passed=pack["gate_passed"], gate_score=pack.get("gate_score", 0))
    pack["job_id"] = jid
    if pack.get("finops"):
        ledger.record_finops(job_id=jid, stage="video_script", **pack["finops"])
    if not pack["ok"]:
        if (getattr(config, "require_wan_motion", False)
                and (pack.get("error") == "wan_motion_required" or pack.get("gpu_fallback_reason"))):
            score.append(dict(name="wan_motion_required", passed=False, score=0,
                              findings=[pack.get("gpu_fallback_reason") or pack.get("error", "blocked")]))
        remember(ledger, {"job_id": jid, "platform": platform, "title": topic if pack["gate_passed"] else "内容拦截",
                          "status": pack["status"], "archive_status": "blocked", "gates": score,
                          **gpu_worker.telemetry(pack)})
        return pack
    src = Path(pack["pack_dir"])
    draft = src / "jianying_draft"
    record = json.loads((src / "cinema_evidence.json").read_bytes())
    files = {k: src / k for k in [*record["files"], "cinema_evidence.json"]}
    score.append(dict(name="cinema_final", passed=True, score=100, findings=[]))
    content = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
    for group in ("videos", "audios"):
        for media in content["materials"][group]:
            ref = Path(media["path"])
            if ref.is_absolute() or ".." in ref.parts or "jianying_draft/" + ref.as_posix() not in files:
                raise ValueError("unresolved draft asset")
    def send_video():
        control.check()
        pack.update(archive(config, ledger, job_id=jid, platform=platform, topic=topic,
                            title=pack["paste_summary"]["title"], date=pack["date"], status=pack["status"],
                            gates=score, summary=pack["paste_summary"], files=files, sync=sync_onedrive,
                            visual_recipe=pack["visual_recipe"],
                            checks={**pack["qc"], **gpu_worker.telemetry(pack), "cover_score": pack["poster"]["score"],
                                    "fallback_reason": pack["video"]["fallback_reason"],
                                    "retention": pack.get("retention"),
                                    "presenter_state": record.get("presenter", {}).get("state", "disabled"),
                                    "evidence_sha256": pack["evidence_sha256"],
                                    **{key: pack[key] for key in ("outro_qr_embedded", "outro_qr_size",
                                                                  "outro_duration_s", "outro_evidence") if key in pack},
                                    "strategy_version": pack.get("strategy_version"),
                                    "renderer": pack["renderer"], "voice": pack["voice"], "bgm": pack["bgm"],
                                    "transitions": pack["transitions"], "probe": pack["probe"]}))
        if sync_onedrive:
            pack["acceptance"] = gates.acceptance(platform, files, score, video=pack,
                                                  proof=pack["archive_status"] == "verified")
            if not pack["acceptance"]["passed"]:
                pack.update(ok=False, status="pending", error="handoff_unverified")
        ledger.record_delivery(job_id=jid, platform=platform, mode=pack["mode"], status=pack["status"],
                               artifact_path=pack["paste_card_path"], remote_path=pack["onedrive_sync"].get("remote_path", ""))
        return pack

    return LocalApproval(files, send_video) if _defer_send else send_video()


def _annotate(ledger, job_id, slot):
    with ledger._tx() as db:
        prepare(db)
        keys = (job_id, slot["platform"])
        row = db.execute("SELECT detail FROM studio_archives WHERE job_id=? AND platform=?", keys).fetchone()
        if row:
            detail = json.loads(row[0])
            detail.update({k: slot[k] for k in ("pillar", "content_style", "title_pattern")})
            db.execute("UPDATE studio_archives SET detail=? WHERE job_id=? AND platform=?",
                       (json.dumps(detail, ensure_ascii=False), *keys))
            return detail.get("gates", [])
    return []


def _preflight(config, platforms, *, zhihu_topic=None, evidence_urls=(), topic_version="", external=False,
               isolated=None, wan_accounts=None):
    """Read-only checks. Never create a draft, a remote folder or a GPU lease here."""
    import os
    import shutil
    import subprocess

    from . import publishers
    from .articles import zhihu_source_ready
    from .comfy_client import wan_steps
    from .config import delivery_remote
    from .draft_media import official_target
    from .ledger import collect_cookie_warnings
    from .poster import vision_route

    if not config.draft_only or config.xiaohongshu_publish_mode != "manual-handoff":
        return "delivery_policy"
    problems = {} if isolated is None else isolated

    def account_check(platform, check, reason, unavailable=None):
        if platform not in platforms or platform in problems:
            return
        try:
            if not check():
                problems[platform] = reason
        except Exception:
            problems[platform] = unavailable or reason

    # Without a resolved plan, check every account whose policy can require Wan.
    if wan_accounts is None:
        wan_accounts = {p for p in platforms if p in registry.VIDEO and registry.VIDEO[p].legacy_story}
    if wan_accounts:
        try:
            wan_steps(production=True)
        except ValueError:
            if isolated is None:
                return "invalid_wan_steps"
            problems.update(dict.fromkeys(wan_accounts, "invalid_wan_steps"))
    account_check("wechat", lambda: publishers._wechat_qr_hash(config),
                  "channels_code_missing", "channels_source_untrusted")
    account_check("shipinhao", lambda: official_target(config), "official_code_unreadable")
    if external:
        # A single external brief can be shared by many accounts. Never
        # downgrade an approval failure to an implicit calendar substitution.
        if not zhihu_source_ready(config, zhihu_topic or "", evidence_urls, topic_version, external=True):
            return "zhihu_evidence_required"
    else:
        account_check("zhihu", lambda: zhihu_source_ready(config, zhihu_topic or "", evidence_urls,
                                                           topic_version, admission=not config.confirmed_plan),
                      "zhihu_evidence_required")
    if problems and (isolated is None or platforms <= problems.keys()):
        return next(iter(problems.values()))
    if not config.workspace_dir.is_dir() or not os.access(config.workspace_dir, os.W_OK):
        return "workspace_unavailable"
    package = Path(os.getenv("STUDIO_REMOTION_DIR") or Path(__file__).resolve().parents[2] / "remotion_studio")
    browser = shutil.which("chromium") or shutil.which("google-chrome") or os.getenv("STUDIO_CHROMIUM")
    if (not browser or not os.access(browser, os.X_OK)
            or not os.access(package / "node_modules/.bin/remotion", os.X_OK)
            or not (package / "index.jsx").is_file()):
        return "remotion_unavailable"
    try:
        vision_route(config)
    except (ValueError, TypeError, KeyError):
        return "vision_unavailable"
    if not all(shutil.which(name) for name in ("ffprobe", "ffmpeg", "rclone", "node")):
        return "delivery_dependencies"
    if platforms.intersection({"zhihu", "juejin"}):
        try:
            health = collect_cookie_warnings(config, include_all=True)
            valid = {row["platform"] for row in health["items"] if row["days_left"] > 0}
        except Exception:
            valid = set()
        for platform in ("zhihu", "juejin"):
            account_check(platform, lambda p=platform: p in valid and
                          all(publishers._resolve_cookie_storage(config, p)), "draft_access_unavailable")
    account_check("wechat", lambda: publishers.check_wechat_token_health(config).get("ok"),
                  "wechat_access_unavailable")
    if problems and (isolated is None or platforms <= problems.keys()):
        return next(iter(problems.values()))
    try:
        remote = delivery_remote(config.rclone_remote)
        if not remote:
            return "archive_unavailable"
        options = ["--config", str(config.rclone_config)] if config.rclone_config else []
        probe = subprocess.run(["rclone", *options, "lsjson", remote, "--stat", "--retries", "1"],
                               capture_output=True, timeout=30)
        if probe.returncode or json.loads(probe.stdout).get("IsDir") is not True:
            return "archive_unavailable"
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return "archive_unavailable"
    return ""


def _prepare_account(config, ledger, slot, strategy, *, deferred, use_llm, external=False,
                     topic="", sources=(), topic_version="", mode="acceptance", compute=None):
    """Shared preparation boundary. Deferred callers own and must close the returned stages."""
    platform = slot["platform"]
    override = external and not is_pet(platform)
    subject = (topic if override else slot["topic"]).strip()
    prompt = "" if override else " ".join([slot.get("hook", ""), *slot.get("keywords", []),
                                            *slot.get("tags", []), slot.get("cta", ""),
                                            slot.get("audience_note", "")]).strip()
    item = {"platform": platform, "time": slot["time"], "ok": False}
    if override:
        item["topic_version"] = topic_version
    progress.emit("prepare", state="started", platform=platform)
    try:
        if platform in VIDEO_PLATFORMS:
            if override:
                prompt = "Approved references, do not invent claims or display URLs: " + " ".join(sources)
            kwargs = dict(platform=platform, topic=subject, use_llm=use_llm,
                          guidance=prompt, _strategy_snapshot=strategy, _motion_mode=mode)
            if compute:
                kwargs["compute"] = compute
            if override and sources:
                kwargs.update(evidence_sources=tuple(sources), topic_version=topic_version)
            work = (build_video_pack(config, **kwargs, _defer=True) if deferred
                    else video_delivery(config, ledger, **kwargs))
        else:
            guidance = "。".join(("" if override else slot["angle"], slot["content_style"],
                                 slot["title_pattern"], prompt))
            guidance += ("。用可复现的编号步骤和脱敏的模拟例子演示，明确示例与事实。"
                         "交代具体输入、核对方法和例外，禁止编造实测结果。")
            work = compose_master_and_adaptations(config, topic=subject, pillar=slot["pillar"],
                                                  summary=guidance, use_llm=use_llm, ledger=ledger,
                                                  platforms=(platform,), evidence_urls=sources if override else (),
                                                  topic_version=topic_version if override else "",
                                                  _calendar=not override, _defer=deferred)
        accepted = work.ready if deferred else bool(work.get("gate_passed") or work.get("ok"))
        details = {}
        if not accepted:
            from .preparation import describe_failure

            details = describe_failure(platform, (work.result if deferred else work) or {})
            item.update(details)
            if details.get("error"):
                item["prepare_error"] = details["error"]
                if details["error"] == "reconcile_required":
                    result = work.result if deferred else work
                    item.update(reconcile_required=True, original_job_id=result.get("original_job_id", ""))
        return (item, slot, subject, work), accepted, details
    except Exception as exc:
        item.update(status="failed", error=type(exc).__name__)
        return (item, slot, subject, None), False, {"error": item["error"]}

@with_failure_cards
def run_workflow(config, ledger, scope="today", *, topic="", use_llm=True, evidence_urls=(), topic_version="",
                 mode=None, resume_from=None, accounts=None, plan_digest=None, account_overrides=None,
                 production_part=None, plan_date=None, schedule_id=None,
                 schedule_due=None, schedule_timezone=None, schedule_policy=None, schedule_gpu=None) -> dict:
    from . import nightly
    if scope not in ("today", "all"):
        raise ValueError("unknown scope")
    control.check()
    mode = mode or ("acceptance" if scope == "all" else "daily")
    if mode not in ("acceptance", "daily") or (scope != "all" and (mode != "daily" or resume_from or accounts)):
        raise ValueError("invalid workflow mode")
    topic = topic.strip()
    external = bool(topic or evidence_urls or topic_version)
    # The staged pipeline protects confirmed work even on a CPU-only worker.
    deferred = config.gpu_mode == "auto" or bool(plan_digest) or getattr(config, "require_wan_motion", False)
    overrides = {}
    try:
        if plan_digest is not None or account_overrides is not None:
            if account_overrides == {}:
                raise topic_selection.SelectionError("invalid_account_overrides")
            account_overrides = topic_selection.normalize(
                plan_digest, {} if account_overrides is None else account_overrides, single=external)
        strategy = topic_selection.active(config) if plan_digest else current_strategy(config, ledger)
        if production_part and (mode != "daily" or not plan_digest or external or resume_from or accounts
                                or production_part not in ("articles", "videos") or not use_llm):
            raise topic_selection.SelectionError("invalid_schedule")
        started_on = date.fromisoformat(plan_date) if production_part else datetime.now(CST).date()
        calendar = topic_selection.slots_for(strategy, scope, started_on)
        slots = calendar
        # A legacy one-off calendar without a strategy style book has no
        # approved reserve pool. Preserve its original preflight and gates.
        if not plan_digest and not external and deferred and strategy.get("styles") and slots:
            slots, _ = topic_selection.selection(config, strategy, scope, started_on)
            for s in slots:
                if s.get("reason") == "reconcile_required" or (
                        s.get("blocked") and (not accounts or s["platform"] in accounts)
                        and not (mode == "daily" and s["reason"] in topic_selection.DAILY_ISOLATED)):
                    raise topic_selection.SelectionError(s["reason"])
        if plan_digest:
            if production_part:
                confirmed = nightly.snapshot(ledger, schedule_id, control.workflow_id(), production_part,
                                             plan_date, scope, plan_digest, account_overrides,
                                             schedule_due, schedule_timezone, schedule_policy, schedule_gpu)
            else:
                confirmed, _ = topic_selection.selection(config, strategy, scope, started_on)
            slots = confirmed
            if production_part:
                queued = set(schedule_gpu) if schedule_policy else VIDEO_PLATFORMS
                slots = [s for s in confirmed if (s["platform"] in queued) == (production_part == "videos")]
                names = {s["platform"] for s in slots}
                account_overrides = {k: v for k, v in account_overrides.items() if k in names}
            overrides = topic_selection.resolve(config, strategy, confirmed, scope, mode, plan_digest,
                                                account_overrides, repair=accounts if resume_from else None,
                                                started_on=started_on if production_part else None,
                                                # A scheduled batch was admitted when it was submitted.
                                                admission=not production_part)
            if production_part:
                eligible = topic_selection.scheduled_accounts(config, slots, overrides)
                nightly.verify_history(config, eligible, overrides)
                slots = [dict(s, fallbacks=nightly.fresh_reserves(config, s.get("fallbacks", []))) for s in slots]
                if not slots and production_part == "articles":
                    return dict(ok=True, scope=scope, mode=mode, items=[], total=0, succeeded=0)
            # checkpoints.plan hashes each entire slot. Keep approvals bound without storing raw references.
            slots = [dict(s, override_digest=topic_selection.digest(overrides[s["platform"]]))
                     if s["platform"] in overrides else s for s in slots]
    except topic_selection.SelectionError as exc:
        progress.emit("preflight", state="blocked", error=str(exc))
        return dict(ok=False, scope=scope, mode=mode, error=str(exc), items=[], succeeded=0)
    strict_batch = deferred and mode == "acceptance"
    progress.emit("preflight", state="started")
    problem = ""
    isolated = {}
    wan, routes = set(), {}
    if not slots:
        problem = "no_scheduled_work"
    elif deferred:
        from dataclasses import replace
        config = replace(config, require_wan_motion=True, confirmed_plan=plan_digest or "")
        zhihu_topic = topic if external else next(
            (s.get("topic", "") for s in slots if s["platform"] == "zhihu"), "")
        zhihu_topic, proof, version = overrides.get("zhihu", (zhihu_topic, evidence_urls, topic_version))
        targets = set(accounts) if mode == "daily" and resume_from and accounts else {s["platform"] for s in slots}
        routes = topic_selection.routes(config, slots, overrides, topic)
        wan = {name for name, need in routes.items() if need == "gpu" and name in targets}
        if schedule_policy:
            for name in (targets & set(schedule_gpu)) ^ wan:
                isolated[name] = "plan_changed"
        if mode == "daily":
            for s in slots:
                if s.get("blocked") and s["platform"] in targets and s["platform"] not in overrides:
                    isolated[s["platform"]] = s["reason"]
        wan.difference_update(isolated)
        subjects = {s["platform"]: s.get("topic", "") for s in slots}
        wan -= {n for n in wan if _footage_instead(config, n, subjects[n])}
        if config.gpu_mode != "auto" and wan:
            if mode == "daily":
                isolated.update(dict.fromkeys(wan, "wan_motion_required"))
            else:
                problem = "wan_motion_required"
        if not problem:
            problem = _preflight(config, targets, zhihu_topic=zhihu_topic, evidence_urls=proof, topic_version=version,
                                 external=external, wan_accounts=wan - isolated.keys(),
                                 isolated=isolated if mode == "daily" else None)
    else:
        from .articles import zhihu_source_ready
        if external:
            if not zhihu_source_ready(config, topic, evidence_urls, topic_version, external=True):
                problem = "zhihu_evidence_required"
        elif "zhihu" not in overrides and any(not zhihu_source_ready(config, s.get("topic", ""))
                                               for s in slots if s["platform"] == "zhihu"):
            problem = "zhihu_evidence_required"
    if not problem and not deferred and mode == "acceptance":
        problem = "wan_motion_required"
    if problem:
        progress.emit("preflight", state="blocked", error=problem)
        items = [dict(platform=s["platform"], time=s["time"], ok=False,
                      status="blocked", error=isolated.get(s["platform"], problem)) for s in slots]
        return dict(ok=False, scope=scope, strategy_version=strategy["version"],
                    total=len(items), succeeded=0, items=items, error=problem,
                    global_failure=problem not in isolated.values())
    for name, reason in isolated.items():
        progress.emit("preflight", platform=name, state="blocked", error=reason)
    progress.emit("preflight", state="ready")
    sources = tuple(evidence_urls)

    cached = {}
    if scope == "all" and deferred:
        try:
            slots, cached = checkpoints.plan(
                slots, strategy=strategy, topic=topic, sources=sources, version=topic_version, use_llm=use_llm,
                mode=mode, resume_from=resume_from, accounts=accounts, config=config)
        except ValueError as exc:
            reason = str(exc) if str(exc).startswith("checkpoint_") else "checkpoint_invalid"
            progress.emit("checkpoint", state="blocked", error=reason)
            return dict(ok=False, mode=mode, scope=scope, error=reason, items=[], succeeded=0)
    elif resume_from or accounts:
        raise ValueError("checkpoint_requires_batch")
    for slot in slots:
        control.account(slot["platform"], ok=False)

    slot_backups = {}

    def prepare_slot(slot):
        name = slot["platform"]
        subject, proof, version = overrides.get(name, (topic, sources, topic_version))
        if name in isolated:
            return (dict(platform=name, time=slot["time"], ok=False, status="blocked", error=isolated[name]),
                    slot, subject or slot["topic"], None)
        fixed = external or name in overrides
        raw_backups = slot.get("fallbacks", ())[:2] if deferred and not fixed else ()
        backups = raw_backups if name not in cached else ()
        index = slot.get("fallback_index", 0)
        if slot.get("replaced") and not fixed and name not in cached:
            progress.emit("topic_fallback", platform=name, state="planned", attempt=0, error=slot["replaced"])
        while True:
            control.check()
            with (checkpoints.bind(name, cached, fallback=index) if scope == "all" and deferred else nullcontext()):
                entry, accepted, details = _prepare_account(
                    config, ledger, slot, strategy, deferred=deferred, use_llm=use_llm,
                    external=fixed, topic=subject, sources=proof, topic_version=version, mode=mode,
                    compute=routes.get(name))
            item, _, _, work = entry
            # An approved GPU film may turn out not to need the GPU, because real footage was found.
            spared = name in (schedule_gpu or ()) and scene_media.supplied(config, name, slot.get("topic", ""))
            if accepted and deferred and ((schedule_policy and not spared
                                           and isinstance(work.request, production.Film) != (name in schedule_gpu))
                                          or (config.gpu_mode != "auto" and isinstance(work.request, production.Film))):
                work.close()
                item.update(ok=False, status="blocked", error="plan_changed")
                progress.emit("prepare", state="blocked", platform=name, error=item["error"])
                return item, slot, subject, None
            reason = ""
            if not accepted and work is not None and index < len(backups) and not work.error:
                reason = fallback_reason(work.result or {})
                # Preserve the original checkpoint index even if a fallback has
                # crossed the CPU/GPU boundary since the plan was approved.
                if reason and name in VIDEO_PLATFORMS:
                    candidate = next((i for i in range(index, len(backups)) if
                                      (topic_selection.slot_compute(config, backups[i]) == "gpu")
                                      == (name in wan)), None)
                    if candidate is None:
                        reason = ""
                    else:
                        index = candidate
            if not reason:
                state = "ready" if accepted else "failed" if work is None else "blocked"
                if index:
                    item["topic_fallbacks"] = index
                if raw_backups:
                    slot_backups[name] = (raw_backups, index)
                progress.emit("prepare", state=state, platform=name, **details)
                return entry
            work.close()
            control.check()
            slot = backups[index]
            index += 1
            progress.emit("topic_fallback", platform=name, state="retry", attempt=index, error=reason)

    if deferred and scope == "all":
        # scope=all selects exactly one slot per account. Only text and voice
        # preparation may overlap, and no platform writes occur in these jobs.
        with ThreadPoolExecutor(max_workers=min(4, max(1, config.max_concurrent))) as pool:
            prepared = list(pool.map(progress.wrap(prepare_slot), slots))
    else:
        prepared = list(map(prepare_slot, slots))
    items = [entry[0] for entry in prepared]
    jobs = [entry for entry in prepared if entry[-1] is not None]
    if any(item.get("reconcile_required") for item in items):
        for item, _, _, work in prepared:
            if work is not None:
                work.close()
            item.update(status="unconfirmed" if item.get("reconcile_required") else "blocked")
        return dict(ok=False, scope=scope, mode=mode, total=len(items), items=items, succeeded=0,
                    outcome="reconcile_required", error="reconcile_required")
    if strict_batch and (len(jobs) != len(items) or any(not job[-1].ready for job in jobs)):
        # A rejected plan completes its generator without requesting a session.
        # Close the other generators (and temporary audio) before returning.
        for item, _, _, work in prepared:
            if work is None:
                continue
            result = work.result or {}
            item.update(status="blocked", error=result.get("error") or (
                "batch_preflight_failed" if work.ready else "content_gate_failed"))
            if result.get("storyboard_issues"):
                item["storyboard_issues"] = result["storyboard_issues"]
            work.close()
        progress.emit("prepare", state="blocked", error="batch_preflight_failed")
        return dict(ok=False, scope=scope, strategy_version=strategy["version"],
                    total=len(items), succeeded=0, items=items, error="batch_preflight_failed")
    def authorization_current(platform=None):
        if plan_digest:
            try:
                latest = topic_selection.active(config)
                # Recheck authorizations at the actual time but never let this job’s own
                # output displace its approved replacements or switch dates mid-batch.
                if topic_selection.slots_for(latest, scope, started_on) != calendar:
                    return False
                expected = {p: data for p, data in overrides.items() if platform in (None, p)}
                requested = {p: account_overrides[p] for p in expected}
                checked = topic_selection.resolve(config, latest, confirmed, scope, mode, plan_digest,
                                                  requested, started_on=started_on, admission=False)
                return checked == expected
            except topic_selection.SelectionError:
                return False
        if not external:
            return True
        from .articles import zhihu_source_ready
        return zhihu_source_ready(config, topic, sources, topic_version, external=True, admission=False)

    if deferred and not authorization_current():
        for _, _, _, work in jobs:
            work.close()
        reason = "confirmation_invalid" if plan_digest else "zhihu_evidence_required"
        progress.emit("prepare", state="blocked", error=reason)
        for item in items:
            item.update(status="blocked", error=reason)
        return dict(ok=False, scope=scope, strategy_version=strategy["version"], total=len(items),
                    succeeded=0, items=items, error=reason)
    if deferred:
        # A strict motion batch should spend its limited window on video first.
        # Preserve the calendar and reporting order, including on partial failure.
        ordered = jobs
        if scope == "all" and getattr(config, "require_wan_motion", False):
            priority = {"douyin_ai": 0, "shipinhao": 1, "bilibili": 2}
            ordered = sorted(jobs, key=lambda entry: priority.get(
                entry[1]["platform"], 3 if entry[1]["platform"] in VIDEO_PLATFORMS else 4))
        production.run_batch(config, list(dict.fromkeys(job[-1] for job in ordered)))
        # Bounded 1-pass post-render/post-poster auto-rebuild for daily zero-GPU videos:
        # if poster/render/video_review blocked on a local editorial/visual gate, automatically
        # rebuild once using the next unused CPU-compatible backup topic without lowering gates.
        if mode == "daily" and not strict_batch and not external:
            for idx, (item, slot, subject, work) in enumerate(jobs):
                platform = slot["platform"]
                if (platform not in VIDEO_PLATFORMS or platform in overrides or platform in wan
                        or (schedule_policy and platform in schedule_gpu)):
                    continue
                if work.error is not None or not isinstance(work.result, dict) or work.result.get("ok") is True:
                    continue
                reason = fallback_reason(work.result)
                if not reason:
                    continue
                raw_backups, used_idx = slot_backups.get(platform, ((), 0))
                candidate = next(
                    (i for i in range(used_idx, len(raw_backups))
                     if topic_selection.slot_compute(config, raw_backups[i]) != "gpu"),
                    None,
                )
                if candidate is None or not authorization_current(platform):
                    continue
                control.check()
                work.close()
                backup_slot = dict(raw_backups[candidate], fallback_index=candidate + 1)
                progress.emit("topic_fallback", platform=platform, state="post_render_rebuild",
                              attempt=candidate + 1, error=reason)
                with (checkpoints.bind(platform, {}, fallback=candidate + 1) if scope == "all" else nullcontext()):
                    rebuilt_entry, accepted, _ = _prepare_account(
                        config, ledger, backup_slot, strategy, deferred=True, use_llm=use_llm,
                        external=False, topic=None, sources=sources, topic_version=topic_version, mode=mode,
                        compute="cpu")
                new_item, new_slot, new_subject, new_work = rebuilt_entry
                if (accepted and new_work is not None
                        and not isinstance(new_work.request, production.Film)):
                    production.run_batch(config, [new_work])
                    new_item["topic_fallbacks"] = candidate + 1
                    new_item["post_render_rebuild"] = True
                    item.clear()
                    item.update(new_item)
                    jobs[idx] = (item, new_slot, new_subject, new_work)
                else:
                    if new_work is not None:
                        new_work.close()
    approvals = {}
    if strict_batch:
        # Stage the real local gates once. No external write is reachable during preparation.
        for item, slot, subject, work in jobs:
            control.check()
            platform = slot["platform"]
            try:
                if work.error or not work.result:
                    raise ValueError("local_generation_failed")
                bundle = work.result
                if platform in VIDEO_PLATFORMS:
                    approval = _deliver_video(config, ledger, bundle, subject, platform, True, _defer_send=True, _motion_mode=mode)
                elif bundle.get("gate_passed"):
                    approval = push_platform_draft(platform, bundle, config, ledger=ledger, _defer_send=True)
                else:
                    approval = {"error": "content_gate_failed"}
                if not isinstance(approval, LocalApproval):
                    item.update(status="blocked", error=approval.get("error") or "local_review_failed")
                else:
                    approvals[platform] = approval
            except Exception as exc:
                item.update(status="failed", error=work.error or type(exc).__name__)
        if (len(approvals) != 11 or not all(a.intact() for a in approvals.values()) or not authorization_current()
                or current_strategy(config, ledger)["version"] != strategy["version"]):
            progress.emit("local_review", state="blocked", error="batch_local_gate_failed")
            for item in items:
                item.setdefault("status", "blocked")
                item.setdefault("error", "batch_local_gate_failed")
            return dict(ok=False, scope=scope, mode=mode, strategy_version=strategy["version"],
                        total=len(items), succeeded=0, items=items, error="batch_local_gate_failed")
        progress.emit("local_review", state="passed", total=len(approvals))
    for item, slot, subject, work in jobs:
        control.check()
        if deferred and work.error is not None:
            item.update(status="failed", error=work.error)
            progress.emit("delivery", state="blocked", platform=slot["platform"], error=work.error)
            continue
        platform = slot["platform"]
        if not authorization_current(platform):
            item.update(status="blocked", error="confirmation_invalid" if plan_digest else "zhihu_evidence_required")
            progress.emit("delivery", state="blocked", platform=platform, error=item["error"])
            continue
        progress.emit("delivery", state="started", platform=platform)
        try:
            if platform in VIDEO_PLATFORMS:
                result = (approvals[platform].deliver() if strict_batch else
                          _deliver_video(config, ledger, work.result, subject, platform, True, _motion_mode=mode) if deferred else work)
                jid = result["job_id"]
            else:
                bundle = work.result if deferred else work
                jid = bundle["job_id"]
                if not bundle["gate_passed"]:
                    result = {"status": "blocked", "error": bundle.get("error") or "content_gate_failed"}
                    failed = [g for report in bundle["gates"].values() for g in gate_summary(report) if not g["passed"]]
                    remember(ledger, dict(job_id=jid, platform=platform, title="内容拦截", gates=failed,
                                          status="blocked", archive_status="blocked"))
                else:
                    result = (approvals[platform].deliver() if strict_batch else
                              push_platform_draft(platform, bundle, config, ledger=ledger))
            sync = result.get("onedrive_sync") or {}
            if sync.get("synced") and result.get("archive_status") == "verified":
                item["archive_path"] = sync.get("remote_path", "").partition(":")[2]
            item.update(job_id=jid, content_id=jid, gates=_annotate(ledger, jid, slot),
                        external_id=_external_id(platform, result.get("external_id")))
            if platform in DRAFTS:
                proof = result.get("readback") or {}
                item["readback_verified"] = proof.get("verified") is True
                if platform == "wechat":
                    from .ledger import QR_CHECKS
                    item.update({k: proof.get(k) for k in QR_CHECKS if type(proof.get(k)) is bool})
            item.update(gpu_worker.telemetry(result if platform in VIDEO_PLATFORMS
                                             else bundle.get("assets", {}).get(platform, {})))
            item.update({k: result[k] for k in ("status", "draft_url", "paste_summary", "archive_status", "error",
                                                  "visual_recipe", "original_job_id", "reconcile_required", "storyboard_issues") if k in result})
            if platform in VIDEO_PLATFORMS and result.get("error") == "narration:speech_duration_out_of_range":
                timing = result.get("tts", {})
                if timing.get("seconds"):
                    item.update(narration_seconds=round(sum(timing["seconds"]), 3), narration_rate=timing["rate"])
            if platform in DRAFTS:
                verified = (result.get("status") == "draft_saved" and bool(item["external_id"])
                            and item["readback_verified"])
            else:
                verified = result.get("status") == "manual_pack_ready"
            item["ok"] = bool(verified and result.get("platform", platform) == platform
                              and result.get("ok") is True and result.get("archive_status") == "verified"
                              and not result.get("dry_run") and not result.get("offline_only"))
            control.account(platform, **{k: v for k, v in item.items() if k in (
                "ok", "content_id", "status", "archive_status", "external_id", "readback_verified")})
            progress.emit("delivery", state="verified" if item["ok"] else "blocked", platform=platform,
                          content_id=jid)
        except Exception as exc:
            _LOG.warning("workflow failed account=%s error=%s", platform, type(exc).__name__)
            item.update(status="failed", error=type(exc).__name__)
            progress.emit("delivery", state="failed", platform=platform, error=item["error"])
    ok = bool(items) and all(i["ok"] for i in items)
    outcome = ("resumed_11" if resume_from else "single_11") if ok and strict_batch else (
        "daily_complete" if ok else "partial" if any(i["ok"] for i in items) else "failed")
    if any(i.get("reconcile_required") or i.get("status") == "unconfirmed" for i in items):
        outcome = "reconcile_required"
    return {"ok": ok, "scope": scope, "mode": mode, "outcome": outcome, "strategy_version": strategy["version"],
            "total": len(items), "succeeded": sum(i["ok"] for i in items), "items": items}
