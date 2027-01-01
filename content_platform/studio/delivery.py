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

from . import control, progress
from .accounts import VIDEO
from .config import PolicyViolationError, StudioConfig
from .draft_media import MARKDOWN_IMAGE
from .ledger import QR_CHECKS, StudioLedger
from .runtime import assert_in_workspace, atomic_write_text, dir_lock, slugify
from .sync import sync_to_onedrive

CST = timezone(timedelta(hours=8))
DRAFTS = ("juejin", "zhihu", "wechat")
XHS = "xiaohongshu"


def _hash(file: Path) -> str:
    with file.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


class LocalApproval:
    """Hold a validated delivery until every local gate in the batch passed."""

    def __init__(self, files, send):
        self._hashes = {path: _hash(path) for path in files.values()}
        self._send = send

    def intact(self):
        return bool(self._hashes) and all(not p.is_symlink() and p.is_file() and _hash(p) == digest
                                          for p, digest in self._hashes.items())

    def deliver(self):
        control.check()
        if not self.intact():
            raise ValueError("changed_after_local_review")
        return self._send()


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
                      ON CONFLICT(job_id, platform) DO UPDATE SET detail=excluded.detail
                      WHERE json_extract(studio_archives.detail,'$.archive_status') IS NOT 'verified'
                         OR json_extract(excluded.detail,'$.archive_status') = 'verified'""",
                   (detail["job_id"], detail["platform"], json.dumps(detail, ensure_ascii=False)))


def _verify_video_copy(folder, platform, checks, receipt):
    """Compare the staged files with the exact inventory approved by the final reviewer."""
    from .cinema_review import _qc_ok
    from .motion_review import valid_manifest
    from .gpu_worker import telemetry

    name = "cinema_evidence.json"
    source = folder / name
    try:
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != checks["evidence_sha256"]:
            raise PolicyViolationError("video evidence changed")
        evidence = json.loads(raw)
        movie = "feature_16x9.mp4" if VIDEO[platform].landscape else "short_9x16.mp4"
        required = {movie, "cover.png", "cover.review.json", "captions.srt", "script.md",
                    "发布粘贴卡.md", "jianying_draft/draft_content.json"}
        if "retention" in evidence or checks.get("retention"):
            from .jianying import STEMS
            reel = "jianying_draft/assets/picture.mp4"
            required.update({reel, "jianying_draft/sources.json", "jianying_draft/draft_meta_info.json"})
            required.update(f"jianying_draft/assets/{name}.wav" for _, name, _ in STEMS)
            proof = evidence["draft_roundtrip"]
            if (proof["passed"] is not True or proof["method"] != "ffmpeg_timeline_keyframes"
                    or proof["master"] != evidence["files"][movie] or proof["picture"] != evidence["files"][reel]
                    or evidence["presenter"]["state"] != checks["presenter_state"]):
                raise PolicyViolationError("editable timeline differs from final review")
        if platform == "shipinhao":
            required.add("evidence/shot_outro.png")
            if checks.get("outro_qr_embedded") is not True or evidence.get("outro_qr_embedded") is not True:
                raise PolicyViolationError("unverified video outro")
        if (evidence["platform"] != platform or telemetry(evidence) != telemetry(checks)
                or telemetry(receipt) != telemetry(checks) or not valid_manifest(platform, evidence)
                or not _qc_ok(platform, evidence["qc"])
                or any(checks.get(key) is not True for key in evidence["qc"])
                or evidence["visual_recipe"] != receipt["visual_recipe"] or evidence["bgm"] != checks["bgm"]
                or not required.issubset(evidence["files"])
                or receipt["sha256"] != {**evidence["files"], name: checks["evidence_sha256"]}):
            raise PolicyViolationError("video differs from final review")
    except PolicyViolationError:
        raise
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise PolicyViolationError("missing or invalid video evidence") from exc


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
        from .motion_review import required_shots
        from .playbooks import get_playbook

        if not visual_recipe or not remotion_complete(checks or {}):
            raise PolicyViolationError("video template not rendered")
        validate_recipe(visual_recipe, get_playbook(platform))
        cuts = visual_recipe["transitions"]
        used = checks.get("transitions", [])
        if (len(used) < 3 or used != [cuts[i % len(cuts)] for i in range(len(used))]
                or checks.get("bgm", {}).get("category") != visual_recipe["bgm_mood"]):
            raise PolicyViolationError("video template mismatch")
        if sync:
            from .visual_sync import demo_metrics
            score = checks.get("vlm_motion_score")
            if (not any(g.get("name") == "cinema_final" for g in gates)
                    or (not demo_metrics(platform, checks) and (
                        checks.get("render_backend") != "digital_24g_wan22"
                        or checks.get("motion_mode") not in ("daily", "acceptance")
                        or type(checks.get("i2v_shots_count")) is not int
                        or checks["i2v_shots_count"] != required_shots(platform, checks["motion_mode"])
                        or type(score) not in (float, int) or not 8.5 <= score <= 10))
                    or not checks.get("evidence_sha256") or "cinema_evidence.json" not in files):
                raise PolicyViolationError("missing video final review")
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
            if platform in VIDEO_PLATFORMS and sync:
                from .scene_media import SCHEMA
                # Old receipts stay readable. A new film without the contract never becomes one.
                if (checks or {}).get("schema_version") != SCHEMA:
                    raise PolicyViolationError("scene evidence contract missing")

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
                receipt.update({key: readback.get(key) is True for key in QR_CHECKS})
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
                         or receipt["qc"].get("readback") != checks["readback"]
                         or any(k in checks["readback"] and receipt.get(k) is not checks["readback"][k]
                                for k in QR_CHECKS)))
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
        if platform in (*DRAFTS, XHS):
            if (receipt.get("gates") != gates or receipt.get("paste_summary") != (summary or {})
                    or receipt.get("qc") != (checks or {})
                    or any(src.is_symlink() or not assert_in_workspace(src, config).is_file()
                           or _hash(src) != receipt["sha256"][k] for k, src in files.items())):
                raise PolicyViolationError("current article does not match archive")
        relative = f"{platform}/{folder.name}"
        if sync:
            if platform in VIDEO_PLATFORMS:
                if receipt.get("gates") != gates or receipt.get("paste_summary") != (summary or {}):
                    raise PolicyViolationError("video receipt changed")
                _verify_video_copy(folder, platform, checks, receipt)
            progress.emit("onedrive", state="started", platform=platform, content_id=job_id)
            try:
                result = sync_to_onedrive(folder, relative, config)
            except Exception:
                progress.emit("onedrive", state="failed", platform=platform, content_id=job_id)
                raise
            progress.emit("onedrive", state="manifest_verified" if result.get("synced") else "pending",
                          platform=platform, content_id=job_id)
        else:
            result = {"synced": False, "skipped": True}
        paste = receipt["paste_summary"]
        cover = next((k for k in ("cover.png", "01_封面.png", "diagram.png") if k in files), "")
        detail = {**receipt, "archive_status": "verified" if result.get("synced") else ("pending" if sync else "local"),
                  "archive_path": result.get("remote_path", "").partition(":")[2] or relative,
                  "cover_path": str(folder / cover) if cover else "",
                  "paste_card": "\n\n".join([paste.get("title", ""), paste.get("body", ""), " ".join(paste.get("tags", [])),
                                               *([paste["comment"]] if paste.get("comment") else [])]).strip(),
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


def _signature(text: str) -> bytes:
    """Store five-character multiset fingerprints, never a second copy of the article."""
    text = _copy_key(text)
    return b"".join(hashlib.blake2s(text[i:i + 5].encode(), digest_size=16).digest()
                    for i in range(max(1, len(text) - 4)))


def _overlaps(first: bytes, second: bytes) -> bool:
    if any(not isinstance(s, bytes) or not s or len(s) % 16 for s in (first, second)):
        raise ValueError("invalid draft signature")
    if first == second:
        return True

    def runs(data):
        return Counter(data[i:i + 16] for i in range(0, len(data), 16))

    # At least 80% of the shorter text, including repeated and reordered paragraphs.
    return (runs(first) & runs(second)).total() * 5 >= min(len(first), len(second)) // 16 * 4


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


class DraftConflict(PolicyViolationError):
    def __init__(self, reason, job_id="", pending=False):
        super().__init__(reason)
        self.details = {"reconcile_required": pending}
        if isinstance(job_id, str) and re.fullmatch(r"[\w-]{1,64}", job_id):
            self.details["original_job_id"] = job_id


def _remember_copy(db, key, signatures):
    db.execute("INSERT OR IGNORE INTO studio_draft_signatures VALUES (?,?,?)", (key, *signatures))


def _check_drafts(db, config, platform, packet, job_id, *, backfill=False):
    """Check the original job's evidence before a new, same-platform write."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    requested = set(config.exclude_draft_jobs)
    unknown = "prior_draft_unverifiable"
    for job in requested:
        platforms = {r[0] for r in db.execute("""SELECT platform FROM studio_deliveries
            WHERE job_id=? AND status IN ('draft_saved','drafted','unconfirmed')""", (job,))}
        if not platforms or not platforms.issubset(DRAFTS):
            raise DraftConflict(unknown, job, True)

    candidate = _intent_key(platform, packet)
    proposed = (_signature(packet["title"]), _signature(packet["markdown"]))
    history = {}
    for row in db.execute("""SELECT DISTINCT d.job_id,d.status,d.artifact_path,d.external_id,j.bundle_dir
            FROM studio_deliveries d LEFT JOIN studio_jobs j ON j.id=d.job_id
            WHERE d.platform=? AND d.status IN ('draft_saved','drafted','unconfirmed')""", (platform,)):
        history.setdefault(row["job_id"], []).append(row)

    # Also cover a crash or concurrent submission between reservation and receipt.
    intents = {}
    if "studio_draft_intents" in tables:
        for row in db.execute("SELECT * FROM studio_draft_intents WHERE platform=?", (platform,)):
            job = row["job_id"]
            if job in intents:
                raise DraftConflict(unknown, job, True)
            intents[job] = row
            history.setdefault(job, [])

    for job, rows in history.items():
        intent = intents.get(job)
        key = intent["fingerprint"] if intent else None
        if job_id and job == job_id and candidate == key and job not in requested:
            # Only the original exact reservation can reuse its existing proof.
            continue
        pending = not intent["external_id"] if intent else any(r["status"] == "unconfirmed" for r in rows)
        try:
            prior = None
            # Older receipts predate intents. Bind their index to the ledger
            # identity without manufacturing a confirmed intent or destination.
            index = key
            if not key:
                refs = sorted((r["artifact_path"], r["external_id"]) for r in rows)
                index = "legacy:" + hashlib.sha256(json.dumps([platform, job, refs]).encode()).hexdigest()
            if job not in requested and "studio_draft_signatures" in tables:
                prior = db.execute("SELECT title,body FROM studio_draft_signatures WHERE fingerprint=?",
                                   (index,)).fetchone()
            if prior is None:
                # Pre-index deployments may lack an intent. Validate the original
                # packet in its own workspace. Explicit exclusions still require
                # the stronger intent/receipt binding and fail on missing evidence.
                paths = {row["artifact_path"] for row in rows}
                if len(paths) != 1 or (job in requested and not intent):
                    raise DraftConflict(unknown, job, True)
                if intent:
                    for row in rows:
                        if row["status"] in ("draft_saved", "drafted") and not row["external_id"]:
                            raise DraftConflict(unknown, job, True)
                        if ((row["status"] in ("draft_saved", "drafted") or (row["external_id"] and not pending))
                                and row["external_id"] != intent["external_id"]):
                            raise DraftConflict(unknown, job, True)
                original = _prior_packet(config, rows[0], platform)
                if key and key != _intent_key(platform, original):
                    raise DraftConflict(unknown, job, True)
                prior = (_signature(original["title"]), _signature(original["markdown"]))
                if backfill:
                    _remember_copy(db, index, prior)
            if any(_overlaps(old, new) for old, new in zip(prior, proposed, strict=True)):
                raise DraftConflict("duplicate_draft", job, pending)
        except DraftConflict:
            raise
        except (OSError, KeyError, ValueError, TypeError, RuntimeError) as exc:
            raise DraftConflict(unknown, job, True) from exc
    return proposed


def draft_exclusion_reason(config: StudioConfig, ledger: StudioLedger, platform: str, packet: dict,
                           *, job_id="", details=None) -> str:
    """Read-only early rejection. The decisive check is inside the reservation transaction."""
    try:
        with ledger._tx() as db:
            _check_drafts(db, config, platform, packet, job_id)
    except DraftConflict as exc:
        if details is not None:
            details.update(exc.details)
        return str(exc)
    except (sqlite3.Error, KeyError, ValueError, TypeError, RuntimeError):
        return "prior_draft_unverifiable"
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


def reserve_draft(ledger: StudioLedger, platform: str, packet: dict, job_id: str, *,
                  config: StudioConfig | None = None) -> tuple[str, str]:
    """Serialize similarity checks and reservation, including across worker processes."""
    key = _intent_key(platform, packet)
    with ledger._tx() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_intents (
                   fingerprint TEXT PRIMARY KEY, job_id TEXT, platform TEXT, external_id TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_signatures (
                   fingerprint TEXT PRIMARY KEY, title BLOB NOT NULL, body BLOB NOT NULL)""")
        found = db.execute("SELECT job_id,external_id FROM studio_draft_intents WHERE fingerprint=?", (key,)).fetchone()
        if found:
            if config is not None and found["job_id"] != job_id:
                raise DraftConflict("duplicate_draft", found["job_id"], not found["external_id"])
            return "", found["external_id"] or ""
        if config is not None:
            signatures = _check_drafts(db, config, platform, packet, job_id, backfill=True)
        else:
            signatures = (_signature(packet["title"]), _signature(packet["markdown"]))
        db.execute("INSERT INTO studio_draft_intents VALUES (?,?,?,NULL)", (key, job_id, platform))
        control.reserve(db, key, platform)
        _remember_copy(db, key, signatures)
        return key, ""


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
        control.settle(db, key)
        if packet and readback and readback.get("verified") is True:
            control.resolve_verified_draft(db, key)


def release_unsent(ledger: StudioLedger, key: str) -> None:
    """Only for errors proven to precede remote draft submission."""
    with ledger._tx() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='studio_outbound'").fetchone():
            if db.execute("SELECT 1 FROM studio_outbound WHERE kind='draft' AND identity=? AND state!='reserved'",
                          (key,)).fetchone():
                return
            db.execute("DELETE FROM studio_outbound WHERE kind='draft' AND identity=?", (key,))
        removed = db.execute("DELETE FROM studio_draft_intents WHERE fingerprint=? AND external_id IS NULL", (key,))
        if removed.rowcount and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_draft_signatures'").fetchone():
            db.execute("DELETE FROM studio_draft_signatures WHERE fingerprint=?", (key,))
