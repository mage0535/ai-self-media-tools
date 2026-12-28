"""Cooperative work ownership. No remote calls while a ledger transaction is open."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar

from . import progress

_EXPIRED = ContextVar("browser_dispatch_expired", default=None)


class Cancelled(BaseException):
    """Must propagate across per-title retry handlers and unwind their finally blocks."""


def workflow_id():
    binding = progress._CURRENT.get()
    return binding[1] if binding else None


@contextmanager
def transaction(*, write=False):
    binding = progress._CURRENT.get()
    if not binding:
        yield None
        return
    path, _ = binding
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=3)) as db, db:
        db.row_factory = sqlite3.Row
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


def _live(db):
    expired = _EXPIRED.get()
    if expired and expired.is_set():
        return False
    wid = workflow_id()
    if not wid:
        return True
    row = db.execute("""SELECT status,owner,cancel_requested_at,reconcile_reason
                        FROM studio_workflow_jobs WHERE job_id=?""", (wid,)).fetchone()
    return bool(row and row["status"] == "running" and row["owner"] == os.getpid()
                and not row["cancel_requested_at"] and not row["reconcile_reason"])


def requested():
    with transaction() as db:
        return not _live(db)


def check(db=None):
    if not (_live(db) if db is not None else not requested()):
        raise Cancelled()


def guard_browser(fn, expired):
    @progress.wrap
    def guarded(browser):
        marker = _EXPIRED.set(expired)
        try:
            check()
            return fn(browser)
        finally:
            _EXPIRED.reset(marker)
    return guarded


def require_reconcile(reason):
    with transaction(write=True) as db:
        if db:
            db.execute("""UPDATE studio_workflow_jobs SET reconcile_reason=COALESCE(reconcile_reason,?)
                          WHERE job_id=? AND status='running'""", (reason, workflow_id()))


def account(platform, **fields):
    """Persist a small recovery summary even if cancellation interrupts the outer loop."""
    with transaction(write=True) as db:
        if not db:
            return
        wid = workflow_id()
        row = db.execute("SELECT accounts_json FROM studio_workflow_jobs WHERE job_id=? AND status='running'",
                         (wid,)).fetchone()
        if row:
            accounts = json.loads(row[0])
            accounts.setdefault(platform, {"platform": platform}).update(fields)
            db.execute("UPDATE studio_workflow_jobs SET accounts_json=? WHERE job_id=?",
                       (json.dumps(accounts), wid))


def prepare_ledger(db):
    db.execute("""CREATE TABLE IF NOT EXISTS studio_cancel_requests(
        request_key TEXT PRIMARY KEY, submit_key TEXT NOT NULL, workflow_id TEXT, created_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS studio_outbound(
        kind TEXT, identity TEXT, workflow_id TEXT, platform TEXT, state TEXT, manifest TEXT,
        PRIMARY KEY(kind, identity))""")


def reserve(db, key, platform):
    if workflow_id():
        check(db)
        db.execute("INSERT INTO studio_outbound VALUES ('draft',?,?,?,'reserved',NULL)",
                   (key, workflow_id(), platform))


_DRAFT = ContextVar("draft_to_send", default=None)


@contextmanager
def draft(key):
    marker = _DRAFT.set(key)
    try:
        yield
    finally:
        _DRAFT.reset(marker)


def before_write():
    key = _DRAFT.get()
    if key and workflow_id():
        begin_send("draft", key)
    else:
        check()


def begin_send(kind, key, *, manifest=None):
    """Linearization point. A request already in flight is never assumed unsent."""
    with transaction(write=True) as db:
        check(db)
        if db is None:
            return
        if kind == "draft":
            if not db.execute("""UPDATE studio_outbound SET state='sending'
                WHERE kind='draft' AND identity=? AND workflow_id=? AND state IN ('reserved','sending')""",
                              (key, workflow_id())).rowcount:
                raise RuntimeError("draft_not_reserved")
        else:
            db.execute("INSERT INTO studio_outbound VALUES ('cloud',?,?,?,'sending',?)",
                       (key, workflow_id(), manifest["folder"].split("/")[0], json.dumps(manifest)))


def settle(db, key, *, kind="draft"):
    # Independent readback may also be performed later outside a workflow.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='studio_outbound'").fetchone():
        db.execute("UPDATE studio_outbound SET state='verified' WHERE identity=? AND kind=?", (key, kind))


def resolve_verified_draft(db, key):
    """A later independent readback can close the last ambiguity, never resume the old run."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='studio_outbound'").fetchone():
        return
    row = db.execute("""SELECT j.job_id,j.cancel_requested_at FROM studio_workflow_jobs j
        JOIN studio_outbound o ON o.workflow_id=j.job_id WHERE o.kind='draft' AND o.identity=?
        AND j.status='reconcile_required' AND j.error='unconfirmed_delivery' AND j.reconcile_reason IS NULL
        AND NOT EXISTS (SELECT 1 FROM studio_outbound u WHERE u.workflow_id=j.job_id AND u.state!='verified')
        AND NOT EXISTS (SELECT 1 FROM studio_outbound d LEFT JOIN studio_draft_proofs p
          ON d.identity=p.fingerprint WHERE d.workflow_id=j.job_id AND d.kind='draft' AND p.fingerprint IS NULL)
        """, (key,)).fetchone()
    if row:
        state = "cancelled" if row[1] else "interrupted"
        db.execute("""UPDATE studio_workflow_jobs SET status=?,error='reconciled_read_only',
                     result=json_set(COALESCE(result,'{}'),'$.outcome',?)
                     WHERE job_id=? AND status='reconcile_required'""", (state, state, row[0]))
        progress.append(db, row[0], "draft_readback", state="reconciled_read_only")


def close_outbound(db, wid):
    """Only a reservation still in 'reserved' can be removed after its worker is fenced."""
    for row in db.execute("""SELECT identity FROM studio_outbound WHERE kind='draft'
                             AND workflow_id=? AND state='reserved'""", (wid,)).fetchall():
        db.execute("DELETE FROM studio_draft_intents WHERE fingerprint=? AND external_id IS NULL", (row[0],))
        db.execute("DELETE FROM studio_draft_signatures WHERE fingerprint=?", (row[0],))
        db.execute("DELETE FROM studio_outbound WHERE kind='draft' AND identity=?", (row[0],))
    return bool(db.execute("SELECT 1 FROM studio_outbound WHERE workflow_id=? AND state='sending'",
                           (wid,)).fetchone())
