"""Optional read-only cloud audit. Run with a delivery path of the form account/folder."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from .config import assert_safe_rclone_subpath, delivery_remote, load_studio_config
from .runtime import assert_in_workspace
from .strategy import PLATFORMS
from .sync import _compare_listing


def _digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def _local_manifest(config, relative):
    if assert_safe_rclone_subpath(relative) != relative or relative.count("/") != 1:
        raise ValueError
    platform, _ = relative.split("/")
    if platform not in PLATFORMS:
        raise ValueError
    folder = config.workspace_dir.expanduser().resolve() / "deliveries" / relative
    if folder != assert_in_workspace(folder, config) or not folder.is_dir():
        raise ValueError
    files = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError
        if path.is_file():
            name = path.relative_to(folder).as_posix()
            if name != assert_safe_rclone_subpath(name) or path.stat().st_nlink != 1:
                raise ValueError
            files[name] = path.stat().st_size
    if not 0 < files.get("receipt.json", 0) <= 4_000_000:
        raise ValueError
    raw = (folder / "receipt.json").read_bytes()
    receipt = json.loads(raw)
    content_id = receipt["job_id"]
    if not re.fullmatch("[a-f0-9]{12}", content_id) or receipt["platform"] != platform:
        raise ValueError
    with closing(sqlite3.connect(config.db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT detail FROM studio_archives WHERE job_id=? AND platform=?",
                         (content_id, platform)).fetchone()
    detail = json.loads(row[0]) if row else {}
    if (detail.get("archive_status") != "verified" or detail.get("retired_at")
            or Path(detail.get("archive_path", "")).parts[-2:] != Path(relative).parts
            or any(k not in detail or detail[k] != v for k, v in receipt.items())
            or not receipt["sha256"] or sorted(receipt["sha256"]) != receipt["files"]
            or "receipt.json" in receipt["sha256"] or set(files) != set(receipt["sha256"]) | {"receipt.json"}):
        raise ValueError
    for name, expected in receipt["sha256"].items():
        with (folder / name).open("rb") as stream:
            if _digest(stream) != expected:
                raise ValueError
    # The receipt is itself uploaded. Hash it in memory only, never inside itself.
    return files, {**receipt["sha256"], "receipt.json": hashlib.sha256(raw).hexdigest()}


def verify_download(config, relative: str) -> dict:
    """Download one file at a time into an anonymous temporary file, never into the workspace."""
    result = {"verified": False, "verified_count": 0, "readback_mode": "download_sha256"}
    try:
        sizes, hashes = _local_manifest(config, relative)
        result["expected_count"] = len(sizes)
        exe = shutil.which("rclone")
        root = delivery_remote(config.rclone_remote)
        if not exe or not root:
            return {**result, "reason": "remote_unavailable"}
        remote = f"{root}/{relative}"
        args = [exe] + (["--config", str(config.rclone_config)] if config.rclone_config else [])
        if not _compare_listing(args, remote, sizes)["synced"]:
            return {**result, "reason": "listing_unverified"}
        for name, size in sizes.items():
            with tempfile.TemporaryFile() as stream:
                proc = subprocess.run([*args, "cat", f"{remote}/{name}", "--count", str(size + 1),
                                       "--retries", "1"], stdout=stream, stderr=subprocess.DEVNULL,
                                      timeout=600, check=False)
                if proc.returncode or stream.seek(0, 2) != size:
                    return {**result, "reason": "incomplete_download"}
                stream.seek(0)
                if _digest(stream) != hashes[name]:
                    return {**result, "reason": "content_mismatch"}
            result["verified_count"] += 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        return {**result, "reason": "unverified_archive"}
    return {**result, "verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("relative", metavar="account/folder")
    outcome = verify_download(load_studio_config(), parser.parse_args().relative)
    print(json.dumps(outcome))
    raise SystemExit(0 if outcome["verified"] else 1)
