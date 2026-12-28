"""Short, redacted progress events for one bound workflow, never a production trigger."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar, copy_context
from datetime import UTC, datetime
from functools import wraps

from .runtime import get_logger

_LOG = get_logger("studio.progress")
_CURRENT = ContextVar("studio_workflow", default=None)
_NUMBERS = frozenset("""
    shot scene attempt redraws_used gpu_inference_s gpu_transfer_s vlm_review_s
    score anatomy action continuity total completed
""".split())
_FLAGS = frozenset(("trusted_source_verified", "image_integrity_verified", "qr_destination_verified"))


def _event(stage, fields):
    if not isinstance(stage, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", stage):
        raise ValueError("invalid progress stage")
    event = {"at": datetime.now(UTC).isoformat(timespec="milliseconds"), "stage": stage}
    for key, value in fields.items():
        if key in _NUMBERS and type(value) in (float, int) and math.isfinite(value):
            event[key] = value
        elif key in _FLAGS and type(value) is bool:
            event[key] = value
        elif key in ("platform", "state") and isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,39}", value):
            event[key] = value
        elif key == "content_id" and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{12}", value):
            event[key] = value
        elif key == "error" and isinstance(value, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_:]{0,79}", value):
            event[key] = value
    return event


def append(db, workflow_id, stage, **fields):
    """Append within the caller's write transaction, preserving the replay cutoff."""
    event = _event(stage, fields)
    row = db.execute("SELECT progress FROM studio_workflow_jobs WHERE job_id=?", (workflow_id,)).fetchone()
    if not row:
        return False
    events = json.loads(row[0] or "{}").get("events", [])
    event["seq"] = events[-1]["seq"] + 1 if events else 1
    events.append(event)
    data = json.dumps({"stage": stage, "events": events[-384:]}, separators=(",", ":"), allow_nan=False)
    db.execute("UPDATE studio_workflow_jobs SET progress=? WHERE job_id=?", (data, workflow_id))
    return True


@contextmanager
def bind(path, workflow_id):
    marker = _CURRENT.set((path, workflow_id))
    try:
        yield
    finally:
        _CURRENT.reset(marker)


def emit(stage, **fields):
    """Independent, short transaction. Observability must never delay GPU teardown."""
    binding = _CURRENT.get()
    if binding is None:
        return False
    path, workflow_id = binding
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0.05)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Late work from a timed-out helper must not replace a terminal event.
            if not db.execute("SELECT 1 FROM studio_workflow_jobs WHERE job_id=? AND status='running'",
                              (workflow_id,)).fetchone():
                return False
            return append(db, workflow_id, stage, **fields)
    except Exception as exc:
        _LOG.warning("progress write failed job=%s error=%s", workflow_id, type(exc).__name__)
        return False


def wrap(fn):
    """Copy the calling context independently for each pool invocation."""
    snapshot = copy_context()

    @wraps(fn)
    def wrapped(*args, **kwargs):
        return snapshot.copy().run(fn, *args, **kwargs)

    return wrapped


def record_stops(db_path, billing_path):
    """Only a closed metering window can attest to a power-off after release."""
    if not db_path.is_file() or not billing_path.is_file():
        return 0
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True, timeout=0.25)) as db:
        if "progress" not in {r[1] for r in db.execute("PRAGMA table_info(studio_workflow_jobs)")}:
            return 0
        pending = {}
        for wid, raw in db.execute(
                "SELECT job_id,progress FROM studio_workflow_jobs "
                "WHERE progress LIKE '%awaiting_watchdog%'"):
            events = json.loads(raw)["events"]
            if any(e["stage"] == "gpu_power" and e["state"] == "stopped" for e in events):
                continue
            for e in reversed(events):
                if e.get("stage") == "gpu_power" and e.get("state") == "awaiting_watchdog":
                    pending[wid] = datetime.fromisoformat(e["at"]).timestamp()
                    break
        if not pending:
            return 0
        closed = []
        with billing_path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    window = json.loads(line)
                    start, end = float(window["started_at"]), float(window["stopped_at"])
                    if 0 < start < end <= datetime.now(UTC).timestamp():
                        closed.append((start, end))
                except (TypeError, KeyError, ValueError):
                    continue
        count = 0
        for wid, released in pending.items():
            if not any(start <= released < end for start, end in closed):
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT progress FROM studio_workflow_jobs WHERE job_id=?", (wid,)).fetchone()
                if row:
                    power = [e for e in json.loads(row[0])["events"] if e["stage"] == "gpu_power"]
                    if (power and power[-1]["state"] == "awaiting_watchdog"
                            and datetime.fromisoformat(power[-1]["at"]).timestamp() == released):
                        count += int(append(db, wid, "gpu_power", state="stopped"))
        return count


def watch_stops(db_path, billing_path, stop):
    """Observe the local meter only. Never manage the power or keep a lease."""
    while not stop.wait(30):
        try:
            record_stops(db_path, billing_path)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
            _LOG.warning("power observation deferred: %s", type(exc).__name__)
