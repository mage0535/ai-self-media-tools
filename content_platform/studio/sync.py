"""Restricted OneDrive synchronization helper via rclone with readback verification."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import (
    StudioConfig,
    assert_not_in_kmm_dir,
    assert_safe_rclone_subpath,
    delivery_remote,
)


def sync_to_onedrive(
    local_dir: Path | str,
    relative_subpath: str,
    config: StudioConfig,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy a Studio output directory to OneDrive outside the knowledge vault and verify via lsjson."""
    safe_subpath = assert_safe_rclone_subpath(relative_subpath)
    src = assert_not_in_kmm_dir(Path(local_dir), config)
    if not src.exists():
        return {"synced": False, "reason": "local_path_missing", "local_path": str(src)}
    if not config.rclone_remote:
        return {"synced": False, "reason": "rclone_remote_not_configured", "local_path": str(src)}
    rclone_bin = shutil.which("rclone")
    if not rclone_bin:
        return {"synced": False, "reason": "rclone_binary_missing", "local_path": str(src)}

    remote_dest = f"{delivery_remote(config.rclone_remote)}/{safe_subpath}"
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
        "--immutable",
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
            "remote_path": remote_dest,
        }

    expected = ({p.relative_to(src).as_posix(): p.stat().st_size for p in src.rglob("*") if p.is_file()}
                if src.is_dir() else {src.name: src.stat().st_size})
    return _compare_listing(base_cmd, remote_dest, expected)


def _compare_listing(base_cmd, remote_dest, expected):
    """Fast remote check. Archive creation verifies local SHA-256 before this comparison."""
    ls_cmd = [*base_cmd, "lsjson", remote_dest, "--recursive", "--files-only"]
    try:
        verify = subprocess.run(ls_cmd, capture_output=True, text=True, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        return {"synced": False, "reason": "rclone_readback_timeout", "remote_path": remote_dest}
    if verify.returncode != 0:
        return {
            "synced": False,
            "reason": f"rclone_readback_failed:{verify.returncode}",
            "remote_path": remote_dest,
        }
    try:
        entries = json.loads(verify.stdout or "[]")
        if not isinstance(entries, list):
            raise ValueError
        actual = {}
        for entry in entries:
            name, size = entry["Path"], entry["Size"]
            if not isinstance(name, str) or name in actual or type(size) is not int or size < 0:
                raise ValueError
            actual[name] = size
    except (KeyError, ValueError, TypeError):
        return {"synced": False, "reason": "rclone_invalid_listing", "remote_path": remote_dest}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    wrong_size = sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k])
    return {
        "synced": bool(expected) and not missing and not wrong_size and not extra,
        "remote_path": remote_dest,
        "readback_mode": "names_count_bytes",
        "verified_files": sorted(actual),
        "verified_count": len(actual),
        "expected_count": len(expected),
        "missing_files": missing,
        "size_mismatch": wrong_size,
        "extra_count": len(extra),
    }
