"""Private registration and readback of an owned Channels card. No network I/O."""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from PIL import Image

from . import draft_media as media


@dataclass(frozen=True)
class Card:
    raw: bytes = field(repr=False)
    account: str = field(repr=False)
    version: str
    box: tuple[int, ...]
    confirmed: bool

    @property
    def binding(self):
        identity = [media.digest(self.raw), self.account, self.version, self.box, self.confirmed]
        return media.digest(json.dumps(identity).encode())

    def valid_proof(self, proof):
        # Reuse only proof for this exact registration. Do not promote
        # previously unconfirmed targets when a new confirmation arrives.
        if (proof.get("card_registration") != self.binding
                or proof.get("trusted_source_verified") is not True
                or proof.get("image_integrity_verified") is not True
                or proof.get("qr_destination_verified") is not (not self.box or self.confirmed)):
            return False
        if not self.box:
            return proof.get("qr_verification_method") == "decoded"
        checks = proof.get("solar_checks")
        return (proof.get("qr_verification_method") == ("manual" if self.confirmed else "unconfirmed")
                and isinstance(checks, list) and len(checks) in (1, 2)
                and all(isinstance(row, dict) and row.get("dots_verified") is True
                        and row.get("sharpness_verified") is True
                        and all(type(row.get(k)) is int and 0 <= row[k] <= 10 for k in ("phash", "dhash"))
                        for row in checks))


def _confirmed(config):
    raw = config.shipinhao_qr_confirmation
    if not raw:
        return False
    try:
        record = json.loads(raw)
        when = datetime.fromisoformat(record["confirmed_at"])
        if (when.tzinfo is not None and when <= datetime.now(timezone.utc)
                and record["account"] == record["observed_account"] == config.shipinhao_qr_account
                and record["version"] == config.shipinhao_qr_version
                and record["sha256"] == config.shipinhao_qr_sha256):
            return True
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    raise ValueError("invalid follow card confirmation")


def registered_card(config):
    path = config.shipinhao_qr_file
    if (not path or path.resolve() != path or not path.is_file() or path.stat().st_size > 8_000_000
            or path.suffix.lower() not in {".jpg", ".jpeg", ".png"}):
        raise ValueError("invalid follow card source")
    raw = path.read_bytes()
    if (media.digest(raw) != config.shipinhao_qr_sha256
            or not re.fullmatch(r"[\w.-]{1,96}", config.shipinhao_qr_account)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", config.shipinhao_qr_version)):
        raise ValueError("unregistered follow card")
    box = ()
    with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG")) as image:
        if (min(image.size) < 128 or image.width * image.height > 16_000_000 or getattr(image, "n_frames", 1) != 1
                or image.getexif().get(274, 1) != 1 or "transparency" in image.info or "A" in image.getbands()):
            raise ValueError("invalid follow card geometry")
        image.load()
        if config.shipinhao_qr_kind == "standard":
            media._qr_target(image)
        elif config.shipinhao_qr_kind == "solar":
            box = tuple(int(v) for v in config.shipinhao_qr_box.split(","))
            x, y, right, bottom = box
            side = right - x
            if (min(x, y) < 0 or right > image.width or bottom > image.height
                    or side != bottom - y or side < max(160, min(image.size) * .4)):
                raise ValueError("invalid follow card region")
            _check_dots(image.crop(box))
        else:
            raise ValueError("invalid follow card kind")
    return Card(raw, config.shipinhao_qr_account, config.shipinhao_qr_version, box, _confirmed(config))


def _check_dots(reference, observed=None):
    """Inspect full-resolution local marks, not just the silhouette of the card."""
    import cv2
    import numpy as np

    def features(image):
        gray = np.asarray(image.convert("L"), dtype=np.float32)
        smooth = cv2.GaussianBlur(gray, (3, 3), .7)
        edges = cv2.magnitude(cv2.Sobel(smooth, -1, 1, 0), cv2.Sobel(smooth, -1, 0, 1))
        # Local contrast in the high-frequency dot field. Exclude blank margins.
        return smooth, cv2.blur(edges, (32, 32))

    before, edge = features(reference)
    low, high = np.percentile(before, (5, 95))
    active = edge > 40
    if high - low < 55 or active.mean() < .12:
        raise ValueError("insufficient follow card detail")
    if observed is None:
        return
    after, other = features(observed)
    midpoint = (low + high) / 2
    # Ignore anti-aliased boundaries but reject a small group of inverted
    # dot interiors, even if the global image statistics barely change.
    swapped = ((before > midpoint) != (after > midpoint)) & (np.abs(before - midpoint) > .22 * (high - low))
    if cv2.boxFilter(swapped.astype(np.float32), -1, (8, 8), normalize=False).max() >= 7:
        raise ValueError("follow card dots differ")
    if ((other[active] < .68 * edge[active]).any() or (other[active] > 1.45 * edge[active]).any()
            or other[active].mean() < .88 * edge[active].mean()):
        raise ValueError("follow card sharpness differs")


def solar_integrity(card, original, remote):
    if min(remote.width / original.width, remote.height / original.height) < .6:
        raise ValueError("undersized follow card")
    # Compare at the actual display copy resolution, including the upload resize.
    before = original.resize(remote.size, Image.Resampling.LANCZOS)
    detail = media._triage(media._hashes(before), media._hashes(remote))
    if detail["group"] == "anomaly":
        raise ValueError("follow card hash anomaly")
    media._local_structure(before, remote, detail["group"] == "inspect")
    box = tuple(round(v * remote.size[i % 2] / original.size[i % 2]) for i, v in enumerate(card.box))
    _check_dots(before.crop(box), remote.crop(box))
    # The instruction is HTML. OCR here is auxiliary, never a condition for success.
    try:
        text, _ = media._ocr_values(remote)
        name_seen = card.account.casefold() in "".join(text.split()).casefold()
    except Exception:
        name_seen = None
    return dict(detail, dots_verified=True, sharpness_verified=True, ocr_name_seen=name_seen)
