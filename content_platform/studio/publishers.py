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
from .delivery import (
    archive,
    confirm_draft,
    gate_summary,
    release_unsent,
    remember,
    reserve_draft,
)
from .gates import (
    EnterprisePIIGate,
    PetSafetyGate,
    PlatformComplianceGate,
    run_all_gates,
)
from .ledger import StudioLedger
from .media import run_in_browser
from .runtime import (
    assert_in_workspace,
    assert_public_http_url,
    atomic_write_text,
    get_logger,
    http_fetch,
    load_bundle_manifest,
)
from .templates import render_wechat_html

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


def _juejin_media_ref(url: str) -> str:
    """Expiring CDN signatures and shard numbers can change on every read."""
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme == "https" and host.endswith((".juejin.cn", ".byteimg.com"))
            and parsed.path not in ("", "/") and not parsed.username):
        return host.split(".", 1)[-1] + parsed.path
    return url


def _juejin_markdown(text: str) -> str:
    return re.sub(r"(!\[[^\]]*\]\()(https://[^)]+)\)",
                  lambda m: m[1] + _juejin_media_ref(m[2]) + ")", text.strip())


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
                created = set()

                def track_creation(response):
                    if (response.url.split("?")[0] == "https://api.juejin.cn/content_api/v1/article_draft/create"
                            and response.request.method == "POST" and response.ok):
                        try:
                            created.add(str(response.json()["data"]["id"]))
                        except (KeyError, TypeError, ValueError):
                            return
                page.on("response", track_creation)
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
                return urls, stray if stray in created else ""

            cdn_urls, stray_id = run_in_browser(_upload_job, timeout=120.0)
            if stray_id:
                try:
                    scratch = _api("/content_api/v1/article_draft/detail", {"draft_id": stray_id})
                    data = (scratch.get("data") or {}).get("article_draft") or {}
                    body = data.get("mark_content") or ""
                    links = re.findall(r"!\[[^\]]*\]\((https?://[^)]+)\)", body)
                    other = re.sub(r"!\[[^\]]*\]\(https?://[^)]+\)", "", body).strip()
                    if (str(data.get("id")) == stray_id and not data.get("title") and not other
                            and links and {_juejin_media_ref(link) for link in links} <= {_juejin_media_ref(link) for link in cdn_urls}):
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
            return {"ok": False, "status": "failed", "error": f"juejin err_no={res.get('err_no')}"}
        did = str((res.get("data") or {}).get("id") or "")
        detail = _api("/content_api/v1/article_draft/detail", {"draft_id": did})
        saved = (detail.get("data") or {}).get("article_draft") or {}
        if (detail.get("err_no") != 0 or str(saved.get("id")) != did or saved.get("title") != payload["title"]
                or _juejin_markdown(str(saved.get("mark_content") or "")) != _juejin_markdown(md_out)):
            return {"ok": False, "status": "failed", "external_id": f"juejin:{did}", "error": "juejin draft detail postcheck failed"}
        return {"ok": True, "status": "draft_saved", "external_id": f"juejin:{did}", "cover_uploaded": bool(cov_url), "inline_uploaded": bool(inl_url)}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"ok": False, "status": "failed", "error": f"juejin request error: {type(exc).__name__}"}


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
                return {"ok": False, "status": "failed", "error": "zhihu login expired"}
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
                return {"ok": False, "status": "failed", "error": "zhihu draft save confirmation missing"}
            if not re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/\d+/edit", page.url.split("?")[0]):
                return {"ok": False, "status": "unconfirmed", "error": "no draft editor id"}
            return {"ok": True, "status": "draft_saved", "external_id": page.url.split("?")[0], "cdn_uploaded": bool(cdn)}
        finally:
            if tmp_md:
                tmp_md.unlink(missing_ok=True)
            ctx.close()

    try:
        return run_in_browser(_zhihu_job, timeout=150.0)
    except Exception as exc:
        return {"ok": False, "status": "failed", "error": f"zhihu draft error: {type(exc).__name__}"}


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
    body = f'--{bnd}\r\nContent-Disposition: form-data; name="media"; filename="{img_path.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode() + img_path.read_bytes() + f"\r\n--{bnd}--\r\n".encode()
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
        if not mid:
            return {"ok": False, "status": "failed", "error": "wechat draft/add empty media_id"}
        saved = json.loads(http_fetch("https://api.weixin.qq.com/cgi-bin/draft/get?" + urllib.parse.urlencode({"access_token": tok}),
                                      data=json.dumps({"media_id": mid}).encode(), headers={"Content-Type": "application/json"},
                                      method="POST", timeout=30, proxy=prx, bypass_proxy=not prx).decode())
        news = saved.get("news_item", [])
        ok = len(news) == 1 and news[0].get("title") == article["title"] and bool(news[0].get("content"))
        return {"ok": ok, "status": "draft_saved" if ok else "unconfirmed", "external_id": f"wechat:{mid}"}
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

    xhs = plat == "xiaohongshu"
    if xhs:
        spec_path = assert_in_workspace(bundle_dir / "xiaohongshu_spec.json", config)
        spec = bundle.get("xiaohongshu") or json.loads(spec_path.read_text(encoding="utf-8"))
        body_md = str(spec.get("body", ""))
    else:
        body_md = assert_in_workspace(bundle_dir / f"{plat}.md", config).read_text(encoding="utf-8")
    gate = run_all_gates(body_md, platform=plat, pillar=pillar, blocklist_file=config.pii_blocklist_file,
                         auto_redact_pii=False, auto_fix_disclosures=False, min_chars=30 if xhs else 80,
                         titles=spec.get("titles", []) if xhs else ())
    report = gate.to_dict()
    prior = bundle.get("gates", {}).get("xiaohongshu" if xhs else plat, {})
    if xhs and prior.get("passed") is False:
        report = prior
    if xhs and bundle.get("gate_passed") is False and report["passed"]:
        report = next((g for g in bundle.get("gates", {}).values() if not g["passed"]), report)
    topic = str(bundle.get("topic") or bundle.get("slug") or "")
    title = str(bundle.get(f"{plat}_title") or (bundle.get("titles") or [topic])[0])
    visible = [topic, title]
    if xhs:
        visible.extend([spec.get("titles"), spec.get("tags"), spec.get("cards")])
    extra = json.dumps(visible, ensure_ascii=False)
    # Evaluate evidence on the body alone. Titles or card numbers cannot rescue a deficient body.
    audits = [EnterprisePIIGate(config.pii_blocklist_file).audit(extra), PlatformComplianceGate().audit(extra)]
    if pillar == "douyin_pet":
        audits.append(PetSafetyGate().audit(extra + "\n" + body_md))
    for result in audits:
        if not result.passed:
            report = {**report, "passed": False, "gates": {**report.get("gates", {}), result.name: vars(result)}}
    scores = gate_summary(report)
    if not report["passed"] or (xhs and bundle.get("gate_passed") is False):
        reason = ",".join(g["name"] for g in scores if not g["passed"]) or "bundle"
        store.record_delivery(job_id=job_id, platform=plat, mode="blocked", status="blocked", error=f"gate_failed:{reason}")
        remember(store, {"job_id": job_id, "platform": plat, "title": "内容拦截", "status": "blocked",
                         "archive_status": "blocked", "gates": scores})
        return {"ok": False, "platform": plat, "mode": "blocked", "status": "blocked",
                "error": f"gate_failed:{reason}", "gates": {**report, "redacted_text": ""}}

    if xhs:
        if len(spec.get("cards", [])) != 5:
            return {"ok": False, "platform": plat, "status": "blocked", "error": "five cards required"}
        pack = render_xhs_carousel(config, {**bundle, "xiaohongshu": spec, "bundle_dir": str(bundle_dir),
                                   "diagram_png": str(assert_in_workspace(bundle_dir / "diagram.png", config))},
                                   theme_name=xhs_theme or ("tech_blueprint" if pillar in {"manufacturing_ai", "opensource_automation"} else "editorial_warm"))
        if not dry_run and pack["renderer"] == "stdlib_png_fallback":
            return {"ok": False, "platform": plat, "status": "blocked", "error": "empty fallback cards"}
        summary = {"title": (spec.get("titles") or [topic])[0], "body": body_md, "tags": spec.get("tags", [])}
        if dry_run:
            return {"ok": True, "platform": plat, "status": "manual_pack_ready", "mode": "manual-handoff",
                    "pack": pack, "paste_summary": summary, "dry_run": True,
                    "onedrive_sync": {"synced": False, "skipped": True}}
        files = {Path(p).name: Path(p) for p in [*pack["cards"], pack["paste_card_path"]]}
        output = archive(config, store, job_id=job_id, platform=plat, topic=topic, title=summary["title"],
                         date=bundle.get("date"), status="manual_pack_ready", gates=scores,
                         files=files, summary=summary, sync=sync_xhs and not dry_run)
        store.record_delivery(job_id=job_id, platform=plat, mode="manual-handoff", status="manual_pack_ready",
                              artifact_path=pack["paste_card_path"], remote_path=output["onedrive_sync"].get("remote_path", ""))
        return {"ok": True, "platform": plat, "mode": "manual-handoff", "status": "manual_pack_ready", "pack": pack, **output}

    cov_img, inl_img = _pick_images(bundle_dir, config, bundle)
    for image in (cov_img, inl_img):
        if image:
            assert_in_workspace(image, config)
    pkt_path = assert_in_workspace(bundle_dir / f"{plat}_draft_packet.json", config)
    packet: dict[str, Any] = {"platform": plat, "draft_only": True, "title": title, "markdown": body_md, "cover_image_path": str(cov_img) if cov_img else "", "inline_diagram_path": str(inl_img) if inl_img else ""}
    if plat == "wechat":
        whtml = assert_in_workspace(bundle_dir / "wechat.html", config)
        packet["html"] = render_wechat_html(body_md, title=title)
        if not dry_run:
            atomic_write_text(whtml, packet["html"])
        packet["cover_concepts"] = bundle.get("cover_concepts") or []
    atomic_write_text(pkt_path, json.dumps(packet, ensure_ascii=False, indent=2))

    key = ""

    def _finish(mode: str, live: dict[str, Any]) -> dict[str, Any]:
        if key and live.get("error") in {"wechat credentials not configured", "wechat token failed",
                "wechat draft requires a cover image", "wechat add_material failed", "zhihu login expired",
                "zhihu adapter unavailable"}:
            release_unsent(store, key)
        store.record_delivery(job_id=job_id, platform=plat, mode=mode, status=live["status"], external_id=live.get("external_id", ""), artifact_path=str(pkt_path), error=live.get("error", ""))
        result = {"ok": live["ok"], "platform": plat, "mode": mode, **live, "packet_path": str(pkt_path)}
        if live.get("status") == "draft_saved" and live.get("external_id"):
            if key:
                confirm_draft(store, key, live["external_id"])
            files = {f"{plat}.md": bundle_dir / f"{plat}.md"}
            if plat == "wechat":
                files["wechat.html"] = whtml
            if inl_img:
                files["diagram.png"] = inl_img
            if cov_img:
                files["cover.png"] = cov_img
            result.update(archive(config, store, platform=plat, job_id=job_id, title=title, topic=topic,
                                  date=bundle.get("date"), status="draft_saved", gates=scores, files=files,
                                  external_id=live["external_id"]))
        return result

    if not dry_run:
        if plat in ("juejin", "zhihu"):
            cstr, stor = _resolve_cookie_storage(config, plat)
            ready = bool(cstr and stor)
        else:
            ready = bool((config.wechat_env_file and config.wechat_env_file.is_file()) or config.wechat_relay_url)
        if ready:
            key, prior_id = reserve_draft(store, plat, packet, job_id)
            if not key:
                if prior_id:
                    return _finish("draft-reused", {"ok": True, "status": "draft_saved", "external_id": prior_id})
                return {"ok": False, "platform": plat, "status": "unconfirmed", "error": "reconcile prior draft first"}

    if not dry_run and plat == "juejin" and ready:
        return _finish("juejin-draft-api", _push_juejin_live_draft(title, body_md, cstr, stor, cov_img, inl_img))
    if not dry_run and plat == "zhihu" and ready:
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
                return _finish("wechat-relay", {"ok": ok, "status": "draft_saved" if ok else "failed", "external_id": mid, "error": "" if ok else "wechat relay failed"})
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
                return _finish("wechat-relay", {"ok": False, "status": "failed", "error": f"wechat relay unreachable: {type(exc).__name__}"})

    reason = "dry_run" if dry_run else f"{plat}_remote_credential_not_configured"
    store.record_delivery(job_id=job_id, platform=plat, mode="draft-packet", status="draft_packet_ready", artifact_path=str(pkt_path), error="" if dry_run else reason)
    return {"ok": True, "platform": plat, "mode": "draft-packet", "status": "draft_packet_ready", "dry_run": dry_run, "note": reason, "packet_path": str(pkt_path)}
