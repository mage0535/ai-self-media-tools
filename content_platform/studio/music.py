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

# Style is an explicit property of the recording, never inferred from slot order.
_STYLES = {
    "tech_pulse": {"synth_pop_electronic", "light_electronic"},
    "office_lofi": {"lofi_chillhop", "lofi", "chillhop"},
    "pet_warm": {"acoustic_guitar", "soft_piano"},
    "global_upbeat": {"upbeat_power_pop", "pop_beat"},
}
_ACCOUNTS = dict(tech_pulse="bilibili", office_lofi="shipinhao", pet_warm="douyin_pet",
                 global_upbeat="youtube_shorts")


def _validate_inventory(tracks):
    if (not isinstance(tracks, list)
            or any(not isinstance(t, dict) or t.get("style") not in _STYLES.get(t.get("category"), set())
                   for t in tracks)
            or any(sum(t["category"] == name for t in tracks) < 4 for name in _STYLES)
            or any(len({t[k] for t in tracks}) != len(tracks) for k in ("sha256", "pcm"))):
        raise ValueError("invalid_track_inventory")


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


def install_library(config, *, sources=None):
    """Publish the catalog only once all recordings, metadata and categories pass."""
    from tempfile import TemporaryDirectory

    settings = _settings(config)
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    seen, tracks = set(), []
    with TemporaryDirectory(dir=root) as work:
        for slot, source in enumerate(settings["sources"] if sources is None else sources):
            category = source.get("category")
            if category not in _STYLES:
                raise ValueError("missing_music_category")
            plan = _resolve(settings, source, _ACCOUNTS[category], str(slot), work)
            audio = Path(plan["audio_path"])
            metadata = Path(plan["source_record_path"]).read_bytes()
            record = json.loads(metadata)
            style = record.get("style")
            if record.get("category") != category or style not in _STYLES[category]:
                raise ValueError("invalid_music_style")
            fingerprint = _pcm_hash(audio)
            if fingerprint in seen:
                raise ValueError("duplicate_instrumental")
            seen.add(fingerprint)
            folder = assert_in_workspace(root / category / plan["fingerprint"], config)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Preserve v4.0 metadata for rollback even for a reused warm recording.
            dest = folder / "bgm_source.json"
            if dest.is_file() and dest.read_bytes() != metadata:
                folder = assert_in_workspace(folder / plan["source_record_sha256"], config)
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write_bytes(folder / "bgm.mp3", audio.read_bytes())
            atomic_write_bytes(folder / "bgm_source.json", metadata)
            tracks.append(dict(category=category, style=style, sha256=plan["fingerprint"], pcm=fingerprint,
                               folder=str(folder.relative_to(root)), metadata=plan["source_record_sha256"]))
    _validate_inventory(tracks)
    atomic_write_bytes(root / "library.json", json.dumps(tracks, indent=2).encode())
    return tracks


def select_track(config, platform, job_id):
    category = get_playbook(platform)["bgm"]
    root = assert_in_workspace(config.workspace_dir / "instrumentals", config)
    tracks = json.loads(assert_in_workspace(root / "library.json", config).read_text())
    _validate_inventory(tracks)
    pool = [r for r in tracks if r["category"] == category]
    identity = hashlib.sha256((platform + "\0" + job_id).encode()).hexdigest()
    db = sqlite3.connect(assert_in_workspace(root / "rotation.sqlite", config), timeout=90)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS plays(job TEXT PRIMARY KEY, category TEXT, digest TEXT)")
        cached = db.execute("SELECT digest FROM plays WHERE job=?", (identity,)).fetchone()
        recent = dict(db.execute("SELECT digest,max(rowid) FROM plays WHERE category=? GROUP BY digest", (category,)))
        selected = (next(t for t in pool if t["sha256"] == cached[0]) if cached else
                    min(pool, key=lambda t: recent.get(t["sha256"], 0)))
        folder = assert_in_workspace(root / selected["folder"], config)
        source = dict(audio_path=str(folder / "bgm.mp3"), record_path=str(folder / "bgm_source.json"))
        plan = _resolve(_settings(config), source, platform, identity, root)
        if plan["fingerprint"] != selected["sha256"] or plan["source_record_sha256"] != selected["metadata"]:
            raise ValueError("track_changed")
        record = json.loads(Path(plan["source_record_path"]).read_bytes())
        if record["category"] != category or record["style"] != selected["style"]:
            raise ValueError("invalid_music_style")
        db.execute("INSERT OR IGNORE INTO plays VALUES(?,?,?)", (identity, category, plan["fingerprint"]))
        db.commit()
        return dict(category=category, id=plan["attribution"]["title"], path=plan["audio_path"],
                    source=plan["attribution"]["artist"], license=plan["license"], sha256=plan["fingerprint"],
                    style=selected["style"], fit_reason=category + " / " + selected["style"])
    finally:
        db.close()
