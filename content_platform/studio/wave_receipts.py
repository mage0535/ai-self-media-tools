"""只在同一获准工作流的明确续跑中复用已通过审核的动作，绝不调用云端。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import control, progress
from .motion_review import _digest, approved_clips

_FIELDS = ("source", "relevance", "start_pose_verified", "start_frame_sha256", "start_frame_attempt")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _sha(value):
    return hashlib.sha256(_encode(value).encode()).hexdigest()


def _family(db):
    return [
        r[0]
        for r in db.execute(
            """WITH RECURSIVE family(id) AS (
        SELECT ? UNION SELECT j.job_id FROM studio_workflow_jobs j JOIN family ON j.resume_from=family.id
        UNION SELECT j.resume_from FROM studio_workflow_jobs j JOIN family ON j.job_id=family.id
        WHERE j.resume_from IS NOT NULL) SELECT id FROM family""",
            (control.workflow_id(),),
        )
    ]


def _fingerprint(film, index):
    pack = film.pack
    scene = pack["scenes"][index]
    return _sha(
        [
            pack["platform"],
            pack["motion_mode"],
            pack["director_digest"],
            pack["aspect"],
            pack["topic"],
            {
                k: scene.get(k)
                for k in (
                    "narration",
                    "keyframe_prompt",
                    "motion_prompt",
                    "motion",
                    "negative_prompt",
                    "scene",
                )
            },
        ]
    )


def bind(film):
    """前置审核已通过，读取同一账户、本次版本的历史成功回执。损坏时在开机前阻断。"""
    if not control.workflow_id() or "director_digest" not in film.pack:
        return
    name = film.pack["platform"]
    with control.transaction(write=True) as db:
        control.check(db)
        db.execute("""CREATE TABLE IF NOT EXISTS studio_wave_receipts(
              workflow_id TEXT, platform TEXT, slot INTEGER, request_hash TEXT,
              payload TEXT, digest TEXT, PRIMARY KEY(workflow_id,platform,slot))""")
        old = [
            row
            for wid in _family(db)
            for row in db.execute(
                "SELECT slot,request_hash,payload,digest FROM studio_wave_receipts WHERE workflow_id=? AND platform=?",
                (wid, name),
            )
        ]
    for index, request, payload, checksum in old:
        if index not in film.actions or request != _fingerprint(film, index) or index in film.accepted:
            raise ValueError("checkpoint_motion_conflict")
        item = json.loads(payload)
        if _sha([request, item]) != checksum:
            raise ValueError("checkpoint_motion_corrupt")
        _copy(film, index, item)
        progress.emit("motion", state="reused", platform=name, scene=index + 1)
    if film.accepted and set(film.accepted) == set(film.actions):
        film.complete = True
    film.wave_owner = control.workflow_id()


def save(film, index):
    if not getattr(film, "wave_owner", None):
        return
    if film.wave_owner != control.workflow_id():
        raise ValueError("checkpoint_motion_owner")
    request = _fingerprint(film, index)
    path, proof = film.accepted[index]
    frame = film.frames[index]
    scene = film.pack["scenes"][index]
    item = {
        "still": str(frame),
        "video": str(path),
        "proof": proof,
        "fields": {k: scene[k] for k in _FIELDS},
        "review": _digest(frame.with_suffix(".review.json")),
    }
    with control.transaction(write=True) as db:
        control.check(db)
        db.execute(
            "INSERT INTO studio_wave_receipts VALUES(?,?,?,?,?,?)",
            (film.wave_owner, film.pack["platform"], index, request, _encode(item), _sha([request, item])),
        )


def _copy(film, index, item):
    current = film.root.parent
    video, frame = Path(item["video"]), Path(item["still"])
    original = video.parent.parent
    if (
        original.parent != current.parent
        or video.parent != original / "motion"
        or frame.parent != original / "keyframes"
        or original == current
    ):
        raise ValueError("checkpoint_motion_root")
    still = current / "keyframes" / frame.name
    still.parent.mkdir(exist_ok=True)
    clip = film.root / video.name
    proof = item["proof"]
    fields = item["fields"]
    if set(fields) != set(_FIELDS) or fields["start_pose_verified"] is not True:
        raise ValueError("checkpoint_motion_pose")
    for src, dest, expected in (
        (frame, still, fields["start_frame_sha256"]),
        (frame.with_suffix(".review.json"), still.with_suffix(".review.json"), item["review"]),
        (video, clip, proof["sha256"]),
        (video.with_suffix(".triptych.png"), clip.with_suffix(".triptych.png"), proof["strip_sha256"]),
    ):
        if src.resolve() != src or not src.is_file() or dest.resolve() != dest:
            raise ValueError("checkpoint_motion_path")
        with src.open("rb") as source, dest.open("xb") as out:
            while part := source.read(1 << 20):
                out.write(part)
        if _digest(dest) != expected:
            raise ValueError("checkpoint_motion_digest")
    scene = film.pack["scenes"][index]
    approved_clips(
        current,
        dict(scene, **fields, motion_paths=[str(clip)], motion_reviews=[proof]),
        film.pack["aspect"] == "16:9",
    )
    scene.update(fields)
    film.frames[index] = still
    film.accepted[index] = clip, proof
