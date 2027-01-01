"""Pilot spending gate. Reserve the worst possible price, in whole fen, before a paid request leaves.

Off unless STUDIO_PILOT_ID is set. Prices are static and come only from the owner's price file:

    {"<provider>:<model>": {"input_fen_per_mtok": 700, "output_fen_per_mtok": 2800,
                            "max_output_tokens": 6000, "image_tokens": 2500},
     "image:<route>": {"per_call_fen": 30}}

A reservation is never refunded. A reply with token usage is settled at its actual price. Anything
else (timeout, refusal, crash) keeps the full worst case as ``unconfirmed_hold``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

PILOT_CAP_FEN = 3000
ITEM_CAP_FEN = 800
_OVERHEAD_TOKENS = 1000  # role markers, JSON schema and provider-side wrapping

_SCHEMA = """CREATE TABLE IF NOT EXISTS studio_budget (
    id TEXT PRIMARY KEY, pilot_id TEXT NOT NULL, item TEXT NOT NULL, route TEXT NOT NULL,
    workflow_id TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL, worst_fen INTEGER NOT NULL CHECK(worst_fen >= 0),
    settled_fen INTEGER, status TEXT NOT NULL CHECK(status IN ('inflight','settled','unconfirmed_hold')),
    created_at TEXT NOT NULL)"""


class BudgetBlocked(RuntimeError):
    """No request was sent. Deliberately not a ValueError or OSError, which the clients retry or skip."""


def enabled(config) -> bool:
    pilot = getattr(config, "pilot_id", "")
    return isinstance(pilot, str) and bool(pilot)


def for_item(config, platform, topic, topic_version=""):
    """Bind one work to its own ceiling. An approved card keeps its identity across versions and titles."""
    if not enabled(config) or config.pilot_item:
        return config
    card = re.fullmatch(r"topic-(.+)-v\d+", topic_version or "")
    subject = "card:" + card[1] if card else re.sub(
        r"[\W_]+", "", unicodedata.normalize("NFKC", topic).casefold())
    return replace(config, pilot_item=hashlib.sha256(f"{platform}\n{subject}".encode()).hexdigest()[:16])


def _whole(value, low=0):
    return type(value) is int and low <= value <= 10**9


def price(config, route) -> dict | None:
    """A complete static price, or None. Zero must be stated explicitly by the owner."""
    try:
        row = json.loads(Path(config.pilot_prices_file).expanduser().read_text(encoding="utf-8"))[route]
        if set(row) == {"per_call_fen"} and _whole(row["per_call_fen"]):
            return row
        if ({"input_fen_per_mtok", "output_fen_per_mtok", "max_output_tokens"} <= set(row)
                <= {"input_fen_per_mtok", "output_fen_per_mtok", "max_output_tokens", "image_tokens"}
                and all(_whole(row[k]) for k in row) and row["max_output_tokens"] >= 1):
            return row
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _token_cost(row, tokens_in, tokens_out):
    return math.ceil((tokens_in * row["input_fen_per_mtok"] + tokens_out * row["output_fen_per_mtok"]) / 1_000_000)


def _identity(pid):
    """A process id alone can be reused after a crash. Its start time cannot."""
    try:
        return f"{pid}:" + Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        try:
            os.kill(pid, 0)
            return f"{pid}:"
        except PermissionError:
            return f"{pid}:"
        except OSError:
            return ""


def _connect(config):
    db = sqlite3.connect(str(config.db_path), timeout=15)
    db.row_factory = sqlite3.Row
    return db


class Hold:
    def __init__(self, config, key, row, worst):
        self._config, self._key, self._price, self.worst_fen = config, key, row, worst

    @property
    def max_output_tokens(self):
        return self._price["max_output_tokens"]

    def settle(self, tokens_in=0, tokens_out=0):
        """Without reported usage the worst case stands."""
        if "per_call_fen" in self._price or not tokens_in or not tokens_out:
            actual = self.worst_fen
        else:
            actual = _token_cost(self._price, tokens_in, tokens_out)
        self._finish("settled", actual)

    def _finish(self, status, actual=None):
        with closing(_connect(self._config)) as db, db:
            db.execute("UPDATE studio_budget SET status=?,settled_fen=? WHERE id=? AND status='inflight'",
                       (status, actual, self._key))


@contextmanager
def outbound(config, route, *, text="", images=0):
    """Wrap exactly one physical paid request. Yields None outside a pilot."""
    if not enabled(config):
        yield None
        return
    row = price(config, route)
    if row is None or (images and "per_call_fen" not in row and not row.get("image_tokens")):
        raise BudgetBlocked("unpriced_model_blocked")
    # No tokenizer emits more tokens than the text has UTF-8 bytes.
    worst = row["per_call_fen"] if "per_call_fen" in row else _token_cost(
        row, len(text.encode()) + _OVERHEAD_TOKENS + images * row.get("image_tokens", 0), row["max_output_tokens"])
    hold = _reserve(config, route, row, worst)
    try:
        yield hold
    finally:
        # A no-op after settle(). Every other outcome might have been billed.
        hold._finish("unconfirmed_hold")


def _reserve(config, route, row, worst):
    from .control import workflow_id
    Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
    key = uuid.uuid4().hex
    with closing(_connect(config)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SCHEMA)
        for item in db.execute("SELECT id,owner FROM studio_budget WHERE status='inflight'").fetchall():
            if _identity(int(item["owner"].split(":")[0])) != item["owner"]:
                db.execute("UPDATE studio_budget SET status='unconfirmed_hold' WHERE id=?", (item["id"],))
        item = config.pilot_item or "unattributed"
        spent = """SELECT COALESCE(SUM(COALESCE(settled_fen, worst_fen)), 0) FROM studio_budget WHERE pilot_id=?"""
        if db.execute(spent, (config.pilot_id,)).fetchone()[0] + worst > PILOT_CAP_FEN:
            raise BudgetBlocked("pilot_budget_exhausted")
        if db.execute(spent + " AND item=?", (config.pilot_id, item)).fetchone()[0] + worst > ITEM_CAP_FEN:
            raise BudgetBlocked("item_budget_exhausted")
        db.execute("INSERT INTO studio_budget VALUES (?,?,?,?,?,?,?,NULL,'inflight',?)",
                   (key, config.pilot_id, item, route, workflow_id() or "", _identity(os.getpid()), worst,
                    datetime.now(timezone.utc).isoformat(timespec="seconds")))
    return Hold(config, key, row, worst)


def report(config) -> dict:
    """Read-only totals for the operator."""
    try:
        with closing(_connect(config)) as db:
            rows = db.execute("""SELECT item,status,COUNT(*) AS calls,SUM(COALESCE(settled_fen,worst_fen)) AS fen
                FROM studio_budget WHERE pilot_id=? GROUP BY item,status""", (config.pilot_id,)).fetchall()
    except sqlite3.Error:
        rows = []
    return dict(pilot_id=config.pilot_id, cap_fen=PILOT_CAP_FEN, used_fen=sum(r["fen"] for r in rows),
                rows=[dict(r) for r in rows])
