"""Authenticated dashboard projections and a small, explicit write surface."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image

from . import jobs
from .config import StudioConfig
from .delivery import CST
from .gpu_billing import gpu_month
from .gpu_worker import telemetry
from .ledger import StudioLedger, collect_cookie_warnings, metric_score, metric_time
from .publishers import check_wechat_token_health
from .runtime import assert_in_workspace

CLIENTS = ("openmausbot", "hermes", "relay-hermes")
_DRAFT_HOSTS = {"juejin.cn", "zhuanlan.zhihu.com", "www.zhihu.com", "mp.weixin.qq.com"}
_GATES = {"enterprise_pii", "anti_slop", "platform_compliance", "ai_compliance", "pet_safety"}


def _safe_link(link: Any) -> str:
    if not isinstance(link, str) or re.search(r"[\x00-\x20\\]", link):
        return ""
    try:
        url = urlsplit(link)
    except ValueError:
        return ""
    if url.scheme == "https" and url.netloc in _DRAFT_HOSTS and not url.fragment and not url.query:
        return link
    return ""


@lru_cache(maxsize=256)
def _preview(file: Path, fingerprint: tuple, checksum: str) -> tuple[str, bytes] | None:
    """Cache bounded previews only while the source identity and change times match."""
    data = file.read_bytes()
    if len(data) != fingerprint[2] or (checksum and hashlib.sha256(data).hexdigest() != checksum):
        return None
    with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
        if image.width * image.height > 16_000_000:
            return None
        image.load()
        if image.width <= 192 and image.height <= 256 and len(data) <= 64_000:
            return Image.MIME[image.format], data
        image.thumbnail((192, 256), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=86)
        return "image/jpeg", buffer.getvalue()


def _cover(config: StudioConfig, item: dict[str, Any]) -> tuple[str, bytes] | None:
    from .operations import archive_folder, archive_problem

    if not item.get("job_id") or not item.get("platform"):
        return None
    try:
        path = item.get("cover_path")
        hashes = item.get("sha256") or {}
        if item.get("archive_path"):
            if not hashes and archive_problem(config, item):
                return None
            folder = archive_folder(config, item)
            # Recover only a named, checksummed cover from this immutable revision.
            if not path:
                path = next((folder / n for n in ("cover.png", "01_封面.png") if n in hashes), None)
            if not path or Path(path).parent != folder:
                return None
        if not path:
            return None
        file = assert_in_workspace(path, config)
        if file != Path(path) or file.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            return None
        stat = file.stat()
        if not file.is_file() or not 0 < stat.st_size <= 8_000_000 or (hashes and file.name not in hashes):
            return None
        fingerprint = stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
        return _preview(file, fingerprint, hashes.get(file.name, ""))
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError, SyntaxError, Image.DecompressionBombError):
        pass
    return None


def _created_day(value: str) -> str:
    try:
        return metric_time(value).astimezone(CST).date().isoformat() if value else ""
    except (TypeError, ValueError, OverflowError):
        return ""


def _delivery_metrics(ledger: StudioLedger, items: list[dict]) -> None:
    """Join before filtering. A same-title rerun must not inherit another work's counters."""
    by_id, by_title = {}, {}
    for item in items:
        item["metrics"] = {}
        key = item["platform"], item.get("title")
        by_title[key] = None if key in by_title else item
        if item["job_id"]:
            by_id[item["platform"], item["job_id"]] = item
    with ledger._tx() as db:
        rows = db.execute("""SELECT m.platform,m.job_id,m.title,f.field,f.value
            FROM studio_metric_fields f JOIN studio_metrics m ON f.metric_id=m.id
            ORDER BY f.recorded_at,m.rowid""")
        for row in rows:
            if row["job_id"]:
                work = by_id.get((row["platform"], row["job_id"]))
            else:
                work = row["title"] and by_title.get((row["platform"], row["title"]))
            if work:
                work["metrics"][row["field"]] = row["value"]
    for item in items:
        fields = item["metrics"]
        item["metrics"] = {k: fields.get(k) for k in ("views", "likes", "saves", "completion_rate")}
        item["metrics"]["score"] = metric_score(fields) if fields else None


_RENDERERS = ("digital_24g_wan22", "digital_24g_t2i", "v42_fallback", "remotion_demo")

_GPU_REASONS = {
    "unknown_gpu_owner", "comfy_render_failed", "unsupported_comfy_version", "comfy_prompt_rejected",
    "off", "budget", "not_configured", "unsafe_configuration", "unsafe_control", "startup_timeout",
    "avatar_busy_or_unknown", "lock_busy", "foreign_lease", "budget_or_contention", "gpu_budget_or_lease",
    "heartbeat_interrupted", "control_preflight", "control_state", "control_reserve", "control_start",
    "control_ready", "control_check", "control_release", "gpu_unavailable", "motion_review_failed",
    "gpu_batch_timeout_capped", "disk_low", "admission_busy", "admission_lost", "gpu_cleanup_failed",
    "motion_rejected", "motion_unavailable", "gpu_budget_exhausted", "keyframe_pose_rejected", "t2i_unavailable", "comfy_cancel_unconfirmed",
}
_EVENT_STAGES = frozenset("""
    preflight prepare topic_fallback checkpoint article storyboard draft_save draft_readback
    gpu gpu_wave comfy keyframe motion gpu_cleanup gpu_power tts compose video_review cinema_final local_review
    delivery onedrive cancel_requested cancelled reconcile_required
""".split())
_EVENT_STATES = frozenset("""
    planned started ready retry read_retry blocked failed passed rejected verified unconfirmed cancelled requested
    opening_hook saved revalidating revalidated reference_saved readback_only reconciled_read_only
    reused_verified draft_saved pending manifest_verified local_passed rendered preview review_retry
    wake_requested already_running released awaiting_watchdog cleanup_unconfirmed shared_reused
    stopped not_started reconcile_required narration motion keyframe_prompt
""".split())
_EVENT_ERRORS = _GPU_REASONS.union("""
    duplicate_draft duplicate_delivery zhihu_evidence_required content_gate_failed storyboard_rejected
    topic_not_authorized master_too_short master_too_long
    batch_preflight_failed batch_local_gate_failed cancel_requested unconfirmed_delivery
    motion_review_unavailable review_aborted keyframe_failed unverified_keyframe narration_length:pace_the_story comfy_transport_failed
""".split())


def _dashboard_job(job):
    """An event projection, not a log viewer. Never include free text, paths or lease references."""
    from .shoot import _COMFY_FAILURES, _FRAME_FAILURES, _REJECTIONS
    from .strategy import PLATFORMS
    errors = _EVENT_ERRORS | _COMFY_FAILURES | _FRAME_FAILURES | _REJECTIONS
    events = []
    for raw in (job.get("progress") or {}).get("events", [])[-384:]:
        seq, stage = raw.get("seq"), raw.get("stage")
        if (type(seq) is not int or not 0 < seq < 2**53 or not isinstance(stage, str)
                or stage not in _EVENT_STAGES or events and seq <= events[-1]["seq"]):
            continue
        event = dict(seq=seq, stage=stage)
        for key, allowed in (("platform", PLATFORMS), ("state", _EVENT_STATES), ("error", errors)):
            if isinstance(raw.get(key), str) and raw[key] in allowed:
                event[key] = raw[key]
        stamp = raw.get("at")
        if isinstance(stamp, str) and re.fullmatch(r"[0-9T:.+Z-]{19,35}", stamp):
            try:
                parsed = datetime.fromisoformat(stamp)
                if parsed.tzinfo:
                    event["at"] = parsed.astimezone(UTC).isoformat(timespec="milliseconds")
            except (ValueError, OverflowError):
                pass
        for key in ("completed", "total", "shot", "scene", "attempt", "redraws_used", "keyframe_redraws_used"):
            if type(raw.get(key)) is int and 0 <= raw[key] <= 10000:
                event[key] = raw[key]
        for key in ("score", "anatomy", "action", "continuity", "gpu_inference_s", "gpu_transfer_s", "vlm_review_s"):
            if type(raw.get(key)) in (int, float) and 0 <= raw[key] <= (86400 if key.endswith("_s") else 10):
                event[key] = round(raw[key], 3)
        for key in ("subject_matches", "prop_visible", "no_pseudo_text", "anatomy_ok"):
            if type(raw.get(key)) is bool:
                event[key] = raw[key]
        if type(raw.get("relevance")) in (int, float) and 0 <= raw["relevance"] <= 1:
            event["relevance"] = round(raw["relevance"], 3)
        events.append(event)
    return dict(job, progress={"stage": events[-1]["stage"], "events": events} if events else {})


def _render_stats(row):
    """Do not label historical deliveries as fallbacks or expose private worker diagnostics."""
    refused = (row.get("archive_status") == row.get("status") == "blocked"
               and "render_backend" in row and row["render_backend"] is None)
    if not refused and row.get("render_backend") not in _RENDERERS:
        return {}
    data = telemetry(row)
    for key in ("gpu_images_count", "i2v_shots_count", "vlm_motion_score", "gpu_elapsed_s", "gpu_cost_cny"):
        value = data.get(key)
        if (type(value) not in (int, float) or not 0 <= value <= (10 if key == "vlm_motion_score" else 1e12)
                or (key.endswith("_count") and type(value) is not int)):
            data[key] = None
    if "motion_mode" in data:
        from .motion_review import required_shots
        mode = data["motion_mode"]
        if (mode not in ("daily", "acceptance") or data.get("render_backend") == "digital_24g_wan22"
                and data["i2v_shots_count"] != required_shots(row.get("platform"), mode)):
            data.update(motion_mode=None, i2v_shots_count=None, vlm_motion_score=None)
    reason = data.get("gpu_fallback_reason")
    if not isinstance(reason, str) or reason not in _GPU_REASONS:
        data["gpu_fallback_reason"] = "gpu_unavailable" if reason else ""
    if refused:
        # A refusal has no film. Keep any measured work but never infer a backend or score.
        data.update(i2v_shots_count=0, vlm_motion_score=None)
    return data


def _gpu_24h(db):
    """Aggregate one allocation per verified archive. Unknown fees invalidate the subtotal."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone():
        return None
    now = datetime.now(UTC)
    rows = []
    for (raw,) in db.execute("""SELECT detail FROM studio_archives WHERE json_valid(detail)
            AND json_extract(detail,'$.archive_status')='verified' AND json_extract(detail,'$.render_backend') IS NOT NULL"""):
        item = json.loads(raw)
        try:
            if not item.get("created_at") or not now - timedelta(hours=24) <= metric_time(item["created_at"]) <= now:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        if stats := _render_stats(item):
            rows.append(stats)
    if not rows:
        return None
    counts = {name: sum(r["render_backend"] == name for r in rows) for name in _RENDERERS}
    if not counts["remotion_demo"]:
        counts.pop("remotion_demo")
    scores = [r["vlm_motion_score"] for r in rows if r["render_backend"] == "digital_24g_wan22"]
    summary = {"backend_counts": counts, "vlm_motion_score": min(scores) if scores and None not in scores else None}
    for key in ("gpu_images_count", "i2v_shots_count", "gpu_elapsed_s", "gpu_cost_cny"):
        values = [r[key] for r in rows]
        summary[key] = round(sum(values), 5) if None not in values else None
    return summary


def _gates(config: StudioConfig, row: dict[str, Any]) -> list[dict[str, Any]]:
    directory = row.pop("bundle_dir")
    if not directory:
        return []
    try:
        path = assert_in_workspace(Path(directory) / "bundle.json", config)
        if not path.is_file() or path.stat().st_size > 4_000_000:
            return []
        doc = json.loads(path.read_bytes())
        if doc.get("job_id") != row["id"]:  # regenerated directory, not this revision
            return []
        result = []
        for channel, section in doc.get("gates", {}).items():
            for name, gate in section.get("gates", {}).items():
                if name not in _GATES:
                    continue
                result.append({"channel": channel, "name": name, "passed": gate["passed"],
                               "score": gate["score"], "hints": gate.get("hints", []),
                               "issues": [f.get("kind") for f in gate.get("findings", []) if f.get("kind")]})
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return []


class Dashboard:
    def __init__(self, config: StudioConfig, ledger: StudioLedger):
        self.config, self.ledger = config, ledger
        self._wechat_lock = threading.Lock()
        self._strategy_lock = threading.Lock()
        self._wechat_cache: dict[str, Any] = {}
        self._refresh_at = 0.0
        with ledger._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS studio_clients (
                client TEXT PRIMARY KEY, last_seen TEXT NOT NULL)""")

    def note_client(self, client: str) -> None:
        if client not in CLIENTS:
            return
        with self.ledger._tx() as db:
            db.execute("""INSERT INTO studio_clients(client,last_seen) VALUES (?,?)
                          ON CONFLICT(client) DO UPDATE SET last_seen=excluded.last_seen""",
                       (client, datetime.now(UTC).isoformat(timespec="seconds")))

    def _wechat(self) -> dict[str, Any]:
        # A poll of the UI must not invalidate WeChat credentials on each request.
        if not self.config.wechat_env_file:
            return {"checked": False}
        with self._wechat_lock:
            if time.monotonic() >= self._refresh_at:
                try:
                    result = check_wechat_token_health(self.config)
                    self._wechat_cache = {"checked": result.get("reason") != "wechat_env_missing",
                                          "ok": bool(result.get("ok")),
                                          "errcode": int(result.get("errcode") or 0),
                                          "expires_in": int(result.get("expires_in") or 0)}
                except (OSError, TypeError, ValueError):
                    self._wechat_cache = {"checked": False, "ok": False}
                self._refresh_at = time.monotonic() + 300
            return self._wechat_cache

    def overview(self) -> dict[str, Any]:
        counts = self.ledger.summary_counts(hours=24)
        with self.ledger._tx() as db:
            seen = dict(db.execute("SELECT client,last_seen FROM studio_clients"))
            gpu = _gpu_24h(db)
            monthly = gpu_month(db, self.config.gpu_billing_path)
            success, total = db.execute("""SELECT count(CASE WHEN gate_passed=1 AND status NOT IN
                ('blocked','failed','not_ready') THEN 1 END),count(*) FROM studio_jobs
                WHERE datetime(created_at) >= datetime('now','-7 days')""").fetchone()
            # Older callers store zero when no tariff is known. Do not mistake
            # unpriced rows or a partial subtotal for a measured daily bill.
            cost_24h = db.execute("""SELECT CASE WHEN min(cost_usd)>0 THEN sum(cost_usd) END
                FROM studio_finops WHERE datetime(created_at)>=datetime('now','-24 hours')""").fetchone()[0]
            costs = db.execute("""SELECT date(created_at,'+8 hours') AS date,count(*) AS calls,
                sum(input_tokens+output_tokens) AS tokens, CASE WHEN min(cost_usd)>0 THEN sum(cost_usd) END AS cost_usd
                FROM studio_finops WHERE date(created_at,'+8 hours')>=date('now','+8 hours','-29 days')
                GROUP BY date ORDER BY date""").fetchall()
        cookies = collect_cookie_warnings(self.config, include_all=True)
        return {"clients": [{"client": name, "last_seen": seen.get(name)} for name in CLIENTS],
                "cookie_check": {"checked": cookies["checked"], "items": cookies.get("items", [])},
                "wechat": self._wechat(), "completed_7d": success, "total_7d": total,
                "success_rate": round(success * 100 / total, 1) if total else None,
                "drafts_24h": counts["drafts_remote_total"], "tokens_24h": counts["finops_tokens"],
                "gpu_month": monthly, "gpu_24h": gpu,
                "cost_usd_24h": cost_24h, "finops": [dict(row) for row in costs]}

    def _deliveries(self, identity=None) -> list[dict[str, Any]]:
        from .operations import delivery_queue
        return delivery_queue(self.config, self.ledger, limit=-1, identity=identity)["items"]

    def thumbnail(self, job_id: str, platform: str) -> tuple[str, bytes]:
        for item in self._deliveries((job_id, platform)):
            if item.get("job_id") != job_id or item.get("platform") != platform:
                continue
            cover = _cover(self.config, item)
            if cover:
                return cover
        raise KeyError("thumbnail")

    def read(self, path: str) -> dict[str, Any]:
        if path == "overview":
            return self.overview()
        if path == "deliveries":
            from .operations import delivery_history_reason
            items = []
            for row in self._deliveries():
                item = {k: row[k] for k in ("job_id", "platform", "title", "status", "published", "archive_status",
                                            "archive_path", "paste_card", "jianying_ready", "created_at", "gates") if k in row}
                item["draft_url"] = _safe_link(row.get("draft_url"))
                item.update(_render_stats(row))
                bgm = row.get("bgm") or {}
                if isinstance(bgm, dict) and bgm.get("id"):
                    item["bgm"] = {k: bgm[k] for k in ("id", "style", "semantic_pool") if k in bgm}
                    item["bgm_match_reason"] = row.get("bgm_match_reason") or bgm.get("bgm_match_reason", "")
                if row.get("visual_recipe"):
                    item["template_id"] = row["visual_recipe"].get("template_id", "")
                for key in ("outro_qr_embedded", "cross_promo_qr_embedded"):
                    if key in row:
                        item[key] = row[key] is True
                item["has_cover"] = bool(_cover(self.config, row))
                item["created_day"] = _created_day(row.get("created_at"))
                item["history_reason"] = delivery_history_reason(self.config, row)
                item["is_current"] = not item["history_reason"]
                items.append(item)
            _delivery_metrics(self.ledger, items)
            items.sort(key=lambda i: i["created_day"], reverse=True)
            return {"items": items, "today": datetime.now(CST).date().isoformat()}
        if path == "metrics":
            from .metrics import metrics_dashboard
            return metrics_dashboard(self.ledger)
        if path == "strategy":
            from .strategy import current_strategy, strategy_history
            current = current_strategy(self.config, self.ledger)
            return {"current": current, "pre_analysis_report": current.get("pre_analysis_report"),
                    "history": strategy_history(self.config, self.ledger)}
        if path == "jobs":
            items = jobs.list_jobs(self.ledger)
            # A running batch may predate the most recent thirty submissions.
            if len(items) == 30:
                seen = {job["job_id"] for job in items}
                items.extend(job for job in jobs.list_jobs(self.ledger, active=True) if job["job_id"] not in seen)
            return {"items": [_dashboard_job(job) for job in items]}
        if path.startswith("jobs/"):
            job = jobs.job_status(self.ledger, path[5:])
            if job.get("code") == -32004:
                raise KeyError("job not found")
            return _dashboard_job(job)
        if path == "audit":
            with self.ledger._tx() as db:
                items = [dict(row) for row in db.execute("""SELECT id,topic,pillar,status,bundle_dir,
                    gate_passed,gate_score,blocker,created_at FROM studio_jobs ORDER BY rowid DESC LIMIT 50""")]
            # Video jobs do not have a text bundle. Their scores are retained in
            # the archive ledger. No draft content or raw findings are returned.
            missing = {}
            for item in items:
                item["gates"] = _gates(self.config, item)
                if not item["gates"]:
                    missing[item["id"]] = item
            if missing:
                for row in self._deliveries():
                    if row["job_id"] not in missing:
                        continue
                    for gate in row.get("gates", []):
                        if gate.get("name") in _GATES:
                            missing[row["job_id"]]["gates"].append({
                                "channel": row["platform"], "name": gate["name"],
                                "passed": gate["passed"], "score": gate["score"],
                                "hints": [], "issues": gate.get("findings", []),
                            })
            return {"items": items}
        raise KeyError(path)

    def write(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        if path == "jobs" and set(data) == {"action"}:
            return _dashboard_job(jobs.enqueue(self.config, self.ledger, data["action"]))
        if path == "metrics" and set(data) == {"records"}:
            from .metrics import import_metrics
            records = data["records"]
            if not isinstance(records, list) or not 1 <= len(records) <= 500:
                raise ValueError("invalid record count")
            if not all(isinstance(item, dict) for item in records):
                raise ValueError("invalid records")
            return import_metrics(self.ledger, records)
        if path == "published" and set(data) in ({"job_id", "platform"}, {"job_id", "platform", "metrics"}):
            from .operations import mark_published
            fields = {"views", "likes", "saves", "comments", "shares", "completion_rate"}
            values = data.get("metrics")
            if values is not None and (not isinstance(values, dict) or set(values) - fields):
                raise ValueError("invalid metrics")
            if not all(isinstance(data[k], str) and data[k] for k in ("job_id", "platform")):
                raise ValueError("invalid delivery")
            return mark_published(self.config, self.ledger, data["job_id"], data["platform"], metrics=values)
        if path == "strategy" and set(data) == {"strategy", "version"} and isinstance(data["strategy"], dict):
            from .strategy import current_strategy, save_strategy
            with self._strategy_lock:
                if data["version"] != current_strategy(self.config, self.ledger).get("version"):
                    raise FileExistsError("stale version")
                return save_strategy(self.config, self.ledger, {**data["strategy"], "version": data["version"]})
        if path in {"jobs", "published", "metrics", "strategy"}:
            raise ValueError("invalid dashboard request")
        raise KeyError(path)
