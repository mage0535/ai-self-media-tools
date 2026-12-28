"""Shared Studio job executor. Never replay a possibly delivered job after a crash."""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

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


def public_result(value: Any) -> Any:
    """Do not retain credentials or unfiltered tracebacks in operational summaries."""
    if isinstance(value, dict):
        return {
            key: public_result(item)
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


def _prepare(db: Any) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS studio_workflow_jobs (
        job_id TEXT PRIMARY KEY, action TEXT NOT NULL, request_hash TEXT NOT NULL, status TEXT NOT NULL, owner INTEGER NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, result TEXT, error TEXT)""")
    # A process can exit after a real draft save but before the receipt is recorded.
    # Never restart that work implicitly. Surface it for reconciliation.
    for row in db.execute("SELECT DISTINCT owner FROM studio_workflow_jobs WHERE status IN ('queued','running')"):
        if row[0] != os.getpid() and os.name == "posix":
            try:
                os.kill(row[0], 0)
            except ProcessLookupError:
                db.execute("""UPDATE studio_workflow_jobs SET status='interrupted',updated_at=?,
                              error='执行进程已结束，请先核对交付记录'
                              WHERE owner=? AND status IN ('queued','running')""", (_now(), row[0]))
            except PermissionError:
                pass


def _read(row: Any) -> dict[str, Any]:
    info = dict(row)
    info.pop("owner", None)
    info.pop("request_hash", None)
    info["result"] = json.loads(info["result"]) if info.get("result") else None
    return info


def job_status(ledger: StudioLedger, job_id: str) -> dict[str, Any]:
    with ledger._tx() as db:
        _prepare(db)
        row = db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError("job not found")
        return _read(row)


def list_jobs(ledger: StudioLedger, limit: int = 30) -> list[dict[str, Any]]:
    with ledger._tx() as db:
        _prepare(db)
        rows = db.execute("SELECT * FROM studio_workflow_jobs ORDER BY rowid DESC LIMIT ?",
                          (max(1, min(limit, 100)),))
        return [_read(row) for row in rows]


def _execute(config: StudioConfig, ledger: StudioLedger, action: str, params: dict[str, Any]) -> dict[str, Any]:
    if action in {"today", "all"}:
        from .operations import run_workflow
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
        with _worker_lock(ledger):
            with ledger._tx() as db:
                if not db.execute("""UPDATE studio_workflow_jobs SET status='running', updated_at=?
                             WHERE job_id=? AND status='queued'""", (_now(), job_id)).rowcount:
                    return
            result = _execute(config, ledger, action, params)
        data = json.dumps(public_result(result), ensure_ascii=False, allow_nan=False)
        ok = result.get("ok", True)
        status, error = ("succeeded", None) if ok else ("failed", "任务未全部通过，请检查交付与门禁")
    except Exception as exc:
        _LOG.warning("job failed action=%s job=%s error=%s", action, job_id, type(exc).__name__)
        status, error, data = "failed", "执行失败，请先核对交付状态", None
    with ledger._tx() as db:
        db.execute("""UPDATE studio_workflow_jobs SET status=?, updated_at=?, result=?, error=?
                      WHERE job_id=?""", (status, _now(), data, error, job_id))


# Longer than the proxy request deadline. An ambiguous late reply must not
# launch another paid batch just because the worker has already finished.
_REPLAY_WINDOW = timedelta(minutes=10)


def _canonical(action, params):
    if action in ("all", "today"):
        return {"topic": params.get("topic", "").strip(), "use_llm": params.get("use_llm", True)}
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
    allowed = {"review": {"use_llm", "automatic"}, "sync_metrics": set()}.get(action, {"topic", "use_llm"})
    if set(params) - allowed or any(type(v) is not bool for k, v in params.items() if k != "topic"):
        raise ValueError("invalid action parameters")
    if not isinstance(params.get("topic", ""), str) or len(params.get("topic", "")) > 200:
        raise ValueError("invalid topic")
    params = _canonical(action, params)
    fingerprints = _fingerprints(action, params)
    request_hash = fingerprints[0]
    job_id, now = uuid.uuid4().hex, _now()
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        _prepare(db)
        cutoff = (datetime.fromisoformat(now) - _REPLAY_WINDOW).isoformat(timespec="seconds")
        # BEGIN IMMEDIATE covers both the read and the insert across processes.
        marks = ",".join("?" for _ in fingerprints)
        active = db.execute(f"""SELECT * FROM studio_workflow_jobs
            WHERE action=? AND request_hash IN ({marks})
              AND (status IN ('queued','running') OR (? AND updated_at >= ?))
            ORDER BY (status IN ('queued','running')) DESC, rowid DESC LIMIT 1""",
            (action, *fingerprints, action in ("all", "today"), cutoff)).fetchone()
        if active is not None:
            return _read(active)
        db.execute("""INSERT INTO studio_workflow_jobs (job_id, action, request_hash, status, owner, created_at, updated_at)
                      VALUES (?,?,?,'queued',?,?,?)""", (job_id, action, request_hash, os.getpid(), now, now))
        queued = _read(db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (job_id,)).fetchone())
    _POOL.submit(_run, config, ledger, job_id, action, dict(params))
    return queued
