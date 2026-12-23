"""Draft-box publishers (Juejin, Zhihu, WeChat draft/add) and hard-locked manual-handoff XHS delivery."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .cards import render_xhs_carousel
from .config import PolicyViolationError, StudioConfig, assert_not_in_kmm_dir, load_env_key_values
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


def _resolve_cookie_path(config: StudioConfig, platform: str) -> Path | None:
    if not config.legacy_config_path or not config.legacy_config_path.is_file():
        return None
    try:
        legacy = json.loads(config.legacy_config_path.read_text(encoding="utf-8"))
        pcfg = (legacy.get("publishers") or {}).get("platforms", {}).get(platform, {})
        cookie_dir = pcfg.get("cookie_dir")
        account = pcfg.get("account", "main")
        if not cookie_dir:
            return None
        from content_platform.auth_registry import resolve_cookie_file

        cfile = resolve_cookie_file(platform, account, cookie_dir)
        return cfile if cfile.is_file() else None
    except Exception:
        return None


def _load_cookie_storage(cookie_path: Path) -> tuple[str, dict[str, Any] | list[Any] | None]:
    try:
        raw = json.loads(cookie_path.read_text(encoding="utf-8"))
        cookies = raw.get("cookies") if isinstance(raw, dict) else raw
        if not isinstance(cookies, list):
            return "", None
        header = "; ".join(f"{c.get('name')}={c.get('value')}" for c in cookies if c.get("name") and c.get("value"))
        storage = raw if isinstance(raw, dict) else {"cookies": cookies}
        return header, storage
    except Exception:
        return "", None


def _pick_bundle_images(bundle_dir: Path, config: StudioConfig, bundle: dict[str, Any]) -> tuple[Path | None, Path | None]:
    """Select clean local cover/diagram images generated for this bundle."""
    diag_png = bundle_dir / "diagram.png"
    xhs_cover = config.xhs_handoff_dir / f"{bundle.get('date', '')}-{bundle.get('slug', '')}" / "01_封面.png"
    cover = xhs_cover if xhs_cover.is_file() else (diag_png if diag_png.is_file() else None)
    inline = diag_png if diag_png.is_file() else cover
    return cover, inline


def _push_juejin_live_draft(
    *,
    title: str,
    markdown: str,
    cookie_path: Path,
    cover_img: Path | None,
    inline_img: Path | None,
) -> dict[str, Any]:
    cookie_str, storage = _load_cookie_storage(cookie_path)
    if not cookie_str or not storage:
        return {"ok": False, "status": "failed", "error": "juejin cookie invalid or missing"}

    def _api(endpoint: str, data: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"https://api.juejin.cn{endpoint}",
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_str,
                "Origin": "https://juejin.cn",
                "Referer": "https://juejin.cn/editor/drafts/new",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
            },
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))

    # Upload images via Playwright editor file chooser if Playwright & local images are available
    cdn_urls: list[str] = []
    sources = [p for p in (cover_img, inline_img) if p is not None and p.is_file()]
    # Deduplicate same file path so we upload at most once and reuse CDN URL
    unique_sources: list[Path] = []
    for p in sources:
        if p not in unique_sources:
            unique_sources.append(p)

    if unique_sources:
        try:
            from playwright.sync_api import sync_playwright

            stray_id = ""
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
                context = browser.new_context(
                    storage_state=storage if isinstance(storage, dict) else {"cookies": storage},
                    locale="zh-CN",
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                )
                page = context.new_page()
                try:
                    page.goto("https://juejin.cn/editor/drafts/new?v=2", wait_until="networkidle", timeout=60000)
                    if "/editor/" in page.url:
                        editor = page.locator(".CodeMirror")
                        upload = page.locator('.bytemd-toolbar-icon[bytemd-tippy-path="5"]').first
                        if upload.count() == 0:
                            upload = page.locator(".bytemd-toolbar-icon").nth(5)
                        for img_path in unique_sources:
                            before = editor.evaluate("e => e.CodeMirror && e.CodeMirror.getValue()") or ""
                            with page.expect_file_chooser(timeout=6000) as chooser:
                                upload.click()
                            chooser.value.set_files(str(img_path))
                            val = before
                            for _ in range(25):
                                page.wait_for_timeout(1000)
                                val = editor.evaluate("e => e.CodeMirror && e.CodeMirror.getValue()") or ""
                                if val != before and "http" in val:
                                    break
                            matches = re.findall(r"!\[[^\]]*\]\((https?://[^)]+)\)", val)
                            cdn_urls.append(matches[-1] if matches else "")
                    m_stray = re.search(r"/editor/drafts/(\d+)", page.url)
                    if m_stray:
                        stray_id = m_stray.group(1)
                finally:
                    context.close()
                    browser.close()
            if stray_id:
                try:
                    _api("/content_api/v1/article_draft/delete", {"draft_id": stray_id})
                except Exception:
                    pass
        except Exception:
            pass

    url_by_src = dict(zip(unique_sources, cdn_urls))
    cover_url = url_by_src.get(cover_img, "") if cover_img else ""
    inline_url = url_by_src.get(inline_img, "") if inline_img else ""
    md_out = markdown
    if inline_url:
        md_out = md_out.replace("./diagram.png", inline_url)

    brief = re.sub(r"\s+", " ", re.sub(r"[#>*`!\[\]()]+", " ", md_out))[:100].strip() or title[:50]
    payload: dict[str, Any] = {
        "title": title[:100],
        "mark_content": md_out,
        "brief_content": brief,
        "category_id": "1",
        "tag_ids": ["6809640405535096840"],
        "edit_type": 10,
    }
    if cover_url:
        payload["cover_image"] = cover_url
    if inline_url:
        payload["inline_image_urls"] = [inline_url]

    try:
        res = _api("/content_api/v1/article_draft/create", payload)
        if res.get("err_no") != 0:
            return {"ok": False, "status": "failed", "error": f"juejin err_no={res.get('err_no')}: {res.get('err_msg', '')[:180]}"}
        draft_id = str((res.get("data") or {}).get("id") or "")
        detail = _api("/content_api/v1/article_draft/detail", {"draft_id": draft_id})
        if detail.get("err_no") != 0:
            return {"ok": False, "status": "failed", "external_id": f"juejin:{draft_id}", "error": "juejin draft detail postcheck failed"}
        return {
            "ok": True,
            "status": "draft_saved",
            "external_id": f"juejin:{draft_id}",
            "cover_uploaded": bool(cover_url),
            "inline_uploaded": bool(inline_url),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"ok": False, "status": "failed", "error": f"juejin request error: {exc}"}


def _push_zhihu_live_draft(
    *,
    title: str,
    markdown: str,
    cookie_path: Path,
    inline_img: Path | None,
) -> dict[str, Any]:
    _, storage = _load_cookie_storage(cookie_path)
    if not storage:
        return {"ok": False, "status": "failed", "error": "zhihu cookie invalid"}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False, "status": "failed", "error": "playwright not installed"}

    from content_platform.zhihu_publisher import ZhihuPublisher

    pub = ZhihuPublisher(save_as_draft=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(
            storage_state=storage if isinstance(storage, dict) else {"cookies": storage},
            locale="zh-CN",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        )
        page = context.new_page()
        tmp_md = None
        try:
            page.goto("https://zhuanlan.zhihu.com/write", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            if "signin" in page.url or "login" in page.url:
                return {"ok": False, "status": "failed", "error": f"zhihu login expired ({page.url})"}

            md_out = markdown
            cdn = ""
            if inline_img and inline_img.is_file():
                for _ in range(2):
                    cdn = pub._upload_to_zhihu_cdn(page, str(inline_img))
                    if cdn:
                        break
                    page.wait_for_timeout(1200)
                if cdn:
                    cdn = cdn.replace("pic-private.zhihu.com", "pic1.zhimg.com")
                    cdn = re.sub(r"~resize:[^?]+", "", cdn)
                    md_out = md_out.replace("./diagram.png", cdn)

            fd, tmp_name = tempfile.mkstemp(prefix="studio_zhihu_", suffix=".md")
            tmp_md = Path(tmp_name)
            with open(fd, "w", encoding="utf-8") as fh:
                fh.write(md_out)

            title_box = page.query_selector('textarea[placeholder*="标题"]')
            if not title_box:
                return {"ok": False, "status": "failed", "error": "zhihu title textarea not found"}
            title_box.fill(title[:100])
            editor = page.query_selector(".public-DraftEditor-content")
            if editor:
                editor.click()
                page.wait_for_timeout(200)
                page.evaluate("document.execCommand('selectAll')")
                page.keyboard.press("Backspace")
                page.wait_for_timeout(200)
            pub._import_markdown(page, tmp_md)
            page.wait_for_timeout(1500)
            page.evaluate("document.querySelector('.public-DraftEditor-content')?.blur()")
            page.keyboard.press("Control+s")
            page.wait_for_timeout(3500)
            saved = bool(
                page.evaluate("() => document.body.innerText.includes('已保存') || document.body.innerText.includes('保存于')")
            )
            url_now = page.url
            if not saved and "/edit" not in url_now:
                return {"ok": False, "status": "failed", "error": f"zhihu draft save confirmation missing ({url_now})"}
            return {"ok": True, "status": "draft_saved", "external_id": url_now or "zhihu:draft", "cdn_uploaded": bool(cdn)}
        except Exception as exc:
            return {"ok": False, "status": "failed", "error": f"zhihu draft error: {type(exc).__name__}: {str(exc)[:180]}"}
        finally:
            if tmp_md:
                tmp_md.unlink(missing_ok=True)
            context.close()
            browser.close()


def _wechat_opener(wechat_proxy: str) -> urllib.request.OpenerDirector:
    if wechat_proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": wechat_proxy, "https": wechat_proxy}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check_wechat_token_health(config: StudioConfig) -> dict[str, Any]:
    """Safely verify WeChat token endpoint through configured proxy without logging secrets."""
    creds = load_env_key_values(config.wechat_env_file)
    app_id = creds.get("WECHAT_APP_ID", "")
    secret = creds.get("WECHAT_APP_SECRET", "")
    if not app_id or not secret:
        return {"ok": False, "reason": "wechat_env_missing"}
    url = "https://api.weixin.qq.com/cgi-bin/token?" + urllib.parse.urlencode(
        {"grant_type": "client_credential", "appid": app_id, "secret": secret}
    )
    opener = _wechat_opener(config.wechat_proxy)
    try:
        with opener.open(urllib.request.Request(url), timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {
            "ok": bool(data.get("access_token")),
            "expires_in": data.get("expires_in", 0),
            "errcode": data.get("errcode", 0),
        }
    except Exception as exc:
        return {"ok": False, "reason": f"wechat_token_err:{type(exc).__name__}"}


def _upload_wechat_multipart(opener: urllib.request.OpenerDirector, url: str, img_path: Path) -> dict[str, Any]:
    boundary = "----StudioBoundary" + uuid.uuid4().hex
    ctype = "image/jpeg" if img_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"media\"; filename=\"{img_path.name}\"\r\nContent-Type: {ctype}\r\n\r\n"
    ).encode("utf-8") + img_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    with opener.open(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _push_wechat_live_draft(
    *,
    config: StudioConfig,
    title: str,
    html_content: str,
    summary_text: str,
    cover_img: Path | None,
    inline_img: Path | None,
) -> dict[str, Any]:
    creds = load_env_key_values(config.wechat_env_file)
    app_id = creds.get("WECHAT_APP_ID", "")
    secret = creds.get("WECHAT_APP_SECRET", "")
    if not app_id or not secret:
        return {"ok": False, "status": "failed", "error": "wechat credentials not configured"}

    opener = _wechat_opener(config.wechat_proxy)
    try:
        tok_url = "https://api.weixin.qq.com/cgi-bin/token?" + urllib.parse.urlencode(
            {"grant_type": "client_credential", "appid": app_id, "secret": secret}
        )
        with opener.open(urllib.request.Request(tok_url), timeout=20) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
        token = str(tok_data.get("access_token") or "")
        if not token:
            return {"ok": False, "status": "failed", "error": f"wechat token errcode={tok_data.get('errcode', 'unknown')}"}

        thumb_source = cover_img or inline_img
        if not thumb_source or not thumb_source.is_file():
            return {"ok": False, "status": "failed", "error": "wechat draft requires a cover image"}
        mat_res = _upload_wechat_multipart(
            opener,
            "https://api.weixin.qq.com/cgi-bin/material/add_material?" + urllib.parse.urlencode({"access_token": token, "type": "image"}),
            thumb_source,
        )
        thumb_id = str(mat_res.get("media_id") or "")
        if not thumb_id:
            return {"ok": False, "status": "failed", "error": f"wechat add_material errcode={mat_res.get('errcode', 'unknown')}"}

        final_html = html_content
        if inline_img and inline_img.is_file():
            up_res = _upload_wechat_multipart(
                opener,
                "https://api.weixin.qq.com/cgi-bin/media/uploadimg?" + urllib.parse.urlencode({"access_token": token}),
                inline_img,
            )
            mmbiz_url = str(up_res.get("url") or "")
            if mmbiz_url:
                final_html = final_html.replace("./diagram.png", mmbiz_url)

        article = {
            "title": title[:64],
            "author": "工程实测笔记",
            "digest": re.sub(r"\s+", " ", re.sub(r"[#>*`!\[\]()]+", " ", summary_text)).strip()[:54],
            "content": final_html,
            "thumb_media_id": thumb_id,
            "need_open_comment": 1,
            "only_fans_can_comment": 0,
        }
        draft_req = urllib.request.Request(
            "https://api.weixin.qq.com/cgi-bin/draft/add?" + urllib.parse.urlencode({"access_token": token}),
            data=json.dumps({"articles": [article]}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(draft_req, timeout=30) as resp:
            draft_res = json.loads(resp.read().decode("utf-8"))
        media_id = str(draft_res.get("media_id") or "")
        if media_id:
            return {"ok": True, "status": "draft_saved", "external_id": f"wechat:{media_id}"}
        return {"ok": False, "status": "failed", "error": f"wechat draft/add errcode={draft_res.get('errcode', 'unknown')}"}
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
    """Deliver content strictly to draft boxes (or XHS manual-handoff pack); never auto-publish."""
    plat = str(platform or "").strip().casefold()
    if plat in {"xhs", "rednote", "xiaohongshu"}:
        plat = "xiaohongshu"
    if plat not in {"xiaohongshu", "juejin", "zhihu", "wechat"}:
        raise ValueError(f"unsupported Studio platform: {platform}")

    if auto_publish or not config.draft_only:
        raise PolicyViolationError(f"auto-publishing to {plat} is blocked by HITL draft-only policy")

    bundle = _load_bundle(bundle_or_dir)
    bundle_dir = Path(str(bundle.get("bundle_dir") or config.drafts_dir))
    store = ledger or StudioLedger(config.db_path)
    job_id = str(bundle.get("job_id") or "")
    pillar = str(bundle.get("pillar") or "opensource_automation")

    if plat == "xiaohongshu":
        chosen_theme = xhs_theme or ("tech_blueprint" if pillar in {"manufacturing_ai", "opensource_automation"} else "editorial_warm")
        pack = render_xhs_carousel(config, bundle, theme_name=chosen_theme)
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

    file_map = {"juejin": "juejin.md", "zhihu": "zhihu.md", "wechat": "wechat.md"}
    body_md = _read_text(bundle_dir, file_map[plat])
    if not body_md.strip():
        raise FileNotFoundError(f"draft file {file_map[plat]} missing in {bundle_dir}")

    gate = run_all_gates(
        body_md,
        platform=plat,
        pillar=pillar,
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
    cover_img, inline_img = _pick_bundle_images(bundle_dir, config, bundle)
    packet_path = assert_not_in_kmm_dir(bundle_dir / f"{plat}_draft_packet.json", config)
    packet: dict[str, Any] = {
        "platform": plat,
        "draft_only": True,
        "title": title,
        "markdown": body_md,
        "cover_image_path": str(cover_img) if cover_img else "",
        "inline_diagram_path": str(inline_img) if inline_img else "",
    }
    if plat == "wechat":
        packet["html"] = _read_text(bundle_dir, "wechat.html")
        packet["cover_concepts"] = bundle.get("cover_concepts") or []
    packet_path.write_text(json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8")

    if not dry_run and plat == "juejin":
        cpath = _resolve_cookie_path(config, "juejin")
        if cpath:
            live = _push_juejin_live_draft(title=title, markdown=body_md, cookie_path=cpath, cover_img=cover_img, inline_img=inline_img)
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

    if not dry_run and plat == "zhihu":
        cpath = _resolve_cookie_path(config, "zhihu")
        if cpath:
            live = _push_zhihu_live_draft(title=title, markdown=body_md, cookie_path=cpath, inline_img=inline_img)
            store.record_delivery(
                job_id=job_id,
                platform="zhihu",
                mode="zhihu-playwright-draft",
                status=live["status"],
                external_id=live.get("external_id", ""),
                artifact_path=str(packet_path),
                error=live.get("error", ""),
            )
            return {"ok": live["ok"], "platform": "zhihu", "mode": "zhihu-playwright-draft", **live, "packet_path": str(packet_path)}

    if not dry_run and plat == "wechat":
        if config.wechat_env_file and config.wechat_env_file.is_file():
            live = _push_wechat_live_draft(
                config=config,
                title=title,
                html_content=packet["html"],
                summary_text=body_md[:120],
                cover_img=cover_img,
                inline_img=inline_img,
            )
            store.record_delivery(
                job_id=job_id,
                platform="wechat",
                mode="wechat-draft-api",
                status=live["status"],
                external_id=live.get("external_id", ""),
                artifact_path=str(packet_path),
                error=live.get("error", ""),
            )
            return {"ok": live["ok"], "platform": "wechat", "mode": "wechat-draft-api", **live, "packet_path": str(packet_path)}
        if config.wechat_relay_url:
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
