"""Day and night share one frozen, verified selection, never a second rolling preview."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta
import json
import re
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import control, topic_selection as topics
from .accounts import MAX_GPU_FILMS, VIDEO
from .delivery import CST


_WAKE_WINDOW = ContextVar("studio_nightly_wake_window", default=None)


def _end(at, hour=6):
    # Use civil time across spring and autumn offset changes.
    day = at.date() + timedelta(days=int(at.hour >= 18))
    return datetime.combine(day, time(hour), at.tzinfo).timestamp()


@contextmanager
def wake_window(params):
    """Bind the last permissible *start* to this confirmed video batch, never to other clients."""
    if params.get("production_part") != "videos":
        # Even if a future generator misclassifies a CPU stage, it cannot wake a card.
        if params.get("production_part") == "articles":
            marker = _WAKE_WINDOW.set((0, 0, 0, 0))
            try:
                yield
            finally:
                _WAKE_WINDOW.reset(marker)
        else:
            yield
        return
    if params.get("schedule_due") is None:
        day = date.fromisoformat(params["plan_date"]) + timedelta(days=1)
        at = datetime.combine(day, time(2), CST)
    else:
        at = datetime.fromtimestamp(params["schedule_due"], ZoneInfo(params["schedule_timezone"]))
    # A legacy slot may contain both story accounts. The hard stop applies
    # even if a caller tries the previous schema without a compute split.
    count = len(params.get("schedule_gpu", ())) or 2
    marker = _WAKE_WINDOW.set((at.timestamp(), _end(at, 5), _end(at), count))
    try:
        yield
    finally:
        _WAKE_WINDOW.reset(marker)


def may_wake(budget=None):
    interval = _WAKE_WINDOW.get()
    if interval is None:
        return True
    due, cutoff, end, count = interval
    now = datetime.now(CST).timestamp()
    if not due <= now < cutoff:
        return False
    # Daily mode, one required shot per scheduled account. Include cold startup,
    # render, review, cleanup and a separate watchdog reserve after release.
    minimum = 480 + count * (42 + 95 + 30) + 60
    return (budget is None or budget >= minimum) and now + (budget or 2700) + 410 <= end


def claim_film(config, platform, topic, *, commit=True):
    """Count one GPU film against its batch and, from 18:00 to 06:00 Beijing time, against the night.

    Every route ends here: calendar, shared brief, approved topic, reserve, retry and single film.
    A claim is never returned. Only the same film of the same workflow may pass again.
    """
    workflow = control.workflow_id() or uuid4().hex
    now = datetime.now(CST)
    night = (now - timedelta(hours=6)).date().isoformat() if now.hour >= 18 or now.hour < 6 else ""
    with closing(sqlite3.connect(str(config.db_path), timeout=15)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS studio_gpu_films (
            id TEXT PRIMARY KEY, batch TEXT NOT NULL, night TEXT NOT NULL, platform TEXT NOT NULL, created_at TEXT NOT NULL)""")
        batch = config.confirmed_plan or _first_workflow(db, workflow)
        key = topics.digest([workflow, platform, topic])
        if db.execute("SELECT 1 FROM studio_gpu_films WHERE id=?", (key,)).fetchone():
            return True
        for field, value in (("batch", batch), ("night", night)):
            if value and db.execute(f"SELECT COUNT(*) FROM studio_gpu_films WHERE {field}=?",
                                    (value,)).fetchone()[0] >= MAX_GPU_FILMS:
                return False
        if commit:
            db.execute("INSERT INTO studio_gpu_films VALUES (?,?,?,?,?)",
                       (key, batch, night, platform, now.isoformat(timespec="seconds")))
        return True


def _first_workflow(db, workflow):
    """A resumed job belongs to the batch that it repairs."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_workflow_jobs'").fetchone():
        for _ in range(20):
            row = db.execute("SELECT resume_from FROM studio_workflow_jobs WHERE job_id=?", (workflow,)).fetchone()
            if not row or not row[0]:
                break
            workflow = row[0]
    return workflow


def normalize(request, params, mode):
    names = {"production_part", "plan_date", "schedule_id"}
    timing = {"schedule_due", "schedule_timezone"}
    split = {"schedule_policy", "schedule_gpu"}
    if not (names | timing | split).intersection(params):
        return
    if (not names <= params.keys() or mode != "daily" or "plan_digest" not in request
            or request.get("resume_from") or request["topic"] or not request["use_llm"]
            or not params.get("client_request_id") or params["production_part"] not in ("articles", "videos")
            or not isinstance(params["schedule_id"], str)
            or not re.fullmatch(r"night-[0-9a-f]{32}", params["schedule_id"])
            or not isinstance(params["plan_date"], str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", params["plan_date"])):
        raise topics.SelectionError("invalid_schedule")
    if split.intersection(params):
        gpu, policy = params.get("schedule_gpu"), params.get("schedule_policy")
        if (policy not in ("split", "night") or not timing <= params.keys() or not isinstance(gpu, list)
                or any(p not in VIDEO for p in gpu)
                or len(set(gpu)) != len(gpu) or (params["production_part"] == "videos" and not gpu)):
            raise topics.SelectionError("invalid_schedule")
        request.update(schedule_policy=policy, schedule_gpu=sorted(gpu))
    if timing.intersection(params):
        due, zone = params.get("schedule_due"), params.get("schedule_timezone")
        if (type(due) is not int or due % 60 or not 0 < due < 253402214400
                or zone not in ("America/Los_Angeles", "Asia/Shanghai")):
            raise topics.SelectionError("invalid_schedule")
        request.update(schedule_due=due, schedule_timezone=zone)
    request.update(production_part=params["production_part"], plan_date=params["plan_date"],
                   schedule_id=topics.digest(params["schedule_id"]))


def window(part, plan_date, schedule_due=None, schedule_timezone=None, policy=None):
    now = datetime.now(CST)
    try:
        day = date.fromisoformat(plan_date)
    except ValueError:
        raise topics.SelectionError("invalid_schedule") from None
    if schedule_due is not None:
        # The editorial date remains in Beijing. The confirmed instant may occur on
        # that same date, particularly for the Los Angeles midnight window.
        try:
            at = datetime.fromtimestamp(schedule_due, ZoneInfo(schedule_timezone))
        except (ZoneInfoNotFoundError, OSError, OverflowError, ValueError, TypeError):
            raise topics.SelectionError("invalid_schedule") from None
        if (6 <= at.hour < 18 or at.fold or at.utcoffset() != at.replace(fold=1).utcoffset()
                or not 0 <= (at.astimezone(CST).date() - day).days <= 2):
            raise topics.SelectionError("invalid_schedule")
        if at.hour == 5 or at.hour == 4 and at.minute > 55:
            raise topics.SelectionError("invalid_night_slot")
        elapsed = now.timestamp() - schedule_due
        if policy:
            if part == "articles" and policy == "split":
                if day == now.date() and -25*3600 <= elapsed < 15*60:
                    return day
            elif elapsed >= 0 and now.timestamp() < _end(at, 5):
                return day
            raise topics.SelectionError("outside_nightly_window")
        if part == "articles" and day == now.date() and -25*3600 <= elapsed < 15*60:
            return day
        if part == "videos" and 0 <= elapsed < 15*60 and now.timestamp() < _end(at, 5):
            return day
        raise topics.SelectionError("outside_nightly_window")
    # Existing registrations without a frozen instant retain their original window.
    if part == "articles" and day == now.date():
        return day
    if (part == "videos" and day + timedelta(days=1) == now.date()
            and now.hour == 2 and now.minute < 15):
        return day
    raise topics.SelectionError("outside_nightly_window")


def _binding(scope, params):
    fields = [scope, params["plan_date"], params["plan_digest"], params.get("account_overrides") or {}]
    if params.get("schedule_due") is not None:
        fields.extend((params["schedule_due"], params["schedule_timezone"]))
    if params.get("schedule_policy"):
        fields.extend((params["schedule_policy"], params["schedule_gpu"]))
    return topics.digest(fields)


def bind(db, config, scope, params, job_id, slots):
    """Run only in the submit transaction, after replay and cancellation checks."""
    part = params["production_part"]
    day = window(part, params["plan_date"], params.get("schedule_due"), params.get("schedule_timezone"),
                 params.get("schedule_policy"))
    key, binding = params["schedule_id"], _binding(scope, params)
    db.execute("""CREATE TABLE IF NOT EXISTS studio_nightly (
        id TEXT PRIMARY KEY, binding TEXT NOT NULL, slots TEXT NOT NULL,
        day_job TEXT UNIQUE NOT NULL, night_job TEXT UNIQUE, night_date TEXT UNIQUE)""")
    if part == "articles":
        if not db.execute("INSERT OR IGNORE INTO studio_nightly VALUES(?,?,?,?,NULL,NULL)",
                          (key, binding, json.dumps(slots, ensure_ascii=False), job_id)).rowcount:
            raise topics.SelectionError("schedule_already_bound")
        return
    row = db.execute("""SELECT n.slots FROM studio_nightly n JOIN studio_workflow_jobs j ON j.job_id=n.day_job
        WHERE n.id=? AND n.binding=? AND n.night_job IS NULL AND j.status IN ('succeeded','partial','failed')
        AND j.cancel_requested_at IS NULL AND j.reconcile_reason IS NULL""", (key, binding)).fetchone()
    if not row:
        raise topics.SelectionError("schedule_not_ready")
    if not db.execute("UPDATE OR IGNORE studio_nightly SET night_job=?,night_date=? WHERE id=? AND night_job IS NULL",
                      (job_id, day.isoformat(), key)).rowcount:
        raise topics.SelectionError("nightly_batch_already_bound")


def snapshot(ledger, key, job_id, part, plan_date, scope, plan_digest, overrides,
             schedule_due=None, schedule_timezone=None, schedule_policy=None, schedule_gpu=None):
    window(part, plan_date, schedule_due, schedule_timezone, schedule_policy)
    expected = _binding(scope, dict(plan_date=plan_date, plan_digest=plan_digest, account_overrides=overrides,
                                    schedule_due=schedule_due, schedule_timezone=schedule_timezone,
                                    schedule_policy=schedule_policy, schedule_gpu=schedule_gpu))
    with ledger._tx() as db:
        row = db.execute("SELECT day_job,night_job,slots FROM studio_nightly WHERE id=? AND binding=?",
                         (key, expected)).fetchone()
        if not row or not job_id or row[int(part == "videos")] != job_id:
            raise topics.SelectionError("schedule_not_authorized")
        return json.loads(row[2])


def verify_history(config, slots, overrides):
    from contextlib import closing
    from sqlite3 import Error
    try:
        with closing(topics._read_db(config.db_path)) as db:
            for slot in slots:
                name = slot["platform"]
                if topics._pending(db, name):
                    raise topics.SelectionError("reconcile_required")
                if topics._duplicate(db, config, name, overrides.get(name, [slot["topic"]])[0]):
                    raise topics.SelectionError("duplicate_draft")
    except (OSError, Error) as exc:
        raise topics.SelectionError("prior_draft_unverifiable") from exc


def fresh_reserves(config, backups):
    """Drop a newly delivered reserve, never silently substitute an unapproved one."""
    keep = []
    for reserve in backups:
        try:
            verify_history(config, [reserve], {})
        except topics.SelectionError:
            continue
        keep.append(reserve)
    return keep
