"""SQLite ledger for jobs, deliveries, FinOps telemetry, post-publish metrics, and Magic health digest."""

from __future__ import annotations

import json
import re
import shlex
import sqlite3
import subprocess
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import StudioConfig

_SCHEMA = """
PRAGMA journal_mode=WAL;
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


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StudioLedger:
    """Thread-safe local SQLite store for Studio v2 telemetry and metrics."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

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
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO studio_jobs
                (id, topic, pillar, status, bundle_dir, gate_passed, gate_score, blocker, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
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
    ) -> str:
        did = uuid.uuid4().hex[:12]
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO studio_deliveries
                (id, job_id, platform, mode, status, external_id, artifact_path, remote_path, error, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (did, job_id, platform, mode, status, external_id, artifact_path, remote_path, error[:500], _now_iso()),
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
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO studio_finops
                (id, job_id, stage, provider, model, input_tokens, output_tokens, cost_usd, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (fid, job_id, stage, provider, model, input_tokens, output_tokens, float(cost_usd), int(latency_ms), _now_iso()),
            )
        return fid

    def record_metrics(
        self,
        *,
        platform: str,
        title: str = "",
        job_id: str = "",
        views: int = 0,
        likes: int = 0,
        saves: int = 0,
        comments: int = 0,
        shares: int = 0,
    ) -> dict[str, Any]:
        mid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO studio_metrics
                (id, job_id, platform, title, views, likes, saves, comments, shares, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, job_id, platform.casefold(), title, int(views), int(likes), int(saves), int(comments), int(shares), now),
            )
        return {
            "id": mid,
            "job_id": job_id,
            "platform": platform.casefold(),
            "title": title,
            "views": int(views),
            "likes": int(likes),
            "saves": int(saves),
            "comments": int(comments),
            "shares": int(shares),
            "recorded_at": now,
        }

    def list_metrics(self, *, platform: str = "", limit: int = 20) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if platform:
                rows = conn.execute(
                    "SELECT * FROM studio_metrics WHERE platform = ? ORDER BY recorded_at DESC LIMIT ?",
                    (platform.casefold(), max(1, limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM studio_metrics ORDER BY recorded_at DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    def compute_pillar_weights(self, *, days: int = 30) -> dict[str, float]:
        """Compute data-driven topic scoring adjustments [-4.0, +6.0] per pillar from recent metrics."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).isoformat(timespec="seconds")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT m.platform, m.title, m.views, m.likes, m.saves, m.comments, m.shares, j.pillar AS job_pillar
                FROM studio_metrics m
                LEFT JOIN studio_jobs j ON m.job_id = j.id
                WHERE m.recorded_at >= ?
                """,
                (cutoff,),
            ).fetchall()
        if not rows:
            return {}

        from .sources import _infer_pillar

        scores_by_pillar: dict[str, list[float]] = {}
        all_scores: list[float] = []
        for r in rows:
            eng = (
                int(r["views"] or 0) * 0.02
                + int(r["likes"] or 0) * 1.0
                + int(r["saves"] or 0) * 2.5
                + int(r["comments"] or 0) * 2.0
                + int(r["shares"] or 0) * 3.0
            )
            pillar = str(r["job_pillar"] or "").strip() or _infer_pillar(str(r["title"] or ""))
            scores_by_pillar.setdefault(pillar, []).append(eng)
            all_scores.append(eng)

        overall_avg = sum(all_scores) / max(len(all_scores), 1)
        if overall_avg <= 0:
            return {pillar: 0.0 for pillar in scores_by_pillar}

        weights: dict[str, float] = {}
        for pillar, vals in scores_by_pillar.items():
            avg_p = sum(vals) / max(len(vals), 1)
            raw_delta = ((avg_p - overall_avg) / overall_avg) * 5.0
            weights[pillar] = round(max(-4.0, min(6.0, raw_delta)), 2)
        return weights

    def has_metric_snapshot(
        self,
        *,
        platform: str,
        title: str,
        views: int,
        likes: int,
        saves: int,
        comments: int,
        shares: int,
    ) -> bool:
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT 1 FROM studio_metrics
                WHERE platform = ? AND title = ? AND views = ? AND likes = ? AND saves = ? AND comments = ? AND shares = ?
                LIMIT 1
                """,
                (platform.casefold(), title, int(views), int(likes), int(saves), int(comments), int(shares)),
            ).fetchone()
        return row is not None

    def summary_counts(self, *, hours: int = 24) -> dict[str, Any]:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        with closing(self._connect()) as conn:
            remote_rows = conn.execute(
                """
                SELECT platform, COUNT(*) AS cnt
                FROM studio_deliveries
                WHERE status IN ('draft_saved', 'drafted') AND created_at >= ?
                GROUP BY platform
                """,
                (cutoff,),
            ).fetchall()
            local_rows = conn.execute(
                """
                SELECT platform, COUNT(*) AS cnt
                FROM studio_deliveries
                WHERE status IN ('draft_packet_ready', 'ready') AND created_at >= ?
                GROUP BY platform
                """,
                (cutoff,),
            ).fetchall()
            xhs_count = conn.execute(
                """
                SELECT COUNT(*) FROM studio_deliveries
                WHERE platform = 'xiaohongshu' AND status IN ('manual_pack_ready', 'ready') AND created_at >= ?
                """,
                (cutoff,),
            ).fetchone()[0]
            blockers = conn.execute(
                """
                SELECT topic, platform_or_stage, detail, ts FROM (
                    SELECT topic, pillar AS platform_or_stage, blocker AS detail, created_at AS ts
                    FROM studio_jobs WHERE status IN ('blocked', 'failed') AND blocker != ''
                    UNION ALL
                    SELECT j.topic, d.platform AS platform_or_stage, d.error AS detail, d.created_at AS ts
                    FROM studio_deliveries d LEFT JOIN studio_jobs j ON d.job_id = j.id
                    WHERE d.status IN ('blocked', 'failed') AND d.error != ''
                ) ORDER BY ts DESC LIMIT 10
                """
            ).fetchall()
            finops = conn.execute(
                "SELECT COALESCE(SUM(cost_usd), 0.0), COALESCE(SUM(input_tokens + output_tokens), 0) FROM studio_finops WHERE created_at >= ?",
                (cutoff,),
            ).fetchone()
        remote_by_platform = {r["platform"]: r["cnt"] for r in remote_rows}
        local_by_platform = {r["platform"]: r["cnt"] for r in local_rows}
        merged_by_platform: dict[str, int] = dict(remote_by_platform)
        for plat, cnt in local_by_platform.items():
            merged_by_platform[plat] = merged_by_platform.get(plat, 0) + cnt
        return {
            "window_hours": hours,
            "drafts_created_total": sum(merged_by_platform.values()),
            "drafts_remote_total": sum(remote_by_platform.values()),
            "draft_packets_local_total": sum(local_by_platform.values()),
            "drafts_by_platform": merged_by_platform,
            "remote_by_platform": remote_by_platform,
            "local_packets_by_platform": local_by_platform,
            "xhs_packs_ready": int(xhs_count),
            "blockers": [dict(r) for r in blockers],
            "finops_cost_usd": round(float(finops[0] or 0.0), 4),
            "finops_tokens": int(finops[1] or 0),
        }


_COOKIE_DAYS_RE = re.compile(
    r"(?:(?P<platform>[A-Za-z0-9_-]+)\s*[:=].*?(?P<days>\d+(?:\.\d+)?)\s*(?:d|day|days|天))"
)


def parse_cookie_health(raw_text: str) -> list[dict[str, Any]]:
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
                    days = info.get("days_left")
                    if days is None:
                        days = info.get("remaining_days")
                    if days is None:
                        days = info.get("auth_expiry_days")
                    if info.get("logged_in") is False and (days is None or float(days) >= 7.0):
                        days = 0.0
                else:
                    days = info
                if days is not None:
                    items.append({"platform": str(plat), "days_left": float(days)})
        elif isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("platform") is not None:
                    days = row.get("days_left")
                    if days is None:
                        days = row.get("remaining_days")
                    if days is None:
                        days = row.get("auth_expiry_days")
                    if days is not None:
                        items.append({"platform": str(row["platform"]), "days_left": float(days)})
    except ValueError:
        for m in _COOKIE_DAYS_RE.finditer(raw):
            items.append({"platform": m.group("platform"), "days_left": float(m.group("days"))})
    return [row for row in items if row["days_left"] < 7.0]


def collect_cookie_warnings(config: StudioConfig) -> dict[str, Any]:
    """Run optional configured cookie-health checker and return `<7d` warnings without printing cookies."""
    if not config.cookie_health_cmd:
        return {"checked": False, "warnings": [], "note": "cookie_health_cmd not configured"}
    try:
        proc = subprocess.run(
            shlex.split(config.cookie_health_cmd),
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        return {
            "checked": proc.returncode == 0,
            "warnings": parse_cookie_health(combined),
            "note": "" if proc.returncode == 0 else f"cookie check exited {proc.returncode}",
        }
    except Exception as exc:
        return {"checked": False, "warnings": [], "note": f"cookie_check_error:{type(exc).__name__}"}


def build_health_digest(
    config: StudioConfig,
    ledger: StudioLedger | None = None,
    *,
    cookie_warnings_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate the concise 4-metric Magic Health Digest (drafts, XHS packs, blockers, <7d cookies)."""
    store = ledger or StudioLedger(config.db_path)
    counts = store.summary_counts(hours=24)

    xhs_dir_packs = []
    if config.xhs_handoff_dir.is_dir():
        xhs_dir_packs = sorted(
            [p.name for p in config.xhs_handoff_dir.iterdir() if p.is_dir() and (p / "发布粘贴卡.md").is_file()],
            reverse=True,
        )

    cookie_info = (
        {"checked": True, "warnings": cookie_warnings_override, "note": ""}
        if cookie_warnings_override is not None
        else collect_cookie_warnings(config)
    )

    blockers = list(counts["blockers"])
    if cookie_info["warnings"]:
        for warn in cookie_info["warnings"]:
            blockers.append(
                {
                    "topic": "cookie_expiry",
                    "platform_or_stage": warn["platform"],
                    "detail": f"remaining_days={warn['days_left']} (<7d)",
                }
            )

    markdown_lines = [
        "### 自媒体工坊运行简报（近 24 小时）",
        f"- 草稿与待投包已生成：**{counts['drafts_created_total']}** 份（远端草稿：{counts['drafts_remote_total']}，本地待传包：{counts['draft_packets_local_total']}；分布：`{json.dumps(counts['drafts_by_platform'], ensure_ascii=False)}`）",
        f"- 小红书手工包就绪：**{max(counts['xhs_packs_ready'], len(xhs_dir_packs))}** 套（最新：{xhs_dir_packs[0] if xhs_dir_packs else '暂无'}；严格仅手工发布）",
        f"- 当前阻塞项：**{len(counts['blockers'])}** 条",
        f"- `<7 天` Cookie 预警：**{len(cookie_info['warnings'])}** 个"
        + (
            "（" + ", ".join(f"{w['platform']} {w['days_left']}d" for w in cookie_info["warnings"]) + "）"
            if cookie_info["warnings"]
            else "（全部健康或未配置检查）"
        ),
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
        "xhs_packs_ready": {
            "count": max(counts["xhs_packs_ready"], len(xhs_dir_packs)),
            "latest": xhs_dir_packs[:5],
        },
        "active_blockers": counts["blockers"],
        "cookie_warnings_lt_7d": cookie_info["warnings"],
        "cookie_check": {"checked": cookie_info["checked"], "note": cookie_info["note"]},
        "finops": {
            "cost_usd_24h": counts["finops_cost_usd"],
            "tokens_24h": counts["finops_tokens"],
        },
        "markdown": "\n".join(markdown_lines),
    }


def _extract_metric_records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("records", "items", "articles", "metrics"):
        val = payload.get(key)
        if isinstance(val, list):
            return [row for row in val if isinstance(row, dict)]
    results = payload.get("results")
    if isinstance(results, list):
        return [row for row in results if isinstance(row, dict)]
    if isinstance(results, dict):
        flat: list[dict[str, Any]] = []
        for plat, items in results.items():
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        flat.append({"platform": plat, **item})
            elif isinstance(items, dict) and any(k in items for k in ("views", "read_count", "likes", "digg_count")):
                flat.append({"platform": plat, **items})
        return flat
    return []


def sync_external_metrics(config: StudioConfig, ledger: StudioLedger | None = None) -> dict[str, Any]:
    """Import performance snapshots (e.g., performance-cycle-result.json) into SQLite idempotently."""
    store = ledger or StudioLedger(config.db_path)
    snap_path = config.perf_snapshot_path
    if snap_path is None or not snap_path.is_file():
        return {
            "ok": True,
            "source_path": str(snap_path) if snap_path else "",
            "inserted": 0,
            "skipped": 0,
            "note": "perf_snapshot_not_found",
            "pillar_weights": store.compute_pillar_weights(),
        }

    try:
        payload = json.loads(snap_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        return {
            "ok": False,
            "source_path": str(snap_path),
            "inserted": 0,
            "skipped": 0,
            "error": f"invalid_json:{type(exc).__name__}",
            "pillar_weights": store.compute_pillar_weights(),
        }

    records = _extract_metric_records(payload)
    inserted = 0
    skipped = 0
    for row in records:
        platform = str(row.get("platform") or row.get("channel") or "unknown").strip().casefold()
        title = str(row.get("title") or row.get("article_title") or "").strip()
        views = int(row.get("views") or row.get("read_count") or row.get("view_count") or 0)
        likes = int(row.get("likes") or row.get("like_count") or row.get("digg_count") or 0)
        saves = int(row.get("saves") or row.get("collect_count") or row.get("favorite_count") or 0)
        comments = int(row.get("comments") or row.get("comment_count") or 0)
        shares = int(row.get("shares") or row.get("share_count") or 0)
        job_id = str(row.get("job_id") or "").strip()
        if store.has_metric_snapshot(
            platform=platform,
            title=title,
            views=views,
            likes=likes,
            saves=saves,
            comments=comments,
            shares=shares,
        ):
            skipped += 1
            continue
        store.record_metrics(
            platform=platform,
            title=title,
            job_id=job_id,
            views=views,
            likes=likes,
            saves=saves,
            comments=comments,
            shares=shares,
        )
        inserted += 1

    return {
        "ok": True,
        "source_path": str(snap_path),
        "records_seen": len(records),
        "inserted": inserted,
        "skipped": skipped,
        "pillar_weights": store.compute_pillar_weights(),
    }
