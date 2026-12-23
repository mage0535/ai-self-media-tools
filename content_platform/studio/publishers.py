"""Draft-box publishers (Juejin/Zhihu/WeChat) and strict manual-handoff Xiaohongshu delivery."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .cards import render_xhs_carousel
from .config import PolicyViolationError, StudioConfig, assert_not_in_kmm_dir
from .gates import run_all_gates
from .ledger import StudioLedger
from .sync import sync_to_onedrive


def _load_bundle(bundle_or_dir: dict[str, Any] | Path | str) -> dict[str, Any]:
    if isinstance(bundle_or_dir, (str, Path)):
        base = Path(bundle_or_dir)
        meta_path = base / "bundle.json" if base.is_dir() else base
        if not meta_path.is_file():
            raise FileNotFoundError(f"bundle.json not found under {base}")
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        data.setdefault("bundle_dir", str(meta_path.parent))
        return data
    return dict(bundle_or_dir)


def _read_text(bundle_dir: Path, filename: str) -> str:
    p = bundle_dir / filename
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _resolve_juejin_cookie(config: StudioConfig) -> str:
    if not config.legacy_config_path or not config.legacy_config_path.is_file():
        return ""
    try:
        legacy = json.loads(config.legacy_config_path.read_text(encoding="utf-8"))
        jcfg = (legacy.get("publishers") or {}).get("platforms", {}).get("juejin", {})
        cookie_dir = jcfg.get("cookie_dir")
        account = jcfg.get("account", "main")
        if not cookie_dir:
            return ""
        from content_platform.auth_registry import resolve_cookie_file

        cfile = resolve_cookie_file("juejin", account, cookie_dir)
        if not cfile.is_file():
            return ""
        raw = json.loads(cfile.read_text(encoding="utf-8"))
        cookies = raw.get("cookies") if isinstance(raw, dict) else raw
        if not isinstance(cookies, list):
            return ""
        return "; ".join(f"{c.get('name')}={c.get('value')}" for c in cookies if c.get("name") and c.get("value"))
    except Exception:
        return ""


def _push_juejin_draft_api(title: str, markdown: str, cookie_header: str) -> dict[str, Any]:
    brief = " ".join(markdown.splitlines()[:8])[:100].strip() or title[:50]
    payload = {
        "title": title[:100],
        "mark_content": markdown,
        "brief_content": brief,
        "category_id": "1",
        "tag_ids": ["6809640405535096840"],
        "edit_type": 10,
    }
    req = urllib.request.Request(
        "https://api.juejin.cn/content_api/v1/article_draft/create",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Cookie": cookie_header,
            "Origin": "https://juejin.cn",
            "Referer": "https://juejin.cn/editor/drafts/new",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        if res.get("err_no") == 0:
            draft_id = str((res.get("data") or {}).get("id") or "")
            return {"ok": True, "status": "draft_saved", "external_id": f"juejin:{draft_id}"}
        return {"ok": False, "status": "failed", "error": f"juejin err_no={res.get('err_no')}: {res.get('err_msg', '')}"}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"ok": False, "status": "failed", "error": f"juejin request error: {exc}"}


def push_platform_draft(
    platform: str,
    bundle_or_dir: dict[str, Any] | Path | str,
    config: StudioConfig,
    *,
    dry_run: bool = False,
    auto_publish: bool = False,
    sync_xhs: bool = True,
    ledger: StudioLedger | None = None,
) -> dict[str, Any]:
    """Deliver content strictly to draft boxes (or XHS manual-handoff pack); never auto-publish."""
    plat = str(platform or "").strip().casefold()
    if plat in {"xhs", "rednote", "xiaohongshu"}:
        plat = "xiaohongshu"
    if plat not in {"xiaohongshu", "juejin", "zhihu", "wechat"}:
        raise ValueError(f"unsupported Studio platform: {platform}")

    if auto_publish or not config.draft_only:
        raise PolicyViolationError(
            f"auto-publishing to {plat} is blocked by HITL draft-only policy"
        )

    bundle = _load_bundle(bundle_or_dir)
    bundle_dir = Path(str(bundle.get("bundle_dir") or config.drafts_dir))
    store = ledger or StudioLedger(config.db_path)
    job_id = str(bundle.get("job_id") or "")

    # Hard Xiaohongshu invariant: NEVER auto-push; generate 1-minute mobile pack + optional OneDrive sync.
    if plat == "xiaohongshu":
        pack = render_xhs_carousel(config, bundle)
        sync_res = (
            sync_to_onedrive(
                pack["pack_dir"],
                f"03-小红书手工包/{Path(pack['pack_dir']).name}",
                config,
                dry_run=dry_run,
            )
            if sync_xhs
            else {"synced": False, "skipped": True}
        )
        store.record_delivery(
            job_id=job_id,
            platform="xiaohongshu",
            mode="manual-handoff",
            status="manual_pack_ready",
            artifact_path=pack["paste_card_path"],
            remote_path=str(sync_res.get("remote_path") or ""),
        )
        return {
            "ok": True,
            "platform": "xiaohongshu",
            "mode": "manual-handoff",
            "status": "manual_pack_ready",
            "pack": pack,
            "onedrive_sync": sync_res,
        }

    # Verify content passes PII + Anti-Slop + GB 45438-2025 before drafting.
    file_map = {"juejin": "juejin.md", "zhihu": "zhihu.md", "wechat": "wechat.md"}
    body_md = _read_text(bundle_dir, file_map[plat])
    if not body_md.strip():
        raise FileNotFoundError(f"draft file {file_map[plat]} missing in {bundle_dir}")

    gate = run_all_gates(
        body_md,
        platform=plat,
        pillar=str(bundle.get("pillar") or "opensource_automation"),
        blocklist_file=config.pii_blocklist_file,
        auto_redact_pii=False,
        auto_fix_disclosures=False,
    )
    if not gate.passed:
        store.record_delivery(
            job_id=job_id,
            platform=plat,
            mode="draft-only",
            status="blocked",
            error="gate_failed_before_draft",
        )
        return {
            "ok": False,
            "platform": plat,
            "status": "blocked",
            "reason": "gate_failed_before_draft",
            "gates": gate.gates,
        }

    title = str(bundle.get(f"{plat}_title") or (bundle.get("titles") or [bundle.get("topic", "")])[0])
    packet_path = assert_not_in_kmm_dir(bundle_dir / f"{plat}_draft_packet.json", config)
    packet: dict[str, Any] = {
        "platform": plat,
        "draft_only": True,
        "title": title,
        "markdown": body_md,
    }
    if plat == "wechat":
        packet["html"] = _read_text(bundle_dir, "wechat.html")
        packet["cover_concepts"] = bundle.get("cover_concepts") or []
    packet_path.write_text(json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")

    # Attempt live draft-box upload only when not dry_run AND credentials/relay exist.
    if not dry_run and plat == "juejin":
        cookie = _resolve_juejin_cookie(config)
        if cookie:
            live = _push_juejin_draft_api(title, body_md, cookie)
            store.record_delivery(
                job_id=job_id,
                platform="juejin",
                mode="juejin-draft-api",
                status=live["status"],
                external_id=live.get("external_id", ""),
                artifact_path=str(packet_path),
                error=live.get("error", ""),
            )
            return {"ok": live["ok"], "platform": "juejin", "mode": "juejin-draft-api", **live, "packet_path": str(packet_path)}

    if not dry_run and plat == "wechat" and config.wechat_relay_url:
        parsed_relay = urllib.parse.urlparse(config.wechat_relay_url)
        if parsed_relay.scheme not in {"http", "https"}:
            raise ValueError(f"unsupported wechat relay scheme: {parsed_relay.scheme}")
        req = urllib.request.Request(
            config.wechat_relay_url,
            data=json.dumps(packet, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                relay_res = json.loads(resp.read().decode("utf-8"))
            media_id = str(relay_res.get("media_id") or "")
            ok = bool(relay_res.get("ok") and media_id)
            status = "draft_saved" if ok else "failed"
            store.record_delivery(
                job_id=job_id,
                platform="wechat",
                mode="wechat-relay",
                status=status,
                external_id=media_id,
                artifact_path=str(packet_path),
                error=str(relay_res.get("error") or ""),
            )
            return {"ok": ok, "platform": "wechat", "mode": "wechat-relay", "status": status, "external_id": media_id, "packet_path": str(packet_path)}
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            err = f"wechat relay unreachable: {exc}"
            store.record_delivery(job_id=job_id, platform="wechat", mode="wechat-relay", status="failed", artifact_path=str(packet_path), error=err)
            return {"ok": False, "platform": "wechat", "mode": "wechat-relay", "status": "failed", "error": err, "packet_path": str(packet_path)}

    # Honest local draft packet receipt when dry_run or remote credential/relay is not enabled.
    reason = "dry_run" if dry_run else f"{plat}_remote_credential_not_configured"
    store.record_delivery(
        job_id=job_id,
        platform=plat,
        mode="draft-packet",
        status="draft_packet_ready",
        artifact_path=str(packet_path),
        error="" if dry_run else reason,
    )
    return {
        "ok": True,
        "platform": plat,
        "mode": "draft-packet",
        "status": "draft_packet_ready",
        "dry_run": dry_run,
        "note": reason,
        "packet_path": str(packet_path),
    }
