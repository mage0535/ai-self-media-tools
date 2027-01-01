"""Real screens, uncut footage, pictures with rights, whole-block cards and the outside editor's pack."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from content_platform import image_provider
from content_platform.studio import (cards, cinema_render, gates, jianying, poster, scene_media, video, visual_sync,
                                     xhs_pages)
from content_platform.studio.config import PolicyViolationError, load_studio_config

STAMP = "2026-12-30T10:00:00+08:00"
OWN = dict(author="demo", asset_id="a1", license="own", retrieved_at=STAMP)
TOPIC = "核对清单"


def texture(seed, size=(360, 480)):
    rng = np.random.default_rng(seed)
    small = rng.integers(30, 225, (12, 9, 3), dtype=np.uint8)
    big = cv2.resize(small, size, interpolation=cv2.INTER_CUBIC).astype(np.int16)
    return np.clip(big + rng.integers(-9, 10, big.shape), 0, 255).astype(np.uint8)


def film(path, frames, fps=24):
    h, w = frames[0].shape[:2]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps),
                    "-i", "-", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
                   input=b"".join(f.tobytes() for f in frames), check=True)


def moving(seed, count=60):
    wide = texture(seed, (480, 600))
    return [wide[i:i + 480, i:i + 360].copy() for i in range(count)]


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})

    def manifest(self, platform, **data):
        from content_platform.studio.runtime import slugify
        folder = self.root / "scene_media" / platform / slugify(TOPIC)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "media.json").write_text(json.dumps({"schema_version": 2, **data}))
        return folder


class ContinuityTests(Base):
    def test_one_take_passes_and_a_cut_a_gap_or_a_repeat_does_not(self):
        path = self.root / "a.mp4"
        film(path, moving(1))
        self.assertEqual(scene_media.continuity(path)["hard_cuts"], 0)
        film(path, moving(1)[:30] + moving(2)[:30])
        with self.assertRaisesRegex(ValueError, "live_footage_hard_cut"):
            scene_media.continuity(path)
        gap = self.root / "gap.mp4"
        film(path, moving(1))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vf", "setpts='PTS+gte(N,30)*1/TB'", "-fps_mode",
                        "vfr", "-c:v", "libx264", str(gap)], check=True)
        with self.assertRaisesRegex(ValueError, "live_footage_not_continuous"):
            scene_media.continuity(gap)
        real = subprocess.run
        def backwards(args, **kw):
            done = real(args, **kw)
            rows = done.stdout.split()
            done.stdout = b"\n".join([*rows[:9], rows[3], *rows[10:]])
            return done
        with patch.object(scene_media.subprocess, "run", backwards), \
                self.assertRaisesRegex(ValueError, "live_footage_not_continuous"):
            scene_media.continuity(path)


class ManifestTests(Base):
    def test_kinds_rights_and_ai_marks_are_checked_before_writing_starts(self):
        row = dict(evidence_kind="live_observation", asset_kind="real_video", file="a.mp4", shows="猫走过纸袋", rights=OWN)
        film(self.manifest("douyin_pet", scenes={"1": row}) / "a.mp4", moving(1))
        found = scene_media.load(self.cfg, "douyin_pet", TOPIC)
        self.assertEqual(found[1]["continuity"]["frames"], 60)
        self.assertEqual(found[1]["rights"]["author"], "demo")
        for change, error in ((dict(rights={}), "scene_media_rights"),
                              (dict(rights=dict(OWN, license="Pexels")), "scene_media_rights"),
                              (dict(rights=dict(OWN, retrieved_at="2999-01-01T00:00:00+00:00")), "scene_media_rights"),
                              (dict(rights=dict(OWN, tags="cat, ai generated")), "ai_tagged_as_real"),
                              (dict(asset_kind="wan_clip"), "scene_media_invalid"),
                              (dict(evidence_kind="anything"), "scene_media_invalid"),
                              (dict(file="../a.mp4"), "scene_media_invalid"),
                              (dict(file="b.mp4"), "scene_media_missing")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                self.manifest("douyin_pet", scenes={"1": {**row, **change}})
                scene_media.load(self.cfg, "douyin_pet", TOPIC)

    def test_recording_needs_an_action_and_a_later_result_both_in_frame(self):
        row = dict(evidence_kind="screen_recording", asset_kind="screen_capture", file="s.mp4", shows="点击后出现清单",
                   rights=dict(license="own", retrieved_at=STAMP), action_box=[10, 20, 80, 40],
                   result_box=[10, 260, 200, 60], action_at=.5, result_at=1.5)
        film(self.manifest("douyin_ai", scenes={"2": row}) / "s.mp4", moving(3))
        self.assertEqual(scene_media.load(self.cfg, "douyin_ai", TOPIC)[2]["union_box"], [10, 20, 200, 300])
        for change, error in ((dict(result_at=.5), "screen_action_result_required"),
                              (dict(result_box=None), "screen_box_invalid"),
                              (dict(result_box=[10, 460, 200, 60]), "screen_box_invalid")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                self.manifest("douyin_ai", scenes={"2": {**row, **change}})
                scene_media.load(self.cfg, "douyin_ai", TOPIC)

    def test_media_is_cut_into_the_frame_and_a_motionless_recording_stops_early(self):
        from content_platform.studio.cinema_review import digest
        plate = self.root / "plate.png"
        Image.fromarray(texture(8, (540, 960))).save(plate)
        spec = dict(width=540, height=960)
        for name, frames, still in (("moves.mp4", moving(3, 110), False), ("rests.mp4", [moving(3, 1)[0]] * 110, True)):
            source = self.root / name
            film(source, frames)
            media = dict(self.media(), source_sha256=digest(source))
            scene = dict(scene=1, duration_s=4.5, media_file=str(source), board=dict(media=media))
            with self.subTest(name=name), patch.object(scene_media, "aperture", return_value=(46, 204, 448, 418)), \
                    patch.object(cinema_render, "motion_seconds", return_value=4.5):
                if still:
                    with self.assertRaisesRegex(ValueError, "scene_media_too_still"):
                        scene_media.prepare(self.root, [scene], spec, {}, [plate])
                    self.assertNotIn("media_edit", scene)
                else:
                    scene_media.prepare(self.root, [scene], spec, {}, [plate])
                    self.assertEqual(scene["source"], "screen_capture")
                    self.assertEqual(scene_media._stream(scene["media_edit"])[:2], (540, 960))
                    # The header clock (mvhd, version 0) must count whole frames, or the editing draft refuses the cut.
                    head = Path(scene["media_edit"]).read_bytes().split(b"mvhd", 1)[1]
                    self.assertEqual(int.from_bytes(head[12:16]) % cinema_render.FPS, 0)
                    source.write_bytes(b"swapped")
                    with self.assertRaisesRegex(ValueError, "scene_media_changed"):
                        scene_media.prepare(self.root, [scene], spec, {}, [plate])

    def media(self):
        return dict(schema_version=2, evidence_kind="screen_recording", asset_kind="screen_capture", start_s=0,
                    duration_s=4.58, size=[360, 480], union_box=[0, 0, 360, 330], action_at=.5, result_at=1.5)

    def test_crop_never_loses_the_action_or_the_result(self):
        for box in ([10, 20, 200, 340], [0, 0, 1000, 120], [700, 900, 300, 90]):
            x, y, w, h = scene_media.crop_for(box, (1080, 1010), 898 / 838)
            self.assertTrue(x <= box[0] and y <= box[1] and x + w >= box[0] + box[2] - 2 and y + h >= box[1] + box[3] - 2)
            self.assertTrue(x + w <= 1080 and y + h <= 1010)
        with self.assertRaisesRegex(ValueError, "screen_box_too_wide"):
            scene_media.crop_for([0, 0, 1900, 1000], (1920, 1080), .5)

    def test_partial_pet_footage_stops_before_any_model_call(self):
        row = dict(evidence_kind="live_observation", asset_kind="real_video", file="a.mp4", shows="猫走过纸袋", rights=OWN)
        pet = "幼犬到家第一周：5项用品清单"
        with patch(f"{__name__}.TOPIC", pet):
            film(self.manifest("douyin_pet", scenes={"1": row}) / "a.mp4", moving(1))
        with patch.object(video, "plan") as plan:
            pack = video.build_video_pack(self.cfg, platform="douyin_pet", topic=pet, compute="cpu")
        self.assertEqual(pack["error"], "blocked_missing_continuous_footage")
        plan.assert_not_called()

    def test_a_pilot_pet_film_without_footage_waits_instead_of_using_the_gpu(self):
        with patch.object(video, "plan") as plan, \
                patch("content_platform.studio.budget.enabled", return_value=True):
            pack = video.build_video_pack(self.cfg, platform="douyin_pet", topic="幼犬到家第一周：5项用品清单", compute="gpu")
        self.assertEqual(pack["error"], "blocked_missing_continuous_footage")
        plan.assert_not_called()

    def test_two_takes_fill_five_scenes_without_showing_a_second_twice(self):
        row = dict(evidence_kind="live_observation", asset_kind="real_video", shows="猫走过纸袋", rights=OWN)
        rows = {str(i + 1): dict(row, file=name, start_s=start) for i, (name, start) in
                enumerate((("a.mp4", 0), ("a.mp4", 1), ("a.mp4", 2), ("b.mp4", 0), ("b.mp4", 1)))}
        folder = self.manifest("douyin_pet", scenes=rows)
        film(folder / "a.mp4", moving(1, 110))
        film(folder / "b.mp4", moving(2, 110))
        with patch.object(scene_media, "continuity", wraps=scene_media.continuity) as check:
            found = scene_media.load(self.cfg, "douyin_pet", TOPIC)
        self.assertEqual((len(found), check.call_count), (5, 2))
        plate = self.root / "plate.png"
        Image.fromarray(texture(8, (540, 960))).save(plate)
        for length, repeated in ((1, False), (1.5, True)):
            scenes = [dict(scene=n, duration_s=length, media_file=m["path"], board=dict(media=m)) for n, m in found.items()]
            with self.subTest(length=length), patch.object(scene_media, "aperture", return_value=(46, 204, 448, 418)), \
                    patch.object(cinema_render, "motion_seconds", return_value=length):
                if repeated:
                    with self.assertRaisesRegex(ValueError, "scene_media_repeated"):
                        scene_media.prepare(self.root, scenes, dict(width=540, height=960), {}, [plate] * 5)
                else:
                    scene_media.prepare(self.root, scenes, dict(width=540, height=960), {}, [plate] * 5)

    def test_loopback_capture_refuses_a_general_hot_list(self):
        with patch.dict("sys.modules", {"playwright": unittest.mock.Mock(), "playwright.sync_api": unittest.mock.Mock()}), \
                patch("content_platform.studio.runtime.assert_public_http_url", side_effect=lambda url, **_: url), \
                self.assertRaisesRegex(ValueError, "broad_trending_blocked"):
            scene_media.capture_screen("https://top.baidu.com/board", [], self.root / "a.mp4", action="#a", result="#b")


class ContractTests(unittest.TestCase):
    TABLE = dict(schema_version=2, evidence_kind="worked_example", asset_kind="native_table")
    LIVE = dict(schema_version=2, evidence_kind="live_observation", asset_kind="real_video", source_sha256="a" * 64,
                rights=OWN, continuity=dict(frames=60, hard_cuts=0, monotonic=True))

    def test_each_kind_needs_its_own_proof(self):
        good = scene_media.valid_row
        self.assertTrue(good(self.TABLE, "remotion_demo", demo=True))
        self.assertTrue(good(self.LIVE, "real_video", demo=True))
        self.assertFalse(good(self.TABLE, "real_video", demo=True))
        self.assertFalse(good(self.LIVE, "remotion_demo", demo=True))
        self.assertFalse(good(dict(self.LIVE, continuity=dict(frames=60, hard_cuts=1, monotonic=True)), "real_video", demo=True))
        self.assertFalse(good(dict(self.TABLE, schema_version=1), "remotion_demo", demo=True))
        with self.assertRaises(ValueError):
            good(dict(self.LIVE, rights={}), "real_video", demo=True)

    def test_deleting_one_field_does_not_reopen_the_old_rules(self):
        full = dict(schema_version=2, scene_media=[self.TABLE], visual_sync=dict(rows=[dict(board=dict(media=self.TABLE))]))
        self.assertFalse(scene_media.has_contract(dict(visual_sync=dict(rows=[dict(board={})]))))
        for key in ("schema_version", "scene_media", "visual_sync"):
            self.assertTrue(scene_media.has_contract({k: v for k, v in full.items() if k != key}), key)

    def test_only_table_scenes_need_a_worked_example(self):
        scenes = [dict(board=dict(media=self.TABLE)), dict(board=dict(media=self.LIVE)), dict(board={})]
        self.assertEqual(scene_media.tables(scenes), [scenes[0], scenes[2]])

    def test_reviewer_sees_the_kind_but_not_the_file_details(self):
        board = dict(route="remotion_demo", headline="看猫", anchor="猫走", media=dict(self.LIVE, shows="猫走过纸袋"))
        scene = dict(scene=1, narration="猫走过去", headline="看猫", board=board)
        with patch.object(visual_sync, "_review_test", return_value=""):
            text = visual_sync.review_context([scene], 0)
        self.assertIn("live_observation", text)
        self.assertIn("猫走过纸袋", text)
        for hidden in ("a" * 64, "rights", "asset_id"):
            self.assertNotIn(hidden, text)


class StockTests(Base):
    HIT = dict(webformatURL="https://cdn.example.com/a.jpg", largeImageURL="https://cdn.example.com/a.jpg", id=7,
               imageWidth=1280, imageHeight=1920, pageURL="https://pixabay.com/photos/cat-7/", user="demo", tags="cat, sofa")

    def test_ai_marked_uploads_are_never_real_photographs(self):
        for tags in ("cat, ai generated, sofa", "midjourney", ["cat", "AI"], "aigc", "人工智能生成"):
            self.assertTrue(image_provider.ai_tagged(dict(tags=tags)), tags)
        self.assertTrue(image_provider.ai_tagged(dict(isAiGenerated=True)))
        for tags in ("cat, sofa", "paint, air, rain, chair", "", None):
            self.assertFalse(image_provider.ai_tagged(dict(tags=tags)), tags)

    def test_stock_still_keeps_its_source_and_loses_the_ai_label(self):
        row = dict(provider="pexels", source_url="https://www.pexels.com/photo/7/", photographer="demo", photo_id="7",
                   license="Pexels", downloaded_at=STAMP)
        def stock(_prompt, output, **_):
            Image.fromarray(texture(5, (1080, 1920))).save(output)
            return {**row, "path": str(output)}
        out = self.root / "art.png"
        with patch.object(image_provider, "_stock_image", stock):
            found = poster.background(self.cfg, "douyin_pet", TOPIC, "cat on a sofa", out)
        self.assertEqual(found["asset_kind"], "real_photo")
        self.assertEqual(found["rights"], dict(author="demo", asset_id="7", source_url=row["source_url"],
                                               license="Pexels", retrieved_at=STAMP))
        self.assertNotIn(b"AI-assisted", out.read_bytes())

    def test_photo_label_names_the_photographer_and_no_ai(self):
        tag = poster._picture_tag("real_photo", "Demo Person")
        self.assertNotIn("AI", json.dumps(tag))
        self.assertEqual(tag["AssetKind"], "real_photo")
        self.assertIn("GB 45438", json.dumps(poster._picture_tag("generated_image")))
        path = self.root / "a.png"
        with Image.fromarray(texture(1)) as image:
            image.save(path)
        self.assertFalse(gates.AIComplianceGate.picture_labelled(path))
        path.write_bytes(cards.inject_png_text_metadata(path.read_bytes(), tag))
        self.assertTrue(gates.AIComplianceGate.picture_labelled(path))
        self.assertFalse(gates.AIComplianceGate.verify_media_metadata_preserved(path)["ok"])


ANSWER = "先让它把每句话都标上页码，再翻到那一页看原文。标不出页码的句子先放一边，不要直接抄进笔记。"


def spec(pairs=()):
    filled = {key: "核对" for key in xhs_pages.slots(pairs)}
    filled.update({k: ANSWER for k in filled if k.endswith(("answer", "note"))})
    return xhs_pages.assemble(filled, pairs)


class CardPageTests(Base):
    def test_content_decides_between_five_and_seven_cards(self):
        self.assertEqual(xhs_pages.split((400,) * 7, 1156), [2, 2, 2, 1])
        self.assertEqual(xhs_pages.split((1000,) * 6, 1156), [1] * 6)
        for heights, error in (((1000,) * 7, "xhs_page_count"), ((300,) * 3, "xhs_page_count"),
                               ((1200, 300, 300, 300), "xhs_block_too_tall")):
            with self.subTest(heights=heights), self.assertRaisesRegex(ValueError, error):
                xhs_pages.split(heights, 1156)

    def test_no_block_is_split_and_no_flowchart_or_cover_strip_is_added(self):
        data = spec()
        with patch("content_platform.studio.media.run_in_browser", return_value=[[500] * 7, 1156]):
            paged = xhs_pages.paginate(data)
        self.assertTrue(xhs_pages.valid(data))
        self.assertTrue(xhs_pages.valid(paged))
        self.assertEqual([b for c in paged["cards"][1:] for b in c["blocks"]], data["blocks"])
        page = xhs_pages.page_html(paged["cards"][1]["blocks"], 2, 5)
        self.assertNotIn("<img", page)
        self.assertIn("document.fonts.ready", __import__("inspect").getsource(xhs_pages._open))
        self.assertFalse(xhs_pages.valid({**paged, "blocks": data["blocks"]}))
        self.assertFalse(xhs_pages.valid({**paged, "cards": paged["cards"][:4]}))
        self.assertFalse(xhs_pages.valid({**paged, "skeleton": "diptych"}))

    def pairs(self):
        rows = []
        folder = self.manifest("xiaohongshu")
        for i in range(4):
            photos = []
            for side in range(2):
                name = f"{i}{side}.png"
                Image.fromarray(texture(10 + 2 * i + side, (600, 800))).save(folder / name)
                photos.append(dict(file=name, label="前后"[side], rights=OWN))
            rows.append(dict(shows="同一张桌面", photos=photos))
        self.manifest("xiaohongshu", pairs=rows)
        return rows

    def test_photo_pairs_need_rights_and_appear_on_their_page(self):
        rows = self.pairs()
        found = xhs_pages.load_pairs(self.cfg, TOPIC)
        self.assertEqual(len(found), 4)
        data = spec(found)
        with patch("content_platform.studio.media.run_in_browser", return_value=[[1000] * 5, 1156]):
            data = xhs_pages.paginate(data)
        self.assertEqual(len(data["cards"]), 6)
        folder = self.root / "b/xiaohongshu"
        folder.mkdir(parents=True)
        pages, art = [folder / "01.png"], []
        Image.fromarray(texture(99, (1080, 1440))).save(pages[0])
        import hashlib
        for card in data["cards"][1:]:
            page = Image.fromarray(texture(50 + card["index"], (270, 360))).resize((1080, 1440))
            page = Image.blend(page, Image.new("RGB", page.size, "white"), .3)
            for block in card["blocks"]:
                if block["type"] == "pair":
                    source = folder / block["photo"]
                    xhs_pages.compose_pair(found[len(art)], source)
                    page.paste(Image.open(source), (64, 300))
                    art.append(dict(file=source.name, kind="photo_pair", asset_kind="real_photo", passed=True,
                                    rights=[OWN, OWN], sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
            target = folder / f"{card['index']:02}.png"
            page.save(target)
            target.write_bytes(cards.inject_png_text_metadata(target.read_bytes(), {"AI-Assisted": "true"}))
            pages.append(target)
        bundle = dict(bundle_dir=str(self.root / "b"), assets=dict(xiaohongshu=dict(illustrations=art)))

        def check(data=data, bundle=bundle):
            errors = []
            gates._card_pages(self.cfg, bundle, data, pages, {"cover"}, errors)
            return errors
        self.assertEqual(check(), [])
        with patch.object(xhs_pages, "unread", return_value=["不要直接抄"]):
            self.assertIn("card_text_truncated", check())
        swapped = copy.deepcopy(bundle)
        swapped["assets"]["xiaohongshu"]["illustrations"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "photo_pair_changed"):
            check(bundle=swapped)
        other = copy.deepcopy(data)
        first, second = other["cards"][1]["blocks"][0], other["cards"][2]["blocks"][0]
        first["photo"], second["photo"] = second["photo"], first["photo"]
        with self.assertRaisesRegex(ValueError, "missing_card_art"):
            check(data=other)
        rows[0]["photos"][0]["rights"] = dict(OWN, tags="ai generated")
        self.manifest("xiaohongshu", pairs=rows)
        with self.assertRaisesRegex(ValueError, "ai_tagged_as_real"):
            xhs_pages.load_pairs(self.cfg, TOPIC)

    def test_optical_reading_notices_a_cut_line(self):
        block = spec()["blocks"][0]
        words = "".join(xhs_pages.copy(block))
        def seen(text):
            return patch("content_platform.cover_quality._run_ocr", return_value=dict(
                available=True, words=[dict(text=text, confidence=90)]))
        with seen(words):
            self.assertEqual(xhs_pages.unread(None, [block]), [])
        with seen(words.replace(ANSWER, ANSWER[:-14])):
            self.assertTrue(xhs_pages.unread(None, [block]))
        with patch("content_platform.cover_quality._run_ocr", return_value=dict(available=False, words=[])):
            self.assertIsNone(xhs_pages.unread(None, [block]))

    def test_offline_rendering_cannot_deliver_an_unreviewed_page_pack(self):
        with self.assertRaisesRegex(PolicyViolationError, "unapproved_carousel"):
            cards.render_xhs_carousel(self.cfg, dict(xiaohongshu=spec()), offline_only=True)


class ExternalPackTests(Base):
    def setUp(self):
        super().setUp()
        from content_platform.studio.cinema_review import digest
        self.pack = self.root / "deliveries/douyin_ai/film"
        assets = self.pack / "jianying_draft/assets"
        assets.mkdir(parents=True)
        film(assets / "picture.mp4", moving(1, 24))
        for name in ("voiceover", "music", "effects"):
            (assets / f"{name}.wav").write_bytes(name.encode())
        (assets / "scene_01.png").write_bytes(b"stock original")
        # Raw stock takes as downloaded, in every place where one could lie.
        for folder in (assets, self.pack / "media", self.root / "scene_media/douyin_pet/film"):
            folder.mkdir(parents=True, exist_ok=True)
            film(folder / "take_1.mp4", moving(5, 24))
        (self.pack / "jianying_draft/sources.json").write_text('{"kept": true}')
        (self.pack / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n打电话 13800138000 核对\n", encoding="utf-8")
        self.record = dict(bgm=dict(source="demo library", license="CC0"),
                           files={f"jianying_draft/assets/{p.name}": digest(p) for p in assets.iterdir()})
        self.save()

    def save(self):
        (self.pack / "cinema_evidence.json").write_text(json.dumps(self.record))

    def test_only_finished_material_leaves_and_the_archive_is_untouched(self):
        before = {p: p.read_bytes() for p in self.pack.rglob("*") if p.is_file()}
        out = self.root / "external"
        jianying.export_external_pack(self.cfg, self.pack, out)
        self.assertEqual({p.name for p in out.iterdir()},
                         {"picture.mp4", "voiceover.wav", "music.wav", "effects.wav", "captions.json", "pack.json"})
        tags = gates.AIComplianceGate.verify_media_metadata_preserved(out / "picture.mp4")["tags"]
        self.assertEqual(tags["ai_disclosure"], "GB 45438-2025")
        from content_platform.studio.cinema_review import digest
        raw = digest(self.root / "scene_media/douyin_pet/film/take_1.mp4")
        self.assertNotIn(raw, {digest(p) for p in out.iterdir()})
        text = (out / "captions.json").read_text() + (out / "pack.json").read_text()
        self.assertNotIn("take_1", text)
        self.assertNotIn("13800138000", text)
        self.assertNotIn(str(self.root), text)
        self.assertEqual(before, {p: p.read_bytes() for p in self.pack.rglob("*") if p.is_file()})

    def test_unlicensed_changed_linked_or_unlabelled_material_stays_inside(self):
        out = self.root / "external"
        def refused(error):
            with self.assertRaisesRegex(ValueError, error):
                jianying.export_external_pack(self.cfg, self.pack, out)
            self.assertFalse(out.exists())
        with patch.object(gates.AIComplianceGate, "verify_media_metadata_preserved", return_value={"tags": {}}):
            refused("external_disclosure_missing")
        music = self.pack / "jianying_draft/assets/music.wav"
        music.write_bytes(b"other")
        refused("external_pack_source")
        music.unlink()
        music.symlink_to(self.pack / "jianying_draft/assets/voiceover.wav")
        refused("external_pack_source")
        self.record["bgm"]["license"] = ""
        self.save()
        refused("external_music_license")
        with self.assertRaisesRegex(ValueError, "external_pack_target"):
            jianying.export_external_pack(self.cfg, self.pack, self.pack / "inside")


if __name__ == "__main__":
    unittest.main()
