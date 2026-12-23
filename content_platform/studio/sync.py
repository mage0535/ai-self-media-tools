"""Restricted OneDrive synchronization helper via rclone with readback verification."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import StudioConfig, assert_not_in_kmm_dir, assert_safe_rclone_subpath


def sync_to_onedrive(
    local_dir: Path | str,
    relative_subpath: str,
    config: StudioConfig,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy a Studio output directory to OneDrive under Obsidian/自媒体工坊 and verify via lsjson."""
    safe_subpath = assert_safe_rclone_subpath(relative_subpath)
    src = assert_not_in_kmm_dir(Path(local_dir), config)
    if not src.exists():
        return {"synced": False, "reason": "local_path_missing", "local_path": str(src)}
    if not config.rclone_remote:
        return {"synced": False, "reason": "rclone_remote_not_configured", "local_path": str(src)}
    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        return {"synced": False, "reason": "rclone_binary_missing", "local_path": str(src)}

    remote_dest = f"{config.rclone_remote}/{safe_subpath}"
    base_cmd = [rclone_bin]
    if config.rclone_config:
        base_cmd.extend(["--config", str(config.rclone_config)])

    if dry_run:
        return {
            "synced": False,
            "dry_run": True,
            "local_path": str(src),
            "remote_path": remote_dest,
        }

    copy_cmd = [
        *base_cmd,
        "copy",
        str(src),
        remote_dest,
        "--update",
        "--transfers",
        "6",
        "--checkers",
        "8",
        "--create-empty-src-dirs",
    ]
    try:
        proc = subprocess.run(copy_cmd, capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return {"synced": False, "reason": "rclone_copy_timeout", "remote_path": remote_dest}
    if proc.returncode != 0:
        return {
            "synced": False,
            "reason": f"rclone_copy_failed:{proc.returncode}",
            "detail": (proc.stderr or proc.stdout)[:240],
            "remote_path": remote_dest,
        }

    ls_cmd = [*base_cmd, "lsjson", remote_dest]
    try:
        verify = subprocess.run(ls_cmd, capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        return {"synced": False, "reason": "rclone_readback_timeout", "remote_path": remote_dest}
    if verify.returncode != 0:
        return {
            "synced": False,
            "reason": f"rclone_readback_failed:{verify.returncode}",
            "detail": (verify.stderr or verify.stdout)[:240],
            "remote_path": remote_dest,
        }
    try:
        entries = json.loads(verify.stdout or "[]")
    except ValueError:
        entries = []
    expected = sorted(p.name for p in src.iterdir()) if src.is_dir() else [src.name]
    verified = [str(item.get("Name") or "") for item in entries if isinstance(item, dict) and item.get("Name")]
    missing = sorted(set(expected) - set(verified))
    return {
        "synced": len(verified) > 0 and not missing,
        "remote_path": remote_dest,
        "verified_files": verified,
        "verified_count": len(verified),
        "missing_files": missing,
    }
