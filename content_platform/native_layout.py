"""Deployment anchors for the optional, privileged legacy worker.

An administrator can map a key to its existing absolute path in the
system-owned native.json file. Never trust task arguments, the working
directory or environment variables for code, identity or proof locations.
Studio and the lightweight CLI need no native deployment.
"""
import json
import os
import stat
from ipaddress import IPv4Address
from pathlib import Path
from socket import INADDR_LOOPBACK

LOOPBACK = str(IPv4Address(INADDR_LOOPBACK))
CONTROL_URL = f"http://{LOOPBACK}:22120"
_SYSTEM_CONFIG = Path("/etc/ai-self-media-tools")
_STATE = Path("/var/lib/ai-self-media-tools")


def _check_file(path: Path) -> None:
    if os.name != "posix" or not path.is_absolute() or ".." in path.parts:
        raise PermissionError("native_file_not_absolute")
    for entry in (*reversed(path.parents), path):
        info = entry.lstat()
        required = stat.S_ISREG if entry == path else stat.S_ISDIR
        if not required(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError("native_file_untrusted")


def _read_layout(file: Path) -> dict:
    if os.name != "posix":
        return {}
    try:
        _check_file(file)
    except FileNotFoundError:
        return {}
    values = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(values, dict):
        raise ValueError("native_layout_invalid")
    return values


_LAYOUT = _read_layout(_SYSTEM_CONFIG / "native.json")


def location(key: str, default: Path | None = None) -> Path:
    if key not in _LAYOUT:
        return default if default is not None else _STATE / key
    path = Path(_LAYOUT[key])
    if not path.is_absolute() or ".." in path.parts or path == path.parent:
        raise PermissionError("native_path_invalid")
    return path


def declared_sha256(value: str) -> str:
    """Validate pinned public integrity digests without changing their serialization."""
    if len(value) != 64 or bytes.fromhex(value).hex() != value:
        raise ValueError("invalid_native_sha256")
    return value


def worker_id() -> str:
    value = _LAYOUT.get("worker_id")
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise PermissionError("native_worker_not_registered")
    return value


def controller_overlay() -> Path | None:
    if "legacy_cli_overlay" not in _LAYOUT:
        return None
    path = location("legacy_cli_overlay")
    if path.name != "legacy_cli_overlay.py":
        raise PermissionError("native_overlay_invalid")
    _check_file(path)
    return path


PROJECT = location("project")
CONFIG = location("config", _SYSTEM_CONFIG)
RUNTIME = location("runtime")
WORKER = location("worker")
MEDIA = location("media")
SDK = location("sdk")
AGENT_BIN = location("agent_bin", SDK / ".venv/bin")
HISTORY = location("history")
