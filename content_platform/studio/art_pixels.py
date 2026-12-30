"""Pixel checks for the visible artwork, independent of labels and review scores."""
from __future__ import annotations

from PIL import Image

from .. import cover_quality


def _opaque(image):
    if getattr(image, "is_animated", False) or (
            ("A" in image.getbands() or "transparency" in image.info)
            and image.convert("RGBA").getchannel("A").getextrema()[0] != 255):
        raise ValueError("art_not_opaque")


def photo(image, role="photo"):
    """Measure the exposed photo, not the text, grid or contrast overlay."""
    import numpy as np

    _opaque(image)
    w, h = image.size
    if role == "panel":
        # The left 1085px of the 1600px canvas can be covered by text panels.
        image = image.crop((w * 7 // 10, 0, w, h))
    elif role == "cover":
        image = image.crop((0, h * 55 // 100, w, h) if h > w else (w * 7 // 10, 0, w, h))
    if min(image.size) < 64:
        raise ValueError("art_too_small")
    sample = image.copy()
    sample.thumbnail((1200, 1200))
    m = cover_quality._pixel_metrics(sample)
    if m["gray_std"] < cover_quality.MIN_GRAY_STD or m["entropy"] < cover_quality.MIN_ENTROPY:
        raise ValueError("flat_artwork")
    # A smooth gradient has high total entropy. Look for local detail in both
    # directions in multiple tiles. Exclude flat fills and isolated hard edges.
    # Text edges on a gradient can dominate a thumbnail. Require tonal variation
    # in both axes away from sharp glyph outlines at delivery scale as well.
    luma = sample.convert("L")
    flat = np.asarray(luma, dtype=np.int16)
    dx, dy = np.abs(np.diff(flat, axis=1)), np.abs(np.diff(flat, axis=0))
    dx, dy = np.maximum(dx[1:], dx[:-1]), np.maximum(dy[:, 1:], dy[:, :-1])
    continuous = np.maximum(dx, dy) <= 30
    detail = (dx[1:-1, 1:-1] > 0) & (dy[1:-1, 1:-1] > 0)
    for i in range(3):
        for j in range(3):
            detail &= continuous[i:i + detail.shape[0], j:j + detail.shape[1]]
    if detail.mean() < .04:
        raise ValueError("missing_tonal_detail")
    scale = 16 / max(image.size)
    cols, rows = (max(2, round(side * scale)) for side in image.size)
    gray = np.asarray(luma.resize((12 * cols, 12 * rows), Image.Resampling.BOX), dtype=np.int16)
    tiles = gray.reshape(rows, 12, cols, 12).transpose(0, 2, 1, 3)
    textured = tiles.std(axis=(2, 3)) >= 5
    for axis in (2, 3):
        delta = np.abs(np.diff(tiles, axis=axis))
        textured &= ((delta >= 2) & (delta <= 48)).mean(axis=(2, 3)) >= .12
    if textured.sum() < max(4, textured.size // 16):
        raise ValueError("missing_image_detail")


def diagram(image):
    """Only actual node-and-arrow output of the Studio renderer gets the diagram exception."""
    import numpy as np

    _opaque(image)
    image.load()
    # diagrams.render_excalidraw_diagram renders 3–5 nodes at device scale 2.
    size = {(2568, 584): 3, (1736, 928): 4, (1736, 1272): 5}
    if image.size not in size or image.info.get("Generator") != "studio-excalidraw-v4":
        raise ValueError("invalid_diagram_geometry")
    count = size[image.size]
    image = image.convert("RGB").resize((image.width // 2, image.height // 2))
    fills = [(255, 247, 237), (236, 253, 245), (239, 246, 255), (254, 243, 199), (245, 243, 255)]
    last = None
    for index in range(count):
        r, c = divmod(index, 3 if count == 3 else 2)
        x, y = 56 + (1 - c if r % 2 else c) * 416, 112 + r * 172
        node = np.asarray(image.crop((x + 10, y + 10, x + 330, y + 98)))
        if ((node == fills[index]).all(axis=2).mean() < .5
                or (node[40:70].max(axis=2) < 110).sum() < 25):
            raise ValueError("missing_diagram_node")
        if last:
            px, py = last
            left = min(px, x) + 340
            box = ((left, y + 42, left + 76, y + 66) if py == y
                   else (x + 158, py + 108, x + 182, y))
            line = np.asarray(image.crop(box).convert("L")) < 155
            if line.any(axis=0 if py == y else 1).mean() < .7:
                raise ValueError("missing_diagram_arrow")
        last = x, y


def _visible(card, patch):
    """Allow vertical layout changes and resampling, but require the reviewed image."""
    import numpy as np

    import cv2
    canvas = np.asarray(card.convert("L").resize((270, 360)))
    patch = np.asarray(patch.convert("L").resize((patch.width // 4, patch.height // 4)))
    scores = cv2.matchTemplate(canvas, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    region = canvas[y:y + patch.shape[0], x:x + patch.shape[1]]
    if patch.std() < 5 or score < .80 or np.abs(region.astype(np.int16) - patch).mean() > 16:
        raise ValueError("missing_card_art")


def card_art(card, cover, kind, flow):
    """The image strip is required on every interior page, including the diagram page."""
    _opaque(card)
    from .cards import ribbon_layout

    height, percent = ribbon_layout(kind)
    width = card.width - 128
    scaled = cover.resize((width, round(width * cover.height / cover.width)))
    top = round((scaled.height - height) * percent / 100)
    strip = scaled.crop((24, top + 12, width - 24, top + height - 12))
    photo(strip)
    _visible(card, strip)
    if kind == "diagram":
        ratio = min(904 / flow.width, 420 / flow.height)
        _visible(card, flow.resize((round(flow.width * ratio), round(flow.height * ratio))))
