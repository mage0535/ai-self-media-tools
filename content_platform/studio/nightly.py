"""Day and night share one frozen, verified selection, never a second rolling preview."""
from datetime import date, datetime, timedelta
import json
import re

from . import topic_selection as topics
from .delivery import CST


def normalize(request, params, mode):
    names = {"production_part", "plan_date", "schedule_id"}
    if not names.intersection(params):
        return
    if (not names <= params.keys() or mode != "daily" or "plan_digest" not in request
            or request.get("resume_from") or request["topic"] or not request["use_llm"]
            or not params.get("client_request_id") or params["production_part"] not in ("articles", "videos")
            or not isinstance(params["schedule_id"], str)
            or not re.fullmatch(r"night-[0-9a-f]{32}", params["schedule_id"])
            or not isinstance(params["plan_date"], str)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", params["plan_date"])):
        raise topics.SelectionError("invalid_schedule")
    request.update(production_part=params["production_part"], plan_date=params["plan_date"],
                   schedule_id=topics.digest(params["schedule_id"]))


def window(part, plan_date):
    now = datetime.now(CST)
    day = date.fromisoformat(plan_date)
    if part == "articles" and day == now.date():
        return day
    if (part == "videos" and day + timedelta(days=1) == now.date()
            and now.hour == 2 and now.minute < 15):
        return day
    raise topics.SelectionError("outside_nightly_window")


def _binding(scope, params):
    return topics.digest([scope, params["plan_date"], params["plan_digest"], params.get("account_overrides") or {}])


def bind(db, config, scope, params, job_id, slots):
    """Run only in the submit transaction, after replay and cancellation checks."""
    part = params["production_part"]
    day = window(part, params["plan_date"])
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


def snapshot(ledger, key, job_id, part, plan_date, scope, plan_digest, overrides):
    window(part, plan_date)
    expected = _binding(scope, dict(plan_date=plan_date, plan_digest=plan_digest, account_overrides=overrides))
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
