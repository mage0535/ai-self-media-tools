"""Shared Studio job executor. Never replay a possibly delivered job after a crash."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from . import control, progress
from .config import StudioConfig
from .gates import EnterprisePIIGate
from .ledger import StudioLedger
from .runtime import get_logger

_LOG = get_logger("studio.jobs")

_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-ops")
_ACTIONS = {"today", "all", "review", "sync_metrics"}
_PRIVATE = re.compile(
    r"(?i)(?:[a-z0-9_-]+[_-])?(?:authorization|cookie(?:s)?(?:[_-]?value)?|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"token|app[_-]?secret|password|secret|bearer|credential)"
)
_UNSAFE = re.compile(r"(?i)(?:bearer\s+\S+|(?:cookie|authorization|token|api[_-]?key|secret|password|appsecret)[\"']?\s*[:=]\s*\S+)")
_PII = EnterprisePIIGate()


def _public_field(key, item):
    # Numeric draft ids can look like contact data. Preserve only typed handles
    # with their exact platform syntax; free text still takes the full PII gate.
    if isinstance(item, str):
        if key in {"job_id", "workflow_id", "content_id", "original_job_id"} and re.fullmatch(
                r"[0-9a-f]{12}(?:[0-9a-f]{20})?", item):
            return item
        if key in {"external_id", "draft_id", "draft_url"} and re.fullmatch(
                r"juejin:[0-9]+|https://juejin\.cn/editor/drafts/[0-9]+|https://zhuanlan\.zhihu\.com/p/[0-9]+/edit", item):
            return item
    return public_result(item)


def public_result(value: Any) -> Any:
    """Do not retain credentials or unfiltered tracebacks in operational summaries."""
    if isinstance(value, dict):
        return {
            key: _public_field(key, item)
            for key, item in value.items()
            if isinstance(key, str) and not _PRIVATE.fullmatch(key) and not key.endswith(("_file", "_dir"))
        }
    if isinstance(value, (tuple, list)):
        return [public_result(item) for item in value]
    if isinstance(value, str):
        return "[已隐藏]" if _UNSAFE.search(value) else _PII.redact(value)
    return value if isinstance(value, (int, float, bool)) else None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _gone(owner):
    if owner != os.getpid() and os.name == "posix":
        try:
            os.kill(owner, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
    return False


def _columns(db):
    return {row[1] for row in db.execute("PRAGMA table_info(studio_workflow_jobs)")}


def _prepare(db: Any) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS studio_workflow_jobs (
        job_id TEXT PRIMARY KEY, action TEXT NOT NULL, request_hash TEXT NOT NULL, status TEXT NOT NULL, owner INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, result TEXT, error TEXT)""")
    columns = _columns(db)
    if "progress" not in columns:
        db.execute("""ALTER TABLE studio_workflow_jobs ADD COLUMN progress TEXT NOT NULL DEFAULT '{}'""")
    if "client_request_ids" not in columns:
        db.execute("""ALTER TABLE studio_workflow_jobs ADD COLUMN client_request_ids TEXT NOT NULL DEFAULT '[]'""")
    for name, spec in {"cancel_requested_at": "TEXT", "reconcile_reason": "TEXT",
                       "accounts_json": "TEXT NOT NULL DEFAULT '{}'", "mode": "TEXT",
                       "business_date": "TEXT", "resume_from": "TEXT"}.items():
        if name not in columns:
            db.execute(f"ALTER TABLE studio_workflow_jobs ADD COLUMN {name} {spec}")
    control.prepare_ledger(db)
    # A process can exit after a real draft save but before the receipt is recorded.
    # Never restart that work implicitly. Surface it for reconciliation.
    for wid, owner in db.execute("SELECT job_id,owner FROM studio_workflow_jobs WHERE status IN ('queued','running')").fetchall():
        if _gone(owner):
            pending = control.close_outbound(db, wid)
            db.execute("""UPDATE studio_workflow_jobs SET status=CASE WHEN ? OR reconcile_reason IS NOT NULL
                          THEN 'reconcile_required' ELSE 'interrupted' END,updated_at=?,
                          error='执行进程已结束，请先核对交付记录'
                          WHERE job_id=? AND status IN ('queued','running')""", (pending, _now(), wid))


def cancel(ledger, job_id, client_request_id, cancel_request_id):
    """Local control only. Verify both the command and original submit before calling."""
    key, command = _client_key(client_request_id), _client_key(cancel_request_id)
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        _prepare(db)
        old = db.execute("SELECT submit_key,workflow_id FROM studio_cancel_requests WHERE request_key=?",
                         (command,)).fetchone()
        if old and (old[0] != key or (job_id and job_id != old[1])):
            return _missing("cancel_request_conflict")
        row = _bound_request(db, key)
        if job_id and (not row or row["job_id"] != job_id):
            return _missing()
        if row and row["action"] not in ("all", "today"):
            return _missing()
        wid = row["job_id"] if row else None
        now = _now()
        db.execute("INSERT OR IGNORE INTO studio_cancel_requests VALUES (?,?,?,?)", (command, key, wid, now))
        if not wid:
            return {"ok": True, "status": "cancelled", "error": "cancel_before_submit"}
        if db.execute("""UPDATE studio_workflow_jobs SET cancel_requested_at=?, updated_at=?,
                          status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END
                          WHERE job_id=? AND status IN ('queued','running') AND cancel_requested_at IS NULL""",
                      (now, now, wid)).rowcount:
            progress.append(db, wid, "cancel_requested", state="requested")
            if row["status"] == "queued":
                progress.append(db, wid, "cancelled", state="cancelled")
        return _read(db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (wid,)).fetchone())


def _read(row: Any) -> dict[str, Any]:
    info = dict(row)
    owner = info.pop("owner")
    if info["status"] in ("queued", "running") and _gone(owner):
        info.update(status="interrupted", error="执行进程已结束，请先核对交付记录")
    info.pop("request_hash", None)
    info.pop("client_request_ids", None)
    info["workflow_id"] = info["job_id"]
    info["progress"] = json.loads(info.get("progress") or "{}")
    if info.get("cancel_requested_at") and info["status"] == "running":
        info["status"] = "cancelling"
    info["accounts"] = public_result(json.loads(info.pop("accounts_json", "{}")))
    gpu = [e for e in info["progress"].get("events", []) if e["stage"] in ("gpu_power", "gpu_cleanup")
           or e["stage"] == "gpu" and e.get("state") in ("wake_requested", "already_running", "ready")]
    info["gpu_power"] = gpu[-1]["state"] if gpu and "state" in gpu[-1] else ("unknown" if gpu else "not_started")
    info["result"] = json.loads(info["result"]) if info.get("result") else None
    if isinstance(info["result"], dict):
        for item in info["result"].get("items") or []:
            if isinstance(item, dict) and item.get("job_id"):
                item.setdefault("content_id", item["job_id"])
    return info


def _client_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:@/-]{0,159}", value):
        raise ValueError("invalid client_request_id")
    return hashlib.sha256(value.encode()).hexdigest()


def _bound_request(db, key):
    return db.execute("""SELECT * FROM studio_workflow_jobs
        WHERE EXISTS (SELECT 1 FROM json_each(client_request_ids) WHERE value=?)""", (key,)).fetchone()


@contextmanager
def _reader(ledger):
    # Never initialize the ledger or write old schemas while resolving a lost receipt.
    path = ledger.db_path.resolve()
    if not path.is_file():
        yield None
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        yield db


def _missing(reason="record_not_found"):
    return {"ok": False, "code": -32004, "error": reason,
            "hint": "Use the 32-hex workflow_id or original client_request_id. Do not resubmit."}


def job_status(ledger, job_id=None, *, workflow_id=None, client_request_id=None, active=False, recent=False):
    """Exactly one selector; a client error is data, not a failed MCP transport."""
    if (type(active) is not bool or type(recent) is not bool
            or sum(x is not None for x in (job_id, workflow_id, client_request_id)) + active + recent != 1):
        return _missing("invalid_selector")
    if active or recent:
        items = list_jobs(ledger, active=active)
        # Keep lists bounded. Use the exact id to obtain per-account evidence.
        return {"ok": True, "items": [
            {k: item[k] for k in ("workflow_id", "job_id", "action", "status", "created_at", "updated_at")}
            for item in items
        ]}
    identifier = workflow_id if workflow_id is not None else job_id
    if client_request_id is not None:
        try:
            key = _client_key(client_request_id)
        except ValueError:
            return _missing("invalid_client_request_id")
    elif not isinstance(identifier, str) or not identifier:
        return _missing("invalid_selector")
    elif re.fullmatch(r"[0-9a-fA-F]{12}", identifier):
        return _missing("wrong_id_type")
    with _reader(ledger) as db:
        columns = _columns(db) if db else set()
        if not columns:
            return _missing()
        if client_request_id is not None:
            row = _bound_request(db, key) if "client_request_ids" in columns else None
        else:
            row = db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (identifier,)).fetchone()
        return _read(row) if row else _missing()


def list_jobs(ledger: StudioLedger, limit: int = 30, *, active=False) -> list[dict[str, Any]]:
    with _reader(ledger) as db:
        if not db or not _columns(db):
            return []
        where = "WHERE status IN ('queued','running')" if active else ""
        rows = db.execute(f"SELECT * FROM studio_workflow_jobs {where} ORDER BY rowid DESC LIMIT ?",
                          (max(1, min(limit, 100)),))
        items = [_read(row) for row in rows]
        return [item for item in items if not active or item["status"] in ("queued", "running", "cancelling")]


def _execute(config: StudioConfig, ledger: StudioLedger, action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action in {"today", "all"}:
        from . import nightly
        from .operations import run_workflow
        with nightly.wake_window(params):
            return run_workflow(config, ledger, scope=action, **params)
    if action == "review":
        from .strategy import review_week
        return review_week(config, ledger, **params)
    from .metrics import sync_metrics
    return sync_metrics(config, ledger)


@contextmanager
def _worker_lock(ledger: StudioLedger):
    # A separate CLI and the HTTP process may target the same SQLite workspace.
    # Do not hold a SQLite transaction while network and rendering work runs.
    if os.name == "posix":
        import fcntl
        path = ledger.db_path.with_suffix(".worker.lock")
        handle = os.open(path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            os.close(handle)
    else:
        yield


def drain() -> None:
    """Wait at a queue barrier before the current host closes its shared ledger."""
    _POOL.submit(lambda: None).result()


def _run(config: StudioConfig, ledger: StudioLedger, job_id: str, action: str, params: dict[str, Any]) -> None:
    try:
        _claim_and_execute(config, ledger, job_id, action, params)
    except Exception as exc:
        # Never replay an ambiguous dispatch. A failed claim is safe to fence separately.
        _LOG.warning("worker unavailable job=%s error=%s", job_id, type(exc).__name__)
        with ledger._tx() as db:
            db.execute("""UPDATE studio_workflow_jobs SET updated_at=?,error='worker_unavailable',
                       status=CASE WHEN status='queued' THEN 'interrupted' ELSE 'reconcile_required' END
                       WHERE job_id=? AND owner=? AND status IN ('queued','running')""",
                       (_now(), job_id, os.getpid()))


def _claim_and_execute(config, ledger, job_id, action, params):
    with _worker_lock(ledger):
        with ledger._tx() as db:
            db.execute("BEGIN IMMEDIATE")
            _prepare(db)
            if action in ("all", "today") and (db.execute("""SELECT 1 FROM studio_workflow_jobs
                    WHERE status='reconcile_required' OR (status='running' AND cancel_requested_at IS NOT NULL)
                    LIMIT 1""").fetchone() or db.execute(
                    "SELECT 1 FROM studio_outbound WHERE state='sending' LIMIT 1").fetchone()):
                db.execute("""UPDATE studio_workflow_jobs SET status='interrupted',error='reconcile_required',
                           updated_at=? WHERE job_id=? AND status='queued'""", (_now(), job_id))
                return
            if not db.execute("""UPDATE studio_workflow_jobs SET status='running', updated_at=?
                         WHERE job_id=? AND status='queued'""", (_now(), job_id)).rowcount:
                return
        _run_owned(config, ledger, job_id, action, params)


def _run_owned(config, ledger, job_id, action, params):
    try:
        with progress.bind(ledger.db_path, job_id):
            control.check()
            result = _execute(config, ledger, action, params)
        data = json.dumps(public_result(result), ensure_ascii=False, allow_nan=False)
        ok = result.get("ok", True)
        status, error = ("succeeded", None) if ok else ("failed", "任务未全部通过，请检查交付与门禁")
        if not ok and result.get("succeeded"):
            status = "partial"
        if any(i.get("status") == "unconfirmed" or i.get("reconcile_required") for i in result.get("items", [])):
            status = "reconcile_required"
    except control.Cancelled:
        status, error, data = "cancelled", None, None
    except Exception as exc:
        _LOG.warning("job failed action=%s job=%s error=%s", action, job_id, type(exc).__name__)
        status, error, data = "failed", "执行失败，请先核对交付状态", None
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=? AND status='running' AND owner=?",
                         (job_id, os.getpid())).fetchone()
        if not row:
            return
        if control.close_outbound(db, job_id) or row["reconcile_reason"] or status == "reconcile_required":
            status, error = "reconcile_required", row["reconcile_reason"] or "unconfirmed_delivery"
        elif row["cancel_requested_at"] and status != "succeeded":
            status, error = "cancelled", None
        if status in ("cancelled", "reconcile_required"):
            if data is None:
                items = list(json.loads(row["accounts_json"]).values())
                for item in items:
                    if not item.get("status"):
                        item["status"] = status
                data = json.dumps(public_result(dict(ok=False, items=items, succeeded=sum(
                    bool(i.get("ok")) for i in items))), ensure_ascii=False)
            summary = json.loads(data)
            summary.update(ok=False, outcome=status)
            data = json.dumps(summary, ensure_ascii=False)
            progress.append(db, job_id, status, state=status)
        db.execute("""UPDATE studio_workflow_jobs SET status=?, updated_at=?, result=?, error=?
                      WHERE job_id=? AND status='running' AND owner=?""",
                   (status, _now(), data, error, job_id, os.getpid()))


# Longer than the proxy request deadline. An ambiguous late reply must not
# launch another paid batch just because the worker has already finished.
_REPLAY_WINDOW = timedelta(minutes=10)


def _canonical(action, params):
    if action in ("all", "today"):
        topic = params.get("topic", "")
        urls = params.get("evidence_urls", [])
        version = params.get("topic_version", "")
        if not isinstance(topic, str) or len(topic) > 200:
            raise ValueError("invalid topic")
        if (not isinstance(urls, list) or len(urls) > 8
                or any(not isinstance(u, str) or len(u) > 1200 for u in urls)):
            raise ValueError("invalid evidence_urls")
        if not isinstance(version, str) or (version and not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", version)):
            raise ValueError("invalid topic_version")
        request = {"topic": topic.strip(), "use_llm": params.get("use_llm", True)}
        if (urls or version) and not request["topic"]:
            raise ValueError("explicit topic required")
        # Do not treat supplied evidence as equivalent to an earlier unqualified topic.
        if urls:
            request["evidence_urls"] = list(urls)
        if version:
            request["topic_version"] = version
        mode = params.get("mode", "acceptance" if action == "all" else "daily")
        if mode not in ("acceptance", "daily") or action == "today" and mode != "daily":
            raise ValueError("invalid mode")
        if mode != ("acceptance" if action == "all" else "daily"):
            request["mode"] = mode
        if "plan_digest" in params or "account_overrides" in params:
            from . import topic_selection

            mapping = topic_selection.normalize(params.get("plan_digest"), params.get("account_overrides", {}),
                                                single=bool(request["topic"] or version or urls))
            if "account_overrides" in params and not mapping:
                raise topic_selection.SelectionError("invalid_account_overrides")
            request["plan_digest"] = params["plan_digest"]
            if mapping:
                request["account_overrides"] = mapping
        parent = params.get("resume_from")
        if parent is not None:
            if not isinstance(parent, str) or not re.fullmatch(r"[0-9a-f]{32}", parent) or action != "all":
                raise ValueError("invalid parent")
            request["resume_from"] = parent
        accounts = params.get("accounts")
        if accounts is not None:
            from .operations import DRAFTS, VIDEO_PLATFORMS, XHS
            if (not parent or not isinstance(accounts, list) or not accounts or
                    any(not isinstance(p, str) or p not in (*DRAFTS, XHS, *VIDEO_PLATFORMS) for p in accounts)
                    or len(set(accounts)) != len(accounts)):
                raise ValueError("invalid accounts")
            request["accounts"] = sorted(accounts)
        from . import nightly
        nightly.normalize(request, params, mode)
        return request
    if action == "review":
        return {"automatic": params.get("automatic", False), "use_llm": params.get("use_llm", True)}
    return {}


def _fingerprints(action, params):
    # Also recognize requests queued by clients before defaults were canonical.
    variants = [params]
    for key, value in _canonical(action, {}).items():
        if params[key] == value:
            variants += [{k: v for k, v in item.items() if k != key} for item in variants]
    return [hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest() for p in variants]


def enqueue(config: StudioConfig, ledger: StudioLedger, action: str,
            params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Submit once while an equivalent action is in progress, including across clients."""
    if not isinstance(action, str) or action not in _ACTIONS:
        raise ValueError("unknown action")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise TypeError("object expected")
    allowed = {"review": {"use_llm", "automatic"}, "sync_metrics": set()}.get(
        action, {"topic", "use_llm", "evidence_urls", "topic_version", "client_request_id", "mode", "resume_from",
                 "accounts", "plan_digest", "account_overrides", "production_part", "schedule_id", "plan_date",
                 "schedule_due", "schedule_timezone", "schedule_policy", "schedule_gpu"})
    if set(params) - allowed or any(type(params[k]) is not bool for k in {"automatic", "use_llm"} & params.keys()):
        raise ValueError("invalid action parameters")
    key = _client_key(params["client_request_id"]) if "client_request_id" in params else None
    from . import topic_selection

    try:
        params = _canonical(action, params)
    except topic_selection.SelectionError as exc:
        return {"ok": False, "error": str(exc), "code": -32009}
    fingerprints = _fingerprints(action, params)
    job_id, now = uuid.uuid4().hex, _now()
    day = (datetime.fromisoformat(now) + timedelta(hours=8)).date().isoformat()
    mode = params.get("mode", "acceptance" if action == "all" else "daily") if action in ("all", "today") else None
    request_hash = fingerprints[0]
    # Check the private cards outside the writer lock. Preserve replay of an existing
    # request even after its preview has expired or an approval has been revoked.
    rejected = None
    slots = None
    if "plan_digest" in params and params.get("production_part") != "videos":
        try:
            plan = topic_selection.active(config)
            scheduled = params.get("schedule_policy")
            date_key = datetime.fromisoformat(day).date()
            if scheduled:
                from . import nightly
                date_key = nightly.window("articles", params["plan_date"], params["schedule_due"],
                                          params["schedule_timezone"], scheduled)
            slots, _ = topic_selection.selection(config, plan, action, date_key)
            approved = topic_selection.resolve(config, plan, slots, action, mode, params["plan_digest"],
                                                params.get("account_overrides"), repair=params.get("accounts"),
                                                started_on=date_key if scheduled else None)
            if scheduled:
                # A resource declaration is not trusted just because it came from the host.
                eligible = topic_selection.scheduled_accounts(config, slots, approved)
                needed = sorted(s["platform"] for s in eligible if topic_selection.compute(
                    config, s["platform"], approved.get(s["platform"], (s["topic"],))[0]) == "gpu")
                if params["schedule_gpu"] != needed:
                    raise topic_selection.SelectionError("plan_changed")
                nightly.verify_history(config, eligible, approved)
        except topic_selection.SelectionError as exc:
            rejected = str(exc)
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        _prepare(db)
        # Bind every alias in the same transaction as deduplication. Retries by
        # original message id remain safe beyond the short equivalence window.
        if key:
            prior = _bound_request(db, key)
            if prior:
                if prior["action"] != action or prior["request_hash"] not in fingerprints:
                    return {"ok": False, "error": "client_request_conflict", "code": -32009}
                return _read(prior)
            if db.execute("SELECT 1 FROM studio_cancel_requests WHERE submit_key=? AND workflow_id IS NULL",
                          (key,)).fetchone():
                return {"ok": False, "status": "cancelled", "error": "cancel_before_submit"}
        if mode:
            pending = db.execute("""SELECT job_id,status FROM studio_workflow_jobs
                WHERE status='reconcile_required' OR (status='running' AND
                (cancel_requested_at IS NOT NULL OR reconcile_reason IS NOT NULL)) LIMIT 1""").fetchone()
            if pending:
                return {"ok": False, "error": "cancelling" if pending[1] == "running" else "reconcile_required",
                        "blocking_workflow_id": pending[0]}
        cutoff = (datetime.fromisoformat(now) - _REPLAY_WINDOW).isoformat(timespec="seconds")
        # BEGIN IMMEDIATE covers both the read and the insert across processes.
        marks = ",".join("?" for _ in fingerprints)
        active = db.execute(f"""SELECT * FROM studio_workflow_jobs
            WHERE action=? AND request_hash IN ({marks})
              AND (status IN ('queued','running') OR (? AND status NOT IN ('cancelled','reconcile_required') AND updated_at >= ? AND (business_date IS NULL OR business_date=?)))
            ORDER BY (status IN ('queued','running')) DESC, rowid DESC LIMIT 1""",
            (action, *fingerprints, action in ("all", "today"), cutoff, day)).fetchone()
        if active is not None:
            if key:
                db.execute("""UPDATE studio_workflow_jobs
                           SET client_request_ids=json_insert(client_request_ids,'$[#]',?) WHERE job_id=?""",
                           (key, active["job_id"]))
            return _read(active)
        if rejected:
            return {"ok": False, "error": rejected, "code": -32009}
        if "production_part" in params:
            from . import nightly
            try:
                nightly.bind(db, config, action, params, job_id, slots)
            except topic_selection.SelectionError as exc:
                return {"ok": False, "error": str(exc), "code": -32009}
        db.execute("""INSERT INTO studio_workflow_jobs (job_id, action, request_hash, status, owner, created_at,
                      updated_at, client_request_ids, mode, business_date, resume_from) VALUES (?,?,?,'queued',?,?,?,?,?,?,?)""",
                   (job_id, action, request_hash, os.getpid(), now, now, json.dumps([key] if key else []), mode, day, params.get("resume_from")))
        queued = _read(db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (job_id,)).fetchone())
    try:
        _POOL.submit(_run, config, ledger, job_id, action, dict(params))
    except RuntimeError:
        # An executor that is closing cannot consume this job. Never auto-replay.
        with ledger._tx() as db:
            db.execute("""UPDATE studio_workflow_jobs SET status='interrupted',updated_at=?,
                       error='worker_unavailable' WHERE job_id=? AND status='queued'""", (_now(), job_id))
            return _read(db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (job_id,)).fetchone())
    return queued
