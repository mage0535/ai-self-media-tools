"""Short, redacted progress events for one bound workflow, never a production trigger."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from contextvars import ContextVar, copy_context
from datetime import UTC, datetime
from functools import wraps

from .runtime import get_logger

_LOG = get_logger("studio.progress")
_CURRENT = ContextVar("studio_workflow", default=None)
_NUMBERS = frozenset("""
    body_chars min_chars max_chars
    shot scene attempt redraws_used keyframe_redraws_used gpu_inference_s gpu_transfer_s vlm_review_s
    score anatomy action continuity total completed relevance
    lease_started_at lease_released_at gpu_window_s gpu_elapsed_s gpu_cost_cny
""".split())
_FLAGS = frozenset(("trusted_source_verified", "image_integrity_verified", "qr_destination_verified",
                    "subject_matches", "prop_visible", "no_pseudo_text", "anatomy_ok",
                    "pose_matches", "prop_matches", "room_to_move", "target_pending", "relevance_verified"))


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
        elif key == "lease_ref" and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{24}", value):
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
    if len(events) > 384:
        # Preserve the most recent power evidence even through a long delivery.
        power = next((e for e in reversed(events) if e["stage"] == "gpu_power"), None)
        events = events[-384:]
        if power and power["seq"] < events[0]["seq"]:
            events[0] = power
    data = json.dumps({"stage": stage, "events": events}, separators=(",", ":"), allow_nan=False)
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


def lease_ref(lease_id):
    """The meter uses the lease as its window key. Do not expose the raw handle."""
    return hashlib.sha256(lease_id.encode()).hexdigest()[:24]


def _digital_owner(admission, now):
    """Read-only positive evidence of a later holder. Never take its flock."""
    if not admission:
        return None
    try:
        with os.fdopen(os.open(admission, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_mode & 0o022:
                return None
            item = json.loads(f.read(4096))
            start, pid = item["started_at"], item["pid"]
            if (item["owner"] in ("digital", "gateway") and type(pid) is int and pid > 0
                    and type(start) in (int, float) and 0 < start <= now):
                # A crashed holder can leave valid-looking metadata. Require
                # a live exclusive kernel lock on the same inode and device.
                device = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
                expected = ["FLOCK", "ADVISORY", "WRITE", str(pid), device]
                with open("/proc/locks", encoding="ascii") as locks:
                    if any(line.split()[1:6] == expected for line in locks):
                        return start
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        pass
    return None


def _windows(path, now):
    """An inconsistent meter defers observation instead of guessing a stop."""
    windows = {}
    if path.is_symlink() or path.stat().st_size > 8_000_000:
        return {}
    with path.open("rb") as stream:
        for line in stream:
            item = json.loads(line)
            key = item.get("window_id", "")
            start, end = item["started_at"], item["stopped_at"]
            if (not isinstance(key, str) or type(start) not in (int, float) or not 0 < start <= now
                    or end is not None and (type(end) not in (int, float) or not start < end <= now)):
                return {}
            # Unkeyed historical events may correlate only with unkeyed records.
            ref = lease_ref(key) if key else ("legacy", start)
            if ref in windows:
                previous, stop = windows[ref]
                if previous != start or (stop is not None and end is not None and stop != end):
                    return {}
                end = stop or end
            windows[ref] = start, end
    return windows


def _power_update(event, windows, owner):
    ref = event.get("lease_ref")
    if not ref:  # Historical unkeyed data only. Never match a new lease by time.
        if event["state"] != "awaiting_watchdog":
            return None
        at = datetime.fromisoformat(event["at"]).timestamp()
        if any(isinstance(k, tuple) and end and start <= at < end for k, (start, end) in windows.items()):
            return {"state": "stopped"}
        return None
    if ref not in windows or not {"lease_started_at", "lease_released_at"} <= event.keys():
        return None
    start, end = windows[ref]
    acquired, released = event["lease_started_at"], event["lease_released_at"]
    if not (0 < acquired <= start <= released and (end is None or released <= end)):
        return None
    # Account only for the metered interval held by this lease. Cooldown
    # and subsequent owners remain visible in the shared card's month total.
    seconds = released - start
    update = dict(lease_ref=ref, lease_started_at=acquired, lease_released_at=released)
    if event["state"] != "cleanup_unconfirmed":
        update.update(gpu_elapsed_s=round(seconds, 3), gpu_cost_cny=round(seconds * 2.37 / 3600, 5))
    if end is not None:
        return dict(update, state="stopped", gpu_window_s=round(end - start, 3))
    if owner and owner >= released and event["state"] == "awaiting_watchdog":
        return dict(update, state="shared_reused")
    return None


def record_stops(db_path, billing_path, admission=None):
    """Only a closed matching metering window can attest to a power-off."""
    if not db_path.is_file() or not billing_path.is_file():
        return 0
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True, timeout=0.25)) as db:
        if "progress" not in {r[1] for r in db.execute("PRAGMA table_info(studio_workflow_jobs)")}:
            return 0
        pending = {}
        for wid, raw in db.execute(
                "SELECT job_id,progress FROM studio_workflow_jobs "
                "WHERE progress LIKE '%awaiting_watchdog%' OR progress LIKE '%shared_reused%' "
                "OR progress LIKE '%cleanup_unconfirmed%'"):
            events = json.loads(raw)["events"]
            power = next((e for e in reversed(events) if e["stage"] == "gpu_power"), None)
            if power and power.get("state") in ("awaiting_watchdog", "shared_reused", "cleanup_unconfirmed"):
                pending[wid] = power
        if not pending:
            return 0
        now = datetime.now(UTC).timestamp()
        windows = _windows(billing_path, now)
        owner = _digital_owner(admission, now)
        count = 0
        for wid, event in pending.items():
            update = _power_update(event, windows, owner)
            if not update:
                continue
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT progress FROM studio_workflow_jobs WHERE job_id=?", (wid,)).fetchone()
                if row:
                    power = [e for e in json.loads(row[0])["events"] if e["stage"] == "gpu_power"]
                    if power and power[-1] == event:
                        count += int(append(db, wid, "gpu_power", **update))
        return count


def watch_stops(db_path, billing_path, stop, admission=None):
    """Observe only local records. Never manage power or take a lease."""
    while not stop.wait(5):
        try:
            record_stops(db_path, billing_path, admission)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            _LOG.warning("power observation deferred: %s", type(exc).__name__)
