"""Replay only private, approved preparation data. Never serialize a generator or GPU state."""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import control, progress

_SLOT = ContextVar("preparation", default=None)
_POLICY = "5.0.5"


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS studio_preparation (
        workflow_id TEXT, platform TEXT, context TEXT NOT NULL, payload TEXT, digest TEXT,
        PRIMARY KEY(workflow_id, platform))""")


def plan(slots, *, strategy, topic, sources, version, use_llm, mode, resume_from, accounts):
    """Validate the entire plan before any generative call, including a repair."""
    wid = control.workflow_id()
    if not wid:
        if resume_from or accounts:
            raise ValueError("checkpoint_requires_workflow")
        return slots, {}
    with control.transaction(write=True) as db:
        control.check(db)
        _table(db)
        requested = set(accounts or ())
        parent = {}
        done = set()
        if resume_from:
            row = db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (resume_from,)).fetchone()
            if not row or row["action"] != "all" or row["mode"] != mode or row["status"] not in (
                    "failed", "partial", "cancelled"):
                raise ValueError("checkpoint_parent_invalid")
            parent = {r["platform"]: r for r in db.execute(
                "SELECT * FROM studio_preparation WHERE workflow_id=?", (resume_from,))}
            if set(parent) != {s["platform"] for s in slots}:
                raise ValueError("checkpoint_incomplete")
            done = {p for p, item in json.loads(row["accounts_json"]).items() if item.get("ok")}
            done.update(i["platform"] for i in json.loads(row["result"] or "{}").get("items", []) if i.get("ok"))
            sent = {r[0] for r in db.execute("""WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT j.job_id FROM studio_workflow_jobs j JOIN family ON j.resume_from=family.id
                UNION SELECT j.resume_from FROM studio_workflow_jobs j JOIN family ON j.job_id=family.id
                    WHERE j.resume_from IS NOT NULL
            ) SELECT platform FROM studio_outbound
                WHERE workflow_id IN family AND kind IN ('draft','cloud') AND state!='reserved'""", (resume_from,))}
            if mode == "acceptance" and (done or sent):
                raise ValueError("checkpoint_delivery_exists")
            if mode == "daily" and (not requested or requested & (done | sent)):
                raise ValueError("select_only_undelivered")
            if not requested.issubset(parent):
                raise ValueError("checkpoint_account_unknown")
        selected, cached = [], {}
        for slot in slots:
            platform = slot["platform"]
            context = _encode(dict(policy=_POLICY, slot=slot, strategy=strategy["version"],
                                   plan_hash=_sha(_encode(strategy).encode()), topic=topic,
                                   source_hash=_sha(_encode([sources, version]).encode()), use_llm=use_llm))
            if parent:
                # A fresh preview may replace the topics just delivered by this parent.
                # A daily repair never consumes the unrequested accounts' checkpoints.
                if mode == "daily" and platform not in requested:
                    continue
                previous = parent[platform]
                if previous["context"] != context:
                    raise ValueError("checkpoint_stale")
                raw = previous["payload"]
                if raw:
                    if _sha((context + raw).encode()) != previous["digest"]:
                        raise ValueError("checkpoint_corrupt")
                    record = json.loads(raw)
                    for path, digest in record["assets"].items():
                        p = Path(path)
                        if p.is_symlink() or not p.is_file() or _sha(p.read_bytes()) != digest:
                            raise ValueError("checkpoint_asset_changed")
                    cached[platform] = record["payload"]
                elif requested and platform not in requested:
                    raise ValueError("checkpoint_missing")
            db.execute("INSERT INTO studio_preparation(workflow_id,platform,context) VALUES (?,?,?)",
                       (wid, platform, context))
            selected.append(slot)
        return selected, cached


@contextmanager
def bind(platform, cached):
    marker = _SLOT.set((platform, cached.get(platform)))
    try:
        yield
    finally:
        _SLOT.reset(marker)


def restore():
    slot = _SLOT.get()
    if slot and slot[1] is not None:
        progress.emit("checkpoint", platform=slot[0], state="revalidating")
        return slot[1]
    return None


def save(payload, *, assets=()):
    slot = _SLOT.get()
    if slot is None or not control.workflow_id():
        return
    platform, previous = slot
    raw = _encode(dict(payload=payload, assets={str(p): _sha(p.read_bytes()) for p in assets}))
    with control.transaction(write=True) as db:
        control.check(db)
        key = control.workflow_id(), platform
        context = db.execute("SELECT context FROM studio_preparation WHERE workflow_id=? AND platform=?", key).fetchone()[0]
        db.execute("UPDATE studio_preparation SET payload=?,digest=? WHERE workflow_id=? AND platform=?",
                   (raw, _sha((context + raw).encode()), *key))
        progress.append(db, key[0], "checkpoint", platform=platform, state="revalidated" if previous else "saved")
