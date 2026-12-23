"""Draft-box publishers (Juejin, Zhihu, WeChat draft/add) and hard-locked manual-handoff XHS delivery."""

from __future__ import annotations

import json
import re
import tempfile
import urllib.error
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

from .cards import render_xhs_carousel
from .config import PolicyViolationError, StudioConfig, load_env_key_values
from .gates import run_all_gates
from .ledger import StudioLedger
from .media import run_in_browser
from .runtime import assert_in_workspace, assert_public_http_url, atomic_write_text, get_logger, http_fetch, load_bundle_manifest
from .sync import sync_to_onedrive

_LOG = get_logger("studio.publishers")
_DIAG_REF_RE = re.compile(r"(?:\./)?diagram\.png")


def _resolve_cookie_storage(config: StudioConfig, platform: str) -> tuple[str, dict[str, Any] | None]:
    if not config.legacy_config_path or not config.legacy_config_path.is_file():
        return "", None
    try:
        legacy = json.loads(config.legacy_config_path.read_text(encoding="utf-8"))
        pcfg = (legacy.get("publishers") or {}).get("platforms", {}).get(platform, {})
        cdir, acct = pcfg.get("cookie_dir"), pcfg.get("account", "main")
        if not cdir:
            return "", None
        from content_platform.auth_registry import resolve_cookie_file

        cfile = resolve_cookie_file(platform, acct, cdir)
        if not cfile.is_file():
            return "", None
        raw = json.loads(cfile.read_text(encoding="utf-8"))
        cookies = raw.get("cookies") if isinstance(raw, dict) else raw
        if not isinstance(cookies, list):
            return "", None
        header = "; ".join(f"{c.get('name')}={c.get('value')}" for c in cookies if c.get("name") and c.get("value"))
        return header, (raw if isinstance(raw, dict) else {"cookies": cookies})
    except (OSError, ValueError, ImportError) as exc:
        _LOG.warning("cookie resolution failed for %s: %s", platform, type(exc).__name__)
        return "", None


def _pick_images(bundle_dir: Path, config: StudioConfig, bundle: dict[str, Any]) -> tuple[Path | None, Path | None]:
    diag = bundle_dir / "diagram.png"
    xhs_cov = config.xhs_handoff_dir / f"{bundle.get('date', '')}-{bundle.get('slug', '')}" / "01_封面.png"
    cov = xhs_cov if xhs_cov.is_file() else (diag if diag.is_file() else None)
    return cov, (diag if diag.is_file() else cov)


def _push_juejin_live_draft(title: str, markdown: str, cookie_str: str, storage: dict[str, Any], cover_img: Path | None, inline_img: Path | None) -> dict[str, Any]:
    def _api(ep: str, body: dict[str, Any]) -> dict[str, Any]:
        raw = http_fetch(
            f"https://api.juejin.cn{ep}",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": cookie_str, "Origin": "https://juejin.cn", "Referer": "https://juejin.cn/editor/drafts/new", "User-Agent": "Mozilla/5.0 Chrome/130.0"},
            method="POST", timeout=20, bypass_proxy=True,
        )
        return json.loads(raw.decode("utf-8"))

    sources = list(dict.fromkeys(p for p in (cover_img, inline_img) if p is not None and p.is_file()))
    cdn_urls: list[str] = []
    if sources:
        try:
            def _upload_job(browser: Any) -> tuple[list[str], str]:
                ctx = browser.new_context(storage_state=storage, locale="zh-CN", user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
                page = ctx.new_page()
                urls, stray = [], ""
                try:
                    page.goto("https://juejin.cn/editor/drafts/new?v=2", wait_until="networkidle", timeout=60000)
                    if "/editor/" in page.url:
                        editor = page.locator(".CodeMirror")
                        btn = page.locator('.bytemd-toolbar-icon[bytemd-tippy-path="5"]').first
                        if btn.count() == 0:
                            btn = page.locator(".bytemd-toolbar-icon").nth(5)
                        for p in sources:
                            before = editor.evaluate("e => e.CodeMirror && e.CodeMirror.getValue()") or ""
                            with page.expect_file_chooser(timeout=6000) as ch:
                                btn.click()
                            ch.value.set_files(str(p))
                            val = before
                            for _ in range(25):
                                page.wait_for_timeout(1000)
                                val = editor.evaluate("e => e.CodeMirror && e.CodeMirror.getValue()") or ""
                                if val != before and "http" in val:
                                    break
                            matches = re.findall(r"!\[[^\]]*\]\((https?://[^)]+)\)", val)
                            urls.append(matches[-1] if matches else "")
                    if m := re.search(r"/editor/drafts/(\d+)", page.url):
                        stray = m.group(1)
                finally:
                    ctx.close()
                return urls, stray

            cdn_urls, stray_id = run_in_browser(_upload_job, timeout=120.0)
            if stray_id:
                try:
                    _api("/content_api/v1/article_draft/delete", {"draft_id": stray_id})
                except Exception as exc:
                    _LOG.debug("cleanup stray juejin draft ignored: %s", type(exc).__name__)
        except Exception as exc:
            _LOG.warning("juejin image upload fallback to text-only draft: %s", type(exc).__name__)

    url_map = dict(zip(sources, cdn_urls))
    cov_url, inl_url = url_map.get(cover_img, ""), url_map.get(inline_img, "")
    md_out = _DIAG_REF_RE.sub(inl_url, markdown) if inl_url else markdown
    brief = re.sub(r"\s+", " ", re.sub(r"[#>*`!\[\]()]+", " ", md_out))[:100].strip() or title[:50]
    payload: dict[str, Any] = {"title": title[:100], "mark_content": md_out, "brief_content": brief, "category_id": "1", "tag_ids": ["6809640405535096840"], "edit_type": 10}
    if cov_url:
        payload["cover_image"] = cov_url
    try:
        res = _api("/content_api/v1/article_draft/create", payload)
        if res.get("err_no") != 0:
            return {"ok": False, "status": "failed", "error": f"juejin err_no={res.get('err_no')}: {str(res.get('err_msg', ''))[:160]}"}
        did = str((res.get("data") or {}).get("id") or "")
        detail = _api("/content_api/v1/article_draft/detail", {"draft_id": did})
        if detail.get("err_no") != 0:
            return {"ok": False, "status": "failed", "external_id": f"juejin:{did}", "error": "juejin draft detail postcheck failed"}
        return {"ok": True, "status": "draft_saved", "external_id": f"juejin:{did}", "cover_uploaded": bool(cov_url), "inline_uploaded": bool(inl_url)}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"ok": False, "status": "failed", "error": f"juejin request error: {exc}"}


def _push_zhihu_live_draft(title: str, markdown: str, storage: dict[str, Any], inline_img: Path | None) -> dict[str, Any]:
    try:
        from content_platform.zhihu_publisher import ZhihuPublisher
    except ImportError:
        return {"ok": False, "status": "failed", "error": "zhihu adapter unavailable"}
    pub = ZhihuPublisher(save_as_draft=True)

    def _zhihu_job(browser: Any) -> dict[str, Any]:
        ctx = browser.new_context(storage_state=storage, locale="zh-CN", user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        page = ctx.new_page()
        tmp_md: Path | None = None
        try:
            page.goto("https://zhuanlan.zhihu.com/write", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            if "signin" in page.url or "login" in page.url:
                return {"ok": False, "status": "failed", "error": f"zhihu login expired ({page.url})"}
            cdn, md_out = "", markdown
            if inline_img and inline_img.is_file():
                for _ in range(2):
                    if cdn := pub._upload_to_zhihu_cdn(page, str(inline_img)):
                        break
                    page.wait_for_timeout(1200)
                if cdn:
                    cdn = re.sub(r"~resize:[^?]+", "", cdn.replace("pic-private.zhihu.com", "pic1.zhimg.com"))
                    md_out = _DIAG_REF_RE.sub(cdn, md_out)
            fd, tmp_name = tempfile.mkstemp(prefix="studio_zhihu_", suffix=".md")
            tmp_md = Path(tmp_name)
            with open(fd, "w", encoding="utf-8") as fh:
                fh.write(md_out)
            tbox = page.query_selector('textarea[placeholder*="标题"]')
            if not tbox:
                return {"ok": False, "status": "failed", "error": "zhihu title textarea not found"}
            tbox.fill(title[:100])
            if ed := page.query_selector(".public-DraftEditor-content"):
                ed.click()
                page.wait_for_timeout(200)
                page.evaluate("document.execCommand('selectAll')")
                page.keyboard.press("Backspace")
                page.wait_for_timeout(200)
            pub._import_markdown(page, tmp_md)
            page.wait_for_timeout(1500)
            page.evaluate("document.querySelector('.public-DraftEditor-content')?.blur()")
            page.keyboard.press("Control+s")
            page.wait_for_timeout(3500)
            saved = bool(page.evaluate("() => document.body.innerText.includes('已保存') || document.body.innerText.includes('保存于')"))
            if not saved and "/edit" not in page.url:
                return {"ok": False, "status": "failed", "error": f"zhihu draft save confirmation missing ({page.url})"}
            return {"ok": True, "status": "draft_saved", "external_id": page.url or "zhihu:draft", "cdn_uploaded": bool(cdn)}
        finally:
            if tmp_md:
                tmp_md.unlink(missing_ok=True)
            ctx.close()

    try:
        return run_in_browser(_zhihu_job, timeout=150.0)
    except Exception as exc:
        return {"ok": False, "status": "failed", "error": f"zhihu draft error: {type(exc).__name__}: {str(exc)[:160]}"}


def check_wechat_token_health(config: StudioConfig) -> dict[str, Any]:
    creds = load_env_key_values(config.wechat_env_file)
    aid, sec = creds.get("WECHAT_APP_ID", ""), creds.get("WECHAT_APP_SECRET", "")
    if not aid or not sec:
        return {"ok": False, "reason": "wechat_env_missing"}
    url = "https://api.weixin.qq.com/cgi-bin/token?" + urllib.parse.urlencode({"grant_type": "client_credential", "appid": aid, "secret": sec})
    try:
        data = json.loads(http_fetch(url, timeout=20, proxy=config.wechat_proxy, bypass_proxy=not config.wechat_proxy).decode("utf-8"))
        return {"ok": bool(data.get("access_token")), "expires_in": data.get("expires_in", 0), "errcode": data.get("errcode", 0)}
    except Exception as exc:
        return {"ok": False, "reason": f"wechat_token_err:{type(exc).__name__}"}


def _wechat_upload(url: str, img_path: Path, proxy: str) -> dict[str, Any]:
    bnd = "----StudioBoundary" + uuid.uuid4().hex
    ctype = "image/jpeg" if img_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    body = f'--{bnd}\r\nContent-Disposition: form-data; name="media"; filename="{img_path.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode("utf-8") + img_path.read_bytes() + f"\r\n--{bnd}--\r\n".encode("utf-8")
    raw = http_fetch(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={bnd}"}, method="POST", timeout=45, proxy=proxy, bypass_proxy=not proxy)
    return json.loads(raw.decode("utf-8"))


def _push_wechat_live_draft(config: StudioConfig, title: str, html_content: str, summary_text: str, cover_img: Path | None, inline_img: Path | None) -> dict[str, Any]:
    creds = load_env_key_values(config.wechat_env_file)
    aid, sec = creds.get("WECHAT_APP_ID", ""), creds.get("WECHAT_APP_SECRET", "")
    if not aid or not sec:
        return {"ok": False, "status": "failed", "error": "wechat credentials not configured"}
    prx = config.wechat_proxy
    try:
        tok_raw = http_fetch("https://api.weixin.qq.com/cgi-bin/token?" + urllib.parse.urlencode({"grant_type": "client_credential", "appid": aid, "secret": sec}), timeout=20, proxy=prx, bypass_proxy=not prx)
        tok = str(json.loads(tok_raw.decode("utf-8")).get("access_token") or "")
        if not tok:
            return {"ok": False, "status": "failed", "error": "wechat token failed"}
        thumb = cover_img or inline_img
        if not thumb or not thumb.is_file():
            return {"ok": False, "status": "failed", "error": "wechat draft requires a cover image"}
        tid = str(_wechat_upload("https://api.weixin.qq.com/cgi-bin/material/add_material?" + urllib.parse.urlencode({"access_token": tok, "type": "image"}), thumb, prx).get("media_id") or "")
        if not tid:
            return {"ok": False, "status": "failed", "error": "wechat add_material failed"}
        fhtml = html_content
        if inline_img and inline_img.is_file():
            if mmbiz := str(_wechat_upload("https://api.weixin.qq.com/cgi-bin/media/uploadimg?" + urllib.parse.urlencode({"access_token": tok}), inline_img, prx).get("url") or ""):
                fhtml = _DIAG_REF_RE.sub(mmbiz, fhtml)
        article = {"title": title[:64], "author": "工程实测笔记", "digest": re.sub(r"\s+", " ", re.sub(r"[#>*`!\[\]()]+", " ", summary_text)).strip()[:54], "content": fhtml, "thumb_media_id": tid, "need_open_comment": 1, "only_fans_can_comment": 0}
        res_raw = http_fetch("https://api.weixin.qq.com/cgi-bin/draft/add?" + urllib.parse.urlencode({"access_token": tok}), data=json.dumps({"articles": [article]}, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST", timeout=30, proxy=prx, bypass_proxy=not prx)
        mid = str(json.loads(res_raw.decode("utf-8")).get("media_id") or "")
        return {"ok": True, "status": "draft_saved", "external_id": f"wechat:{mid}"} if mid else {"ok": False, "status": "failed", "error": "wechat draft/add empty media_id"}
    except Exception as exc:
        return {"ok": False, "status": "failed", "error": f"wechat draft error: {type(exc).__name__}"}


def push_platform_draft(
    platform: str,
    bundle_or_dir: dict[str, Any] | Path | str,
    config: StudioConfig,
    *,
    dry_run: bool = False,
    auto_publish: bool = False,
    sync_xhs: bool = True,
    xhs_theme: str = "",
    ledger: StudioLedger | None = None,
) -> dict[str, Any]:
    plat = str(platform or "").strip().casefold()
    if plat not in {"juejin", "zhihu", "wechat", "xiaohongshu"}:
        raise ValueError(f"unsupported Studio platform: {platform}")
    if auto_publish or not config.draft_only:
        raise PolicyViolationError(f"auto-publishing to {plat} is blocked by HITL draft-only policy")

    bundle, bundle_dir = load_bundle_manifest(bundle_or_dir, config, enforce_workspace=True)
    store = ledger or StudioLedger(config.db_path)
    job_id, pillar = str(bundle.get("job_id") or ""), str(bundle.get("pillar") or "opensource_automation")

    if plat == "xiaohongshu":
        pack = render_xhs_carousel(config, {**bundle, "bundle_dir": str(bundle_dir)}, theme_name=xhs_theme or ("tech_blueprint" if pillar in {"manufacturing_ai", "opensource_automation"} else "editorial_warm"))
        sync_res = sync_to_onedrive(pack["pack_dir"], f"03-小红书手工包/{Path(pack['pack_dir']).name}", config) if sync_xhs else {"synced": False, "skipped": True}
        store.record_delivery(job_id=job_id, platform="xiaohongshu", mode="manual-handoff", status="manual_pack_ready", artifact_path=pack["paste_card_path"], remote_path=str(sync_res.get("remote_path") or ""))
        return {"ok": True, "platform": "xiaohongshu", "mode": "manual-handoff", "status": "manual_pack_ready", "pack": pack, "onedrive_sync": sync_res}

    body_md = (bundle_dir / {"juejin": "juejin.md", "zhihu": "zhihu.md", "wechat": "wechat.md"}[plat]).read_text(encoding="utf-8") if (bundle_dir / {"juejin": "juejin.md", "zhihu": "zhihu.md", "wechat": "wechat.md"}[plat]).is_file() else ""
    if not body_md.strip():
        raise FileNotFoundError(f"missing drafted markdown for {plat} in {bundle_dir}")

    gate = run_all_gates(body_md, platform=plat, pillar=pillar, blocklist_file=config.pii_blocklist_file, auto_redact_pii=False, auto_fix_disclosures=False)
    if not gate.passed:
        store.record_delivery(job_id=job_id, platform=plat, mode="blocked", status="blocked", error=f"gate_failed:{plat}")
        return {"ok": False, "platform": plat, "mode": "blocked", "status": "blocked", "error": "failed quality/compliance gate before drafting", "gates": gate.to_dict()}

    title = str(bundle.get(f"{plat}_title") or (bundle.get("titles") or [bundle.get("topic", "")])[0])
    cov_img, inl_img = _pick_images(bundle_dir, config, bundle)
    pkt_path = assert_in_workspace(bundle_dir / f"{plat}_draft_packet.json", config)
    packet: dict[str, Any] = {"platform": plat, "draft_only": True, "title": title, "markdown": body_md, "cover_image_path": str(cov_img) if cov_img else "", "inline_diagram_path": str(inl_img) if inl_img else ""}
    if plat == "wechat":
        whtml = bundle_dir / "wechat.html"
        packet["html"] = whtml.read_text(encoding="utf-8") if whtml.is_file() else ""
        packet["cover_concepts"] = bundle.get("cover_concepts") or []
    atomic_write_text(pkt_path, json.dumps(packet, ensure_ascii=False, indent=2))

    def _finish(mode: str, live: dict[str, Any]) -> dict[str, Any]:
        store.record_delivery(job_id=job_id, platform=plat, mode=mode, status=live["status"], external_id=live.get("external_id", ""), artifact_path=str(pkt_path), error=live.get("error", ""))
        return {"ok": live["ok"], "platform": plat, "mode": mode, **live, "packet_path": str(pkt_path)}

    if not dry_run and plat == "juejin":
        cstr, stor = _resolve_cookie_storage(config, "juejin")
        if cstr and stor:
            return _finish("juejin-draft-api", _push_juejin_live_draft(title, body_md, cstr, stor, cov_img, inl_img))
    if not dry_run and plat == "zhihu":
        _, stor = _resolve_cookie_storage(config, "zhihu")
        if stor:
            return _finish("zhihu-playwright-draft", _push_zhihu_live_draft(title, body_md, stor, inl_img))
    if not dry_run and plat == "wechat":
        if config.wechat_env_file and config.wechat_env_file.is_file():
            return _finish("wechat-draft-api", _push_wechat_live_draft(config, title, packet["html"], body_md[:120], cov_img, inl_img))
        if config.wechat_relay_url:
            assert_public_http_url(config.wechat_relay_url, allow_loopback=True)
            try:
                relay = json.loads(http_fetch(config.wechat_relay_url, data=json.dumps(packet, ensure_ascii=False).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST", timeout=30, allow_loopback=True).decode("utf-8"))
                mid = str(relay.get("media_id") or "")
                ok = bool(relay.get("ok") and mid)
                return _finish("wechat-relay", {"ok": ok, "status": "draft_saved" if ok else "failed", "external_id": mid, "error": str(relay.get("error") or "")})
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                return _finish("wechat-relay", {"ok": False, "status": "failed", "error": f"wechat relay unreachable: {exc}"})

    reason = "dry_run" if dry_run else f"{plat}_remote_credential_not_configured"
    store.record_delivery(job_id=job_id, platform=plat, mode="draft-packet", status="draft_packet_ready", artifact_path=str(pkt_path), error="" if dry_run else reason)
    return {"ok": True, "platform": plat, "mode": "draft-packet", "status": "draft_packet_ready", "dry_run": dry_run, "note": reason, "packet_path": str(pkt_path)}
