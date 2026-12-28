"""Indexed SQLite ledger with metric UPSERT, file-based cookie health checks, and 4-metric digest."""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import StudioConfig
from .runtime import get_logger

_LOG = get_logger("studio.ledger")

QR_CHECKS = ("trusted_source_verified", "image_integrity_verified", "qr_destination_verified")

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA cache_size=-8000;
CREATE TABLE IF NOT EXISTS studio_jobs (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    pillar TEXT NOT NULL,
    status TEXT NOT NULL,
    bundle_dir TEXT NOT NULL DEFAULT '',
    gate_passed INTEGER NOT NULL DEFAULT 0,
    gate_score INTEGER NOT NULL DEFAULT 0,
    blocker TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_deliveries (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    external_id TEXT NOT NULL DEFAULT '',
    artifact_path TEXT NOT NULL DEFAULT '',
    remote_path TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_metrics (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    views INTEGER NOT NULL DEFAULT 0,
    likes INTEGER NOT NULL DEFAULT 0,
    saves INTEGER NOT NULL DEFAULT 0,
    comments INTEGER NOT NULL DEFAULT 0,
    shares INTEGER NOT NULL DEFAULT 0,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_finops (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""

_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_deliveries_created_plat ON studio_deliveries(created_at, platform);
CREATE INDEX IF NOT EXISTS idx_finops_created ON studio_finops(created_at);
CREATE TABLE IF NOT EXISTS studio_metric_daily (
    metric_id TEXT NOT NULL, day TEXT NOT NULL, recorded_at TEXT NOT NULL,
    snapshot TEXT NOT NULL, PRIMARY KEY(metric_id, day)
);
CREATE INDEX IF NOT EXISTS idx_metric_day ON studio_metric_daily(day);
CREATE TABLE IF NOT EXISTS studio_strategies (
    version INTEGER PRIMARY KEY, week_start TEXT NOT NULL, effective_at TEXT NOT NULL,
    source TEXT NOT NULL, strategy TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_strategy_week ON studio_strategies(week_start);
"""

_DIMENSIONS = ("pillar", "content_style", "title_pattern")
_COUNTS = ("views", "likes", "saves", "comments", "shares")
_METRIC_FIELDS = (*_COUNTS, "completion_rate")
_CST = timezone(timedelta(hours=8))


def metric_time(value: str | None = None) -> datetime:
    """Normalize ISO timestamps. A naive date is a Beijing calendar date."""
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=_CST)).astimezone(timezone.utc)


def metric_score(row: dict[str, Any]) -> float:
    """Keep the original rewards, plus up to five points for completion."""
    factors = (0.02, 1, 2.5, 2, 3, 0.05)
    return round(sum(float(row.get(key) or 0) * factor for key, factor in zip(_METRIC_FIELDS, factors)), 4)


def pillar_weights(rows: list[dict[str, Any]]) -> dict[str, float]:
    buckets: dict[str, list[float]] = {}
    for row in rows:
        buckets.setdefault(row["pillar"], []).append(metric_score(row))
    if not buckets:
        return {}
    mean = sum(sum(v) for v in buckets.values()) / len(rows)
    return {k: round(max(-4.0, min(6.0, (sum(v) / len(v) / mean - 1) * 5)), 2) if mean else 0.0
            for k, v in buckets.items()}


def _daily(conn: sqlite3.Connection, row: dict[str, Any]) -> bool:
    day = metric_time(row["recorded_at"]).astimezone(_CST).date().isoformat()
    change = conn.execute(
        """INSERT INTO studio_metric_daily(metric_id,day,recorded_at,snapshot) VALUES (?,?,?,?)
           ON CONFLICT(metric_id,day) DO UPDATE SET snapshot=excluded.snapshot,recorded_at=excluded.recorded_at
           WHERE excluded.recorded_at >= studio_metric_daily.recorded_at
             AND excluded.snapshot != studio_metric_daily.snapshot""",
        (row["id"], day, row["recorded_at"], json.dumps(row, ensure_ascii=False, sort_keys=True)),
    )
    return bool(change.rowcount)


def _other_delivery(conn: sqlite3.Connection, platform: str, title: str, job_id: str) -> bool:
    """Check title ambiguity against the same archived and legacy works as the panel."""
    archives = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone()
    if archives and conn.execute("""SELECT 1 FROM studio_archives WHERE platform=? AND json_valid(detail)
            AND json_extract(detail,'$.title')=? AND job_id<>? LIMIT 1""", (platform, title, job_id)).fetchone():
        return True
    # The v3.0 job topic is displayed only when there is no newer archive for this receipt.
    exclude = """AND NOT EXISTS (SELECT 1 FROM studio_archives a
                 WHERE a.platform=d.platform AND a.job_id=d.job_id)""" if archives else ""
    return bool(conn.execute(f"""SELECT 1 FROM studio_deliveries d JOIN studio_jobs j ON j.id=d.job_id
           WHERE d.platform=? AND j.topic=? AND d.job_id<>?
           AND d.status IN ('draft_saved','manual_pack_ready','blocked') {exclude} LIMIT 1""",
                             (platform, title, job_id)).fetchone())


def _archive_dimensions(conn: sqlite3.Connection, platform: str, job_id: str, title: str) -> dict[str, str]:
    """Only attribute an observation to an unambiguous delivered work."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone():
        return {}
    rows = conn.execute(
        """SELECT job_id,detail FROM studio_archives WHERE platform=? AND json_valid(detail)
           AND CASE WHEN ? != '' THEN job_id=? ELSE json_extract(detail,'$.title')=? END LIMIT 2""",
        (platform, job_id, job_id, title),
    ).fetchall()
    if len(rows) != 1 or (not job_id and _other_delivery(conn, platform, title, rows[0]["job_id"])):
        return {}
    info = json.loads(rows[0]["detail"])
    if not isinstance(info, dict):
        return {}
    return {"job_id": rows[0]["job_id"], **{k: str(info.get(k) or "") for k in ("title", *_DIMENSIONS)}}


def _save_fields(conn: sqlite3.Connection, row: dict[str, Any], fields) -> None:
    """Do not let a partial refresh advance the observation time of an omitted counter."""
    conn.executemany(
        """INSERT INTO studio_metric_fields(metric_id, field, recorded_at, value) VALUES (?,?,?,?)
           ON CONFLICT(metric_id,field) DO UPDATE SET recorded_at=excluded.recorded_at,value=excluded.value
           WHERE excluded.recorded_at >= studio_metric_fields.recorded_at""",
        ((row["id"], key, row["recorded_at"], row[key]) for key in fields),
    )


def _migrate_field_times(conn: sqlite3.Connection) -> None:
    """Keep v3/v4 work totals and daily history intact. Backfill only dated evidence."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_metric_fields'").fetchone():
        return
    conn.execute("""CREATE TABLE studio_metric_fields (
        metric_id TEXT NOT NULL, field TEXT NOT NULL, recorded_at TEXT NOT NULL, value NUMERIC NOT NULL,
        PRIMARY KEY(metric_id,field)) WITHOUT ROWID""")
    previous = {}
    for entry in conn.execute("SELECT metric_id,snapshot FROM studio_metric_daily ORDER BY metric_id,day"):
        row = json.loads(entry["snapshot"])
        if row["id"] != previous.get("id"):
            previous = {"id": row["id"]}
        # Older partial imports copied earlier counts into the daily snapshot. Only
        # a first measurement or a changed value proves freshness in that format.
        values = {k: row[k] for k in row["observed"].split(",") if k in _METRIC_FIELDS
                  and row.get(k) is not None and (row.get("source") == "legacy" or previous.get(k) != row[k])}
        if values:
            _save_fields(conn, row, values)
            previous.update(values)
    # Rows from older installations with no daily history still carry a dated observation.
    for raw in conn.execute("""SELECT m.* FROM studio_metrics m WHERE NOT EXISTS
                              (SELECT 1 FROM studio_metric_daily d WHERE d.metric_id=m.id)"""):
        row = dict(raw)
        _save_fields(conn, row, (k for k in row["observed"].split(",")
                                 if k in _METRIC_FIELDS and row.get(k) is not None))


def _migrate_metrics(conn: sqlite3.Connection) -> None:
    """Add v3.1 fields in one transaction and seed history only from actual observations."""
    conn.execute("BEGIN IMMEDIATE")
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(studio_metrics)")}
    if "metric_key" not in columns:
        from .sources import _infer_pillar

        for name in (*_DIMENSIONS, "source", "external_id", "metric_key", "observed"):
            conn.execute(f"ALTER TABLE studio_metrics ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE studio_metrics ADD COLUMN completion_rate REAL")
        # Existing v3.0 snapshots have title identity only. Preserve older collisions as history.
        conn.execute("DROP INDEX IF EXISTS idx_metrics_plat_title")
        keys: dict[tuple[str, str], str] = {}
        rows = conn.execute("""SELECT m.*, j.pillar AS job_pillar FROM studio_metrics m
                              LEFT JOIN studio_jobs j ON j.id=m.job_id ORDER BY m.recorded_at DESC,m.id DESC""").fetchall()
        for raw in rows:
            row = dict(raw)
            key = "job:" + row["job_id"] if row["job_id"] else "title:" + row["title"]
            item = (row["platform"], key)
            mid = keys.setdefault(item, row["id"])
            row.update(pillar=row.pop("job_pillar") or _infer_pillar(row["title"]), content_style="unknown",
                       title_pattern="unknown", source="legacy", observed=",".join(sorted(_COUNTS)),
                       metric_key=key)
            row["recorded_at"] = metric_time(row["recorded_at"]).isoformat(timespec="seconds")
            conn.execute("""UPDATE studio_metrics SET pillar=:pillar, content_style=:content_style,
                            title_pattern=:title_pattern,source=:source,observed=:observed,
                            metric_key=:metric_key,recorded_at=:recorded_at WHERE id=:id""", row)
            if mid != row["id"]:
                # Some installations predate the unique index. Keep the exact old row,
                # including observations superseded on the very same day.
                conn.execute("""CREATE TABLE IF NOT EXISTS studio_metric_legacy_duplicates(
                                id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)""")
                conn.execute("INSERT INTO studio_metric_legacy_duplicates VALUES(?,?)",
                             (row["id"], json.dumps(dict(raw), ensure_ascii=False)))
                conn.execute("DELETE FROM studio_metrics WHERE id=?", (row["id"],))
                row["id"] = mid
            _daily(conn, row)
    _migrate_field_times(conn)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_metric_work ON studio_metrics(platform, metric_key)")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_metric_dimensions
                    ON studio_metrics(platform,pillar,content_style,title_pattern,recorded_at)""")


_INIT_LOCK = threading.Lock()
_INIT_SEEN: dict[str, int] = {}
_COOKIE_DAYS_RE = re.compile(r"(?:(?P<platform>[A-Za-z0-9_-]+)\s*[:=].*?(?P<days>\d+(?:\.\d+)?)\s*(?:d|day|days|天))")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StudioLedger:
    """SQLite store for Studio jobs, deliveries, FinOps telemetry, and deduplicated post metrics."""

    def __init__(self, db_path: Path | str, *, persistent: bool = False) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._persistent = persistent
        self._conn_lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._ensure_initialized()

    def _open_raw(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _ensure_initialized(self) -> None:
        key = str(self.db_path)
        try:
            inode = self.db_path.stat().st_ino
        except OSError:
            inode = -1
        with _INIT_LOCK:
            if inode != -1 and _INIT_SEEN.get(key) == inode:
                return
            with closing(self._open_raw()) as conn, conn:
                conn.executescript(_SCHEMA_SQL)
                conn.executescript(_INDEX_SQL)
                _migrate_metrics(conn)
                # Keep historical deliveries unknown. A source hash cannot prove a scan.
                fields = {r["name"] for r in conn.execute("PRAGMA table_info(studio_deliveries)")}
                for name in QR_CHECKS:
                    if name not in fields:
                        conn.execute(f"ALTER TABLE studio_deliveries ADD COLUMN {name} INTEGER CHECK({name} IN (0, 1))")
            _INIT_SEEN[key] = self.db_path.stat().st_ino

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        if self._persistent:
            with self._conn_lock:
                if self._conn is None:
                    self._conn = self._open_raw()
                with self._conn:
                    yield self._conn
            return
        with closing(self._open_raw()) as conn, conn:
            yield conn

    def close(self) -> None:
        with self._conn_lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def record_job(
        self,
        *,
        topic: str,
        pillar: str,
        status: str,
        bundle_dir: str = "",
        gate_passed: bool = True,
        gate_score: int = 100,
        blocker: str = "",
        job_id: str | None = None,
    ) -> str:
        jid = job_id or uuid.uuid4().hex[:12]
        with self._tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO studio_jobs (id, topic, pillar, status, bundle_dir, gate_passed, gate_score, blocker, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (jid, topic, pillar, status, bundle_dir, int(gate_passed), int(gate_score), blocker, _now_iso()),
            )
        return jid

    def record_delivery(
        self,
        *,
        job_id: str,
        platform: str,
        mode: str,
        status: str,
        external_id: str = "",
        artifact_path: str = "",
        remote_path: str = "",
        error: str = "",
        qr_checks: dict[str, bool] | None = None,
    ) -> str:
        if qr_checks is not None and (platform != "wechat" or set(qr_checks) != set(QR_CHECKS)
                                     or any(type(v) is not bool for v in qr_checks.values())):
            raise ValueError("invalid follow card checks")
        did = uuid.uuid4().hex[:12]
        with self._tx() as conn:
            conn.execute(
                """INSERT INTO studio_deliveries
                   (id, job_id, platform, mode, status, external_id, artifact_path, remote_path, error, created_at,
                    trusted_source_verified, image_integrity_verified, qr_destination_verified)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (did, job_id, platform, mode, status, external_id, artifact_path, remote_path, error[:500], _now_iso(),
                 *((qr_checks or {}).get(k) for k in QR_CHECKS)),
            )
        return did

    def record_finops(
        self,
        *,
        job_id: str,
        stage: str,
        provider: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
    ) -> str:
        fid = uuid.uuid4().hex[:12]
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO studio_finops (id, job_id, stage, provider, model, input_tokens, output_tokens, cost_usd, latency_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fid, job_id, stage, provider, model, input_tokens, output_tokens, float(cost_usd), int(latency_ms), _now_iso()),
            )
        return fid

    def record_metrics(
        self,
        *,
        platform: str,
        title: str = "",
        job_id: str = "",
        views: int | None = None,
        likes: int | None = None,
        saves: int | None = None,
        comments: int | None = None,
        shares: int | None = None,
        pillar: str = "",
        content_style: str = "",
        title_pattern: str = "",
        completion_rate: float | None = None,
        recorded_at: str = "",
        external_id: str = "",
        source: str = "manual",
    ) -> dict[str, Any]:
        """UPSERT a work and keep per-day observations. Omitted counters stay unobserved."""
        from .sources import _infer_pillar

        platform = platform.strip().casefold()
        at = metric_time(recorded_at).isoformat(timespec="seconds")
        supplied = dict(zip(_COUNTS, (views, likes, saves, comments, shares)))
        if any(not 0 <= int(v) <= 2**63 - 1 or int(v) != float(v) for v in supplied.values() if v is not None):
            raise ValueError("invalid_counter")
        if completion_rate is not None and not 0 <= float(completion_rate) <= 100:
            raise ValueError("invalid_completion_rate")
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")
            archive = _archive_dimensions(conn, platform, job_id, title.strip())
            job_id = job_id or archive.get("job_id", "")
            job = conn.execute("SELECT topic,pillar FROM studio_jobs WHERE id=?", (job_id,)).fetchone() if job_id else None
            title = title.strip() or archive.get("title") or (job["topic"] if job else "")
            if not platform or not (title or job_id or external_id):
                raise ValueError("missing_work_identity")
            key = "external:" + external_id if external_id else ("job:" + job_id if job_id else "title:" + title)
            old = conn.execute("SELECT * FROM studio_metrics WHERE platform=? AND metric_key=?", (platform, key)).fetchone()
            if not old and title:
                same = conn.execute("SELECT * FROM studio_metrics WHERE platform=? AND title=? LIMIT 2", (platform, title)).fetchall()
                if len(same) == 1:
                    found = same[0]
                    conflict = (external_id and found["external_id"] and external_id != found["external_id"]) or (
                        job_id and found["job_id"] and job_id != found["job_id"])
                    # A title-only observation cannot identify a particular revision
                    # when several archived jobs on this platform share that title.
                    if not conflict and bool(job_id) != bool(found["job_id"]) and not (
                            external_id and external_id == found["external_id"]):
                        conflict = _other_delivery(conn, platform, title, job_id or found["job_id"])
                    if not conflict:
                        old = found
                        if not external_id and (old["external_id"] or not job_id):
                            key = old["metric_key"]
            prior = dict(old) if old else {}
            mid = prior.get("id") or uuid.uuid4().hex[:12]
            fields = {k for k, v in supplied.items() if v is not None}
            if completion_rate is not None:
                fields.add("completion_rate")
            if not fields:
                raise ValueError("missing_metrics")
            older = bool(old and at < prior["recorded_at"])
            base = prior
            if older:
                day = metric_time(at).astimezone(_CST).date().isoformat()
                previous = conn.execute("SELECT snapshot FROM studio_metric_daily WHERE metric_id=? AND day=?",
                                        (mid, day)).fetchone()
                base = json.loads(previous[0]) if previous else {}
            observed = fields | set(filter(None, base.get("observed", "").split(",")))
            row = dict(id=mid, metric_key=key, job_id=job_id or prior.get("job_id", ""),
                       platform=platform, title=title or prior.get("title", ""),
                       external_id=external_id or prior.get("external_id", ""),
                       pillar=pillar or archive.get("pillar") or (job["pillar"] if job else "") or prior.get("pillar") or _infer_pillar(title),
                       content_style=content_style or archive.get("content_style") or prior.get("content_style") or "unknown",
                       title_pattern=title_pattern or archive.get("title_pattern") or prior.get("title_pattern") or "unknown",
                       source=source, recorded_at=at, observed=",".join(sorted(observed)),
                       completion_rate=float(completion_rate) if completion_rate is not None else base.get("completion_rate"))
            row.update({k: int(v) if v is not None else base.get(k, 0) for k, v in supplied.items()})
            _save_fields(conn, row, fields)
            if not older and old and all(prior[k] == v for k, v in row.items() if k != "recorded_at"):
                same_day = metric_time(at).astimezone(_CST).date() == metric_time(prior["recorded_at"]).astimezone(_CST).date()
                if (not recorded_at and same_day) or at == prior["recorded_at"]:
                    return {**prior, "changed": False}
            if not older:
                cols = list(row)
                assignments = ",".join(f"{k}=excluded.{k}" for k in cols if k != "id")
                conn.execute(f"""INSERT INTO studio_metrics ({','.join(cols)})
                    VALUES ({','.join(':'+k for k in cols)}) ON CONFLICT(id) DO UPDATE SET {assignments}""", row)
            changed = _daily(conn, row)
            return {**row, "changed": changed}

    def list_metrics(self, *, platform: str = "", limit: int = 20) -> list[dict[str, Any]]:
        with self._tx() as conn:
            if platform:
                rows = conn.execute("SELECT * FROM studio_metrics WHERE platform = ? ORDER BY recorded_at DESC LIMIT ?", (platform.casefold(), max(1, limit))).fetchall()
            else:
                rows = conn.execute("SELECT * FROM studio_metrics ORDER BY recorded_at DESC LIMIT ?", (max(1, limit),)).fetchall()
        return [dict(r) for r in rows]

    def has_metric_snapshot(self, *, platform: str, title: str, views: int, likes: int, saves: int, comments: int, shares: int) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM studio_metrics WHERE platform = ? AND title = ? AND views = ? AND likes = ? AND saves = ? AND comments = ? AND shares = ? LIMIT 1",
                (platform.casefold(), title, int(views), int(likes), int(saves), int(comments), int(shares)),
            ).fetchone()
        return row is not None

    def account_performance(self, platforms) -> dict[str, dict]:
        """Latest observation per work in 30 Beijing calendar days. Unmeasured is distinct from zero."""
        now = datetime.now(_CST)
        cutoff = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        bounds = [d.astimezone(timezone.utc).isoformat(timespec="seconds") for d in (cutoff, now)]
        with self._tx() as db:
            rows = db.execute("""SELECT m.platform, f.metric_id, f.field, f.value
                                FROM studio_metric_fields f JOIN studio_metrics m ON m.id=f.metric_id
                                WHERE f.recorded_at BETWEEN ? AND ?""", bounds).fetchall()
        result = {}
        for platform in platforms:
            items = [r for r in rows if r["platform"] == platform]
            summary = {"posts": len({r["metric_id"] for r in items})}
            for key in ("views", "likes", "saves", "completion_rate"):
                values = [r["value"] for r in items if r["field"] == key]
                summary[key] = None if not values else (
                    round(sum(values) / len(values), 2) if key == "completion_rate" else sum(values))
                summary[key + "_samples"] = len(values)
            result[platform] = summary
        return result

    def compute_pillar_weights(self, *, days: int = 30) -> dict[str, float]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat(timespec="seconds")
        with self._tx() as conn:
            rows = conn.execute("SELECT * FROM studio_metrics WHERE recorded_at >= ?", (cutoff,)).fetchall()
        return pillar_weights([dict(r) for r in rows])

    def summary_counts(self, *, hours: int = 24) -> dict[str, Any]:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        with self._tx() as conn:
            remote_rows = conn.execute("SELECT platform, COUNT(DISTINCT COALESCE(NULLIF(external_id,''), id)) AS cnt FROM studio_deliveries WHERE status IN ('draft_saved', 'drafted') AND created_at >= ? GROUP BY platform", (cutoff,)).fetchall()
            local_rows = conn.execute("SELECT platform, COUNT(*) AS cnt FROM studio_deliveries WHERE status IN ('draft_packet_ready', 'ready') AND created_at >= ? GROUP BY platform", (cutoff,)).fetchall()
            xhs_count = conn.execute("SELECT COUNT(*) FROM studio_deliveries WHERE platform = 'xiaohongshu' AND status IN ('manual_pack_ready', 'ready') AND created_at >= ?", (cutoff,)).fetchone()[0]
            blockers = conn.execute(
                """
                SELECT topic, platform_or_stage, detail, ts FROM (
                    SELECT topic, pillar AS platform_or_stage, blocker AS detail, created_at AS ts FROM studio_jobs WHERE status IN ('blocked', 'failed') AND blocker != ''
                    UNION ALL
                    SELECT j.topic, d.platform AS platform_or_stage, d.error AS detail, d.created_at AS ts FROM studio_deliveries d LEFT JOIN studio_jobs j ON d.job_id = j.id WHERE d.status IN ('blocked', 'failed', 'unconfirmed') AND d.error != ''
                    AND NOT EXISTS (
                        SELECT 1 FROM studio_deliveries later
                        WHERE later.job_id=d.job_id AND later.platform=d.platform AND later.rowid>d.rowid
                        AND later.status IN ('draft_saved','manual_pack_ready')
                        AND (d.external_id='' OR later.external_id=d.external_id)
                    )
                ) ORDER BY ts DESC LIMIT 10
                """
            ).fetchall()
            finops = conn.execute("SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(input_tokens + output_tokens), 0) FROM studio_finops WHERE created_at >= ?", (cutoff,)).fetchone()
        remote_map = {r["platform"]: r["cnt"] for r in remote_rows}
        local_map = {r["platform"]: r["cnt"] for r in local_rows}
        merged = dict(remote_map)
        for plat, cnt in local_map.items():
            merged[plat] = merged.get(plat, 0) + cnt
        return {
            "window_hours": hours,
            "drafts_created_total": sum(merged.values()),
            "drafts_remote_total": sum(remote_map.values()),
            "draft_packets_local_total": sum(local_map.values()),
            "drafts_by_platform": merged,
            "remote_by_platform": remote_map,
            "local_packets_by_platform": local_map,
            "xhs_packs_ready": int(xhs_count),
            "blockers": [dict(r) for r in blockers],
            "finops_cost_usd": round(float(finops[0] or 0.0), 4),
            "finops_tokens": int(finops[1] or 0),
        }


def parse_cookie_health(raw_text: str, *, include_all: bool = False) -> list[dict[str, Any]]:
    """Parse JSON or CLI cookie-health text and flag platforms with < 7 days left."""
    raw = str(raw_text or "").strip()
    if not raw:
        return []
    items: list[dict[str, Any]] = []
    try:
        parsed = json.loads(raw)
        rows = parsed["platforms"] if (isinstance(parsed, dict) and "platforms" in parsed) else parsed
        if isinstance(rows, dict):
            for plat, info in rows.items():
                if isinstance(info, dict):
                    days = next((info.get(k) for k in ("days_left", "remaining_days", "auth_expiry_days") if info.get(k) is not None), None)
                    if info.get("logged_in") is False or info.get("expired") is True:
                        days = 0.0
                else:
                    days = info
                if days is not None:
                    items.append({"platform": str(plat), "days_left": float(days)})
        elif isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("platform") is not None:
                    days = next((row.get(k) for k in ("days_left", "remaining_days", "auth_expiry_days") if row.get(k) is not None), None)
                    if row.get("logged_in") is False or row.get("expired") is True:
                        days = 0.0
                    if days is not None:
                        items.append({"platform": str(row["platform"]), "days_left": float(days)})
    except ValueError:
        for m in _COOKIE_DAYS_RE.finditer(raw):
            items.append({"platform": m.group("platform"), "days_left": float(m.group("days"))})
    return items if include_all else [row for row in items if row["days_left"] < 7.0]


def collect_cookie_warnings(config: StudioConfig, *, include_all: bool = False) -> dict[str, Any]:
    """Read cookie status JSON file safely with zero subprocess shell execution."""
    empty = {"items": []} if include_all else {}
    target: Path | None = config.cookie_status_file
    if target is None and config.cookie_health_cmd:
        try:
            tokens = shlex.split(config.cookie_health_cmd)
        except ValueError:
            tokens = []
        if len(tokens) == 2 and tokens[0] == "cat":
            target = Path(tokens[1]).expanduser()
        else:
            return {**empty, "checked": False, "warnings": [], "note": "arbitrary cookie_health_cmd disabled; configure STUDIO_COOKIE_STATUS_FILE"}
    if target is None:
        return {**empty, "checked": False, "warnings": [], "note": "cookie_status_file not configured"}
    if not target.is_file():
        return {**empty, "checked": False, "warnings": [], "note": f"cookie status file missing: {target.name}"}
    try:
        raw = target.read_text(encoding="utf-8", errors="replace")
        items = parse_cookie_health(raw, include_all=True)
        result = {"checked": True, "warnings": [r for r in items if r["days_left"] < 7], "note": ""}
        if include_all:
            result["items"] = items
        return result
    except (TypeError, ValueError, OSError) as exc:
        _LOG.warning("cookie status read error: %s", type(exc).__name__)
        return {**empty, "checked": False, "warnings": [], "note": f"cookie_read_error:{type(exc).__name__}"}


def build_health_digest(
    config: StudioConfig,
    ledger: StudioLedger | None = None,
    *,
    cookie_warnings_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    store = ledger or StudioLedger(config.db_path)
    counts = store.summary_counts(hours=24)
    xhs_dir_packs = (
        sorted([p.name for p in config.xhs_handoff_dir.iterdir() if p.is_dir() and (p / "发布粘贴卡.md").is_file()], reverse=True)
        if config.xhs_handoff_dir.is_dir()
        else []
    )
    cookie_info = {"checked": True, "warnings": cookie_warnings_override, "note": ""} if cookie_warnings_override is not None else collect_cookie_warnings(config)
    markdown_lines = [
        "### 自媒体工坊运行简报（近 24 小时）",
        f"- 草稿与待投包已生成：**{counts['drafts_created_total']}** 份（远端草稿：{counts['drafts_remote_total']}，本地待传包：{counts['draft_packets_local_total']}；分布：`{json.dumps(counts['drafts_by_platform'], ensure_ascii=False)}`）",
        f"- 小红书手工包就绪：**{max(counts['xhs_packs_ready'], len(xhs_dir_packs))}** 套（最新：{xhs_dir_packs[0] if xhs_dir_packs else '暂无'}；严格仅手工发布）",
        f"- 当前阻塞项：**{len(counts['blockers'])}** 条",
        f"- `<7 天` Cookie 预警：**{len(cookie_info['warnings'])}** 个"
        + ("（" + ", ".join(f"{w['platform']} {w['days_left']}d" for w in cookie_info["warnings"]) + "）" if cookie_info["warnings"] else "（全部健康或未配置检查）"),
    ]
    return {
        "drafts_created": {
            "total": counts["drafts_created_total"],
            "remote_total": counts["drafts_remote_total"],
            "local_packets_total": counts["draft_packets_local_total"],
            "by_platform": counts["drafts_by_platform"],
            "remote_by_platform": counts["remote_by_platform"],
            "local_packets_by_platform": counts["local_packets_by_platform"],
        },
        "xhs_packs_ready": {"count": max(counts["xhs_packs_ready"], len(xhs_dir_packs)), "latest": xhs_dir_packs[:5]},
        "active_blockers": counts["blockers"],
        "cookie_warnings_lt_7d": cookie_info["warnings"],
        "cookie_check": {"checked": cookie_info["checked"], "note": cookie_info["note"]},
        "finops": {"cost_usd_24h": counts["finops_cost_usd"], "tokens_24h": counts["finops_tokens"]},
        "markdown": "\n".join(markdown_lines),
    }


def _extract_metric_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("records", "items", "articles", "metrics"):
        if isinstance(payload.get(key), list):
            return [r for r in payload[key] if isinstance(r, dict)]
    res = payload.get("results")
    if isinstance(res, list):
        return [r for r in res if isinstance(r, dict)]
    if isinstance(res, dict):
        flat: list[dict[str, Any]] = []
        for plat, items in res.items():
            if isinstance(items, list):
                flat.extend({"platform": plat, **x} for x in items if isinstance(x, dict))
            elif isinstance(items, dict):
                flat.append({"platform": plat, **items})
        return flat
    return []


def sync_external_metrics(config: StudioConfig, ledger: StudioLedger | None = None) -> dict[str, Any]:
    """Compatibility entry point for existing CLI and MCP clients."""
    from .metrics import sync_metrics

    return sync_metrics(config, ledger or StudioLedger(config.db_path))
