"""Shared security, SSRF, atomic I/O, locking, JSON, and HTTP helpers for Studio v3."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import PolicyViolationError, StudioConfig, assert_not_in_kmm_dir

_LOGGER: logging.Logger | None = None
_LOG_LOCK = threading.Lock()
_DIR_LOCKS_GUARD = threading.Lock()
_DIR_LOCKS: dict[str, threading.RLock] = {}

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".arpa")


def get_logger(name: str = "studio") -> logging.Logger:
    """Return a clean stderr logger for non-secret operational diagnostics."""
    global _LOGGER
    with _LOG_LOCK:
        if _LOGGER is None:
            logger = logging.getLogger("studio")
            if not logger.handlers:
                handler = logging.StreamHandler(sys.stderr)
                handler.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
                logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            logger.propagate = False
            _LOGGER = logger
    return logging.getLogger(name) if name != "studio" else _LOGGER


def is_loopback_host(hostname: str) -> bool:
    cf = hostname.strip().casefold()
    if cf in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(cf).is_loopback
    except ValueError:
        return False


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def assert_public_http_url(url: str, *, allow_loopback: bool = False) -> str:
    """Validate URL scheme and reject loopback/private/link-local/metadata SSRF targets."""
    cleaned = str(url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"unsupported URL: {cleaned[:120]}")
    host = parsed.hostname.strip().casefold()
    if allow_loopback and is_loopback_host(host):
        return cleaned
    if host in {"localhost", "localhost.localdomain"} or any(host.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
        raise PolicyViolationError(f"SSRF blocked private hostname: {host}")
    try:
        ip_lit = ipaddress.ip_address(host)
        if _is_forbidden_ip(ip_lit):
            raise PolicyViolationError(f"SSRF blocked private IP: {host}")
        return cleaned
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            addr_raw = str(info[4][0]).split("%", 1)[0]
            try:
                if _is_forbidden_ip(ipaddress.ip_address(addr_raw)):
                    raise PolicyViolationError(f"SSRF blocked resolved private address for {host}: {addr_raw}")
            except ValueError:
                continue
    except socket.gaierror:
        pass
    return cleaned


def http_fetch(
    url: str,
    *,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str = "GET",
    timeout: float = 15.0,
    max_bytes: int = 4 * 1024 * 1024,
    proxy: str = "",
    bypass_proxy: bool = False,
    allow_loopback: bool = False,
    bound_stream: bool = False,
) -> bytes:
    """Unified SSRF-checked HTTP fetch with clean HTTPError resource closing."""
    safe_url = assert_public_http_url(url, allow_loopback=allow_loopback)
    host = (urllib.parse.urlparse(safe_url).hostname or "").casefold()
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    elif bypass_proxy or (allow_loopback and is_loopback_host(host)):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    req_headers = {"User-Agent": "ai-self-media-studio/3.0", **(headers or {})}
    req = urllib.request.Request(safe_url, data=data, headers=req_headers, method=method)
    end = time.monotonic() + timeout
    try:
        with opener.open(req, timeout=timeout) as resp:
            if not bound_stream:
                return resp.read(max_bytes)
            # A heartbeat resets the inactivity timeout. Bound this response only.
            sock = resp.fp.raw._sock
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("response_deadline")

            def interrupt():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            timer = threading.Timer(remaining, interrupt)
            timer.start()
            try:
                raw = resp.read(max_bytes + 1)
                if time.monotonic() >= end or resp.length:
                    raise TimeoutError("response_incomplete")
                if len(raw) > max_bytes:
                    raise ValueError("oversized_response")
                return raw
            finally:
                timer.cancel()
                timer.join()
    except urllib.error.HTTPError as exc:
        if bound_stream:
            exc.close()
            raise
        try:
            body_preview = exc.read(512).decode("utf-8", errors="replace")
        except Exception:
            body_preview = ""
        code, reason, hdrs = exc.code, exc.reason, exc.headers
        exc.close()
        redacted_url = safe_url.split("?", 1)[0].split("#", 1)[0]
        err = urllib.error.HTTPError(redacted_url, code, f"{reason} {body_preview}".strip(), hdrs, None)
        err.close()
        raise err from None


def assert_in_workspace(target: Path | str, config: StudioConfig) -> Path:
    """Ensure read/write target stays inside Studio workspace and outside read-only KMM notes."""
    resolved = assert_not_in_kmm_dir(target, config)
    ws = config.workspace_dir.expanduser().resolve()
    if resolved != ws and not resolved.is_relative_to(ws):
        raise PolicyViolationError(f"path escapes Studio workspace ({ws}): {resolved}")
    return resolved


def load_bundle_manifest(
    bundle_or_dir: dict[str, Any] | Path | str,
    config: StudioConfig,
    *,
    enforce_workspace: bool = True,
) -> tuple[dict[str, Any], Path]:
    """Load and boundary-validate bundle.json and its bundle directory."""
    if isinstance(bundle_or_dir, (str, Path)):
        base = Path(bundle_or_dir)
        meta_path = (base / "bundle.json") if base.is_dir() else base
        resolved_dir = assert_in_workspace(meta_path.parent, config) if enforce_workspace else assert_not_in_kmm_dir(meta_path.parent, config)
        meta_file = resolved_dir / meta_path.name
        if not meta_file.is_file():
            raise FileNotFoundError(f"bundle manifest not found: {meta_file}")
        bundle = json.loads(meta_file.read_text(encoding="utf-8"))
        return bundle, resolved_dir
    bundle = dict(bundle_or_dir)
    raw_dir = Path(str(bundle.get("bundle_dir") or config.drafts_dir))
    resolved_dir = assert_in_workspace(raw_dir, config) if enforce_workspace else assert_not_in_kmm_dir(raw_dir, config)
    return bundle, resolved_dir


@contextmanager
def dir_lock(path: Path | str) -> Iterator[None]:
    """Process-local re-entrant lock keyed by canonical path to prevent concurrent overwrite races."""
    key = str(Path(path).expanduser().resolve())
    with _DIR_LOCKS_GUARD:
        lock = _DIR_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DIR_LOCKS[key] = lock
    with lock:
        yield


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


def atomic_write_text(path: Path, text: str) -> Path:
    return atomic_write_bytes(path, text.encode("utf-8"))


def extract_json_object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```\s*$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None


def slugify(text: str, max_len: int = 42) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text.strip()).strip("-")
    return cleaned[:max_len] or "topic"
