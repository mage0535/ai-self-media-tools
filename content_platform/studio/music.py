"""Validate a rights-cleared local collection and rotate instrumental cues per work."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

from ..audio_plan_resolver import resolve_audio_plan
from .playbooks import get_playbook
from .runtime import assert_in_workspace, atomic_write_bytes

# Curated source slots. Order reflects measured attacks and regularity, not file names.
_GROUPS = {
    "tech_pulse": ((13, 12, 10, 9), "Steady arpeggios or regular accents for a technical walkthrough"),
    "office_lofi": ((11, 0, 2, 15), "Restrained piano dynamics leave room for a spoken explanation"),
    "pet_warm": ((14, 1, 7, 8), "Warm acoustic timbre and a gentle melodic line"),
    "global_upbeat": ((3, 5, 6, 4), "Bright lilting pulse for short cuts and demonstrations"),
}


def _pcm_hash(path):
    sample = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-t", "40", "-ac", "1",
                             "-ar", "8000", "-f", "s16le", "-"], capture_output=True, check=True, timeout=30)
    if not sample.stdout:
        raise ValueError("empty_music")
    return hashlib.sha256(sample.stdout).hexdigest()


def _settings(config):
    raw = json.loads(config.legacy_config_path.read_text(encoding="utf-8"))["audio_plan_resolver"]
    return {k: raw[k] for k in ("sources", "license_grants", "native_quality_script", "native_quality_sha256")}


def _resolve(settings, source, account, identity, directory):
    route = "youtube" if account == "youtube_shorts" else account
    plan = resolve_audio_plan({"audio_plan_resolver": dict(settings, sources=[source])},
                              {"id": identity, "platform": route}, directory)
    if plan.get("status") != "resolved" or plan["quality_evidence"]["status"] != "passed":
        raise ValueError("music_rights_or_quality_rejected")
    return plan


def install_library(config):
    """Provision only from operator-configured local files. No music acquisition."""
    from tempfile import TemporaryDirectory

    settings = _settings(config)
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    seen, tracks = set(), []
    if len(settings["sources"]) != 16:
        raise ValueError("require_sixteen_native_tracks")
    with TemporaryDirectory(dir=root) as work:
        for category, (slots, _) in _GROUPS.items():
            for slot in slots:
                account = {"pet_warm": "douyin_pet", "office_lofi": "shipinhao",
                           "tech_pulse": "bilibili", "global_upbeat": "youtube_shorts"}[category]
                plan = _resolve(settings, settings["sources"][slot], account, str(slot), work)
                audio = Path(plan["audio_path"])
                fingerprint = _pcm_hash(audio)
                if fingerprint in seen:
                    raise ValueError("duplicate_instrumental")
                seen.add(fingerprint)
                folder = assert_in_workspace(root / category / plan["fingerprint"], config)
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_write_bytes(folder / "bgm.mp3", audio.read_bytes())
                atomic_write_bytes(folder / "bgm_source.json", Path(plan["source_record_path"]).read_bytes())
                tracks.append(dict(category=category, sha256=plan["fingerprint"], pcm=fingerprint,
                                   metadata=plan["source_record_sha256"]))
    atomic_write_bytes(root / "library.json", json.dumps(tracks, indent=2).encode())
    return tracks


def select_track(config, platform, job_id):
    category = get_playbook(platform)["bgm"]
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    tracks = json.loads(assert_in_workspace(root / "library.json", config).read_text())
    pool = [r for r in tracks if r["category"] == category]
    if len(pool) != 4 or any(len({r[k] for r in tracks}) != 16 for k in ("sha256", "pcm")):
        raise ValueError("invalid_track_inventory")
    identity = hashlib.sha256((platform + "\0" + job_id).encode()).hexdigest()
    db = sqlite3.connect(assert_in_workspace(root / "rotation.sqlite", config), timeout=90)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS plays(job TEXT PRIMARY KEY, category TEXT, digest TEXT)")
        cached = db.execute("SELECT digest FROM plays WHERE job=?", (identity,)).fetchone()
        recent = dict(db.execute("SELECT digest,max(rowid) FROM plays WHERE category=? GROUP BY digest", (category,)))
        selected = (next(t for t in pool if t["sha256"] == cached[0]) if cached else
                    min(pool, key=lambda t: recent.get(t["sha256"], 0)))
        folder = assert_in_workspace(root / category / selected["sha256"], config)
        source = dict(audio_path=str(folder / "bgm.mp3"), record_path=str(folder / "bgm_source.json"))
        plan = _resolve(_settings(config), source, platform, identity, root)
        if plan["fingerprint"] != selected["sha256"] or plan["source_record_sha256"] != selected["metadata"]:
            raise ValueError("track_changed")
        db.execute("INSERT OR IGNORE INTO plays VALUES(?,?,?)", (identity, category, plan["fingerprint"]))
        db.commit()
        return dict(category=category, id=plan["attribution"]["title"], path=plan["audio_path"],
                    source=plan["attribution"]["artist"], license=plan["license"], sha256=plan["fingerprint"],
                    fit_reason=_GROUPS[category][1])
    finally:
        db.close()
