"""Authenticated dashboard projections and a small, explicit write surface."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import jobs
from .config import StudioConfig
from .ledger import StudioLedger, collect_cookie_warnings
from .publishers import check_wechat_token_health
from .runtime import assert_in_workspace

CLIENTS = ("openmausbot", "hermes", "relay-hermes")
_DRAFT_HOSTS = {"juejin.cn", "zhuanlan.zhihu.com", "www.zhihu.com", "mp.weixin.qq.com"}
_GATES = {"enterprise_pii", "anti_slop", "platform_compliance", "ai_compliance", "pet_safety"}


def _safe_link(link: Any) -> str:
    if not isinstance(link, str) or re.search(r"[\x00-\x20\\]", link):
        return ""
    try:
        url = urlsplit(link)
    except ValueError:
        return ""
    if url.scheme == "https" and url.netloc in _DRAFT_HOSTS and not url.fragment and not url.query:
        return link
    return ""


def _cover(config: StudioConfig, item: dict[str, Any]) -> Path | None:
    path = item.get("cover_path")
    if not path:
        return None
    try:
        file = assert_in_workspace(path, config)
        if file.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and file.is_file() and file.stat().st_size <= 8_000_000:
            return file
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _gates(config: StudioConfig, row: dict[str, Any]) -> list[dict[str, Any]]:
    directory = row.pop("bundle_dir")
    if not directory:
        return []
    try:
        path = assert_in_workspace(Path(directory) / "bundle.json", config)
        if not path.is_file() or path.stat().st_size > 4_000_000:
            return []
        doc = json.loads(path.read_bytes())
        if doc.get("job_id") != row["id"]:  # regenerated directory, not this revision
            return []
        result = []
        for channel, section in doc.get("gates", {}).items():
            for name, gate in section.get("gates", {}).items():
                if name not in _GATES:
                    continue
                result.append({"channel": channel, "name": name, "passed": gate["passed"],
                               "score": gate["score"], "hints": gate.get("hints", []),
                               "issues": [f.get("kind") for f in gate.get("findings", []) if f.get("kind")]})
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return []


class Dashboard:
    def __init__(self, config: StudioConfig, ledger: StudioLedger):
        self.config, self.ledger = config, ledger
        self._wechat_lock = threading.Lock()
        self._strategy_lock = threading.Lock()
        self._wechat_cache: dict[str, Any] = {}
        self._refresh_at = 0.0
        with ledger._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS studio_clients (
                client TEXT PRIMARY KEY, last_seen TEXT NOT NULL)""")

    def note_client(self, client: str) -> None:
        if client not in CLIENTS:
            return
        with self.ledger._tx() as db:
            db.execute("""INSERT INTO studio_clients(client,last_seen) VALUES (?,?)
                          ON CONFLICT(client) DO UPDATE SET last_seen=excluded.last_seen""",
                       (client, datetime.now(UTC).isoformat(timespec="seconds")))

    def _wechat(self) -> dict[str, Any]:
        # A poll of the UI must not invalidate WeChat credentials on each request.
        if not self.config.wechat_env_file:
            return {"checked": False}
        with self._wechat_lock:
            if time.monotonic() >= self._refresh_at:
                try:
                    result = check_wechat_token_health(self.config)
                    self._wechat_cache = {"checked": result.get("reason") != "wechat_env_missing",
                                          "ok": bool(result.get("ok")),
                                          "errcode": int(result.get("errcode") or 0),
                                          "expires_in": int(result.get("expires_in") or 0)}
                except (OSError, TypeError, ValueError):
                    self._wechat_cache = {"checked": False, "ok": False}
                self._refresh_at = time.monotonic() + 300
            return self._wechat_cache

    def overview(self) -> dict[str, Any]:
        counts = self.ledger.summary_counts(hours=24)
        with self.ledger._tx() as db:
            seen = dict(db.execute("SELECT client,last_seen FROM studio_clients"))
            success, total = db.execute("""SELECT count(CASE WHEN gate_passed=1 AND status NOT IN
                ('blocked','failed','not_ready') THEN 1 END),count(*) FROM studio_jobs
                WHERE datetime(created_at) >= datetime('now','-7 days')""").fetchone()
            # Older callers store zero when no tariff is known. Do not mistake
            # unpriced rows or a partial subtotal for a measured daily bill.
            cost_24h = db.execute("""SELECT CASE WHEN min(cost_usd)>0 THEN sum(cost_usd) END
                FROM studio_finops WHERE datetime(created_at)>=datetime('now','-24 hours')""").fetchone()[0]
            costs = db.execute("""SELECT date(created_at,'+8 hours') AS date,count(*) AS calls,
                sum(input_tokens+output_tokens) AS tokens, CASE WHEN min(cost_usd)>0 THEN sum(cost_usd) END AS cost_usd
                FROM studio_finops WHERE date(created_at,'+8 hours')>=date('now','+8 hours','-29 days')
                GROUP BY date ORDER BY date""").fetchall()
        cookies = collect_cookie_warnings(self.config, include_all=True)
        return {"clients": [{"client": name, "last_seen": seen.get(name)} for name in CLIENTS],
                "cookie_check": {"checked": cookies["checked"], "items": cookies.get("items", [])},
                "wechat": self._wechat(), "completed_7d": success, "total_7d": total,
                "success_rate": round(success * 100 / total, 1) if total else None,
                "drafts_24h": counts["drafts_remote_total"], "tokens_24h": counts["finops_tokens"],
                "cost_usd_24h": cost_24h, "finops": [dict(row) for row in costs]}

    def _deliveries(self) -> list[dict[str, Any]]:
        from .operations import delivery_queue
        return delivery_queue(self.config, self.ledger)["items"]

    def thumbnail(self, job_id: str, platform: str) -> tuple[str, bytes]:
        for item in self._deliveries():
            if item.get("job_id") != job_id or item.get("platform") != platform:
                continue
            file = _cover(self.config, item)
            if file:
                data = file.read_bytes()
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    return "image/png", data
                if data.startswith(b"\xff\xd8\xff"):
                    return "image/jpeg", data
                if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
                    return "image/webp", data
        raise KeyError("thumbnail")

    def read(self, path: str) -> dict[str, Any]:
        if path == "overview":
            return self.overview()
        if path == "deliveries":
            items = []
            for row in self._deliveries():
                item = {k: row[k] for k in ("job_id", "platform", "title", "status", "published", "archive_status",
                                            "archive_path", "paste_card", "jianying_ready", "created_at", "gates") if k in row}
                item["draft_url"] = _safe_link(row.get("draft_url"))
                item["has_cover"] = bool(_cover(self.config, row))
                items.append(item)
            return {"items": items}
        if path == "metrics":
            from .metrics import metrics_dashboard
            return metrics_dashboard(self.ledger)
        if path == "strategy":
            from .strategy import current_strategy, strategy_history
            current = current_strategy(self.config, self.ledger)
            return {"current": current, "pre_analysis_report": current.get("pre_analysis_report"),
                    "history": strategy_history(self.config, self.ledger)}
        if path == "jobs":
            return {"items": jobs.list_jobs(self.ledger)}
        if path.startswith("jobs/"):
            return jobs.job_status(self.ledger, path[5:])
        if path == "audit":
            with self.ledger._tx() as db:
                items = [dict(row) for row in db.execute("""SELECT id,topic,pillar,status,bundle_dir,
                    gate_passed,gate_score,blocker,created_at FROM studio_jobs ORDER BY rowid DESC LIMIT 50""")]
            # Video jobs do not have a text bundle. Their scores are retained in
            # the archive ledger. No draft content or raw findings are returned.
            missing = {}
            for item in items:
                item["gates"] = _gates(self.config, item)
                if not item["gates"]:
                    missing[item["id"]] = item
            if missing:
                for row in self._deliveries():
                    if row["job_id"] not in missing:
                        continue
                    for gate in row.get("gates", []):
                        if gate.get("name") in _GATES:
                            missing[row["job_id"]]["gates"].append({
                                "channel": row["platform"], "name": gate["name"],
                                "passed": gate["passed"], "score": gate["score"],
                                "hints": [], "issues": gate.get("findings", []),
                            })
            return {"items": items}
        raise KeyError(path)

    def write(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        if path == "jobs" and set(data) == {"action"}:
            return jobs.enqueue(self.config, self.ledger, data["action"])
        if path == "metrics" and set(data) == {"records"}:
            from .metrics import import_metrics
            records = data["records"]
            if not isinstance(records, list) or not 1 <= len(records) <= 500:
                raise ValueError("invalid record count")
            if not all(isinstance(item, dict) for item in records):
                raise ValueError("invalid records")
            return import_metrics(self.ledger, records)
        if path == "published" and set(data) in ({"job_id", "platform"}, {"job_id", "platform", "metrics"}):
            from .operations import mark_published
            fields = {"views", "likes", "saves", "comments", "shares", "completion_rate"}
            values = data.get("metrics")
            if values is not None and (not isinstance(values, dict) or set(values) - fields):
                raise ValueError("invalid metrics")
            if not all(isinstance(data[k], str) and data[k] for k in ("job_id", "platform")):
                raise ValueError("invalid delivery")
            return mark_published(self.config, self.ledger, data["job_id"], data["platform"], metrics=values)
        if path == "strategy" and set(data) == {"strategy", "version"} and isinstance(data["strategy"], dict):
            from .strategy import current_strategy, save_strategy
            with self._strategy_lock:
                if data["version"] != current_strategy(self.config, self.ledger).get("version"):
                    raise FileExistsError("stale version")
                return save_strategy(self.config, self.ledger, {**data["strategy"], "version": data["version"]})
        if path in {"jobs", "published", "metrics", "strategy"}:
            raise ValueError("invalid dashboard request")
        raise KeyError(path)
