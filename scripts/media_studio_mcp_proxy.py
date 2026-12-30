#!/usr/bin/env python3
"""Zero-dependency MCP stdio-to-HTTP proxy for ai-self-media-studio v3."""

from __future__ import annotations

from ipaddress import IPv4Address
from socket import INADDR_LOOPBACK
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def _load_token() -> str:
    val = os.environ.get("STUDIO_AUTH_TOKEN", "").strip()
    if val:
        return val
    tf = os.environ.get("STUDIO_AUTH_TOKEN_FILE", "").strip()
    if tf and Path(tf).is_file():
        return Path(tf).read_text(encoding="utf-8").strip()
    return ""


def main() -> int:
    base_url = os.environ.get("STUDIO_SERVICE_URL", f"http://{IPv4Address(INADDR_LOOPBACK)}:18862").rstrip("/")
    endpoint = f"{base_url}/mcp"
    bearer = _load_token()
    try:
        timeout = float(os.environ.get("STUDIO_PROXY_TIMEOUT", "300") or "300")
    except ValueError:
        timeout = 300.0
    opener = build_opener(ProxyHandler({}))
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {bearer}"} if bearer else {})}

    profile = Path(__file__).with_suffix(".client")
    client = os.environ.get("STUDIO_CLIENT", "")
    if not client and profile.is_file():
        client = profile.read_text(encoding="utf-8").strip()
    if client in {"openmausbot", "hermes", "relay-hermes"}:
        headers["X-Studio-Client"] = client

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        rpc_id = payload.get("id")
        if payload.get("method") in ("notifications/initialized", "notifications/cancelled") and rpc_id is None:
            continue
        req = Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8").strip()
            if rpc_id is not None and body:
                print(body, flush=True)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            if rpc_id is not None:
                msg = (
                    f"Studio service HTTP {exc.code}"
                    if isinstance(exc, HTTPError)
                    else f"Studio service unreachable: {type(exc).__name__}"
                )
                print(
                    json.dumps(
                        {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32000, "message": msg}},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
