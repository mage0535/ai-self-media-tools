"""Replay only private, approved preparation data. Never serialize a generator or GPU state."""
from __future__ import annotations

import hashlib
import json
import os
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


def plan(slots, *, strategy, topic, sources, version, use_llm, mode, resume_from, accounts, config=None):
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
        parent_errors = {}
        done = set()
        if resume_from:
            row = db.execute("SELECT * FROM studio_workflow_jobs WHERE job_id=?", (resume_from,)).fetchone()
            if not row or row["action"] != "all" or row["mode"] != mode or row["status"] not in (
                    "failed", "partial", "cancelled"):
                raise ValueError("checkpoint_parent_invalid")
            parent = {r["platform"]: r for r in db.execute(
                "SELECT * FROM studio_preparation WHERE workflow_id=?", (resume_from,))}
            parent_errors = {
                i["platform"]: str(i.get("error") or "")
                for i in json.loads(row["result"] or "{}").get("items", [])
                if isinstance(i, dict) and i.get("platform") and not i.get("ok")
            }
            expected = {s["platform"] for s in slots}
            if (mode != "daily" and set(parent) != expected) or (
                    mode == "daily" and (not parent or not set(parent).issubset(expected))):
                raise ValueError("checkpoint_incomplete")
            done = {p for p, item in json.loads(row["accounts_json"]).items() if item.get("ok")}
            done.update(i["platform"] for i in json.loads(row["result"] or "{}").get("items", []) if i.get("ok"))
            # A previous sibling repair may already have completed this delivery.
            for summary, result in db.execute("""WITH RECURSIVE family(id) AS (
                SELECT ? UNION SELECT j.job_id FROM studio_workflow_jobs j JOIN family ON j.resume_from=family.id
                UNION SELECT j.resume_from FROM studio_workflow_jobs j JOIN family ON j.job_id=family.id
                    WHERE j.resume_from IS NOT NULL
                ) SELECT accounts_json,result FROM studio_workflow_jobs WHERE job_id IN family""", (resume_from,)):
                done.update(p for p, item in json.loads(summary or "{}").items() if item.get("ok"))
                done.update(i["platform"] for i in json.loads(result or "{}").get("items", []) if i.get("ok"))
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
                # A failed job is itself part of the recommendation history. Bind
                # reuse to the verified original slot, not today's reserve ordering.
                raw = previous["payload"]
                old, current = json.loads(previous["context"]), json.loads(context)
                original, proposed = old.pop("slot"), current.pop("slot")
                if (old != current or original["platform"] != platform
                        or original.get("override_digest") != proposed.get("override_digest")):
                    raise ValueError("checkpoint_stale")
                if raw:
                    if _sha((previous["context"] + raw).encode()) != previous["digest"]:
                        raise ValueError("checkpoint_corrupt")
                    context, slot = previous["context"], original
                    record = json.loads(raw)
                    for path, digest in record["assets"].items():
                        p = Path(path)
                        if p.is_symlink() or not p.is_file() or _sha(p.read_bytes()) != digest:
                            raise ValueError("checkpoint_asset_changed")
                    index = record.get("fallback", 0)
                    if type(index) is not int or not 0 <= index <= min(2, len(slot.get("fallbacks", ()))):
                        raise ValueError("checkpoint_corrupt")
                    if index:
                        slot = dict(slot["fallbacks"][index - 1], fallback_index=index,
                                    fallbacks=slot.get("fallbacks", ()))
                    if not topic and not slot.get("override_digest") and slot != proposed:
                        from .topic_selection import _duplicate, _pending
                        if (not config or _pending(db, platform)
                                or _duplicate(db, config, platform, slot["topic"])):
                            raise ValueError("checkpoint_stale")
                    # Do not replay a daily checkpoint whose prepared script/exhibits already failed on a local
                    # editorial/visual/TTS gate; releasing cached[platform] allows clean regeneration. If the
                    # parent also exhausted its fallback slots, switch to today's fresh proposed slot & reserves.
                    err = parent_errors.get(platform, "")
                    retryable_daily = mode == "daily" and (
                        err in ("failed:visual_verbal_sync", "speech_failed", "content_gate_failed")
                        or (err.startswith(("poster:", "storyboard:", "narration:", "demonstrations:"))
                            and err not in ("poster:vision_transport_rejected", "poster:Error"))
                    )
                    if retryable_daily:
                        if not topic and not original.get("override_digest") and index >= min(2, len(original.get("fallbacks", ()))):
                            context = _encode(dict(policy=_POLICY, slot=proposed, strategy=strategy["version"],
                                                   plan_hash=_sha(_encode(strategy).encode()), topic=topic,
                                                   source_hash=_sha(_encode([sources, version]).encode()), use_llm=use_llm))
                            slot = proposed
                    else:
                        cached[platform] = record["payload"]
                elif requested and platform not in requested:
                    raise ValueError("checkpoint_missing")
            db.execute("INSERT INTO studio_preparation(workflow_id,platform,context) VALUES (?,?,?)",
                       (wid, platform, context))
            selected.append(slot)
        return selected, cached


@contextmanager
def bind(platform, cached, *, fallback=0):
    marker = _SLOT.set((platform, cached.get(platform), fallback))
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
    platform, previous, fallback = slot
    raw = _encode(dict(payload=payload, fallback=fallback, assets={str(p): _sha(p.read_bytes()) for p in assets}))
    with control.transaction(write=True) as db:
        control.check(db)
        key = control.workflow_id(), platform
        context = db.execute("SELECT context FROM studio_preparation WHERE workflow_id=? AND platform=?", key).fetchone()[0]
        db.execute("UPDATE studio_preparation SET payload=?,digest=? WHERE workflow_id=? AND platform=?",
                   (raw, _sha((context + raw).encode()), *key))
        state = "revalidated" if previous else "saved"
        if payload.get("stage") in ("story", "demonstrations"):
            state = "cached_" + payload["stage"]
        progress.append(db, key[0], "checkpoint", platform=platform, state=state)


def stage_key(kind, *inputs):
    return _sha(_encode([kind, *inputs]).encode())


def partial(stage, story, *, demonstrations=None, recipe=None, assets=()):
    """Keep independently reviewed inputs on a failed take, never mark them ready."""
    if _SLOT.get() and control.workflow_id():
        save(dict(story=story, demonstrations=demonstrations, recipe=recipe, stage=stage, passed=False),
             assets=assets)


def cover_key(platform, script, card, recipe, demonstrations):
    from .poster import _MODEL
    return stage_key("poster-native-v2" if demonstrations else "poster-v1", platform, _sha(script.read_bytes()), _sha(card.read_bytes()),
                     recipe, demonstrations, _MODEL, os.environ.get("STUDIO_ART_AUTHORIZATION_REVISION", ""))


def previous_cover(saved, key, root):
    """Only reuse a verified sibling, and still go through the poster proof gate."""
    record = (saved or {}).get("approved_cover")
    if not record or record.get("key") != key:
        return None
    image = Path(record["path"])
    review = image.with_suffix(".review.json")
    script = image.parent / "script.md"
    try:
        if (image.parent.parent != root.parent or image.name != "cover.png" or image.parent == root
                or image.parent.is_symlink() or any(p.is_symlink() or not p.is_file()
                                                   for p in (image, review, script))
                or _sha(image.read_bytes()) != record["image"] or _sha(review.read_bytes()) != record["review"]
                or script.read_bytes() != (root / "script.md").read_bytes()):
            return None
    except OSError:
        return None
    return image


def remember_cover(platform, key, image):
    """Attach immutable proof to this attempt only, after the generator resumed."""
    wid = control.workflow_id()
    if not wid:
        return
    proof = image.with_suffix(".review.json")
    if not proof.is_file() or proof.is_symlink():
        return
    record = dict(path=str(image), key=key, image=_sha(image.read_bytes()), review=_sha(proof.read_bytes()))
    with control.transaction(write=True) as db:
        control.check(db)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_preparation'").fetchone():
            return
        row = db.execute("SELECT context,payload,digest FROM studio_preparation WHERE workflow_id=? AND platform=?",
                         (wid, platform)).fetchone()
        if not row or not row["payload"]:
            return
        if _sha((row["context"] + row["payload"]).encode()) != row["digest"]:
            raise ValueError("checkpoint_corrupt")
        payload = json.loads(row["payload"])
        if not payload["payload"].get("passed") or str(image.parent / "script.md") not in payload["assets"]:
            return
        payload["payload"]["approved_cover"] = record
        raw = _encode(payload)
        db.execute("UPDATE studio_preparation SET payload=?,digest=? WHERE workflow_id=? AND platform=?",
                   (raw, _sha((row["context"] + raw).encode()), wid, platform))
