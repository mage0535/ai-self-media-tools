"""Curated, immutable handoffs. Never copy the entire workspace or a private draft packet."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import PolicyViolationError, StudioConfig
from .draft_media import MARKDOWN_IMAGE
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
            sync: bool = True, checks: dict | None = None, visual_recipe: dict | None = None) -> dict:
    from .video import VIDEO_PLATFORMS

    if platform not in (*DRAFTS, XHS, *VIDEO_PLATFORMS) or not re.fullmatch(r"[\w-]+", job_id):
        raise ValueError("invalid delivery identity")
    if not files or not gates or not all(g["passed"] is True for g in gates):
        raise PolicyViolationError("failed gate")
    if platform in DRAFTS and (status != "draft_saved" or not draft_link(platform, external_id)):
        raise PolicyViolationError("no remote draft receipt")
    if platform not in DRAFTS and (status != "manual_pack_ready" or external_id):
        raise PolicyViolationError("manual-only delivery")
    if platform in VIDEO_PLATFORMS:
        from .cinema_render import remotion_complete, validate_recipe
        from .playbooks import get_playbook

        if not visual_recipe or not remotion_complete(checks or {}):
            raise PolicyViolationError("video template not rendered")
        validate_recipe(visual_recipe, get_playbook(platform))
        cuts = visual_recipe["transitions"]
        used = checks.get("transitions", [])
        if (len(used) < 3 or used != [cuts[i % len(cuts)] for i in range(len(used))]
                or checks.get("bgm", {}).get("category") != visual_recipe["bgm_mood"]):
            raise PolicyViolationError("video template mismatch")
    if any(Path(k).is_absolute() or ".." in Path(k).parts or Path(k).as_posix() != k
           or k == "receipt.json" or k.endswith("_draft_packet.json") for k in files):
        raise PolicyViolationError("untrusted archive entry")
    day = datetime.strptime(date, "%Y-%m-%d").date() if date else datetime.now(CST).date()
    name = f"{day}-{slugify(topic)}"
    parent = assert_in_workspace(config.workspace_dir / "deliveries" / platform, config)
    folder = parent / name
    with dir_lock(folder):
        if folder.is_symlink() or (folder / "receipt.json").is_symlink():
            raise PolicyViolationError("linked delivery receipt")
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
            from .gpu_worker import telemetry
            receipt.update(telemetry(checks or {}))
            if platform == "wechat":
                readback = (checks or {}).get("readback", {})
                receipt["cross_promo_qr_embedded"] = all(
                    readback.get(k) is True for k in ("verified", "cross_promo_qr_embedded", "cross_promo_qr_at_end")
                )
            if visual_recipe is not None:
                receipt["visual_recipe"] = visual_recipe
                if checks and checks.get("strategy_version") is not None:
                    receipt["strategy_version"] = checks["strategy_version"]
                if checks and "bgm" in checks:
                    receipt["bgm"] = checks["bgm"]
                    if checks["bgm"].get("bgm_match_reason"):
                        receipt["bgm_match_reason"] = checks["bgm"]["bgm_match_reason"]
                if platform == "shipinhao":
                    for key in ("outro_qr_embedded", "outro_qr_size", "outro_duration_s", "outro_evidence"):
                        if key in checks:
                            receipt[key] = checks[key]
            atomic_write_text(receipt_file, json.dumps(receipt, ensure_ascii=False, indent=2))
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        if (receipt["job_id"] != job_id or receipt["draft_id"] != external_id or receipt["platform"] != platform
                or receipt["status"] != status or receipt["title"] != title
                or (platform == "wechat" and (checks or {}).get("readback", {}).get("cross_promo_qr_embedded")
                    and (receipt.get("cross_promo_qr_embedded") is not True
                         or receipt["qc"].get("readback") != checks["readback"]))
                or receipt.get("visual_recipe") != visual_recipe
                or (visual_recipe is not None and receipt.get("bgm") != (checks or {}).get("bgm"))
                or (platform in VIDEO_PLATFORMS and (receipt["qc"] != checks
                    or receipt.get("strategy_version") != checks.get("strategy_version")))):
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


def _intent_key(platform: str, packet: dict) -> str:
    # Preserve existing intent keys. New media must not cause an unresolved v3 draft to be replayed.
    return hashlib.sha256(json.dumps([platform, packet["title"], packet["markdown"]],
                                     ensure_ascii=False).encode()).hexdigest()


def _copy_key(text: str) -> str:
    if not isinstance(text, str) or len(text) > 100_000:
        raise ValueError("invalid draft copy")
    text = MARKDOWN_IMAGE.sub("", text)
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.I)
    key = "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())
    if not key:
        raise ValueError("missing draft copy")
    return key


def _overlaps(first: str, second: str) -> bool:
    # Compare five-character runs with multiplicity. Adding a new section or
    # moving paragraphs cannot hide a copy of most of the shorter draft.
    if first == second:
        return True
    span = min(len(first), len(second)) - 4
    if span <= 0:
        return False

    def runs(text):
        return Counter(text[i:i + 5] for i in range(len(text) - 4))

    return (runs(first) & runs(second)).total() * 5 >= span * 4


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("ambiguous draft packet")
    return obj


def _prior_packet(config, row, platform):
    path = Path(row["artifact_path"])
    if (path != assert_in_workspace(path, config) or path.parent != Path(row["bundle_dir"])
            or path.name != f"{platform}_draft_packet.json"):
        raise ValueError("untrusted draft packet")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("untrusted draft file")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("draft file changed")
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("oversized draft packet")
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or data.get("platform") != platform or data.get("draft_only") is not True:
        raise ValueError("incorrect draft identity")
    return data


def draft_exclusion_reason(config: StudioConfig, ledger: StudioLedger, platform: str, packet: dict) -> str:
    """Read only the requested history. Never create, change or resolve old intents."""
    jobs = config.exclude_draft_jobs
    if not jobs:
        return ""
    unknown = "prior_draft_unverifiable"
    try:
        with ledger._tx() as db:
            for job in jobs:
                rows = db.execute("""SELECT DISTINCT d.platform,d.status,d.artifact_path,d.external_id,j.bundle_dir
                    FROM studio_deliveries d JOIN studio_jobs j ON j.id=d.job_id
                    WHERE d.job_id=? AND d.status IN ('draft_saved','unconfirmed')""", (job,)).fetchall()
                if not rows or any(row["platform"] not in DRAFTS for row in rows):
                    return unknown
                relevant = [row for row in rows if row["platform"] == platform]
                if not relevant:
                    continue
                if len(relevant) != 1:
                    return unknown
                row = relevant[0]
                prior = _prior_packet(config, row, platform)
                intent = db.execute("""SELECT job_id,external_id FROM studio_draft_intents
                    WHERE fingerprint=? AND platform=?""", (_intent_key(platform, prior), platform)).fetchone()
                if not intent or intent["job_id"] != job:
                    return unknown
                if row["status"] == "draft_saved":
                    if not row["external_id"] or row["external_id"] != intent["external_id"]:
                        return unknown
                elif intent["external_id"] is not None:
                    return unknown
                for field in ("title", "markdown"):
                    if _overlaps(_copy_key(prior[field]), _copy_key(packet[field])):
                        return "duplicate_draft"
    except (OSError, sqlite3.Error, KeyError, ValueError, TypeError, RuntimeError):
        return unknown
    return ""


def _proofs(db: Any) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_proofs (
        fingerprint TEXT PRIMARY KEY, external_id TEXT NOT NULL, assets TEXT NOT NULL, readback TEXT NOT NULL)""")


def saved_proof(ledger: StudioLedger, platform: str, packet: dict, external_id: str) -> dict:
    with ledger._tx() as db:
        _proofs(db)
        row = db.execute("SELECT assets,readback FROM studio_draft_proofs WHERE fingerprint=? AND external_id=?",
                         (_intent_key(platform, packet), external_id)).fetchone()
        if row and json.loads(row["assets"]) == packet.get("asset_hashes"):
            return json.loads(row["readback"])
    return {}


def reserve_draft(ledger: StudioLedger, platform: str, packet: dict, job_id: str) -> tuple[str, str]:
    """Persist intent before the remote write. Ambiguous outcomes require reconciliation."""
    key = _intent_key(platform, packet)
    with ledger._tx() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_intents (
                   fingerprint TEXT PRIMARY KEY, job_id TEXT, platform TEXT, external_id TEXT)""")
        if db.execute("INSERT OR IGNORE INTO studio_draft_intents VALUES (?,?,?,NULL)",
                      (key, job_id, platform)).rowcount:
            return key, ""
        found = db.execute("SELECT external_id FROM studio_draft_intents WHERE fingerprint=?", (key,)).fetchone()
        return "", found[0] or ""


def confirm_draft(ledger: StudioLedger, key: str, external_id: str, *, packet: dict | None = None,
                  readback: dict | None = None) -> None:
    with ledger._tx() as db:
        if not db.execute("UPDATE studio_draft_intents SET external_id=? WHERE fingerprint=? AND external_id IS NULL",
                          (external_id, key)).rowcount:
            raise PolicyViolationError("draft intent already resolved")
        if packet and readback:
            _proofs(db)
            db.execute("INSERT INTO studio_draft_proofs VALUES (?,?,?,?)",
                       (key, external_id, json.dumps(packet["asset_hashes"]), json.dumps(readback)))


def release_unsent(ledger: StudioLedger, key: str) -> None:
    """Only for errors proven to precede remote draft submission."""
    with ledger._tx() as db:
        db.execute("DELETE FROM studio_draft_intents WHERE fingerprint=? AND external_id IS NULL", (key,))
