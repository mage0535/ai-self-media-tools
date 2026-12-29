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


def _wechat_image_source(attrs):
    # Only a single, unambiguous CDN image can be attested by a static readback.
    if any(k in {"srcset", "data-srcset"} and (v or "").strip() for k, v in attrs):
        raise ValueError("responsive draft image")
    sources = {}
    for key, value in attrs:
        if key not in {"src", "data-src"}:
            continue
        if key in sources:
            raise ValueError("duplicate draft image source")
        url = (value or "").strip()
        sources[key] = "https:" + url if url.startswith("//") else url
    if len({cdn_key("wechat", url) for url in sources.values() if url}) != 1:
        raise ValueError("draft image source mismatch")
    return urlsplit(sources.get("src") or sources["data-src"]).geturl()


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
        if self.check_visibility and tag in {"picture", "source"}:
            raise ValueError("responsive draft image")
        if tag == "img":
            if self.check_visibility:
                if hidden:
                    raise ValueError("hidden draft image")
                source = _wechat_image_source(attrs)
            else:
                values = dict(attrs)
                source = values.get("data-src") or values.get("src") or ""
            self.last_image_at = -1 if hidden else len(self.text)
            self.images.append(source)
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


def html_parts(body: str, *, check_visibility=False) -> tuple[str, list[str]]:
    parsed = _Article(check_visibility=check_visibility)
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


def _hashes(image):
    """Two fixed 64-bit grayscale fingerprints. Neither can authorize a write."""
    import math
    from PIL import Image
    gray = image.convert("L")
    pixels = gray.resize((32, 32), Image.Resampling.LANCZOS).tobytes()
    axis = [[math.cos(math.pi * freq * (x + .5) / 32) for x in range(32)] for freq in range(8)]
    rows = [[sum(pixel * weight for pixel, weight in zip(pixels[i:i+32], basis))
             for basis in axis] for i in range(0, 1024, 32)]
    coeff = [sum(row[k] * x for row, x in zip(rows, basis)) for basis in axis for k in range(8)]
    ordered = sorted(coeff)
    threshold = (ordered[31] + ordered[32]) / 2
    small = gray.resize((9, 8), Image.Resampling.LANCZOS)
    return (sum((value > threshold) << i for i, value in enumerate(coeff)),
            sum((small.getpixel((x+1, y)) > small.getpixel((x, y))) << (8*y+x)
                for y in range(8) for x in range(8)))


def _triage(before, after):
    phash, dhash = [(a ^ b).bit_count() for a, b in zip(before, after, strict=True)]
    maximum = max(phash, dhash)
    return dict(phash=phash, dhash=dhash,
                group="candidate" if maximum <= 4 else "inspect" if maximum <= 10 else "anomaly")


def _local_structure(before, after, inspect):
    """Check aligned local luminance changes and edges, even for color-shifted collisions."""
    from PIL import Image, ImageChops, ImageFilter
    target = tuple(min(x, y) for x, y in zip(before.size, after.size))
    a, b = [i.resize(target, Image.Resampling.LANCZOS) for i in (before, after)]
    cells = tuple(max(1, d // 16) for d in target)
    diff = ImageChops.difference(a, b)
    if max(band.resize(cells, Image.Resampling.BOX).getextrema()[1] for band in diff.split()) > (18 if inspect else 26):
        raise ValueError("local structure differs")
    edges = [im.convert("L").filter(ImageFilter.GaussianBlur(1)).filter(ImageFilter.FIND_EDGES) for im in (a, b)]
    if ImageChops.difference(*edges).resize(cells, Image.Resampling.BOX).getextrema()[1] > (12 if inspect else 20):
        raise ValueError("local edges differ")


def _ocr_values(image):
    """Read numbers with their sign, separators, units and amount markers. Never log OCR text."""
    import unicodedata

    from ..cover_quality import _run_ocr
    # No glyphs are possible on a truly constant panel.
    if all(lo == hi for lo, hi in image.getextrema()):
        return "", []
    result = _run_ocr(image, expected_text="中文 English")
    if not result.get("available"):
        raise ValueError("draft OCR unavailable")
    lines = {}
    for word in result["words"]:
        lines.setdefault((word["block"], word["line"]), []).append(word["text"])
    text = "\n".join("".join(parts) for parts in lines.values())
    text = unicodedata.normalize("NFKC", text)
    values = re.findall(r"(?:[$¥€£]|CNY|USD)?[+-]?\d+(?:[,.]\d+)*(?:%|元|万|亿|美元|GB|MB|kg|ms)?", text)
    return text, values


def _check_copy(before, after, copy):
    import unicodedata

    from ..cover_quality import read_poster_title

    def normalize(text):
        return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text))

    headline, box = copy.get("headline"), copy.get("title_box")
    if headline and box and not read_poster_title(after, headline, box):
        raise ValueError("draft cover title differs")
    if copy.get("cover_column") and box and headline:
        # Only this fixed wide-cover layout has a registered text column.
        # Compare all recognized copy in the column, including the subheading.
        left, values = _ocr_values(before.crop(copy["cover_column"]))
        right, observed = _ocr_values(after.crop(copy["cover_column"]))
        if normalize(headline) not in normalize(right) or normalize(left) != normalize(right):
            raise ValueError("draft cover title differs")
    else:
        left, values = _ocr_values(before)
        right, observed = _ocr_values(after)
    if values != observed:
        raise ValueError("draft numeric copy differs")
    expected = copy.get("section") or (headline if headline and not box else "")
    if expected and normalize(expected) not in normalize(right):
        raise ValueError("draft title differs")
    if copy.get("diagram") and (not normalize(left) or normalize(left) != normalize(right)):
        raise ValueError("draft diagram copy differs")
    expected_text = "\n".join([headline or "", expected, *(row[1] for row in copy.get("excerpts", []))])
    for number in re.findall(r"\d+(?:[,.]\d+)*", unicodedata.normalize("NFKC", expected_text)):
        if number not in re.findall(r"\d+(?:[,.]\d+)*", right):
            raise ValueError("draft expected number absent")
    return len(values)


def _qr_target(image):
    """Compare independent decodes in memory. A QR-shaped region is not a decoded destination."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        raise ValueError("follow card decoder unavailable") from None
    try:
        image = image.convert("L")
        image.thumbnail((2048, 2048))
        detector = cv2.QRCodeDetector()
        ok, values, _, _ = detector.detectAndDecodeMulti(np.asarray(image))
        if ok and len(values) == 1 and values[0].strip():
            return values[0]
        if not ok:
            value, _, _ = detector.detectAndDecode(np.asarray(image))
            if value.strip():
                return value
    except (cv2.error, TypeError, UnicodeError, AttributeError):
        raise ValueError("follow card destination unreadable") from None
    raise ValueError("follow card destination unreadable")


def official_target(config):
    """Verify both the original and exact rendered variant against an independent registration."""
    from PIL import Image
    from .cinema_render import official_qr

    path = config.wechat_mp_qr_file
    if not path or not config.wechat_mp_target_sha256:
        raise ValueError("missing official target")
    scaled = official_qr(path)
    with Image.open(path, formats=("JPEG", "PNG")) as image:
        target = _qr_target(image)
    if digest(target.encode()) != config.wechat_mp_target_sha256 or _qr_target(scaled) != target:
        raise ValueError("official destination differs")
    return target


def _align_wechat(original, remote, copy):
    """Allow a single measured central cover crop, never an arbitrary best fit."""
    ratio = remote.width / remote.height
    w, h = original.size
    if abs(w / h - ratio) * remote.height <= 2:
        return original, copy
    if copy.get("title_box") and (w, h) == (900, 383) and abs(remote.width - remote.height*16/9) <= 2:
        width = round(h * 16 / 9)
        left = (w-width)//2
        x1, y1, x2, y2 = copy["title_box"]
        if left <= x1 < x2 <= left + width:
            return original.crop((left, 0, left+width, h)), dict(copy, title_box=[x1-left, y1, x2-left, y2])
    raise ValueError("invalid draft image geometry")


def _wechat_reference(original, remote, copy, fmt):
    """Reproduce a known CDN transform, never search over crops or edit a saved asset."""
    from PIL import Image, ImageChops

    if (fmt == "JPEG" and original.size == (900, 383) and remote.size == (900, 382)
            and copy.get("headline") and copy.get("title_box")):
        x, y, right, bottom = copy["title_box"]
        column = round(original.width * .61)
        if not (0 < x < right <= column and 0 < y < bottom < remote.height):
            raise ValueError("invalid draft image geometry")
        # Strip only the final scanline. Model the chroma subsampling on the
        # reviewed original before the same whole-image and local checks.
        source = original.crop((0, 0, *remote.size))
        buf = io.BytesIO()
        source.save(buf, format="JPEG", quality=80, subsampling=2)
        with Image.open(io.BytesIO(buf.getvalue())) as encoded:
            predicted = encoded.convert("RGB")
        if _triage(_hashes(source), _hashes(remote))["group"] != "candidate":
            raise ValueError("draft hash anomaly")
        _local_structure(source.convert("L").convert("RGB"), remote.convert("L").convert("RGB"), False)
        return predicted, dict(copy, cover_column=(x, y, column, remote.height))
    original, copy = _align_wechat(original, remote, copy)
    if (fmt == "PNG" and remote.width == 1080 and original.width > remote.width
            and (copy.get("section") or copy.get("diagram")) and not copy.get("title_box")
            and abs(original.height * remote.width / original.width - remote.height) <= .5):
        import cv2
        import numpy as np
        reference = Image.fromarray(cv2.resize(np.asarray(original), remote.size, interpolation=cv2.INTER_AREA))
        # At most one quantization level at every channel of every pixel.
        # Keep the original strict path for any other rewrite.
        if max(hi for _, hi in ImageChops.difference(reference, remote).getextrema()) <= 1:
            _local_structure(original, remote, False)
            return reference, copy
    return original, copy


def _verify_image(platform: str, url: str, local: Path, *, downloaded=None, fine_detail=False,
                  audit=None, copy=None, card=None) -> str:
    from PIL import Image, ImageChops, ImageOps, ImageStat

    cdn_key(platform, url)
    limit = 16 * 1024 * 1024
    raw = downloaded[cdn_key(platform, url)] if downloaded is not None else http_fetch(re.sub(r"^http:", "https:", url), timeout=15, max_bytes=limit,
                     headers={"Referer": {"juejin": "https://juejin.cn/", "zhihu": "https://zhuanlan.zhihu.com/",
                                          "wechat": "https://mp.weixin.qq.com/"}[platform]})
    with Image.open(io.BytesIO(raw)) as remote, Image.open(io.BytesIO(card.raw) if card else local) as original:
        if (len(raw) >= limit or remote.width * remote.height > 32_000_000 or min(remote.size) < 128
                or getattr(remote, "n_frames", 1) != 1):
            raise ValueError("invalid draft image geometry")
        remote.load()
        original.load()
        if platform == "wechat":
            fmt = remote.format
            remote = ImageOps.exif_transpose(remote)
            if ("A" in remote.getbands() or "transparency" in remote.info) and remote.convert("RGBA").getchannel("A").getextrema()[0] < 255:
                raise ValueError("transparent draft image")
            if fine_detail:
                original, copy = _align_wechat(original.convert("RGB"), remote, copy or {})
            else:
                original, copy = _wechat_reference(original.convert("RGB"), remote.convert("RGB"), copy or {}, fmt)
        elif abs(original.width / original.height - remote.width / remote.height) > 0.04:
            raise ValueError("invalid draft image geometry")
        size = (384, 576) if fine_detail else (48, 48)
        before, after = (image.convert("RGB").resize(size) for image in (original, remote))
        delta = ImageChops.difference(before, after)
        diff = ImageStat.Stat(delta)
        if fine_detail:
            patches = delta.convert("L").resize((12, 18), Image.Resampling.BOX)
            if max(diff.rms) > 18 or patches.getextrema()[1] > 30:
                raise ValueError("follow card pixels differ")
            if card and card.box:
                from .follow_card import solar_integrity
                audit.append(solar_integrity(card, original, remote.convert("RGB")))
            elif _qr_target(original) != _qr_target(remote):
                raise ValueError("follow card destination differs")
        if max(diff.mean) > 18:
            raise ValueError("remote image differs from the reviewed original")
        if platform == "wechat" and not fine_detail:
            remote = remote.convert("RGB")
            stage = _triage(_hashes(original), _hashes(remote))
            if stage["group"] == "anomaly":
                raise ValueError("draft hash anomaly")
            _local_structure(original, remote, stage["group"] == "inspect")
            numbers = _check_copy(original, remote.resize(original.size, Image.Resampling.LANCZOS), copy)
            if audit is not None:
                audit.append(dict(stage, structure_verified=True, ocr_verified=True, numbers=numbers,
                                  source=digest(local.read_bytes()), remote=digest(raw), size=list(remote.size)))
        return digest(after.tobytes())


def verify_wechat_qr(content: str, uploaded: str, source: Path, *, config=None) -> dict:
    from .follow_card import registered_card

    if not config or config.shipinhao_qr_file != source:
        raise ValueError("missing follow card registration")
    card = registered_card(config)
    actual = wechat_qr_tail(content)
    checks = []
    fingerprint = _verify_image("wechat", actual, source, fine_detail=True, card=card, audit=checks)
    if cdn_key("wechat", uploaded) != cdn_key("wechat", actual):
        initial = _verify_image("wechat", uploaded, source, fine_detail=True, card=card, audit=checks)
        # CDN variants of the solar card are independently checked against the registered dots.
        if not card.box and fingerprint != initial:
            raise ValueError("rewritten follow card differs")
    method = "decoded" if not card.box else ("manual" if card.confirmed else "unconfirmed")
    return {"cross_promo_qr_embedded": True, "cross_promo_qr_at_end": True,
            "trusted_source_verified": True, "image_integrity_verified": True,
            "qr_destination_verified": method != "unconfirmed", "qr_verification_method": method,
            "card_registration": card.binding, "solar_checks": checks,
            "cross_promo_qr_pixels_sha256": fingerprint}


def verify_remote(platform: str, *, visible: str, actual: list[str], expected: list[str],
                  images: list[Path], cover: Path, cover_url: str, downloaded=None, copy=None) -> dict:
    from .gates import body_chars

    chars = body_chars(visible)
    if len(images) < 3 or len(actual) != len(images) or len(expected) != len(images) or chars < 1800:
        raise ValueError("incomplete draft readback")
    refs = [cdn_key(platform, u) for u in actual]
    uploaded = [cdn_key(platform, u) for u in expected]
    if len(set(refs)) != len(images) or len(set(uploaded)) != len(images) or cdn_key(platform, cover_url) in refs:
        raise ValueError("duplicate image references")
    if refs != uploaded and platform != "wechat":
        raise ValueError("invalid image references in saved draft")
    if any(key in uploaded and key != uploaded[i] for i, key in enumerate(refs)):
        raise ValueError("image order mismatch")
    audit = []
    labels = copy or [{} for _ in range(1 + len(images))]
    hashes = [_verify_image(platform, u, p, downloaded=downloaded, audit=audit, copy=label)
              for u, p, label in zip([cover_url, *actual], [cover, *images], labels, strict=True)]
    if refs != uploaded:
        # Both CDN variants must independently match the same reviewed slot, including its OCR.
        originals = [_verify_image(platform, u, p, audit=audit, copy=label)
                     for u, p, label in zip(expected, images, labels[1:], strict=True)]
        if len(set(originals)) != len(images):
            raise ValueError("duplicate remote draft media")
    if len(set(hashes)) != len(hashes):
        raise ValueError("duplicate remote draft media")
    proof = {"verified": True, "body_chars": chars, "remote_images": len(actual), "cover_verified": True}
    if platform == "wechat":
        proof["image_checks"] = audit
    return proof
