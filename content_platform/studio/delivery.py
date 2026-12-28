"""Curated, immutable handoffs. Never copy the entire workspace or a private draft packet."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import PolicyViolationError, StudioConfig
from .ledger import StudioLedger
from .runtime import assert_in_workspace, atomic_write_text, dir_lock, slugify
from .sync import sync_to_onedrive

CST = timezone(timedelta(hours=8))
DRAFTS = ("juejin", "zhihu", "wechat")
XHS = "xiaohongshu"


def _hash(file: Path) -> str:
    with file.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def draft_link(platform: str, external_id: str) -> str:
    if platform == "juejin" and re.fullmatch(r"juejin:\d+", external_id):
        return "https://juejin.cn/editor/drafts/" + external_id.split(":")[1]
    if platform == "zhihu" and re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/\d+/edit", external_id):
        return external_id
    # WeChat draft IDs are API handles, not public links.
    return "https://mp.weixin.qq.com/" if platform == "wechat" and external_id else ""


def gate_summary(report: dict) -> list[dict]:
    return [{"name": k, "passed": v["passed"], "score": v["score"],
             "findings": [f.get("kind", "") for f in v.get("findings", [])]}
            for k, v in report.get("gates", {}).items()]


def prepare(db: Any) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS studio_archives (
        job_id TEXT, platform TEXT, detail TEXT NOT NULL, published INTEGER DEFAULT 0,
        PRIMARY KEY(job_id, platform))""")


def remember(ledger: StudioLedger, detail: dict) -> None:
    with ledger._tx() as db:
        prepare(db)
        db.execute("""INSERT INTO studio_archives(job_id, platform, detail) VALUES (?,?,?)
                      ON CONFLICT(job_id, platform) DO UPDATE SET detail=excluded.detail""",
                   (detail["job_id"], detail["platform"], json.dumps(detail, ensure_ascii=False)))


def archive(config: StudioConfig, ledger: StudioLedger, *, job_id: str, platform: str,
            topic: str, title: str, status: str, gates: list[dict], files: dict[str, Path],
            date: str = "", external_id: str = "", summary: dict | None = None,
            sync: bool = True, checks: dict | None = None) -> dict:
    from .video import VIDEO_PLATFORMS

    if platform not in (*DRAFTS, XHS, *VIDEO_PLATFORMS) or not re.fullmatch(r"[\w-]+", job_id):
        raise ValueError("invalid delivery identity")
    if not gates or not all(g["passed"] for g in gates):
        raise PolicyViolationError("failed gate")
    if platform in DRAFTS and (status != "draft_saved" or not external_id):
        raise PolicyViolationError("no remote draft receipt")
    day = datetime.strptime(date, "%Y-%m-%d").date() if date else datetime.now(CST).date()
    name = f"{day}-{slugify(topic)}"
    parent = assert_in_workspace(config.workspace_dir / "deliveries" / platform, config)
    folder = parent / name
    with dir_lock(folder):
        if folder.exists():
            rec = folder / "receipt.json"
            if not rec.is_file() or json.loads(rec.read_text(encoding="utf-8")).get("job_id") != job_id:
                folder = parent / f"{name}-{job_id[:8]}"
        if folder.is_symlink() or (folder.exists() and any(f.is_symlink() for f in folder.rglob("*"))):
            raise PolicyViolationError("linked delivery artifact")
        folder = assert_in_workspace(folder, config)
        folder.mkdir(parents=True, exist_ok=True)
        receipt_file = folder / "receipt.json"
        if not receipt_file.exists():
            if any(folder.iterdir()):
                raise PolicyViolationError("incomplete prior archive")

            for rel, src in files.items():
                dst = assert_in_workspace(folder / rel, config)
                if not dst.is_relative_to(folder) or src.is_symlink() or not assert_in_workspace(src, config).is_file() or not src.stat().st_size:
                    raise PolicyViolationError("unsafe or missing artifact")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
            receipt = {"job_id": job_id, "platform": platform, "title": title, "status": status,
                       "draft_id": external_id, "created_at": datetime.now(CST).isoformat(timespec="seconds"), "draft_url": draft_link(platform, external_id),
                       "gates": gates, "qc": checks or {}, "paste_summary": summary or {}, "files": sorted(files),
                       "sha256": {k: _hash(folder / k) for k in files}}
            atomic_write_text(receipt_file, json.dumps(receipt, ensure_ascii=False, indent=2))
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        if receipt["job_id"] != job_id or receipt["draft_id"] != external_id:
            raise PolicyViolationError("archive identity mismatch")
        paths = {f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()}
        if paths != set(files) | {"receipt.json"} or sorted(files) != receipt["files"]:
            raise PolicyViolationError("unexpected archive contents")
        if any(_hash(folder / k) != receipt["sha256"][k] for k in files):
            raise PolicyViolationError("changed archive contents")
        relative = f"{platform}/{folder.name}"
        result = sync_to_onedrive(folder, relative, config) if sync else {"synced": False, "skipped": True}
        paste = receipt["paste_summary"]
        cover = next((k for k in ("cover.png", "01_封面.png", "diagram.png") if k in files), "")
        detail = {**receipt, "archive_status": "verified" if result.get("synced") else ("pending" if sync else "local"),
                  "archive_path": result.get("remote_path", "").partition(":")[2] or relative,
                  "cover_path": str(folder / cover) if cover else "",
                  "paste_card": "\n\n".join([paste.get("title", ""), paste.get("body", ""), " ".join(paste.get("tags", []))]).strip(),
                  "jianying_ready": (folder / "jianying_draft/draft_content.json").is_file()}
        remember(ledger, detail)
        return {"onedrive_sync": result, "archive_dir": str(folder), "draft_url": detail["draft_url"],
                "archive_status": detail["archive_status"], "paste_summary": paste}


def reserve_draft(ledger: StudioLedger, platform: str, packet: dict, job_id: str) -> tuple[str, str]:
    """Persist intent before the remote write. Ambiguous outcomes require reconciliation."""
    key = hashlib.sha256(json.dumps([platform, packet["title"], packet["markdown"]],
                                    ensure_ascii=False).encode()).hexdigest()
    with ledger._tx() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_intents (
                   fingerprint TEXT PRIMARY KEY, job_id TEXT, platform TEXT, external_id TEXT)""")
        if db.execute("INSERT OR IGNORE INTO studio_draft_intents VALUES (?,?,?,NULL)",
                      (key, job_id, platform)).rowcount:
            return key, ""
        found = db.execute("SELECT external_id FROM studio_draft_intents WHERE fingerprint=?", (key,)).fetchone()
        return "", found[0] or ""


def confirm_draft(ledger: StudioLedger, key: str, external_id: str) -> None:
    with ledger._tx() as db:
        db.execute("UPDATE studio_draft_intents SET external_id=? WHERE fingerprint=?", (external_id, key))


def release_unsent(ledger: StudioLedger, key: str) -> None:
    """Only for errors proven to precede remote draft submission."""
    with ledger._tx() as db:
        db.execute("DELETE FROM studio_draft_intents WHERE fingerprint=? AND external_id IS NULL", (key,))
