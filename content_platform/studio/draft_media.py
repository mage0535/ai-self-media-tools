"""Bind reviewed local files to draft image slots and validate the independently fetched copies."""

from __future__ import annotations

import hashlib
import html
import io
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from .config import PolicyViolationError
from .sources import http_fetch

MARKDOWN_IMAGE = re.compile(r"!\[[^\]\n]*\]\(([^()\s]+)\)")
_HTML_SRC = re.compile(r"""(<img\b[^>]*?\s(?:data-)?src\s*=\s*)(['"])([^'"]+)\2""", re.IGNORECASE)
_CDN = {"juejin": ("juejin.cn", "byteimg.com"), "zhihu": ("zhimg.com",),
        "wechat": ("mmbiz.qpic.cn", "mmbiz.qlogo.cn")}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checked_file(root: Path, relative: str) -> Path:
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root) or not path.is_file() or not path.stat().st_size:
        raise PolicyViolationError("missing or untrusted delivery artifact")
    return path


_VOID_TAGS = set("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:(?:display|content-visibility)\s*:\s*(?:none|hidden)|visibility\s*:\s*(?:hidden|collapse)"
    r"|(?:opacity|(?:max-)?(?:width|height)|font-size)\s*:\s*0+(?:\.0+)?(?:px|%|em|rem)?)\s*(?:!\s*important\s*)?(?:;|$)",
    re.IGNORECASE,
)


def _hidden_element(tag, attrs):
    if tag in {"template", "head", "noscript"}:
        return True
    for key, value in attrs:
        value = (value or "").strip().lower()
        if key == "hidden" or (key == "aria-hidden" and value == "true"):
            return True
        if key == "style" and _HIDDEN_STYLE.search(value):
            return True
        if tag == "img" and key in {"width", "height"} and re.fullmatch(r"0+(?:px|%)?", value):
            return True
    return False


class _Article(HTMLParser):
    def __init__(self, *, check_visibility=False):
        super().__init__()
        self.images = []
        self.text = []
        self.check_visibility = check_visibility
        self.stack = []
        self.last_image_at = -1

    @property
    def hidden(self):
        return bool(self.stack and self.stack[-1][1])

    def handle_starttag(self, tag, attrs):
        hidden = self.hidden or tag in {"script", "style"} or (self.check_visibility and _hidden_element(tag, attrs))
        if tag == "img":
            values = dict(attrs)
            self.last_image_at = -1 if hidden else len(self.text)
            self.images.append(values.get("data-src") or values.get("src") or "")
        elif tag not in _VOID_TAGS:
            self.stack.append((tag, hidden))

    def handle_endtag(self, tag):
        if tag not in _VOID_TAGS:
            for index in range(len(self.stack) - 1, -1, -1):
                if self.stack[index][0] == tag:
                    del self.stack[index:]
                    break

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def html_parts(body: str) -> tuple[str, list[str]]:
    parsed = _Article()
    parsed.feed(body)
    parsed.close()
    return "\n".join(parsed.text), parsed.images


def wechat_qr_tail(content: str) -> str:
    """Check visible placement, since WeChat can drop comments and change CDN paths."""
    from .gates import WECHAT_ECOSYSTEM_CTA

    parsed = _Article(check_visibility=True)
    parsed.feed(content)
    parsed.close()
    split = parsed.last_image_at
    before = re.sub(r"\s+", "", "".join(parsed.text[:split]))
    after = "".join(parsed.text[split:]).strip()
    message = re.sub(r"\s+", "", WECHAT_ECOSYSTEM_CTA["wechat"])
    if split < 0 or after or not before.endswith(message) or before.count(message) != 1:
        raise ValueError("missing or misplaced WeChat follow card")
    url = parsed.images[-1]
    cdn_key("wechat", url)
    return url


def article_files(root: Path, platform: str, title: str, body: str, assets: dict) -> tuple[Path, list[Path], str]:
    refs = MARKDOWN_IMAGE.findall(body)
    if (len(refs) < 3 or len(set(refs)) != len(refs)
            or re.search(r"<img\b", body, re.IGNORECASE)
            or any(not re.fullmatch(rf"\./{platform}/[\w-]+\.png", ref) for ref in refs)):
        raise PolicyViolationError("article must reference unique reviewed illustrations")
    cover = checked_file(root, f"{platform}/cover.png")
    images = [checked_file(root, ref) for ref in refs]
    reviews = assets.get("illustrations", [])
    actual = [digest(p.read_bytes()) for p in [cover, *images]]
    if (len(set(actual)) != len(actual) or actual[0] != assets["cover"]["sha256"]
            or actual[1:] != [review.get("sha256") for review in reviews]
            or not all(review.get("passed") is True for review in [assets["cover"], *reviews])
            or assets["title_sha256"] != digest(title.encode()) or assets["body_sha256"] != digest(body.encode())):
        raise PolicyViolationError("article or media changed after review")
    rich = ""
    if platform == "wechat":
        raw = checked_file(root, "wechat.html").read_bytes()
        rich = raw.decode()
        if digest(raw) != assets["html_sha256"] or html_parts(rich)[1] != refs:
            raise PolicyViolationError("wechat layout does not match the reviewed article")
    return cover, images, rich


def cdn_key(platform: str, url: str) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme not in ({"https", "http"} if platform == "wechat" else {"https"})
            or parsed.username is not None or parsed.port is not None or parsed.path in {"", "/"}
            or not (platform == "zhihu" and host == "pic-private.zhihu.com"
                    or any(host == domain or host.endswith("." + domain) for domain in _CDN[platform]))):
        raise ValueError("unexpected draft image origin")
    # The same upload may be served by a different shard with fresh signed query parameters.
    if platform == "zhihu":
        return re.sub(r"_(?:r|b|hd|720w|1440w)(?=\.)|~resize:.*", "", parsed.path)
    if platform == "wechat":
        return parsed.path.rstrip("/").removesuffix("/0")
    return host.split(".", 1)[-1] + parsed.path


def replace_images(platform: str, body: str, paths: list[Path], urls: list[str]) -> str:
    if len(paths) < 3 or len(urls) != len(paths) or len({cdn_key(platform, u) for u in urls}) != len(paths):
        raise ValueError("incomplete or duplicate uploads")
    mapping = {f"./{platform}/{path.name}": url for path, url in zip(paths, urls, strict=True)}
    if platform == "wechat":
        rewritten = _HTML_SRC.sub(lambda m: m[1] + m[2] + html.escape(mapping[m[3]], quote=True) + m[2], body)
        result = html_parts(rewritten)[1]
    else:
        rewritten = MARKDOWN_IMAGE.sub(lambda m: m[0].replace("(" + m[1] + ")", "(" + mapping[m[1]] + ")"), body)
        result = MARKDOWN_IMAGE.findall(rewritten)
    if result != urls:
        raise ValueError("image order mismatch")
    return rewritten


def _verify_image(platform: str, url: str, local: Path, *, downloaded=None, fine_detail=False) -> str:
    from PIL import Image, ImageChops, ImageStat

    cdn_key(platform, url)
    limit = 16 * 1024 * 1024
    raw = downloaded[cdn_key(platform, url)] if downloaded is not None else http_fetch(re.sub(r"^http:", "https:", url), timeout=15, max_bytes=limit,
                     headers={"Referer": {"juejin": "https://juejin.cn/", "zhihu": "https://zhuanlan.zhihu.com/",
                                          "wechat": "https://mp.weixin.qq.com/"}[platform]})
    with Image.open(io.BytesIO(raw)) as remote, Image.open(local) as original:
        if (len(raw) >= limit or remote.width * remote.height > 32_000_000
                or min(remote.size) < 128 or abs(original.width / original.height - remote.width / remote.height) > 0.04):
            raise ValueError("invalid draft image geometry")
        # Accommodate CDN re-encoding, while rejecting placeholder images or swapped assets.
        # Inspect the full portrait artwork at higher resolution for the extra follow card.
        # A low-resolution global mean alone can miss a swapped code within a white panel.
        size = (384, 576) if fine_detail else (48, 48)
        before, after = (image.convert("RGB").resize(size) for image in (original, remote))
        delta = ImageChops.difference(before, after)
        diff = ImageStat.Stat(delta)
        if fine_detail:
            patches = delta.convert("L").resize((12, 18), Image.Resampling.BOX)
            if max(diff.rms) > 18 or patches.getextrema()[1] > 30:
                raise ValueError("follow card pixels differ")
        if max(diff.mean) > 18:
            raise ValueError("remote image differs from the reviewed original")
        return digest(after.tobytes())


def verify_wechat_qr(content: str, uploaded: str, source: Path) -> dict:
    actual = wechat_qr_tail(content)
    fingerprint = _verify_image("wechat", actual, source, fine_detail=True)
    if cdn_key("wechat", uploaded) != cdn_key("wechat", actual):
        if fingerprint != _verify_image("wechat", uploaded, source, fine_detail=True):
            raise ValueError("rewritten follow card differs")
    return {"cross_promo_qr_embedded": True, "cross_promo_qr_at_end": True,
            "cross_promo_qr_pixels_sha256": fingerprint}


def verify_remote(platform: str, *, visible: str, actual: list[str], expected: list[str],
                  images: list[Path], cover: Path, cover_url: str, downloaded=None) -> dict:
    from .gates import body_chars

    chars = body_chars(visible)
    if len(images) < 3 or len(actual) != len(images) or len(expected) != len(images) or chars < 1800:
        raise ValueError("incomplete draft readback")
    refs = [cdn_key(platform, u) for u in actual]
    uploaded = [cdn_key(platform, u) for u in expected]
    if len(set(refs)) != len(images) or len(set(uploaded)) != len(images):
        raise ValueError("duplicate image references")
    if refs != uploaded and platform != "wechat":
        raise ValueError("invalid image references in saved draft")
    hashes = [_verify_image(platform, u, p, downloaded=downloaded)
              for u, p in zip([cover_url, *actual], [cover, *images], strict=True)]
    # WeChat may rewrite all permanent paths on draft/add. Verify both sets
    # in order against the approved pixels and compare the decoded results.
    if refs != uploaded:
        originals = [_verify_image(platform, u, p) for u, p in zip(expected, images, strict=True)]
        if hashes[1:] != originals:
            raise ValueError("rewritten image pixels differ")
    if len(set(hashes)) != len(hashes):
        raise ValueError("duplicate remote draft media")
    return {"verified": True, "body_chars": chars, "remote_images": len(actual), "cover_verified": True}
