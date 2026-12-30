"""Studio GPU metering from confirmed power windows and delivered shots."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .delivery import CST
from .ledger import metric_time


def _uptime(path: Path | None, since: float, now: float) -> tuple[float | None, str]:
    """One JSON line per power event. An open event is completed by its matching stop."""
    windows = {}
    try:
        if not path or not path.is_absolute() or path.resolve() != path or not path.is_file():
            return None, "unavailable"
        if path.stat().st_size > 8_000_000:
            return None, "invalid"
        with path.open("rb") as data:
            for line in data:
                record = json.loads(line)
                key = record["window_id"]
                start, end = record["started_at"], record["stopped_at"]
                if (not isinstance(key, str) or not key.strip()
                        or type(start) not in (int, float) or not 0 < start <= now
                        or end is not None and (type(end) not in (int, float) or not start < end <= now)):
                    return None, "invalid"
                if key in windows:
                    old_start, old_end = windows[key]
                    if start != old_start or (end is not None and old_end is not None and end != old_end):
                        return None, "invalid"
                    if old_end is not None:
                        continue
                windows[key] = start, end
    except OSError:
        return None, "unavailable"
    except (KeyError, TypeError, ValueError, RecursionError, RuntimeError):
        return None, "invalid"

    if not windows:
        return None, "unavailable"
    # A shared card can only be on once. Overlapping sessions must not double bill.
    pending = any(end is None for _, end in windows.values())
    cursor, total = since, 0
    for start, end in sorted((s, e) for s, e in windows.values() if e is not None):
        total += max(0, end - max(cursor, start))
        cursor = max(cursor, end)
    if pending:
        return total or None, "pending"
    return total, "ok"


def _shots(db, since: datetime, now: datetime) -> int | None:
    # The archive primary key (job_id, platform) survives receipt retries and retirement.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone():
        return 0
    total = 0
    for (raw,) in db.execute("""SELECT detail FROM studio_archives WHERE json_valid(detail)
            AND json_extract(detail,'$.archive_status') IN ('verified','retired')
            AND json_extract(detail,'$.render_backend')='digital_24g_wan22'"""):
        item = json.loads(raw)
        try:
            if not item.get("created_at") or not since <= metric_time(item["created_at"]) <= now:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        count = item.get("i2v_shots_count")
        if type(count) is not int or not 0 < count <= 1e12:
            return None
        if "motion_mode" in item:
            from .motion_review import required_shots
            if (item["motion_mode"] not in ("daily", "acceptance")
                    or count != required_shots(item.get("platform"), item["motion_mode"])):
                return None
        total += count
    return total


def gpu_month(db, path: Path | None, *, now: datetime | None = None) -> dict:
    now = (now or datetime.now(CST)).astimezone(CST)
    since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    seconds, status = _uptime(path, since.timestamp(), now.timestamp())
    return {
        "month": since.strftime("%Y-%m"),
        "uptime_s": round(seconds, 3) if seconds is not None else None,
        "gpu_cost_cny": round(seconds * 2.37 / 3600, 5) if seconds is not None else None,
        "i2v_shots_count": _shots(db, since, now),
        "billing_status": status,
    }
