"""Framing follows the words, the evidence and the week. It never follows the account."""
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from content_platform.studio import cinema_render, director, framing, recipes, scene_media
from content_platform.studio.accounts import VIDEO
from content_platform.studio.config import load_studio_config
from tests.studio.test_scene_evidence import film, texture

ROOT = Path(__file__).resolve().parents[2]
TALL, WIDE = (1080, 1920), (1920, 1080)
LIVE = dict(evidence_kind="live_observation", asset_kind="real_video", source_sha256="a" * 64, size=[1080, 1920], optional=True)
SCREEN = dict(evidence_kind="screen_recording", asset_kind="screen_capture", source_sha256="b" * 64, size=[1080, 1010],
              union_box=[100, 100, 700, 600])
WATCH = ("猫咪竖着耳朵慢慢靠近纸袋，尾巴轻轻摆动。", "observation")
TEACH = ("先打开设置，再点击通知，对比前后两种提醒。", "steps")
WHY = ("这其实说明它紧绷的原因，并不是讨厌你，因为环境变了。", "metric")
TABLE = ("幼猫每天喂4次，每次20克，水换2次。", "metric")


def scene(number, said, items=2):
    return dict(scene=number, narration=said[0], headline="标题", board=dict(kind=said[1], items=["甲方内容", "乙方内容", "丙方内容", "丁方内容"][:items]))


def plan(*lines, item=LIVE, recipe=None, size=TALL):
    scenes = [scene(i, line) for i, line in enumerate(lines, 1)]
    return list(framing.plan(scenes, {s["scene"]: item for s in scenes}, recipe or {}, size).values())


class Choice(unittest.TestCase):
    def test_different_scripts_give_different_framings(self):
        for said, expected in ((WATCH, "full_bleed"), (TEACH, "split_focus"), (WHY, "framed_editorial")):
            with self.subTest(said=said):
                self.assertEqual(framing.choose(scene(2, said), LIVE, {}, TALL), expected)

    def test_one_film_mixes_framings_and_keeps_a_pure_list_on_its_native_board(self):
        self.assertEqual(plan(WATCH, TEACH, WHY, TABLE, WATCH),
                         ["full_bleed", "split_focus", "framed_editorial", None, "full_bleed"])

    def test_no_more_than_two_scenes_in_a_row_look_the_same(self):
        for said in (WATCH, TEACH, WHY):
            shown = plan(*[said] * 5)
            self.assertGreaterEqual(len(set(shown)), 2)
            self.assertFalse([1 for a, b, c in zip(shown, shown[1:], shown[2:]) if a == b == c])

    def test_the_account_is_not_an_input(self):
        self.assertNotIn("platform", inspect.signature(framing.choose).parameters)
        self.assertNotIn("platform", inspect.signature(framing.plan).parameters)
        source = Path(framing.__file__).read_text(encoding="utf-8")
        self.assertFalse([name for name in VIDEO if name in source])
        # The same story on two accounts of the same shape is framed the same way, and each account gets every framing.
        for platform in VIDEO:
            size = WIDE if VIDEO[platform].landscape else TALL
            item = dict(LIVE, size=list(size))
            seen = {name for said in (WATCH, TEACH, WHY) for name in plan(said, said, item=item, size=size)}
            self.assertEqual(seen, set(framing.FRAMINGS), platform)

    def test_the_director_recipe_tips_a_line_that_fits_several_framings(self):
        plain = scene(2, ("它今天的样子和昨天差不多。", "observation"))
        chosen = {framing.choose(plain, LIVE, dict(spatial_layout=layout, narrative_arc=arc), TALL) for layout, arc in (
            ("evidence_hero", "scene_story"), ("split_compare", "contrast_fix"), ("editorial_sheet", "deep_breakdown"))}
        self.assertGreaterEqual(len(chosen), 2)

    def test_evidence_and_shape_limit_the_choice(self):
        self.assertNotIn("full_bleed", plan(WATCH, WATCH, WATCH, item=SCREEN))
        self.assertNotIn("full_bleed", plan(WATCH, WATCH, item=dict(LIVE, size=[1920, 1080])))
        self.assertEqual(framing.choose(scene(2, TEACH, items=4), LIVE, {}, TALL), "framed_editorial")
        self.assertEqual(plan(WATCH, TEACH, item=dict(LIVE, framings=["framed_editorial"])), ["framed_editorial"] * 2)

    def test_only_footage_we_searched_for_is_ever_left_out(self):
        supplied = {k: v for k, v in LIVE.items() if k != "optional"}
        self.assertNotIn(None, plan(TABLE, TABLE, item=supplied))
        self.assertEqual([bool(x) for x in plan(TABLE, TABLE)], [True, False])      # The opening always keeps its picture.

    def test_the_opening_avoids_this_weeks_framing_and_skin(self):
        recipe = dict(visual_skin="warm_journal", recent_openings=[])
        seen = []
        for _ in range(3):
            seen.append(plan(WATCH, recipe=recipe)[0])
            recipe["recent_openings"].append(f"{seen[-1]}:warm_journal")
        self.assertEqual(sorted(seen), sorted(framing.FRAMINGS))
        self.assertTrue(plan(WATCH, recipe=recipe)[0])     # Every pair used: still a valid choice.


class Contract(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_history_feeds_the_opening_into_the_next_recipe(self):
        cfg = load_studio_config(workspace_dir=self.root, env={})
        now = datetime.now(timezone.utc)
        openings = (dict(source_sha256="a" * 64, framing="split_focus"), dict(source_sha256="a" * 64), dict(evidence_kind="worked_example"))
        for i, first in enumerate(openings):
            folder = self.root / "deliveries/douyin_pet" / f"f{i}"
            folder.mkdir(parents=True)
            (folder / "receipt.json").write_text(json.dumps(dict(
                created_at=(now - timedelta(days=3 - i)).isoformat(), visual_recipe=dict(visual_skin="warm_journal"))))
            (folder / "cinema_evidence.json").write_text(json.dumps(dict(scene_media=[first])))
        recipe = recipes.resolve_recipe(cfg, "douyin_pet", "猫咪靠近纸袋")
        self.assertEqual(recipe["recent_openings"], ["split_focus:warm_journal", "framed_editorial:warm_journal"])
        from content_platform.studio.playbooks import get_playbook
        cinema_render.validate_recipe(recipe, get_playbook("douyin_pet"))

    def test_framing_is_sealed_and_older_evidence_still_reads(self):
        rights = dict(author="demo", asset_id="1", source_url="https://example.com/1", license="own", retrieved_at="2026-12-30T10:00:00+08:00")
        row = dict(LIVE, schema_version=2, rights=rights, continuity=dict(frames=60, hard_cuts=0, monotonic=True))
        good = scene_media.valid_row
        self.assertTrue(good(row, "real_video", demo=True))
        for name in framing.FRAMINGS:
            self.assertTrue(good(dict(row, framing=name), "real_video", demo=True))
        self.assertFalse(good(dict(row, framing="poster"), "real_video", demo=True))
        screen = dict(row, evidence_kind="screen_recording", asset_kind="screen_capture", start_s=0, action_at=1, result_at=2)
        self.assertTrue(good(dict(screen, framing="split_focus"), "screen_capture", demo=True))
        self.assertFalse(good(dict(screen, framing="full_bleed"), "screen_capture", demo=True))
        self.assertEqual(scene_media.aperture(1080, 1920), (91, 408, 898, 838))
        self.assertEqual(scene_media.aperture(1920, 1080), (480, 176, 960, 540))

    def test_attach_writes_the_framing_and_returns_a_listed_scene_to_its_table(self):
        scenes = [dict(scene(i, line), i2v=False) for i, line in enumerate((WATCH, TEACH, TABLE), 1)]
        for s in scenes:
            s["board"]["route"] = "remotion_demo"
        media = {n: dict(LIVE, path="/x.mp4", framings=list(framing.FRAMINGS)) for n in (1, 2, 3)}
        with patch.object(director, "_digest", return_value="d"), patch.object(director, "validate"):
            scene_media.attach(dict(scenes=scenes), "douyin_pet", media, {})
        self.assertEqual([s["board"]["media"].get("framing") for s in scenes], ["full_bleed", "split_focus", None])
        self.assertEqual([scene_media.kind(s) for s in scenes], ["live_observation", "live_observation", "worked_example"])
        self.assertEqual(scene_media.tables(scenes), [scenes[2]])
        self.assertNotIn("media_file", scenes[2])
        self.assertFalse({"path", "framings", "optional"} & set(scenes[0]["board"]["media"]))

    def test_each_framing_fills_its_window_without_bars(self):
        from content_platform.studio.cinema_review import digest
        wide = texture(3, (700, 1100))
        film(self.root / "a.mp4", [wide[:, i * 4:i * 4 + 720].copy() for i in range(60)])
        plate = self.root / "plate.png"
        for size in (TALL, WIDE):
            Image.new("RGB", size, "#FF00FF").save(plate)
            for name in framing.FRAMINGS:
                item = dict(LIVE, framing=name, start_s=0, duration_s=2.5, source_sha256=digest(self.root / "a.mp4"))
                s = dict(scene=1, duration_s=.5, media_file=str(self.root / "a.mp4"), board=dict(media=item))
                with self.subTest(size=size, framing=name):
                    scene_media.prepare(self.root, [s], dict(width=size[0], height=size[1]), dict(pacing="fast"), [plate])
                    ok, frame = cv2.VideoCapture(s["media_edit"]).read()
                    self.assertTrue(ok)
                    b, g, r = (frame[:, :, i].astype(int) for i in range(3))
                    empty = (b > 200) & (r > 200) & (g < 60)
                    x, y, w, h = scene_media.aperture(*size, name)
                    self.assertLess(empty[y + 4:y + h - 4, x + 4:x + w - 4].mean(), .01)
                    outside = np.ones(empty.shape, bool)
                    outside[max(0, y - 4):y + h + 4, max(0, x - 4):x + w + 4] = False
                    if outside.any():
                        self.assertGreater(empty[outside].mean(), .99)


def _browser():
    return shutil.which("chromium") or shutil.which("google-chrome") or os.getenv("STUDIO_CHROMIUM")


def _modules():
    for base in (os.getenv("STUDIO_REMOTION_DIR"), ROOT / "remotion_studio"):
        if base and (Path(base) / "node_modules/.bin/remotion").is_file():
            return Path(base) / "node_modules"
    return None


class Source(unittest.TestCase):
    JSX = (ROOT / "remotion_studio/index.jsx").read_text(encoding="utf-8")

    def test_no_scene_number_is_drawn_on_the_cross_fading_plate(self):
        plate = self.JSX[self.JSX.index("function Plate("):self.JSX.index("function Copy(")]
        self.assertNotIn("number(", plate)
        # Each native layout already numbers the scene in its own header.
        for name in ("PanelHeader", "ChatThread", "EvidenceHero", "SplitCompare", "VerticalTimeline"):
            body = self.JSX[self.JSX.index(f"function {name}("):]
            body = body[:body.index("\nfunction ", 10)]
            self.assertRegex(body, r"number\(|<ChapterBar", name)

    def test_white_text_keeps_its_contrast_over_pure_white_footage(self):
        *rgb, alpha = map(float, re.search(r'BACKING="rgba\((\d+),(\d+),(\d+),([\d.]+)\)"', self.JSX).groups())
        mixed = [(c * alpha + 255 * (1 - alpha)) / 255 for c in rgb]
        light = sum(k * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4) for k, v in zip((.2126, .7152, .0722), mixed))
        self.assertGreaterEqual(1.05 / (light + .05), 4.5)

    @unittest.skipUnless(shutil.which("node"), "requires Node")
    def test_a_caption_never_shows_before_its_voice(self):
        code = self.JSX[self.JSX.index("function resolveActiveCue("):self.JSX.index("function Subtitle(")]
        code += """
const cues=[{text:"a",start:.7,end:2},{text:"b",start:2.05,end:3},{text:"c",start:4,end:5}], scene={start_s:0,end_s:9}, seen=[];
for(let f=0;f<108;f++){const c=resolveActiveCue(cues,f/12,scene,12); seen.push(c?c.text:"");}
console.log(JSON.stringify(seen));"""
        seen = json.loads(subprocess.run(["node", "-e", code], capture_output=True, check=True, timeout=30).stdout)
        starts = dict(a=.7, b=2.05, c=4)
        for f, text in enumerate(seen):
            if text:
                self.assertGreaterEqual(f / 12, starts[text])
        self.assertEqual(seen[:9], [""] * 9)
        self.assertEqual(seen[24], "a")          # A gap under one frame does not flicker.
        self.assertEqual(seen[37:48], [""] * 11)  # A real pause shows nothing.


@unittest.skipUnless(_modules() and _browser(), "requires Remotion and Chromium")
class Rendered(unittest.TestCase):
    """Real browser frames of every framing, in both orientations and all skins."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        package = self.root / "remotion"
        package.mkdir()
        (package / "node_modules").symlink_to(_modules().resolve())
        shutil.copyfile(ROOT / "remotion_studio/index.jsx", package / "index.jsx")
        shutil.copyfile(ROOT / "remotion_studio/package.json", package / "package.json")
        self.enterContext(patch.dict(os.environ, STUDIO_REMOTION_DIR=str(package)))

    def frames(self, platform, skin, size, *, seconds=1.0, names=(*framing.FRAMINGS, None)):
        rows = []
        for i, name in enumerate(names):
            start = i * seconds
            board = dict(route="remotion_demo", kind="steps", headline="先让它自己走近", anchor="别急着伸手",
                         items=["水碗放在窝旁边", "等它自己闻一闻"], speech="x")
            row = dict(scene=i + 1, start_s=start, end_s=start + seconds, duration_s=seconds, narration="x", headline="标题", board=board,
                       item_times=[start, start + seconds / 2], beats=[dict(text="水碗放在窝旁边", at=start, end=start + seconds)])
            if name:
                board["media"] = dict(LIVE, framing=name)
                row["picture_window"] = scene_media.aperture(*size, name)
            else:
                board.update(media=dict(evidence_kind="worked_example"), example=dict(kind="grid", focus=0, empty_rows=[], rows=[
                    ["近处 尿垫", "1张"], ["远处 尿垫", "2张"]], matrix=dict(columns=["来源", "核验项", "值"], rows=[
                        dict(field="近处", values=["尿垫", "1张"]), dict(field="远处", values=["尿垫", "2张"])])))
            rows.append(row)
        end = len(rows) * seconds
        cue = dict(text="水碗放在窝旁边，", start=.7, end=end, tokens=[dict(leading="", word="水碗放在窝旁边", tail="，", start=.7)])
        recipe = dict(pacing="gentle", visual_skin=skin, caption_theme=recipes.VISUAL_SKINS[skin]["caption_theme"], highlight="phrase",
                      spatial_layout="evidence_hero", tone_style="warm_companion", template_id=recipes.TEMPLATES[platform])
        band = cinema_render.caption_band(*size)
        data = dict(width=size[0], height=size[1], english=False, frames=round(end * 12), brand="观察室", accent="#F6C698", account=platform,
                    recipe=recipe, scenes=rows, cues=[cue], fade_s=.75, visual_skin=skin, caption_theme=recipe["caption_theme"], caption_band=band)
        scratch = Path(tempfile.mkdtemp(dir=self.root))
        pattern, reason = cinema_render._overlay(scratch, data)
        self.assertEqual(reason, "")
        return [np.asarray(Image.open(p).convert("RGBA")) for p in sorted(pattern.parent.glob("*.png"))]

    def test_graphics_stay_in_their_zone_and_clear_of_captions(self):
        keep = os.getenv("STUDIO_TEST_FRAMES")
        for platform, size in (("douyin_pet", TALL), ("bilibili", WIDE)):
            for skin in recipes.VISUAL_SKINS:
                with self.subTest(skin=skin, size=size):
                    shots = self.frames(platform, skin, size)
                    if keep:
                        for i in (8, 20, 24, 32, 44):
                            Image.fromarray(shots[i]).save(Path(keep) / f"{platform}-{skin}-{i:02d}.png")
                    h, band = size[1], cinema_render.caption_band(*size)
                    top = cinema_render.caption_origin(h, size[0], band)
                    self.assertFalse(shots[7][h:, :, 3].any(), "caption before the voice")
                    self.assertTrue(shots[9][h:, :, 3].any())
                    words = np.nonzero(shots[9][h:, :, 3].any(axis=1))[0]
                    solid = shots[8][:h, :, 3] > 180      # Full screen: two labels, and the rest stays open.
                    self.assertLess(solid.mean(), .16)
                    self.assertFalse(solid[top + words[0]:].any())
                    split = shots[20][:h, :, 3] > 180
                    self.assertFalse(split[top + words[0]:].any())
                    _, _, pw, ph = scene_media.aperture(*size, "split_focus")
                    self.assertLess(split[:ph - 40, :pw].mean(), .12)
                    x, y, w, hh = scene_media.aperture(*size, "framed_editorial")
                    self.assertFalse((shots[32][y + 14:y + hh - 14, x + 14:x + w - 14, 3] > 20).any())     # Rounded corners may reach in.
                    # Right after a picture, the board's background no longer shows the old one.
                    self.assertGreater((shots[36][:h, :, 3] > 250).mean(), .95)


if __name__ == "__main__":
    unittest.main()
