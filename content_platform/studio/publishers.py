"""Draft-box publishers (Juejin, Zhihu, WeChat draft/add) and hard-locked manual-handoff XHS delivery."""

from __future__ import annotations

import http.client
import io
import json
import re
import tempfile
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

from PIL import Image

from . import control, gates, gpu_worker, progress
from .cards import render_xhs_carousel
from .config import PolicyViolationError, StudioConfig, load_env_key_values
from .delivery import (
    DraftConflict,
    archive,
    _intent_key,
    _prior_packet,
    draft_link,
    confirm_draft,
    draft_exclusion_reason,
    gate_summary,
    release_unsent,
    remember,
    reserve_draft,
    saved_proof,
)
from .draft_media import (
    MARKDOWN_IMAGE,
    article_files,
    cdn_key,
    checked_file,
    digest,
    html_parts,
    replace_images,
    verify_remote,
    verify_wechat_qr,
)
from .follow_card import registered_card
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
    atomic_write_text,
    get_logger,
    http_fetch,
    load_bundle_manifest,
)

_LOG = get_logger("studio.publishers")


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


def check_wechat_token_health(config: StudioConfig) -> dict[str, Any]:
    creds = load_env_key_values(config.wechat_env_file)
    aid, sec = creds.get("WECHAT_APP_ID", ""), creds.get("WECHAT_APP_SECRET", "")
    if not aid or not sec:
        return {"ok": False, "reason": "wechat_env_missing"}
    url = "https://api.weixin.qq.com/cgi-bin/token?" + urllib.parse.urlencode({"grant_type": "client_credential", "appid": aid, "secret": sec})
    try:
        data = json.loads(http_fetch(url, timeout=20, proxy=config.wechat_proxy, bypass_proxy=not config.wechat_proxy).decode("utf-8"))
        return {"ok": bool(data.get("access_token")), "expires_in": data.get("expires_in", 0), "errcode": data.get("errcode", 0)}
    except (OSError, TypeError, ValueError) as exc:
        return {"ok": False, "reason": f"wechat_token_err:{type(exc).__name__}"}


def _wechat_upload(url: str, img_path: Path, proxy: str) -> dict[str, Any]:
    bnd = "----StudioBoundary" + uuid.uuid4().hex
    ctype = "image/jpeg" if img_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    body = f'--{bnd}\r\nContent-Disposition: form-data; name="media"; filename="{img_path.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode() + img_path.read_bytes() + f"\r\n--{bnd}--\r\n".encode()
    control.before_write()
    raw = http_fetch(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={bnd}"}, method="POST", timeout=45, proxy=proxy, bypass_proxy=not proxy)
    result = json.loads(raw.decode("utf-8"))
    if result.get("errcode"):
        raise ValueError("wechat media upload failed")
    return result


def _failure(stage: str, *, sent: bool, external_id: str = "") -> dict:
    return {"ok": False, "status": "unconfirmed" if sent else "failed", "error": stage,
            "external_id": external_id, "unsent": not sent}


def _saved(external_id: str, proof: dict) -> dict:
    return {"ok": True, "status": "draft_saved", "external_id": external_id,
            "readback": proof, "cover_uploaded": True, "inline_uploaded": True}


def _juejin_uploads(browser: Any, storage: dict, paths: list[Path]) -> list[str]:
    """Use only the image uploader. Disable editor writes instead of deleting a guessed scratch ID."""
    ctx = browser.new_context(storage_state=storage, locale="zh-CN", service_workers="block")
    try:
        ctx.route("**/article_draft/**", lambda route: route.abort())
        page = ctx.new_page()
        page.goto("https://juejin.cn/editor/drafts/new?v=2", wait_until="domcontentloaded", timeout=60000)
        editor = page.locator(".CodeMirror")
        editor.wait_for(timeout=15000)
        button = page.locator('.bytemd-toolbar-icon[bytemd-tippy-path="5"]').first
        if not button.count():
            button = page.locator(".bytemd-toolbar-icon").nth(5)
        urls = []
        for path in paths:
            with page.expect_file_chooser(timeout=6000) as ch:
                button.click()
            control.before_write()
            ch.value.set_files({"name": path.name, "mimeType": "image/png", "buffer": path.read_bytes()})
            for _ in range(25):
                page.wait_for_timeout(1000)
                text = editor.evaluate("e => e.CodeMirror && e.CodeMirror.getValue()") or ""
                current = [u for u in MARKDOWN_IMAGE.findall(text) if u.startswith("https://")]
                added = [u for u in current if _juejin_media_ref(u) not in {_juejin_media_ref(old) for old in urls}]
                if len(added) == 1:
                    cdn_key("juejin", added[0])
                    urls.append(added[0])
                    break
            else:
                raise ValueError("missing image upload")
        return urls
    finally:
        ctx.close()


def _juejin_read_images(browser, storage, did, markdown, urls):
    """Read private draft assets via the authenticated editor, never forwarding credentials."""
    if not did.isdecimal():
        raise ValueError("invalid draft identity")
    expected = {cdn_key("juejin", url) for url in urls}
    ctx = browser.new_context(storage_state=storage, locale="zh-CN", service_workers="block")
    hits = {}

    def capture(response):
        if response.request.resource_type == "image" and response.status == 200:
            try:
                key = cdn_key("juejin", response.url)
            except ValueError:
                return
            if key in expected:
                hits[key] = response

    def readonly(route):
        req = route.request
        if req.method in ("GET", "HEAD", "OPTIONS") or (
                req.method == "POST" and urllib.parse.urlsplit(req.url).path.endswith("/article_draft/detail")):
            route.continue_()
        else:
            route.abort()

    try:
        ctx.route("**/*", readonly)
        page = ctx.new_page()
        page.on("response", capture)
        target = "https://juejin.cn/editor/drafts/" + did
        page.goto(target + "?v=2", wait_until="domcontentloaded", timeout=45000)
        editor = page.locator(".CodeMirror")
        editor.wait_for(timeout=16000)
        for _ in range(16):
            page.wait_for_timeout(500)
            text = editor.evaluate("e=>e.CodeMirror.getValue()") or ""
            if _juejin_markdown(text) == _juejin_markdown(markdown) and len(hits) == len(expected):
                break
        if page.url.split("?")[0] != target or _juejin_markdown(text) != _juejin_markdown(markdown):
            raise ValueError("draft editor mismatch")
        if set(hits) != expected:
            raise ValueError("missing private draft images")
        return {k: r.body() for k, r in hits.items()}
    finally:
        ctx.close()


def _push_juejin_live_draft(title: str, markdown: str, cookie_str: str, storage: dict,
                            cover_img: Path, images: list[Path], *, checkpoint=None, resume=None) -> dict:
    def api(action: str, body: dict) -> dict:
        raw = http_fetch(
            f"https://api.juejin.cn/content_api/v1/article_draft/{action}",
            data=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json", "Cookie": cookie_str, "Origin": "https://juejin.cn",
                     "Referer": "https://juejin.cn/editor/drafts/new", "User-Agent": "Mozilla/5.0 Chrome/130.0"},
            method="POST", timeout=20, bypass_proxy=True,
        )
        return json.loads(raw)

    sent, external_id = False, ""
    try:
        if resume is not None:
            external_id, urls = resume["id"], resume["urls"]
            did = external_id.split(":")[1]
            sent = True
        else:
            urls = run_in_browser(lambda browser: _juejin_uploads(browser, storage, [cover_img, *images]), timeout=210)
        if len({cdn_key("juejin", u) for u in urls}) != 1 + len(images):
            return _failure("juejin incomplete image upload", sent=False)
        md = replace_images("juejin", markdown, images, urls[1:])
        if resume is None:
            brief = re.sub(r"\s+", " ", MARKDOWN_IMAGE.sub("", md)).strip()[:100]
            payload = {"title": title[:100], "mark_content": md, "brief_content": brief, "category_id": "1",
                       "tag_ids": ["6809640405535096840"], "edit_type": 10, "cover_image": urls[0]}
            sent = True
            control.before_write()
            created = api("create", payload)
            did = str((created.get("data") or {}).get("id") or "")
            if created.get("err_no") != 0 or not did.isdecimal():
                return _failure("juejin draft creation unconfirmed", sent=True)
            external_id = f"juejin:{did}"
            if checkpoint:
                checkpoint(external_id, urls)
            progress.emit("draft_readback", state="started", platform="juejin")
        detail = api("detail", {"draft_id": did})
        article = (detail.get("data") or {}).get("article_draft") or {}
        actual = str(article.get("mark_content") or "")
        cover_url = str(article.get("cover_image") or "")
        if (detail.get("err_no") != 0 or str(article.get("id")) != did or article.get("title") != title[:100]
                or _juejin_markdown(actual) != _juejin_markdown(md)
                or cdn_key("juejin", cover_url) != cdn_key("juejin", urls[0])):
            return _failure("juejin draft readback mismatch", sent=True, external_id=external_id)
        refs = MARKDOWN_IMAGE.findall(actual)
        options = dict(visible=actual, actual=refs, expected=urls[1:], images=images,
                       cover=cover_img, cover_url=cover_url)
        try:
            proof = verify_remote("juejin", **options)
        except OSError:
            observed = run_in_browser(lambda browser: _juejin_read_images(
                browser, storage, did, actual, [cover_url, *refs]), timeout=95)
            proof = verify_remote("juejin", **options, downloaded=observed)
        return _saved(external_id, proof)
    except Exception as exc:  # noqa: BLE001 - Playwright exceptions must not leak user data.
        return _failure(f"juejin draft: {type(exc).__name__}", sent=sent, external_id=external_id)


_WECHAT_API = "https://api.weixin.qq.com/cgi-bin/"


def _wechat_query(config: StudioConfig) -> str:
    creds = load_env_key_values(config.wechat_env_file)
    aid, sec = creds.get("WECHAT_APP_ID", ""), creds.get("WECHAT_APP_SECRET", "")
    if not aid or not sec:
        raise ValueError("wechat credentials not configured")
    params = urllib.parse.urlencode({"grant_type": "client_credential", "appid": aid, "secret": sec})
    raw = http_fetch(_WECHAT_API + "token?" + params, timeout=20,
                     proxy=config.wechat_proxy, bypass_proxy=not config.wechat_proxy)
    tok = json.loads(raw).get("access_token")
    if not tok:
        raise ValueError("wechat token failed")
    return "?" + urllib.parse.urlencode({"access_token": tok})


def _wechat_post(config, query, action, body):
    if action not in {"draft/add", "draft/get"}:
        raise PolicyViolationError("draft actions only")
    raw = http_fetch(_WECHAT_API + action + query, data=json.dumps(body, ensure_ascii=False).encode(),
                     headers={"Content-Type": "application/json"}, method="POST",
                     timeout=30, proxy=config.wechat_proxy, bypass_proxy=not config.wechat_proxy)
    result = json.loads(raw)
    if result.get("errcode"):
        raise ValueError("wechat draft request failed")
    return result


def read_wechat_draft(config: StudioConfig, external_id: str) -> dict:
    """Read a single draft again out of band. Never echo request URLs or the raw response."""
    if not re.fullmatch(r"wechat:[\w-]+", external_id):
        raise ValueError("invalid draft identity")
    try:
        result = _wechat_post(config, _wechat_query(config), "draft/get", {"media_id": external_id.split(":")[1]})
        news = result.get("news_item", [])
        if len(news) == 1 and isinstance(news[0], dict):
            return news[0]
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        pass
    raise ValueError("wechat draft unavailable")


def _wechat_qr_hash(config: StudioConfig) -> str:
    if not config.shipinhao_qr_file and not config.shipinhao_qr_sha256:
        return ""
    return digest(registered_card(config).raw)


def _upload_follow_card(url: str, card, proxy: str) -> dict[str, Any]:
    # Upload the checked snapshot. Do not reopen a possibly replaced source by path.
    with Image.open(io.BytesIO(card.raw)) as image:
        suffix = ".jpg" if image.format == "JPEG" and image.width <= 1080 else ".png"
        with tempfile.NamedTemporaryFile(suffix=suffix) as display:
            if image.width <= 1080:
                display.write(card.raw)
            else:
                size = (1080, round(image.height * 1080 / image.width))
                if size[1] < 128:
                    raise ValueError("invalid follow card display geometry")
                image.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(display, format="PNG")
            display.flush()
            return _wechat_upload(url, Path(display.name), proxy)


def _card_checks(config, source_hash, proof):
    # A failed remote read does not invalidate a verified local registration.
    source = intact = False
    try:
        card = registered_card(config)
        source = digest(card.raw) == source_hash
        intact = (source and card.valid_proof(proof) and proof.get("cross_promo_qr_at_end") is True
                  and bool(re.fullmatch(r"[a-f0-9]{64}", proof.get("cross_promo_qr_pixels_sha256") or "")))
    except (OSError, ValueError, TypeError, RuntimeError, Image.DecompressionBombError):
        pass
    return dict(trusted_source_verified=source, image_integrity_verified=intact,
                qr_destination_verified=intact and proof.get("qr_destination_verified") is True)


def _push_wechat_live_draft(config: StudioConfig, title: str, html_content: str, summary_text: str,
                            cover_img: Path, images: list[Path], *, expected_qr_hash: str | None = None,
                            checkpoint=None, resume=None, copy=None) -> dict:
    from .templates import wechat_article_only, wechat_follow_card

    proxy = config.wechat_proxy
    stage = "upload"
    sent, external_id = False, ""
    try:
        rich = wechat_article_only(html_content)
        if not PlatformComplianceGate().audit(html_parts(rich)[0], platform="wechat").passed:
            return _failure("unapproved article promotion", sent=False)
        qr_hash = _wechat_qr_hash(config)
        if expected_qr_hash is not None and expected_qr_hash != qr_hash:
            return _failure("follow card changed before upload", sent=False)
        query = _wechat_query(config)
        if resume is not None:
            external_id, urls, tid = resume["id"], resume["urls"], resume["thumb"]
            sent = True
            mid = external_id.split(":")[1]
            qr_url = resume["card"]
            material = {"url": resume["cover"]}
            body = replace_images("wechat", rich, images, urls) + wechat_follow_card(qr_url=qr_url)
        else:
            material = _wechat_upload(_WECHAT_API + "material/add_material" + query + "&type=image", cover_img, proxy)
            tid = material.get("media_id")
            if not tid:
                return _failure("wechat add_material failed", sent=False)
            upload = _WECHAT_API + "media/uploadimg" + query
            urls = [_wechat_upload(upload, img, proxy).get("url", "") for img in images]
            body = replace_images("wechat", rich, images, urls)
            qr_url = ""
            if qr_hash:
                snapshot = registered_card(config)
                if digest(snapshot.raw) != qr_hash:
                    return _failure("follow card changed before upload", sent=False)
                qr_result = _upload_follow_card(upload, snapshot, proxy)
                qr_url = qr_result.get("url", "")
                if (qr_result.get("errcode") or not qr_url
                        or cdn_key("wechat", qr_url) in {cdn_key("wechat", url) for url in urls}
                        or _wechat_qr_hash(config) != qr_hash):
                    return _failure("wechat follow card upload failed", sent=False)
            body += wechat_follow_card(qr_url=qr_url)
            article = {"title": title[:64], "author": "工程实测笔记", "thumb_media_id": tid, "content": body,
                       "digest": re.sub(r"\s+", " ", MARKDOWN_IMAGE.sub("", summary_text)).strip()[:54],
                       "need_open_comment": 1, "only_fans_can_comment": 0}
            stage = "save"
            sent = True
            control.before_write()
            mid = _wechat_post(config, query, "draft/add", {"articles": [article]}).get("media_id")
            if not isinstance(mid, str) or not re.fullmatch(r"[\w-]+", mid):
                return _failure("wechat draft/add unconfirmed", sent=True)
            external_id = f"wechat:{mid}"
            if checkpoint:
                checkpoint(external_id, urls, thumb=tid, card=qr_url, cover=material.get("url") or "")
        # Once saved, only repeat GET-by-ID and media reads. A network fault
        # on the last image must never cause a second draft/add.
        for attempt in range(2):
            # Never reuse card proof from a previous CDN read.
            card = {}
            try:
                stage = "readback"
                if attempt or resume is None:
                    progress.emit("draft_readback", state="retry" if attempt else "started", platform="wechat")
                news = _wechat_post(config, query, "draft/get", {"media_id": mid}).get("news_item", [])
                if len(news) != 1 or news[0].get("title") != title[:64] or news[0].get("thumb_media_id") != tid:
                    return _failure("wechat draft readback mismatch", sent=True, external_id=external_id)
                content = news[0]["content"]
                visible, actual = html_parts(content, check_visibility=True)
                if re.sub(r"\s+", "", visible) != re.sub(r"\s+", "", html_parts(body)[0]):
                    return _failure("wechat draft changed", sent=True, external_id=external_id)
                # The footer cannot count towards the article's minimum text or three illustrations.
                card = {"cross_promo_qr_embedded": False}
                if qr_hash:
                    stage = "follow_card"
                    media_keys = {cdn_key("wechat", ref) for ref in (*urls, *actual[:-1])}
                    if (not actual or cdn_key("wechat", actual[-1]) in media_keys
                            or cdn_key("wechat", qr_url) in media_keys):
                        raise ValueError("duplicate follow card")
                    card = verify_wechat_qr(content, qr_url, config.shipinhao_qr_file, config=config)
                    if _wechat_qr_hash(config) != qr_hash:
                        return _failure("follow card changed", sent=True, external_id=external_id)
                    actual = actual[:-1]
                stage = "article_media"
                cover_url = news[0].get("thumb_url") or material.get("url", "")
                proof = verify_remote("wechat", visible=html_parts(rich)[0], actual=actual, expected=urls, images=images,
                                      cover=cover_img, cover_url=cover_url, copy=copy)
                return _saved(external_id, {**proof, **card})
            except (OSError, http.client.HTTPException, ValueError) as exc:
                # Only re-read a saved article. Some CDN replicas lag behind
                # draft storage. Require the *entire* comparison again.
                if isinstance(exc, ValueError) and stage != "article_media":
                    raise
                if attempt:
                    if isinstance(exc, ValueError):
                        code = {"rewritten image pixels differ": "rewrite",
                                "remote image differs from the reviewed original": "pixels",
                                "invalid draft image geometry": "geometry",
                                "incomplete draft readback": "incomplete",
                                "draft hash anomaly": "hash_anomaly",
                                "draft OCR unavailable": "ocr_unavailable",
                                "draft title differs": "ocr_title",
                                "draft cover title differs": "ocr_cover",
                                "draft diagram copy differs": "ocr_diagram",
                                "draft numeric copy differs": "ocr_numbers",
                                "draft expected number absent": "ocr_missing",
                                "local structure differs": "local_structure",
                                "local edges differ": "local_edges",
                                "duplicate remote draft media": "duplicate"}.get(str(exc), "invalid")
                        stage += "_" + code
                    raise
                time.sleep(2)
    except (OSError, http.client.HTTPException, TypeError, ValueError, KeyError, AttributeError, Image.DecompressionBombError) as exc:
        failed = _failure(f"wechat draft {stage}: {type(exc).__name__}", sent=sent, external_id=external_id)
        if stage.startswith("article_media") and card.get("image_integrity_verified") is True:
            # Separate the verified card from the unconfirmed article. This
            # partial proof cannot confirm the intent or authorize archiving.
            failed["readback"] = card
        return failed


_ZH_TITLE = 'textarea[placeholder*="标题"]'
_ZH_BODY = ".public-DraftEditor-content"
_ZH_COVER = ':is(.UploadPicture-wrapper, .TitleImage, .WriteIndex-titleImage, .ArticleCover, [class*="TitleImage"], [class*="ArticleCover"])'


def _check_zhihu_text(source, visible, body):
    """Verify visible words, identifiers and actual link targets, including Zhihu's redirect wrapper."""
    from .articles import _citation_urls

    expected = _citation_urls(source)
    # Zhihu displays the contents, but not the paired Markdown fence's
    # "text" language hint. Never strip prose, code, digits or unmatched tags.
    source = re.sub(r"(?m)^\x60{3}text[ \t]*\r?\n([^\x60]+?)^\x60{3}[ \t]*\r?$", r"\1", source)
    displayed = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", source)
    def words(text):
        return re.sub(r"[^\u3400-\u9fffA-Za-z0-9]", "", text)

    numeric = r"[+-]?\d+(?:[.,]\d+)*"
    if (not words(displayed) or words(displayed) != words(visible)
            or re.findall(numeric, displayed) != re.findall(numeric, visible)):
        raise ValueError("zhihu content readback mismatch")
    if expected:
        targets = body.locator("a[href]").evaluate_all("links => links.map(a => a.href)")
        actual = []
        for link in targets:
            parsed = urllib.parse.urlsplit(link)
            if parsed.scheme == "https" and parsed.netloc == "link.zhihu.com":
                values = urllib.parse.parse_qs(parsed.query).get("target", [])
                if len(values) != 1:
                    raise ValueError("ambiguous zhihu citation")
                link = values[0]
            actual.append(link)
        if actual != expected:
            raise ValueError("zhihu citation mismatch")


def _zhihu_readback(browser, storage: dict, editor_url: str, title: str, markdown: str,
                    urls: list[str], images: list[Path], cover: Path) -> dict:
    """Read from a new context. The writer's open DOM and local storage are not proof of a saved draft."""
    fresh = browser.new_context(storage_state=storage, locale="zh-CN", service_workers="block")
    try:
        fresh.route("**/*", lambda route: route.continue_() if route.request.method in ("GET", "HEAD", "OPTIONS")
                    else route.abort())
        page = fresh.new_page()
        hits, snapshots = {}, []
        article_id = editor_url.split("/")[-2]

        def capture(response):
            parsed = urllib.parse.urlsplit(response.url)
            if response.request.method != "GET" or response.status != 200:
                return
            if response.request.resource_type == "image":
                try:
                    hits[cdn_key("zhihu", response.url)] = response
                except ValueError:
                    return
            elif (parsed.hostname or "").endswith(".zhihu.com") and "draft" in parsed.path:
                snapshots.append(response)

        page.on("response", capture)
        page.goto(editor_url, wait_until="domcontentloaded", timeout=45000)
        body = page.locator(_ZH_BODY)
        body.wait_for(timeout=18000)
        body.locator("img").nth(len(urls) - 1).wait_for(state="attached", timeout=18000)
        if page.url.split("?")[0] != editor_url or page.locator(_ZH_TITLE).input_value() != title[:100]:
            raise ValueError("zhihu editor identity mismatch")
        for image in body.locator("img").all():
            image.scroll_into_view_if_needed(timeout=5000)
            page.wait_for_timeout(400)
        visible = body.inner_text()
        # The editor interleaves its own caption prompts between text blocks.
        for caption in body.locator("figcaption").all_inner_texts():
            if caption.strip():
                visible = visible.replace(caption, "", 1)
        source = MARKDOWN_IMAGE.sub("", markdown)
        _check_zhihu_text(source, visible, body)
        actual = body.locator("img").evaluate_all(
            "imgs => imgs.map(i => i.dataset.original || i.dataset.actualsrc || i.currentSrc || i.src)")
        cover_url = page.locator(_ZH_COVER).first.evaluate(r"""box => {
            const image = box.querySelector('img');
            if (image) return image.currentSrc || image.src;
            for (const el of [box, ...box.querySelectorAll('*')]) {
                const match = getComputedStyle(el).backgroundImage.match(/url\(["']?(https:\/\/[^"')]+)/);
                if (match) return match[1];
            }
            return '';
        }""")
        options = dict(visible=visible, actual=actual, expected=urls, images=images, cover=cover)
        private = any(urllib.parse.urlsplit(u).hostname == "pic-private.zhihu.com" for u in actual)
        if private:
            # In the private editor, the picture wrapper owns only a file input.
            # Obtain the cover identity from the independently loaded draft response.
            cover_url = ""
            for response in snapshots:
                try:
                    snapshot = response.json()
                except (ValueError, TypeError):
                    continue
                if (isinstance(snapshot, dict) and str(snapshot.get("id")) == article_id
                        and snapshot.get("title") == title[:100] and not snapshot.get("is_published")):
                    cover_url = snapshot.get("image_url") or ""
                    break
            refs = {cdn_key("zhihu", value) for value in [cover_url, *actual]}
            for _ in range(16):
                if refs.issubset(hits):
                    break
                page.wait_for_timeout(500)
            if not refs.issubset(hits):
                raise ValueError("unobserved private draft images")
            options["downloaded"] = {key: hits[key].body() for key in refs}
        return verify_remote("zhihu", **options, cover_url=cover_url)
    finally:
        fresh.close()


def _zhihu_media_only(route):
    req = route.request
    if req.method in ("PUT", "POST") and control.requested():
        return route.abort()
    parsed = urllib.parse.urlsplit(req.url)
    host = parsed.hostname or ""
    upload = (host == "api.zhihu.com" and parsed.path.startswith("/images")
              or host.endswith((".zhimg.com", ".qiniup.com", ".qbox.me", ".aliyuncs.com")))
    if req.method in ("GET", "HEAD", "OPTIONS") or (
            parsed.scheme == "https" and req.method in ("PUT", "POST") and upload):
        route.continue_()
    else:
        route.abort()


def _push_zhihu_live_draft(title: str, markdown: str, storage: dict, cover_img: Path, images: list[Path],
                           *, checkpoint=None, resume=None) -> dict:
    if resume is not None:
        editor_url = resume["id"]
        try:
            proof = run_in_browser(lambda browser: _zhihu_readback(
                browser, storage, editor_url, title, markdown, resume["urls"], images, cover_img), timeout=105)
            return _saved(editor_url, proof)
        except Exception as exc:
            return _failure(f"zhihu readback: {type(exc).__name__}", sent=True, external_id=editor_url)

    try:
        from content_platform.zhihu_publisher import ZhihuPublisher
    except ImportError:
        return _failure("zhihu adapter unavailable", sent=False)
    pub = ZhihuPublisher(save_as_draft=True)
    editor_url = ""

    def authorize_request(route):
        if route.request.method not in ("GET", "HEAD", "OPTIONS") and control.requested():
            return route.abort()
        return route.continue_()

    def write_and_read(browser):
        nonlocal editor_url
        ctx = browser.new_context(storage_state=storage, locale="zh-CN", service_workers="block")
        try:
            if control.workflow_id():
                ctx.route("**/*", progress.wrap(authorize_request))
            page = ctx.new_page()
            page.goto("https://zhuanlan.zhihu.com/write", timeout=60000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            if "signin" in page.url or "login" in page.url:
                return _failure("zhihu login expired", sent=False)
            page.locator(_ZH_TITLE).wait_for(timeout=15000)
            editor = page.locator(_ZH_BODY)
            editor.wait_for(timeout=15000)
            if (page.url.split("?")[0].rstrip("/") != "https://zhuanlan.zhihu.com/write"
                    or page.locator(_ZH_TITLE).input_value().strip()
                    or editor.inner_text().replace("\u200b", "").strip() or editor.locator("img,video").count()):
                return _failure("zhihu editor is not blank", sent=False)
            # Keep temporary inline uploads out of the editor being imported.
            uploads = ctx.new_page()
            try:
                uploads.route("**/*", progress.wrap(_zhihu_media_only))
                uploads.goto("https://zhuanlan.zhihu.com/write", timeout=45000, wait_until="domcontentloaded")
                uploads.locator(_ZH_BODY).wait_for(timeout=15000)
                urls = []
                for image in images:
                    control.before_write()
                    url = pub._upload_to_zhihu_cdn(uploads, str(image))
                    url = re.sub(r"~resize:[^?]+", "", url.replace("pic-private.zhihu.com", "pic1.zhimg.com"))
                    cdn_key("zhihu", url)
                    urls.append(url)
                md = replace_images("zhihu", markdown, images, urls)
            except Exception as exc:
                return _failure(f"zhihu media: {type(exc).__name__}", sent=False)
            finally:
                uploads.close()
            if page.locator(_ZH_TITLE).input_value().strip() or editor.inner_text().replace("\u200b", "").strip():
                return _failure("zhihu editor changed", sent=False)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "article.md"
                path.write_text(md, encoding="utf-8")
                control.before_write()
                pub._import_markdown(page, path)
            editor.locator("img").nth(len(images) - 1).wait_for(state="attached", timeout=15000)
            control.before_write()
            page.locator(_ZH_TITLE).fill(title[:100])
            candidate = page.url.split("?")[0]
            if re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/\d+/edit", candidate):
                editor_url = candidate
            area = page.locator(_ZH_COVER).first
            field = area.locator('input[type="file"]').first
            if field.count():
                control.before_write()
                field.set_input_files({"name": cover_img.name, "mimeType": "image/png", "buffer": cover_img.read_bytes()})
            else:
                with page.expect_file_chooser(timeout=8000) as chooser:
                    area.click(timeout=6000)
                control.before_write()
                chooser.value.set_files({"name": cover_img.name, "mimeType": "image/png", "buffer": cover_img.read_bytes()})
            page.wait_for_timeout(2000)
            crop = page.locator('[role="dialog"] button').filter(has_text=re.compile(r"^(确定|完成|保存)$"))
            if crop.count() == 1 and crop.is_visible():
                control.before_write()
                crop.click()
            page.wait_for_timeout(2000)
            control.before_write()
            page.keyboard.press("Control+s")
            page.wait_for_timeout(4000)
            url = page.url.split("?")[0]
            if not re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/\d+/edit", url):
                return _failure("zhihu draft identity unavailable", sent=True)
            editor_url = url
        finally:
            if not editor_url and "page" in locals():
                candidate = page.url.split("?")[0]
                if re.fullmatch(r"https://zhuanlan\.zhihu\.com/p/\d+/edit", candidate):
                    editor_url = candidate
            try:
                if checkpoint and editor_url and "urls" in locals() and len(urls) == len(images):
                    checkpoint(editor_url, urls)
            finally:
                ctx.close()
        progress.emit("draft_readback", state="started", platform="zhihu")
        proof = _zhihu_readback(browser, storage, editor_url, title, markdown, urls, images, cover_img)
        return _saved(editor_url, proof)

    try:
        return run_in_browser(write_and_read, timeout=280.0)
    except Exception as exc:  # noqa: BLE001 - browsers can fail after an autosave.
        # The editor can autosave on the first image upload, even before a stable ID becomes available.
        return _failure(f"zhihu draft: {type(exc).__name__}", sent=True, external_id=editor_url)


def _valid_draft_id(platform, identifier):
    return bool(isinstance(identifier, str) and draft_link(platform, identifier)
                and (platform != "wechat" or re.fullmatch(r"wechat:[\w-]+", identifier)))


def _pending_draft(store, key, platform, packet, job_id, record=None):
    """Persist only the handle and unsigned slot references, never editor sessions or query strings."""
    assets = digest(json.dumps(packet["asset_hashes"], sort_keys=True).encode())

    def validate(data):
        if not _valid_draft_id(platform, data["id"]):
            raise ValueError("invalid draft identity")

        def clean(url):
            cdn_key(platform, url)
            parsed = urllib.parse.urlsplit(url)
            return parsed._replace(query="", fragment="").geturl()

        data["urls"] = [clean(url) for url in data["urls"]]
        if len(data["urls"]) != len(packet["inline_image_paths"]) + int(platform == "juejin"):
            raise ValueError("invalid draft slots")
        if platform == "wechat":
            if not data["thumb"] or bool(data["card"]) != bool(packet["asset_hashes"].get("cross_promo_qr")):
                raise ValueError("invalid draft reference")
            for field in ("cover", "card"):
                if data[field]:
                    data[field] = clean(data[field])
        return data

    with store._tx() as db:
        def table(name):
            return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()

        def blocked(identifier=""):
            identifier = identifier if _valid_draft_id(platform, identifier) else ""
            result = _failure("prior draft lacks independent slot evidence", sent=True, external_id=identifier)
            owner = intent["job_id"] if intent else job_id
            if isinstance(owner, str) and re.fullmatch(r"[\w-]{1,64}", owner):
                result.update(original_job_id=owner, reconcile_required=True)
            return result

        intent = db.execute("""SELECT fingerprint,job_id,external_id FROM studio_draft_intents
                               WHERE fingerprint=? AND platform=?""", (key, platform)).fetchone() if table("studio_draft_intents") else None
        if record is not None:
            if not intent or intent["job_id"] != job_id or intent["external_id"] is not None:
                raise ValueError("unbound draft reference")
            db.execute("""CREATE TABLE IF NOT EXISTS studio_draft_pending (
                fingerprint TEXT PRIMARY KEY, assets TEXT NOT NULL, reference TEXT NOT NULL)""")
            db.execute("INSERT INTO studio_draft_pending VALUES (?,?,?)",
                       (key, assets, json.dumps(validate(record))))
            return None
        prior = db.execute("""SELECT DISTINCT external_id FROM studio_deliveries WHERE job_id=? AND platform=?
                              AND status IN ('unconfirmed','draft_saved','drafted')""",
                           (job_id, platform)).fetchall()
        if len(prior) > 1:
            return blocked()
        known = prior[0][0] if prior else ""
        if not intent:
            if prior or (table("studio_draft_intents") and db.execute(
                    "SELECT 1 FROM studio_draft_intents WHERE job_id=? AND platform=?", (job_id, platform)).fetchone()):
                return blocked(known)
            return None
        if intent["external_id"]:
            if not _valid_draft_id(platform, intent["external_id"]) or (known and known != intent["external_id"]):
                return blocked()
            return None
        if job_id != intent["job_id"] or not table("studio_draft_pending"):
            return blocked(known)
        row = db.execute("SELECT reference FROM studio_draft_pending WHERE fingerprint=? AND assets=?",
                         (key, assets)).fetchone()
        if not row:
            return blocked(known)
        try:
            data = validate(json.loads(row[0]))
        except (KeyError, TypeError, ValueError, AttributeError):
            return blocked(known)
        if known and known != data["id"]:
            return blocked()
        return data


def _wechat_copy(assets):
    if not assets:
        return None
    cover = assets["cover"]
    return [{"headline": cover["headline"], "title_box": cover["quality"]["title_box"]},
            *[{"diagram": True} if item["kind"] == "architecture" else
              {"section": item["section"], "excerpts": item["excerpts"]} for item in assets["illustrations"]]]


def _image_evidence(proof, packet, images):
    slots = proof.get("image_checks")
    if not isinstance(slots, list) or len(slots) not in {len(images) + 1, 2 * len(images) + 1}:
        return False
    inline = [packet["asset_hashes"].get(f"wechat/{p.name}") for p in images]
    expected = [packet["asset_hashes"]["cover.png"], *inline]
    if len(slots) > len(expected):
        expected.extend(inline)
    for item, source in zip(slots, expected, strict=True):
        if (not isinstance(item, dict) or not source or item.get("source") != source
                or item.get("structure_verified") is not True or item.get("ocr_verified") is not True
                or type(item.get("numbers")) is not int or item["numbers"] < 0
                or not re.fullmatch(r"[a-f0-9]{64}", item.get("remote") or "")
                or any(type(item.get(k)) is not int or not 0 <= item[k] <= 10 for k in ("phash", "dhash"))):
            return False
        maximum = max(item["phash"], item["dhash"])
        if item.get("group") != ("candidate" if maximum <= 4 else "inspect"):
            return False
    if len(set(item["remote"] for item in slots[:len(images)+1])) != len(images)+1:
        return False
    return True


def _push_reviewed(config, store, *, platform, packet, pkt_path, files, bundle, checks, scores,
                   readback_only=False) -> dict:
    """Send only the reviewed packet. Reuse an ID only with evidence for these exact assets."""
    job_id, title = bundle["job_id"], packet["title"]
    identity = dict(platform=platform, content_id=job_id)
    candidate = _intent_key(platform, packet)
    resume = _pending_draft(store, candidate, platform, packet, job_id) if packet.get("asset_hashes") else None
    if resume and resume.get("status") == "unconfirmed":
        progress.emit("draft_readback", state="unconfirmed", **identity)
        return {"platform": platform, **resume}
    if readback_only and not resume:
        return {"ok": False, "platform": platform, "status": "blocked", "error": "approved_topic_required"}
    conflict = {}
    if not resume and (reason := draft_exclusion_reason(config, store, platform, packet,
                                                        job_id=job_id, details=conflict)):
        return {"ok": False, "platform": platform, "status": "blocked", "error": reason, **conflict}
    if platform in {"juejin", "zhihu"}:
        cstr, storage = _resolve_cookie_storage(config, platform)
        ready = bool(cstr and storage)
    else:
        # Legacy relays return only an ID, without a separately verifiable cover and article.
        ready = bool(config.wechat_env_file and config.wechat_env_file.is_file())
    if not ready:
        reason = "wechat relay lacks independent readback" if platform == "wechat" and config.wechat_relay_url else "credentials unavailable"
        store.record_delivery(job_id=job_id, platform=platform, mode="draft-packet", status="draft_packet_ready",
                              artifact_path=str(pkt_path), error=reason)
        return {"ok": False, "platform": platform, "mode": "draft-packet", "status": "draft_packet_ready",
                "error": reason, "packet_path": str(pkt_path)}

    images = [Path(path) for path in packet["inline_image_paths"]]
    cover = files["cover.png"]
    qr_hash = packet["asset_hashes"].get("cross_promo_qr", "")
    try:
        copy = _wechat_copy(bundle.get("assets", {}).get("wechat")) if platform == "wechat" else None
    except (KeyError, ValueError, TypeError, AttributeError):
        return {"platform": platform, "status": "blocked", "ok": False, "error": "missing_ocr_evidence"}

    def changed():
        hashes = packet["asset_hashes"]
        return any(path.is_symlink() or not path.is_file() or digest(path.read_bytes()) != hashes.get(name)
                   for name, path in files.items())

    if changed():
        return {"platform": platform, "status": "blocked", "ok": False, "error": "changed_draft_assets"}
    try:
        key, prior_id = (candidate, "") if resume else reserve_draft(store, platform, packet, job_id, config=config)
    except DraftConflict as exc:
        return {"ok": False, "platform": platform, "status": "blocked", "error": str(exc), **exc.details}

    def checkpoint(identifier, urls, **fields):
        # A saved reference is not proof of the content, images or cover.
        _pending_draft(store, key, platform, packet, job_id, dict(id=identifier, urls=urls, **fields))
        progress.emit("draft_save", state="reference_saved", **identity)

    if key:
        if resume:
            progress.emit("draft_readback", state="readback_only", **identity)
        else:
            progress.emit("draft_save", state="started", **identity)

    with control.draft(key if not resume else None):
        if not key:
            proof = saved_proof(store, platform, packet, prior_id) if prior_id else {}
            if not proof:
                progress.emit("draft_readback", state="unconfirmed", **identity)
                return {"ok": False, "platform": platform, "status": "unconfirmed",
                        "error": "reconcile prior draft first", "external_id": prior_id}
            mode, live = "draft-reused", _saved(prior_id, proof)
        elif platform == "juejin":
            mode = "juejin-draft-api"
            live = _push_juejin_live_draft(title, packet["markdown"], cstr, storage, cover, images,
                                           checkpoint=checkpoint, resume=resume)
        elif platform == "zhihu":
            mode = "zhihu-playwright-draft"
            live = _push_zhihu_live_draft(title, packet["markdown"], storage, cover, images,
                                          checkpoint=checkpoint, resume=resume)
        else:
            mode = "wechat-draft-api"
            live = _push_wechat_live_draft(config, title, packet["html"], packet["markdown"], cover, images,
                                           expected_qr_hash=qr_hash, checkpoint=checkpoint, resume=resume, copy=copy)
    if resume:
        mode = "draft-readback"
        if live.get("external_id") != resume["id"] or live.get("unsent"):
            live = _failure("draft readback unconfirmed", sent=True, external_id=resume["id"])

    proof, identifier = live.get("readback") or {}, live.get("external_id", "")
    if identifier and not _valid_draft_id(platform, identifier):
        live, identifier = _failure("invalid draft reference", sent=True), ""
    if key and live.get("unsent") and not identifier:
        release_unsent(store, key)
    qr_checks = _card_checks(config, qr_hash, proof) if platform == "wechat" and qr_hash else None
    if live.get("ok") or live.get("status") == "draft_saved":
        if (not live.get("ok") or live.get("status") != "draft_saved" or not _valid_draft_id(platform, identifier)
                or proof.get("verified") is not True or proof.get("cover_verified") is not True
                or (platform == "wechat" and proof.get("cross_promo_qr_embedded", False) is not bool(qr_hash))
                or (copy and not _image_evidence(proof, packet, images))
                or (qr_hash and not (qr_checks and qr_checks["image_integrity_verified"]))
                or proof.get("body_chars", 0) < 1800 or proof.get("remote_images") != len(images) or len(images) < 3):
            live = _failure("incomplete draft readback", sent=True, external_id=identifier)
        elif changed():
            live = _failure("local files changed during upload", sent=True, external_id=identifier)
        elif key:
            confirm_draft(store, key, identifier, packet=packet, readback=proof)
    evidence = {"qr_checks": qr_checks} if qr_checks is not None else {}
    control.account(platform, content_id=job_id, status=live["status"], external_id=identifier,
                    readback_verified=live.get("ok") is True)
    store.record_delivery(job_id=job_id, platform=platform, mode=mode, status=live["status"], external_id=identifier,
                          artifact_path=str(pkt_path), error=live.get("error", ""), **evidence)
    if live["ok"]:
        progress.emit("draft_readback", state="verified" if key else "reused_verified",
                      **identity, **(qr_checks or {}))
    else:
        progress.emit("draft_readback" if identifier else "draft_save", state=live["status"],
                      **identity, **(qr_checks or {}))
    result = {"platform": platform, "mode": mode, **live, "packet_path": str(pkt_path)}
    if readback_only or resume:
        return {**result, "archive_status": "readback_only"}
    if live["ok"]:
        control.check()
        if not gates.acceptance(platform, files, scores, proof=proof.get("verified"))["passed"]:
            return {**result, "ok": False, "error": "acceptance_failed", "archive_status": "blocked"}
        if changed():
            return {**result, "ok": False, "error": "local files changed during upload", "archive_status": "blocked"}
        result.update(archive(config, store, platform=platform, job_id=job_id, title=title, topic=bundle["topic"],
                              date=bundle.get("date"), status="draft_saved", gates=scores, files=files,
                              external_id=identifier, checks={**checks, "readback": proof, "retention": bundle.get("retention", {}).get(platform)}))
    return result


def _cover_checks(cover: Path) -> dict:
    review = json.loads(checked_file(cover.parent, cover.with_suffix(".review.json").name).read_bytes())
    score = float(review["score"])
    if (review.get("passed") is not True or not 8.5 <= score <= 10
            or review.get("sha256") != digest(cover.read_bytes())):
        raise PolicyViolationError("unverified cover")
    checks = {"cover_score": score, "cover_size": [int(review["width"]), int(review["height"])]}
    if cover.parent.name == "zhihu":
        from .poster import zhihu_cover_checks
        checks["cover_checks"] = zhihu_cover_checks(review)
    return checks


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
    offline_only: bool = False,
    _defer_send=False,
) -> dict[str, Any]:
    from .delivery import LocalApproval
    plat = str(platform or "").strip().casefold()
    if plat not in {"juejin", "zhihu", "wechat", "xiaohongshu"}:
        raise ValueError("unsupported Studio platform")
    if auto_publish or not config.draft_only:
        raise PolicyViolationError("auto-publishing is blocked by HITL draft-only policy")
    if type(offline_only) is not bool or type(dry_run) is not bool:
        raise ValueError("offline_only and dry_run must be booleans")
    bundle, root = load_bundle_manifest(bundle_or_dir, config, enforce_workspace=True)
    store = ledger or StudioLedger(config.db_path)
    job_id = str(bundle.get("job_id") or "")
    pillar = str(bundle.get("pillar") or "opensource_automation")
    topic = str(bundle.get("topic") or "")
    xhs = plat == "xiaohongshu"
    preview = offline_only or dry_run

    def blocked(reason: str, gate_data: dict | None = None) -> dict:
        report = gate_data or {"passed": False, "gates": {}}
        summary = gate_summary(report)
        if not any(not g["passed"] for g in summary):
            summary.append({"name": reason, "score": 0, "passed": False, "findings": [reason]})
        store.record_delivery(job_id=job_id, platform=plat, mode="blocked", status="blocked", error=reason)
        remember(store, {"job_id": job_id, "platform": plat, "title": "内容拦截", "status": "blocked",
                         "archive_status": "blocked", "gates": summary})
        return {"ok": False, "platform": plat, "mode": "blocked", "status": "blocked",
                "error": reason, "gates": {**report, "passed": False, "redacted_text": ""}}

    prior = bundle.get("gates", {}).get("wechat_md" if plat == "wechat" else plat, {})
    if not re.fullmatch(r"[\w-]+", job_id) or bundle.get("gate_passed") is not True or prior.get("passed") is not True:
        return blocked("bundle_review_failed", prior)
    if not offline_only and bundle.get("offline_only") is not False:
        return blocked("unreviewed_or_offline_bundle")
    assets = bundle.get("assets", {}).get(plat, {})
    spec = {}
    try:
        if xhs:
            raw = checked_file(root, "xiaohongshu_spec.json").read_bytes()
            spec = bundle.get("xiaohongshu") or json.loads(raw)
            body = str(spec.get("body", ""))
            title = (spec.get("titles") or [""])[0]
            if not offline_only and (digest(raw) != assets["body_sha256"] or spec != json.loads(raw)
                                     or digest(title.encode()) != assets["title_sha256"]):
                return blocked("changed_xhs_spec")
        else:
            body = checked_file(root, f"{plat}.md").read_bytes().decode()
            title = str(bundle.get(f"{plat}_title") or "")
        if not title or not body.strip():
            return blocked("missing_article")
    except (OSError, KeyError, TypeError, ValueError, PolicyViolationError):
        return blocked("missing_or_invalid_source")

    report = run_all_gates(body, platform=plat, pillar=pillar, blocklist_file=config.pii_blocklist_file,
                           auto_redact_pii=False, auto_fix_disclosures=False, min_chars=30 if xhs else 80,
                           titles=spec.get("titles", [])).to_dict()
    extra = json.dumps([topic, title, spec], ensure_ascii=False)
    audits = [EnterprisePIIGate(config.pii_blocklist_file).audit(extra), PlatformComplianceGate().audit(extra)]
    if pillar == "douyin_pet":
        audits.append(PetSafetyGate().audit(extra + "\n" + body))
    for result in audits:
        if not result.passed:
            report["passed"] = False
            report["gates"][result.name] = vars(result)
    if not report["passed"]:
        return blocked("content_gate_failed", report)

    cover, images, rich, checks = None, [], "", {}
    if not offline_only:
        try:
            if xhs:
                cover = checked_file(root, "xiaohongshu/cover.png")
                if assets["cover"]["sha256"] != digest(cover.read_bytes()):
                    return blocked("changed_cover")
            else:
                cover, images, rich = article_files(root, plat, title, body, assets)
                final = gates.audit_article_delivery(config, platform=plat, title=title, body=body, cover=cover,
                                                      images=images, bundle=bundle, offline_only=False).to_dict()
                if not final["passed"] or not final.get("gates"):
                    return blocked("article_final_review_failed", final)
                report["gates"].update(final["gates"])
            checks = {**_cover_checks(cover), **gpu_worker.telemetry(assets)}
        except (OSError, KeyError, TypeError, ValueError, PolicyViolationError):
            return blocked("unverified_article_assets")

    from .articles import delivery_authorized
    readback_only = not preview and not delivery_authorized(config, store, root, bundle, plat, body)

    if xhs:
        if readback_only:
            return blocked("approved_topic_required")
        if not 5 <= len(spec.get("cards", [])) <= 7:
            return blocked("invalid_card_count")
        from .cards import select_card_theme
        recent_xhs = []
        try:
            for prev in store.list_deliveries(platform="xiaohongshu", limit=12):
                tname = (prev.get("metadata") or {}).get("theme") or (prev.get("evidence") or {}).get("theme")
                if tname:
                    recent_xhs.append(str(tname))
        except Exception:
            recent_xhs = []
        theme = xhs_theme or select_card_theme(title=title, body=body, pillar=pillar, recent_themes=list(reversed(recent_xhs)))
        try:
            diagram = (bundle.get("diagram_png") if offline_only or "skeleton" in spec
                       else str(checked_file(root, "xiaohongshu/diagram.png")))
            pack = render_xhs_carousel(config, {**bundle, "xiaohongshu": spec, "bundle_dir": str(root),
                                                "diagram_png": diagram},
                                       theme_name=theme, cover_path=cover, offline_only=offline_only)
            if not offline_only:
                if pack["renderer"] == "stdlib_png_fallback":
                    return blocked("empty_cards")
                cards = [assert_in_workspace(card, config) for card in pack["cards"]]
                if len(cards) != len(spec["cards"]) or digest(cards[0].read_bytes()) != digest(cover.read_bytes()):
                    return blocked("card_manifest_mismatch")
                final = gates.audit_xhs_delivery(config, bundle=bundle, spec=spec, cards=cards, offline_only=False).to_dict()
                if not final["passed"] or not final.get("gates"):
                    return blocked("card_final_review_failed", final)
                report["gates"].update(final["gates"])
                checks.update(_cover_checks(cards[0]))
        except (OSError, KeyError, TypeError, ValueError, PolicyViolationError):
            return blocked("unverified_cards")
        summary = {"title": title, "body": body, "tags": spec.get("tags", [])}
        output = {"ok": True, "platform": plat, "mode": "manual-handoff", "status": "manual_pack_ready", "pack": pack}
        if preview:
            return {**output, "paste_summary": summary, "dry_run": True, "onedrive_sync": {"synced": False, "skipped": True}}
        files = {p.name: p for p in [*cards, cards[0].with_suffix(".review.json"), Path(pack["paste_card_path"])]}
        if not gates.acceptance(plat, files, gate_summary(report))["passed"]:
            return blocked("manual_acceptance_failed")
        if not delivery_authorized(config, store, root, bundle, plat, body):
            return blocked("approved_topic_required")
        def send_cards():
            control.check()
            if not delivery_authorized(config, store, root, bundle, plat, body):
                return blocked("approved_topic_required")
            output.update(archive(config, store, job_id=job_id, platform=plat, topic=topic, title=title,
                                  date=bundle.get("date"), status="manual_pack_ready", gates=gate_summary(report),
                                  files=files, summary=summary, sync=sync_xhs,
                                  checks={**checks, "retention": bundle.get("retention", {}).get(plat)}))
            store.record_delivery(job_id=job_id, platform=plat, mode="manual-handoff", status="manual_pack_ready",
                                  artifact_path=pack["paste_card_path"], remote_path=output["onedrive_sync"].get("remote_path", ""))
            return output

        return LocalApproval(files, send_cards) if _defer_send else send_cards()

    files = {f"{plat}.md": root / f"{plat}.md"}
    if cover:
        files["cover.png"] = cover
        files.update({f"{plat}/{p.name}": p for p in images})
    if rich:
        files["wechat.html"] = root / "wechat.html"
    packet = {"platform": plat, "draft_only": True, "title": title, "markdown": body, "html": rich,
              "cover_image_path": str(cover or ""), "inline_image_paths": [str(p) for p in images],
              "inline_diagram_path": str(images[0]) if images else "",
              "asset_hashes": {name: digest(path.read_bytes()) for name, path in files.items()}}
    if plat == "wechat":
        try:
            if qr_hash := _wechat_qr_hash(config):
                # Bind the receipt to this card without copying its private path or bytes.
                packet["asset_hashes"]["cross_promo_qr"] = qr_hash
            elif not preview:
                return blocked("missing_wechat_follow_card")
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
            return blocked("invalid_wechat_follow_card")
    pkt_path = assert_in_workspace(root / f"{plat}_draft_packet.json", config)
    if readback_only and not pkt_path.is_file():
        return blocked("approved_topic_required")
    if pkt_path.exists():
        # Do not overwrite the independent evidence used by a previous saved or uncertain intent.
        with store._tx() as db:
            protected = db.execute("""SELECT 1 FROM studio_deliveries WHERE job_id=? AND platform=?
                                     AND status IN ('draft_saved','drafted','unconfirmed')""", (job_id, plat)).fetchone()
            if not protected and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_draft_intents'").fetchone():
                protected = db.execute("SELECT 1 FROM studio_draft_intents WHERE job_id=? AND platform=?",
                                       (job_id, plat)).fetchone()
        if readback_only or config.exclude_draft_jobs or protected:
            try:
                prior = _prior_packet(config, dict(artifact_path=pkt_path, bundle_dir=root), plat)
            except (OSError, ValueError, TypeError, RuntimeError):
                prior = None
            if prior != packet or not protected:
                return {"ok": False, "platform": plat, "status": "blocked", "error": "draft_packet_exists"}
        else:
            atomic_write_text(pkt_path, json.dumps(packet, ensure_ascii=False, indent=2))
    else:
        atomic_write_text(pkt_path, json.dumps(packet, ensure_ascii=False, indent=2))
    if preview:
        return {"ok": True, "platform": plat, "mode": "draft-packet", "status": "draft_packet_ready",
                "dry_run": True, "packet_path": str(pkt_path)}
    def send_draft():
        control.check()
        if not readback_only and not delivery_authorized(config, store, root, bundle, plat, body):
            return blocked("approved_topic_required")
        return _push_reviewed(config, store, platform=plat, packet=packet, pkt_path=pkt_path, files=files,
                              readback_only=readback_only,
                              bundle=bundle, checks=checks, scores=gate_summary(report))
    if _defer_send:
        conflict = {}
        reason = draft_exclusion_reason(config, store, plat, packet, job_id=job_id, details=conflict)
        if readback_only or reason:
            return blocked(reason or "approved_topic_required")
        return LocalApproval({**files, "packet": pkt_path}, send_draft)
    return send_draft()
