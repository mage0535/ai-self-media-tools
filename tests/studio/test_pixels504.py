"""Synthetic, credential-free artwork for the production pixel gates."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from content_platform.studio import art_pixels, articles_visuals, gates
from content_platform.studio.config import load_studio_config
from content_platform.studio.media import inject_png_text_metadata


def _encoded(image, **extra):
    buf = BytesIO()
    image.save(buf, "PNG")
    return inject_png_text_metadata(buf.getvalue(), {"AI-Assisted": "true", "Standard": "GB-45438-2025", **extra})


def _png(number, width=960, height=540):
    y, x = np.mgrid[:144, :192]
    levels = 128 + 49 * np.sin((x + number) * .14) + 50 * np.sin(y * .19 + x * .07)
    image = Image.fromarray(levels.astype("uint8")).resize((width, height)).convert("RGB")
    return _encoded(image)


def _flow_png(steps=3):
    size = {3: (1284, 292), 4: (868, 464), 5: (868, 636)}[steps]
    image = Image.new("RGB", size, "#FAF7F0")
    draw = ImageDraw.Draw(image)
    colors = ("#FFF7ED", "#ECFDF5", "#EFF6FF", "#FEF3C7", "#F5F3FF")
    previous = None
    for i in range(steps):
        r, c = divmod(i, 3 if steps == 3 else 2)
        x, y = 56 + (1 - c if r % 2 else c) * 416, 112 + r * 172
        if previous:
            draw.line([previous, (x + 170, y + 54)], "#334155", 3)
        draw.rectangle((x, y, x + 340, y + 108), fill=colors[i], outline="teal", width=3)
        draw.text((x + 20, y + 54), "CHECK SAMPLE", fill="black", font=ImageFont.load_default(size=20))
        previous = x + 170, y + 54
    return _encoded(image.resize((size[0] * 2, size[1] * 2)), Generator="studio-excalidraw-v4")


class ArtworkTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = load_studio_config(workspace_dir=self.root, env={})

    def test_flat_text_gradient_and_transparent_art_never_pass(self):
        source = Image.open(BytesIO(_png(3))).convert("RGBA")
        source.putalpha(0)
        gradient = Image.linear_gradient("L").resize((960, 540)).convert("RGB")
        text = Image.new("RGB", gradient.size, "navy")
        draw = ImageDraw.Draw(text)
        draw.text((15, 200), "READ THE NOTES", fill="white", font=ImageFont.load_default(size=90))
        labels = gradient.copy()
        for y in range(0, 500, 40):
            ImageDraw.Draw(labels).text((10, y), "SAMPLE TEXT " * 8, fill="white", font=ImageFont.load_default(size=30))
        for image in (source, gradient, text, labels):
            with self.subTest(mode=image.mode), self.assertRaises(ValueError):
                art_pixels.photo(image)

    def test_text_and_review_labels_cannot_substitute_for_visible_art(self):
        for role, size in (("panel", (1600, 900)), ("cover", (900, 383)), ("cover", (1080, 1440))):
            page = Image.open(BytesIO(_png(3, *size)))
            w, h = size
            page.paste("navy", (int(w * .69), 0, w, h) if w > h else (0, h // 2, w, h))
            with self.subTest(size=size), self.assertRaises(ValueError):
                art_pixels.photo(page, role)

    def test_cache_and_final_gate_both_reject_low_entropy(self):
        path = self.root / "section-01.art.png"
        path.write_bytes(_encoded(Image.new("RGB", (960, 540), "teal")))
        with self.assertRaises(ValueError):
            articles_visuals._pixels(path)
        with self.assertRaises(ValueError):
            gates._pixels(self.cfg, path)

    def test_diagram_metadata_alone_does_not_create_an_exception(self):
        for nodes in (3, 4, 5):
            path = self.root / "diagram.png"
            path.write_bytes(_flow_png(nodes))
            gates._pixels(self.cfg, path, role="diagram")
            with Image.open(path) as image:
                image.load()
                image.paste("white", (792, 280, 944, 384))
                path.write_bytes(_encoded(image, Generator="studio-excalidraw-v4"))
            with self.assertRaisesRegex(ValueError, "missing_diagram_arrow"):
                gates._pixels(self.cfg, path, role="diagram")
