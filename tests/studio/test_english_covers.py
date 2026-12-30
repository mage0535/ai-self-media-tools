"""Exercise both English layouts with real font measurements and offline images."""

from io import BytesIO
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from PIL import Image, ImageDraw

from content_platform.studio import poster


class EnglishCoverTests(TestCase):
    def test_unsafe_fit_fails_closed(self):
        page = Mock()
        page.evaluate.return_value = False
        with self.assertRaisesRegex(ValueError, "english_cover_layout_overflow"):
            poster._fit_short_text(page)

    def test_long_rows_and_edge_details_survive_rendering(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("requires Playwright")
        with TemporaryDirectory() as root, sync_playwright() as pw:
            binary = os.environ.get("STUDIO_TEST_BROWSER") or shutil.which("chromium") or pw.chromium.executable_path
            if not Path(binary).is_file():
                self.skipTest("requires Chromium")
            browser = pw.chromium.launch(headless=True, executable_path=binary)
            try:
                page = browser.new_page(offline=True, viewport={"width": 1080, "height": 1920})
                photo = Path(root) / "photo.png"
                # Stress all three independent widths, including a percentage-sized empty cell.
                rows = [["W" * 16, "M" * 16], ["Missing warranty", "Blank"], ["Version", "A & B"]]
                example = dict(rows=rows, empty_rows=[1], focus=2)
                for size in [(1080, 1920), (1920, 1080), (1024, 1024)]:
                    image = Image.new("RGB", size, "#426477")
                    draw = ImageDraw.Draw(image)
                    # Two isolated details at opposite ends of a tall or wide subject.
                    draw.rectangle((48, 48, 96, 96), fill="#ff0000")
                    draw.rectangle((size[0]-96, size[1]-96, size[0]-48, size[1]-48), fill="#00ff00")
                    image.save(photo)
                    for platform in ("tiktok", "youtube_shorts"):
                        for case in (example, None):
                            with self.subTest(platform=platform, size=size, worked=bool(case)):
                                page.set_content(poster._html(platform, photo, "Warranty Claim",
                                                              "Compare monthly warranties", 0, example=case))
                                page.evaluate("document.fonts.ready")
                                poster._fit_short_text(page)
                                self.assertEqual(page.locator("h1").inner_text(), "Warranty Claim")
                                self.assertEqual(page.locator("p").inner_text(), "Compare monthly warranties")
                                self.assertTrue(page.locator("main > *, section div").evaluate_all(
                                    "els => els.every(el => el.scrollWidth <= el.clientWidth)"))
                                if case:
                                    self.assertEqual(page.locator("section div.stacked").count(), 1)
                                    self.assertEqual(page.locator("section i").count(), 1)
                                    self.assertNotIn("Blank", page.locator("section").inner_text())
                                    self.assertEqual(page.locator(".key span").inner_text(), "A & B")
                                    card = page.locator("section").bounding_box()
                                    self.assertLess(card["y"] + card["height"], page.locator("aside").bounding_box()["y"])
                                art = Image.open(BytesIO(page.locator("aside").screenshot())).convert("RGB")
                                colors = art.getcolors(maxcolors=art.width * art.height)
                                for color in [(255, 0, 0), (0, 255, 0)]:
                                    self.assertTrue(any(rgb == color and n > 30 for n, rgb in colors))
            finally:
                browser.close()
