"""Offline layered handoff. Encode real video and audio, without any external service."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import wave

import numpy as np
from PIL import Image, ImageDraw

from content_platform.studio import cinema_render as render, cinema_review, delivery, exposition, jianying, poster
from content_platform.studio.playbooks import get_playbook


class LayeredEditTests(TestCase):
    @classmethod
    def setUpClass(cls):
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = cls.root = Path(work.name)
        spec = dict(get_playbook("douyin_ai"), width=540, height=960)
        sound = root / "speech.wav"
        with wave.open(str(sound), "wb") as f:
            f.setparams((2, 2, 44100, 0, "NONE", ""))
            wave_data = np.random.default_rng(1).integers(-300, 300, 88200, dtype=np.int16)
            f.writeframes(wave_data.tobytes())

        def layers(scratch, data):
            directory = scratch / "layers"
            directory.mkdir()
            for n in range(data["frames"]):
                image = Image.new("RGBA", (540, 960 + data["caption_band"]))
                draw = ImageDraw.Draw(image)
                draw.rectangle((30, 300, 500, 600), fill="#ffccea")
                draw.ellipse((50+2*n, 390, 200+2*n, 540), fill="#faa200")
                draw.rectangle((90, 1160, 445, 1185), fill="white")
                image.save(directory / f"{n:03}.png")
            return directory / "*.png", ""

        shots, images, cues = [], [], []
        for i in range(5):
            image = root / f"base{i}.png"
            Image.new("RGB", (540, 960), (60+i*20, 60, 90)).save(image)
            images.append(image)
            cues.append(dict(start=i+.1, end=i+.8, text=f"Caption {i}"))
            end = i+1+(1/24 if i == 4 else 0)
            shots.append(dict(scene=i+1, duration_s=end-i, start_s=i, end_s=end, speed=1,
                              speech_start=i+.1, speech_end=i+.8, board={"route":"remotion_demo"}))
        with patch.object(render, "_overlay", side_effect=layers), patch.object(render, "_prepare_motion"):
            movie = render.render(root, spec, "douyin_ai", shots, images, [sound]*5, sound, cues)
        cls.master, cls.shots = Path(movie["path"]), shots
        cls.captions = (root / "captions.srt").read_text(encoding="utf-8")
        project = jianying.export_jianying_draft(
            root / "jianying_draft", draft_name="Demo", visual_paths=images,
            durations_s=[s["duration_s"] for s in shots], audio_path=None, clean_video=root / "clean.mp4",
            srt_text=cls.captions, width=540, height=960)
        cls.doc = json.loads(Path(project["draft_content_path"]).read_bytes())

    def check(self, draft, master=None):
        return jianying.verify_timeline(self.root, draft, self.shots, master or self.master, self.captions)

    def test_separate_reel_stems_and_editable_captions(self):
        result = self.check(self.doc)
        self.assertTrue(result["passed"])
        self.assertGreaterEqual(result["caption_differences"], 5)
        self.assertEqual(len(result["frames"]), 10)
        self.assertEqual(len(set(t["path"] for t in self.doc["materials"]["audios"])), 3)
        self.assertEqual([a["type"] for a in self.doc["materials"]["videos"]], ["video"])
        self.assertEqual(len(self.doc["materials"]["texts"]), 5)
        sources = json.loads((self.root / "jianying_draft/sources.json").read_bytes())
        self.assertEqual([a["type"] for a in sources["materials"]["videos"]], ["photo"]*5)

    def test_draft_rejects_frozen_or_wrong_timing(self):
        doc = deepcopy(self.doc)
        doc["tracks"][0]["segments"][2]["source_timerange"]["start"] = 0
        with self.assertRaisesRegex(ValueError, "draft_video_segment"):
            self.check(doc)
        doc = deepcopy(self.doc)
        doc["materials"]["videos"][0].update(path="./assets/scene_01.png", type="photo")
        with self.assertRaisesRegex(ValueError, "draft_picture"):
            self.check(doc)

    def test_no_mixed_replacement_or_caption_substitution(self):
        draft = deepcopy(self.doc)
        draft["tracks"][2]["segments"][0]["volume"] = 0
        with self.assertRaisesRegex(ValueError, "draft_audio_track"):
            self.check(draft)
        draft = deepcopy(self.doc)
        draft["materials"]["texts"][1]["content"] = '{"text":"wrong text"}'
        with self.assertRaisesRegex(ValueError, "draft_caption"):
            self.check(draft)
        with self.assertRaisesRegex(ValueError, "draft_caption_not_separate"):
            self.check(self.doc, self.root / "clean.mp4")


class OutroLayerTests(TestCase):
    def test_fractional_xfade_preserves_all_66_outro_frames_on_both_tracks(self):
        import cv2

        # Actual five-scene timing that produced 1,301 frames and delayed the first QR frame.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shots, start = [], 0
            for end in (277, 519, 752, 961, 1300):
                shots.append(dict(start_s=start/24, end_s=end/24, duration_s=(end-start)/24,
                                  movement="pan_left", board={"route": "remotion_demo"}))
                start = end
            base = root/"scene.png"
            Image.new("RGB", (160, 192), "black").save(base)
            data = dict(width=160, height=192, account="shipinhao", caption_band=32, recipe={"pacing": "steady"})
            with wave.open(str(root/"mix.wav"), "wb") as sound:
                sound.setparams((2, 2, 44100, 0, "NONE", ""))
                sound.writeframes(bytes(4*round(44100*1300/24)))
            (root/"overlay.ass").write_text(
                "[Script Info]\nScriptType: v4.00+\n[Events]\nFormat: Layer, Start, End, Style, Name, "
                "MarginL, MarginR, MarginV, Effect, Text\n")
            layer = Image.new("RGBA", (160, 224))
            for n in range(650):
                if n == 617:
                    layer.paste("white", (0, 0, 160, 192))
                    code = cv2.QRCodeEncoder_create().encode("acceptance")
                    layer.paste(Image.fromarray(code).resize((125, 125), Image.Resampling.NEAREST), (16, 33))
                layer.save(root/f"layer{n:04d}.png")
            master = root/"master.mp4"
            self.assertTrue(render._picture([base]*5, shots, ["fade", "smoothleft", "wipeup", "dissolve"],
                                            data, root/"layer*.png", root, root, master))
            for target in (master, root/"clean.mp4"):
                clip = cv2.VideoCapture(str(target))
                try:
                    self.assertEqual(clip.get(cv2.CAP_PROP_FRAME_COUNT), 1300)
                    self.assertTrue(clip.set(cv2.CAP_PROP_POS_FRAMES, 1233))
                    for frame in range(1233, 1300):
                        ok, image = clip.read()
                        self.assertTrue(ok)
                        self.assertEqual(float(image.mean()) > 150, frame >= 1234)
                        if frame in (1234, 1267, 1299):
                            self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0], "acceptance")
                finally:
                    clip.release()

    def test_outro_geometry_excludes_caption_strip(self):
        side = render.QR_SIDE
        with TemporaryDirectory() as folder:
            root = Path(folder)
            page = Image.new("RGBA", (side+100, side+240))
            page.paste("white", (0, 0, side+100, side+100))
            for n in range(round(render.OUTRO_SECONDS*12)):
                page.save(root / f"{n:03}.png")
            patch_image = Image.new("RGB", (side, side), "black")
            with patch.object(render, "official_qr", return_value=patch_image):
                render._seal_outro(root / "*.png", dict(start=0, side=side), None, band=140)
            with Image.open(root / "000.png") as saved:
                self.assertEqual(saved.getpixel((50, 50)), (0, 0, 0, 255))
                self.assertEqual(saved.getpixel((49, 49)), (255, 255, 255, 255))
                self.assertEqual(saved.getpixel((50, side+100))[3], 0)

class StagedInventoryTests(TestCase):
    def test_copy_requires_the_reviewed_edit_and_every_stem(self):
        with TemporaryDirectory() as folder, patch("content_platform.studio.motion_review.valid_manifest",
                                                   return_value=True):
            root = Path(folder)
            qc = dict.fromkeys(("dimensions", "audio_stream", "duration", "loudness", "ducking", "ai_metadata",
                                "motion", "subtitles", "prescreen", "cinema", "body_visual", "verdict",
                                "three_tracks", "visual_verbal_sync"), True)
            names = ["short_9x16.mp4", "cover.png", "cover.review.json", "captions.srt", "script.md", "发布粘贴卡.md",
                     "jianying_draft/draft_content.json", "jianying_draft/draft_meta_info.json",
                     "jianying_draft/sources.json", "jianying_draft/assets/picture.mp4",
                     "jianying_draft/assets/voiceover.wav", "jianying_draft/assets/music.wav",
                     "jianying_draft/assets/effects.wav"]
            files = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
            proof = dict(method="ffmpeg_timeline_keyframes", passed=True, picture=files[names[9]], master=files[names[0]])
            record = dict(platform="douyin_ai", qc=qc, visual_recipe={}, bgm={}, retention={}, presenter={"state":"off"},
                          files=files, draft_roundtrip=proof)

            def check():
                raw = json.dumps(record).encode()
                (root / "cinema_evidence.json").write_bytes(raw)
                digest = hashlib.sha256(raw).hexdigest()
                checks = dict(**qc, evidence_sha256=digest, bgm={}, presenter_state="off")
                receipt = dict(visual_recipe={}, sha256={**files, "cinema_evidence.json": digest})
                delivery._verify_video_copy(root, "douyin_ai", checks, receipt)

            check()
            for missing in names[7:]:
                checksum = files.pop(missing)
                with self.assertRaises(delivery.PolicyViolationError):
                    check()
                files[missing] = checksum
            proof["passed"] = False
            with self.assertRaises(delivery.PolicyViolationError):
                check()

class ScriptAndCoverTests(TestCase):
    def test_final_contract_retains_the_actual_claim_basis(self):
        lines = ["总结看似齐全，为什么还会漏掉条件？", "先查看原文，圈出一个条件。",
                 "再对照摘要找这个条件。", "例如可以核对日期和例外。", "查不到就回到原文核对。"]
        scenes = []
        for i, line in enumerate(lines):
            part = dict(kind="steps", items=["查看原文", "核对日期"], basis="example" if i == 3 else "demo",
                        check=f"逐条检查是否仍有条件缺失，检查对象为第{i+1}条记录")
            scenes.append(dict(narration=line, anchor=line[:4], headline=f"核对要点{i+1}",
                               component=part, board=deepcopy(part)))
        scenes[1]["component"].update(basis="fact", source=1, url="https://example.org/report", quote=lines[1])
        scenes[1]["board"] = deepcopy(scenes[1]["component"])
        title, subtitle = "核对摘要", "检查遗漏的条件"
        pack = dict(retention={}, platform="douyin_ai", topic="AI 摘要核对", scenes=scenes,
                    paste_summary=dict(title=title, body=subtitle + "\n声明"))
        for row in scenes:
            row["semantic_review"] = exposition.seal(pack["platform"], pack["topic"], row, title, subtitle)
        with patch("content_platform.studio.playbooks.validate_generation_quality_contract",
                   return_value={"passed": True}) as judge:
            self.assertTrue(cinema_review._script_ok(pack, lines))
            ledger = judge.call_args.args[0]["evidence_ledger"]
            self.assertEqual([row["basis"] for row in ledger], ["demo", "fact", "demo", "example", "demo"])
            self.assertEqual(ledger[1]["source"], scenes[1]["component"]["url"])
            self.assertEqual(ledger[1]["quote"], lines[1])
            with self.assertRaisesRegex(ValueError, "semantic_review_mismatch"):
                changed = dict(pack, paste_summary=dict(title="修改后的标题", body=pack["paste_summary"]["body"]))
                cinema_review._script_ok(changed, lines)
            self.assertEqual(ledger[0]["status"], "pending_validation")
            scenes[1]["component"]["basis"] = "example"
            self.assertFalse(cinema_review._script_ok(pack, lines))
            scenes[1].pop("component")
            self.assertFalse(cinema_review._script_ok(pack, lines))
            pack.pop("retention")
            pack["scenes"] = [dict(narration=line) for line in lines]
            self.assertFalse(cinema_review._script_ok(pack, lines))
            judge.assert_called_once()

    def test_unreadable_video_cover_requires_a_new_literal_phrase(self):
        def response(title):
            obj = dict(scene="plain drawer", headline=title, deck="按关键词找回对话")
            return SimpleNamespace(text=json.dumps(obj))
        cfg = SimpleNamespace(pii_blocklist_file=None)
        unreadable = ["旧话翻抽屉"]
        with patch.object(poster, "StudioLLMClient") as client:
            complete = client.return_value.complete
            complete.side_effect = [response(unreadable[0]), response("查找记录")]
            args = (cfg, "shipinhao", "查找聊天记录", "历史对话", "用关键词筛选")
            actual = poster._brief(*args, unreadable=unreadable)
            self.assertEqual(actual["headline"], "查找记录")
            self.assertEqual(complete.call_count, 2)
            feed = json.loads(complete.call_args.kwargs["user_prompt"])
            self.assertEqual(feed[-1]["rejected_headlines"], unreadable)
            complete.side_effect = [response(unreadable[0])] * 2
            with self.assertRaisesRegex(ValueError, "poster_unreadable_headline_repeated"):
                poster._brief(*args, unreadable=unreadable)

    def test_only_photo_direction_goes_back_to_the_image_model(self):
        review = dict(passed=False, dimensions=dict(typography=8, lighting=7, integrity=8, composition=8),
                      advice="Keep the surface texture visible. Enlarge the headline.")
        self.assertEqual(poster._photo_feedback(review), "Keep the surface texture visible.")
        review["advice"] = "Make the text bolder."
        self.assertIn("soft side light", poster._photo_feedback(review))
        review["advice"] = "Move the phone lower and soften its shadow."
        self.assertEqual(poster._photo_feedback(review), review["advice"])

    def test_kuaishou_typography_only_advice_does_not_leave_repaint_blind(self):
        from content_platform.studio.config import load_studio_config

        with TemporaryDirectory() as tmp:
            cfg = load_studio_config(workspace_dir=Path(tmp), env={})
            cover = Path(tmp) / "cover.png"
            brief = dict(scene="Plain shipping parcel", headline="退货清单", deck="核对包装和封口")
            first = dict(image_observed=True, relevant=True, title_readable=True,
                         dimensions=dict(composition=8, lighting=9, typography=9, integrity=7),
                         advice="Adjust the headline and remove fake letters.")
            last = dict(first, dimensions=dict(first["dimensions"], integrity=8))

            def layout(*args):
                cover.write_bytes(f"offline-{args[-1]}".encode())
                return dict(passed=True, failures=[], ocr=1, thumbnail=1)

            with (patch.object(poster, "_brief", return_value=brief),
                  patch.object(poster, "background", return_value=dict(source="fixture")) as background,
                  patch.object(poster, "_compose", side_effect=layout),
                  patch.object(poster, "_visual", side_effect=[first, last])):
                review = poster.create_poster(cfg, "kuaishou", "退货清单", "核对包装和封口", "退货检查", cover)
            self.assertEqual([a["score"] for a in review["attempts"]], [8.25, 8.5])
            self.assertEqual(review["attempts"][0]["dimensions"]["integrity"], 7)
            self.assertIn("Simplify the physical scene", background.call_args.args[3])
            self.assertNotIn("Adjust the headline", background.call_args.args[3])

    def test_demo_cover_distinct_native_titles_and_evidence(self):
        with TemporaryDirectory() as tmp:
            photo = Path(tmp)/"hero.png"
            Image.new("RGB", (768, 960), "#78695c").save(photo)
            for platform, title, rows in (
                ("bilibili", "核对班车", [["旧版", "9点发车"], ["新版", "8点发车"]]),
                ("douyin_ai", "核对日程", [["计划", "原定九点"], ["变更", "推迟一小时"]]),
                ("youtube_shorts", "Due Date", [["Task", "Send draft"], ["Notes", "Not stated"],
                                               ["Summary", "Added: Friday"]])):
                body = poster._html(platform, photo, title, "Check", 0,
                                    example=dict(kind="grid", rows=rows, focus=1)).split("</style>")[1]
                self.assertEqual(body.count("<h1>"), 1)
                self.assertIn(title, body)
                self.assertEqual(body.count("<section>"), 1)
                for pair in rows:
                    for value in pair:
                        self.assertIn(value, body)

    def test_background_must_be_clean_before_typesetting(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"hero.png"
            grid = Image.new("RGB", (960, 720), "white")
            draw = ImageDraw.Draw(grid)
            for x in range(50, 900, 140):
                draw.line((x, 60, x, 660), fill="black", width=3)
            for y in range(60, 670, 95):
                draw.line((50, y, 890, y), fill="black", width=3)
            grid.save(path)
            with self.assertRaisesRegex(ValueError, "background_grid"):
                poster._clean_hero(path)
            Image.new("RGB", grid.size, "green").save(path)
            with patch.object(poster.cover_quality, "_run_ocr", return_value={
                    "available": True, "words": [{"text": "12:55", "confidence": 91}]}):
                with self.assertRaisesRegex(ValueError, "background_text"):
                    poster._clean_hero(path)
            with patch.object(poster.cover_quality, "_run_ocr", return_value={"available": False}):
                with self.assertRaisesRegex(ValueError, "ocr_unavailable"):
                    poster._clean_hero(path)
            with patch.object(poster.cover_quality, "_run_ocr", return_value={"available": True, "words": []}):
                poster._clean_hero(path)

    def test_unchanged_attribute_cannot_hide_in_a_combined_label(self):
        scene = dict(narration="会名没变，楼层从一楼改到二楼。", board=dict(items=["核对改动", "再看一次"]))
        legacy = dict(kind="diff", rows=[["改前", "晨会楼层一楼"], ["改后", "晨会楼层二楼"]], focus=1)
        with self.assertRaisesRegex(ValueError, "missing_example"):
            exposition.validate_example(legacy, "shipinhao", scene)
        table = exposition._worksheet(dict(kind="contrast", columns=["字段", "改前", "改后"], focus=2,
            rows=[dict(field="会名", values=["晨会", "晨会"]), dict(field="楼层", values=["一楼", "二楼"])]))
        exposition.validate_example(table, "shipinhao", scene)
        table["matrix"]["rows"][0]["values"][1] = "晚会"
        with self.assertRaises(ValueError):
            exposition.validate_example(table, "shipinhao", scene)
        self.assertTrue(exposition._shared_comparison("The name is unchanged but the room changed."))
        self.assertFalse(exposition._shared_comparison("The room changed."))

    def test_english_cover_reuses_a_coherent_case_and_never_fills_a_missing_value(self):
        def scene(case):
            return dict(narration="Find the mismatch", headline="Check the list",
                        board=dict(items=["Read the source", "Compare entries"], example=case))

        compact = scene(dict(kind="grid", rows=[["Booking", "Train A 9:00"], ["AI plan", "Train B 9:30"]], focus=1))
        longer = scene(dict(kind="diff", rows=[["A", "9:00"], ["B", "9:30"], ["Gap", "30 minutes"]], focus=2))
        self.assertIs(poster._cover_example("youtube_shorts", [longer, compact]), longer["board"]["example"])
        opening = scene(dict(kind="contrast", focus=2, rows=[
            ["Task", "Send the draft"], ["Notes A Due", "Not stated"], ["AI summary B Due", "Added: Friday"]]))
        exception = scene(dict(kind="diff", focus=1, rows=[
            ["Original date", "Friday"], ["Revised date", "Monday"]]))
        self.assertIs(poster._cover_example("youtube_shorts", [opening, exception]),
                      opening["board"]["example"])
        simple = scene(dict(kind="list", rows=[["Color", "Blue"], ["Material", "Cotton"]], focus=0))
        diff = scene(dict(kind="diff", rows=[["Draft departure", "8:40"], ["Train departure", "8:10"]], focus=1))
        missing = scene(dict(kind="grid", rows=[["Source", "Blue tee, small"], ["List", "Blue tee"],
                                                ["Size", "Blank"]], empty_rows=[2], focus=2))
        with TemporaryDirectory() as folder:
            image = Path(folder) / "photo.png"
            Image.new("RGB", (1024, 1024), (87, 128, 132)).save(image)
            for account, scenes, expected, absent in (
                    ("tiktok", [missing, simple], ["Blue tee, small", "<i></i>"], ["Blank", "Cotton"]),
                    ("youtube_shorts", [diff, simple], ["8:40", "8:10"], ["Cotton", "Blue tee"])):
                selected = poster._cover_example(account, scenes)
                html = poster._html(account, image, "Check & Match", "See the difference", 0, example=selected)
                for text in ["Check &amp; Match", "EXAMPLE", *expected]:
                    self.assertIn(text, html.split("</style>")[1])
                for text in absent:
                    self.assertNotIn(text, html.split("</style>")[1])
                section = html.split("<section>")[1].split("</section>")[0]
                self.assertEqual(section.count(":</b> <span>"), len(selected["rows"]))
                self.assertEqual(section.count('class="key"'), 1)
                self.assertNotIn("grid-template-columns", html)
            missing["board"]["example"]["empty_rows"] = [0]
            with self.assertRaisesRegex(ValueError, "invalid_empty_rows"):
                poster._cover_example("tiktok", [missing])

    def test_english_hero_only_zooms_when_edges_leave_safe_margins(self):
        image = Image.new("RGB", (1024, 1024), (18, 64, 117))
        draw = ImageDraw.Draw(image)
        draw.rectangle((350, 520, 680, 720), fill="orange")
        zoom, cx, cy = poster._hero_placement(image)
        self.assertTrue(100 < zoom <= 155)
        self.assertLess(abs(cx-50), 2)
        self.assertGreater(cy, 55)
        tall = Image.new("RGB", (600, 1200), "black")
        ImageDraw.Draw(tall).rectangle((8, 430, 592, 780), fill="orange")
        self.assertGreater(poster._hero_placement(tall, (960, 1050))[0], 125)
        draw.rectangle((10, 100, 1013, 930), outline="white", width=19)
        self.assertEqual(poster._hero_placement(image)[0], 100)

    def test_square_art_is_framed_for_the_correct_account(self):
        with TemporaryDirectory() as folder:
            image = Path(folder) / "frame.png"
            Image.new("RGB", (1024, 1024), (115, 153, 175)).save(image)
            horizontal = poster._html("bilibili", image, "试跑样例", "看清输入和输出", 0)
            vertical = poster._html("tiktok", image, "Cold Phone", "Why batteries slow down", 0)
            self.assertIn("mask-image:linear-gradient(90deg", horizontal)
            self.assertIn("<aside></aside>", horizontal)
            self.assertIn("background-size:contain", vertical)
            self.assertIn("aspect-ratio:1024/1024", vertical)
            self.assertNotIn("filter:brightness", vertical)
            self.assertIn("text-align:left", vertical)
            self.assertNotIn("STUDIO LAB", horizontal + vertical)
            Image.new("RGB", (1080, 1920), (240, 202, 165)).save(image)
            portrait = poster._html("tiktok", image, "Cold Phone", "Why batteries slow down", 0)
            self.assertNotIn("background-size:contain", portrait)
            self.assertIn("mask-image:linear-gradient", portrait)

    def test_square_covers_keep_the_whole_subject_and_recover_highlights(self):
        with TemporaryDirectory() as folder:
            image = Path(folder) / "scene.png"
            Image.new("RGB", (1024, 1024), (241, 239, 236)).save(image)
            for account in ("kuaishou", "youtube_shorts", "tiktok"):
                html = poster._html(account, image, "A & B", "C", 1)
                self.assertIn("A &amp; B", html)
                self.assertIn("background-size:contain", html)
                self.assertIn("filter:brightness", html)
                self.assertIn("contrast(", html)
                self.assertIn("<aside></aside>", html)
                self.assertEqual(html.count("data:image/png"), 1)
            with Image.open(image) as source:
                from content_platform.studio.art_pixels import photo
                with self.assertRaises(ValueError):
                    photo(source)


class ExampleSurfaceTests(TestCase):
    @staticmethod
    def run_component(script):
        # Exercise renderer geometry and timing without a browser or any installed npm package.
        jsx = (Path(__file__).resolve().parents[2] / "remotion_studio/index.jsx").read_text(encoding="utf-8")
        program = (jsx[jsx.index("const clamp ="):jsx.index("const number =")]
                   + jsx[jsx.index("const labels="):jsx.index("function Diagram(")]
                   + jsx[jsx.index("function exampleLayout("):jsx.index("function Example(")] + script)
        completed = subprocess.run(["node", "-"], input=program, capture_output=True, text=True,
                                   check=True, timeout=10)
        return json.loads(completed.stdout)

    def test_english_if_then_uses_a_continuous_stem_without_a_glyph(self):
        labels, stem, original = self.run_component("""
            console.log(JSON.stringify([labels.branch[1], branchConnector(true), branchConnector(false)]))
        """)
        self.assertEqual(labels, ["If", "Then"])
        self.assertEqual(stem, "M400 0V66")
        self.assertIn("L400 53", original)

    def test_examples_avoid_presenter_and_captions(self):
        layouts = self.run_component("""
            const layouts=[];
            for (const wide of [false,true]) for (const host of [false,true])
              for (const english of [false,true])
                layouts.push({wide,host,...exampleLayout(wide,host,english)});
            console.log(JSON.stringify(layouts))
        """)
        for layout in layouts:
            x, y, scale = layout["example"]
            dx, dy, dw, ds = layout["diagram"]
            width, height = (1920, 1080) if layout["wide"] else (1080, 1920)
            captions = render.caption_origin(height, width, render.caption_band(width, height))
            self.assertLess(y + 10 + scale*467, captions)
            self.assertLess(dy + 10 + ds*542, captions)
            self.assertLess(x + scale*864, width*.95)
            if layout["wide"]:
                self.assertLess(dx + (dw + 24)*ds, x)
                if layout["host"]:
                    self.assertLess(x + scale*864, .76*width)
            else:
                self.assertLess(dy + 10 + ds*542, y)
                if layout["host"]:
                    self.assertGreater(x, .33*width)
                    self.assertLess(dy + 10 + ds*542, .51*height)

    def test_explicit_matrix_and_voice_clock(self):
        result = self.run_component("""
          const table={columns:["Source","Item","Value"], rows:[
            {field:"Draft fixed",values:["Cloud Tee","medium"]},
            {field:"Order",values:["Cloud Tee","medium"]}]};
          const cuts=tableBeats({start_s:10,speech_start:10.4,speech_end:24,end_s:25,beats:[{at:12}]},
            [{start:10.4,tokens:Array.from({length:23},(_,i)=>({start:11+i*.55}))}]);
          let bad=0;
          for(const data of [null,{...table,rows:[["draft","fixed"],["a","b"]]}]){
            try{displayMatrix(data)}catch(e){bad++}
          }
          console.log(JSON.stringify([displayMatrix(table),cuts,bad]));
        """)
        table, cuts, bad = result
        self.assertEqual(table[1], ["Draft fixed", "Cloud Tee", "medium"])
        self.assertEqual(bad, 2)
        self.assertEqual((cuts[:2], cuts[-1]), ([10, 12], 25))
        self.assertLessEqual(max(b-a for a, b in zip(cuts, cuts[1:])), 2.2)

    def test_search_focus_uses_token_onsets_even_across_subtitle_pages(self):
        result = self.run_component("""
          const rows=[["Source","Item","Value"],["Notes A","task","Send the draft"],
              ["Search","Friday","No match"],["Draft line","due","Not stated"]];
          const s={speech_start:7.16,speech_end:12.51};
          const cues=[{tokens:[{word:"Search",start:8.46},{word:"for",start:8.84}]},
              {tokens:[{word:"Friday,",start:9.02},{word:"draft",start:10.13},{word:"line",start:10.47}]}];
          const run=()=>[8,8.47,9.1,9.95,10.25,11].map(t=>evidenceFocus(rows,s,t,cues,t<9.8?0:2));
          const a=run();
          rows[2]=["Lookup","Monday","Absent"];
          cues[0].tokens[0].word="Check";cues[1].tokens[0].word="Monday!";
          console.log(JSON.stringify([a,run()]));
        """)
        self.assertEqual(result, [[0,1,1,1,2,2],[0,0,1,1,2,2]])

    def test_cell_follows_spoken_page_and_revisits_split_chinese_label(self):
        result = self.run_component("""
          const s={speech_start:0,speech_end:10};
          const cues=[["晨会","从","一","楼","到","二楼"],["没","变","的","会","名不算"]]
            .map((words,i)=>({tokens:words.map((word,j)=>({start:i*5+j*.5,word}))}));
          const matrix=[["字段","旧","新"],["会名","晨会","晨会"],["楼层","一楼","二楼"]];
          const rows=[["Field","Notes","AI"],["Task","Send the draft","Send the draft"],
            ["Due","Not stated","Added: Friday"]];
          const en=[{tokens:[{word:"send",start:0},{word:"the",start:.3},{word:"draft",start:.5}]},
            {tokens:[{word:"but",start:3},{word:"adds",start:4},{word:"Friday",start:5}]}];
          console.log(JSON.stringify([...([0,1,2.6,5,7].map(t=>evidenceCell(matrix,s,t,cues,-1))),
            evidenceCell(rows,s,3.1,en,0)].map(x=>[x.row,x.column])));
        """)
        self.assertEqual(result, [[0,-1],[1,1],[1,2],[0,0],[0,0],[1,2]])

    def test_spoken_hours_differentiate_departure_from_arrival(self):
        result = self.run_component("""
          const s={speech_start:0,speech_end:10,board:{example:{kind:"timeline"}}};
          const rows=[["service","time"],["班车·新版","8点发车"],["班车·旧版","9点发车"],
            ["按旧版9点到","晚1小时"]];
          const cues=[["旧","版","九点","新版","八点"],["按","旧","版","九点","到"]]
            .map((words,i)=>({tokens:words.map((word,j)=>({start:i*5+j*.6,word}))}));
          console.log(JSON.stringify([0,1.3,2.5,5,7.5].map(t=>evidenceFocus(rows,s,t,cues,0))));
        """)
        self.assertEqual(result, [1,1,0,2,2])

    def test_correction_targets_corrected_value_then_baseline_and_notice(self):
        result = self.run_component("""
          const s={speech_start:0,speech_end:8,board:{example:{kind:"diff"}}};
          const rows=[["来源","核验项","值"],["旧版","晨会","仍是9点"],
                      ["新版","晨会","误9点→正10点"],["通知","晨会","改到10点"]];
          const cues=[["用","晨会","十","点","替换","读错"],["跟","旧","版","逐行比"],["发","通知","前"]]
            .map((words,i)=>({tokens:words.map((word,j)=>({start:i*3+j*.3,word}))}));
          console.log(JSON.stringify([1,2,3.6,6.5].map(t=>evidenceCell(rows,s,t,cues,0).row)));
        """)
        self.assertEqual(result, [1, 1, 0, 2])

    def test_io_checks_ordered_result_from_visible_inputs(self):
        from content_platform.studio.visual_sync import _review_test
        rows = [{"field": name, "values": [label, value]} for name, label, value in
                [("附件甲", "旧版晨会", "9点"), ("附件乙", "新版晨会", "10点"), ("输出", "晨会", "9点→10点")]]
        board = {"kind": "io", "check": "inspect upload UI", "example": {"kind": "grid", "matrix": {
            "columns": ["来源", "核验项", "值"], "rows": rows}}}
        test = _review_test(board)
        for cue in ("附件甲", "附件乙", "输出", "order", "Reject"):
            self.assertIn(cue, test)
        for cue in ("upload", "10点", "absent"):
            self.assertNotIn(cue, test)
        rows[-1]["values"][-1] = "10−9=1"
        self.assertIn("Recompute", _review_test(board))

    def test_independent_operation_uses_final_matrix_not_old_analogy(self):
        from content_platform.studio.visual_sync import _review_test
        rows = [{"field": name, "values": ["meeting", value]} for name, value in
                [("old", "9"), ("new", "10"), ("delta", "10−9=1")]]
        board = {"check": "Use a clock", "example": {"kind": "grid", "matrix": {
            "columns": ["record", "subject", "time"], "rows": rows}}}
        test = _review_test(board)
        self.assertNotIn("clock", test)
        self.assertIn("Recompute", test)
        self.assertIn("delta", test)
        rows.pop()
        self.assertIn("Compare", _review_test(board))
        self.assertEqual(_review_test({"check": "original"}), "original")

    def test_short_real_word_reconfirmed_and_pseudo_type_still_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"texture.png"
            bg = Image.new("RGB",(800,500),"white")
            bg.save(path)
            word = dict(text="ON", left=14, top=10, width=32, height=20, confidence=76)
            with patch.object(poster.cover_quality, "_run_ocr",return_value={"available":True,"words":[word]}):
                with self.assertRaisesRegex(ValueError,"background_text"):
                    poster._clean_hero(path)
            draw = ImageDraw.Draw(bg)
            for x in range(20,210,24):
                draw.line([(x,100),(x,120),(x+12,120),(x+12,100)],fill="black",width=3)
            bg.save(path)
            with patch.object(poster.cover_quality, "_run_ocr",return_value={"available":True,"words":[]}):
                with self.assertRaisesRegex(ValueError,"background_glyphs"):
                    poster._clean_hero(path)

    def test_comparison_advances_once_even_with_repeated_speech(self):
        paths = self.run_component("""
          const runs=[];
          for(const duration of [3.5,6,12,18,25]) {
            const s={start_s:3,speech_start:3.25,speech_end:3+duration,end_s:3+duration,
              beats:[{at:4},{at:5},{at:7}]};
            const tokens=[3.4,4,5,6,7,9,12].map(start=>({word:"Name",start}));
            runs.push(Array.from({length:101},(_,i)=>readingPhase(s,3+i*duration/100,[{tokens}])));
          }
          console.log(JSON.stringify(runs));
        """)
        for path in paths:
            self.assertFalse(path[25]["result"])
            self.assertTrue(path[72]["result"])
            for key in ("progress", "result"):
                values = [item[key] for item in path]
                self.assertEqual(values, sorted(values))
            self.assertEqual((path[0]["progress"], path[-1]["progress"]), (0, 1))

    def test_evidence_summary_uses_both_states_or_the_spoken_condition(self):
        self.assertEqual(self.run_component("""
          const m={rows:[{values:["原位置","一楼"]},{values:["原位置","三楼"]}]};
          const board={kind:"steps",items:["核对时间","确认班次"],speech:"先核对时间。班次不一致就分开看。",
            example:{kind:"diff",matrix:m}};
          const first=evidenceSummary({board},false);
          board.example.kind="flow";
          console.log(JSON.stringify([first,evidenceSummary({board},false)]))
        """), ["原位置  一楼 → 三楼", "班次不一致就分开看"])

    def test_contrast_preserves_both_explicit_values_at_every_cue(self):
        values, invalid = self.run_component("""
          const s={start_s:0,speech_start:1,speech_end:7,item_times:[1,4],board:{}};
          const rows=[["Both names","Cloud Tee"],["Order size","Medium"],["Draft size","Missing"]];
          s.board.example={kind:"contrast",rows,focus:2};
          const values=[0,2,4,7].map(t=>exampleState(s,t).rows);
          s.board.example.rows=rows.slice(1); s.board.example.focus=1;
          let invalid=false;
          try {exampleState(s,2)} catch(e) {invalid=e.message==="invalid_contrast"}
          console.log(JSON.stringify([values, invalid]));
        """)
        self.assertEqual(values, [[["Both names", "Cloud Tee"], ["Order size", "Medium"],
                                    ["Draft size", "Missing"]]] * 4)
        self.assertTrue(invalid)

    def test_no_spoken_match_keeps_each_demonstration_neutral(self):
        results = self.run_component("""
          const rows=[["A","6"],["B","8"],["A + B","14"]];
          const scene={start_s:0,speech_start:1,speech_end:7,item_times:[1,4],board:{}};
          const progress=[];
          for (const kind of ["grid","list","flow","device","timeline","diff"]) {
            scene.board.example={kind,rows,focus:2};
            progress.push([0,2.5,4,5.5,8].map(t=>{
              const {focus,read}=exampleState(scene,t); return [focus,read]
            }))
          }
          const invalid=[null,{kind:"fake",rows,focus:0},{kind:"grid",rows,focus:3},
                         {kind:"grid",rows:[["a","x"],["b",""]],focus:1}];
          const rejected=invalid.map(example=>{
            scene.board.example=example;
            try { exampleState(scene,1); return false; } catch(e) { return e.message; }
          });
          console.log(JSON.stringify({progress,rejected}))
        """)
        self.assertEqual(results["progress"], [[[-1, n] for n in (0, .5, 0, .5, 1)]]*6)
        self.assertEqual(results["rejected"], ["invalid_demonstration"]*4)

    def test_late_label_reads_the_worked_example_during_the_lead_in(self):
        result = self.run_component("""
          const scene={speech_start:0,speech_end:8,item_times:[5.5,7.2],
            beats:[0,2,4,6].map(at=>({at})),
            board:{example:{kind:"grid",rows:[["A","6"],["B","8"]],focus:1}}};
          console.log(JSON.stringify([0,1,3,4,5,7].map(t=>exampleState(scene,t).read)))
        """)
        self.assertEqual(result, [0,.5,.5,0,.5,.5])

    def test_repeated_entity_does_not_rewind_steps_or_conflate_shared_values(self):
        result = self.run_component("""
          const beats=phrases=>phrases.map((text,at)=>({at,end:at+1,text}));
          const versions=[["旧版提取","一楼"],["新版提取","二楼"]];
          const steps=[["贴上通知"],["标明旧版和新版"],["对照时间和地点"]];
          const plan={board:{kind:"steps"},item_times:[0,1,2],
            beats:beats(["贴上通知，","标上旧版和新版。","请对照时间和地点，","列出旧版和新版怎么写。"])};
          const data=[["核对时间","下午两点"],["新版原文","地点：二楼"],["最终会场","二楼"]];
          const grid={beats:beats(["二楼。","确认二楼确实在新版里。","二楼和下午两点。"])};
          console.log(JSON.stringify([[1,2,3].map(t=>spokenRow(steps,plan,t,true)),
            [1,2,3].map(t=>sharedLabels(versions,plan,t)),[0,1,2].map(t=>spokenRow(data,grid,t))]))
        """)
        self.assertEqual(result, [[1, 2, 2], [True, False, True], [-1, 1, -1]])

    def test_paraphrase_needs_corroboration_within_the_same_step_and_sentence(self):
        result = self.run_component("""
          const rows=[["日历地点","一楼"],["重开时间","下午两点"]];
          const s={board:{items:["修改地点","重开核对时间"]},item_times:[0,1],
            beats:[{at:1,end:2,text:"保存后再打开，"},{at:2,end:3,text:"确认时间没改。"}]};
          const focus=()=>spokenRow(rows,s,1.5);
          const out=[focus()];
          s.beats[1].text="确认地点没改。";out.push(focus());
          s.beats[1].text="确认时间没改。";s.beats[0].text="保存后再打开。";out.push(focus());
          s.beats[0].text="保存后再打开，";s.item_times.push(2);out.push(focus());
          console.log(JSON.stringify(out))
        """)
        self.assertEqual(result, [1, -1, -1, -1])

    def test_phrase_restart_keeps_reading_progress_and_literal_quote(self):
        out = self.run_component("""
          const s={speech_start:1,speech_end:9,item_times:[1,3,5,7],
            board:{speech:"先搜「一楼」，再核对位置。",example:{kind:"flow",
              rows:[["日历地点","一楼"],["重开时间","下午两点"]],focus:1}}};
          const read=t=>exampleState(s,t);
          const a=read(2),b=read(6);
          s.board.speech="先搜「一楼」，再搜「二楼」。";
          const multi=read(7).quote;
          s.board.speech="上传两份日程。输入：按会名对照。再核实。";
          console.log(JSON.stringify([a.read===b.read,a.progress,b.progress,b.quote,multi,read(6).quote]))
        """)
        self.assertEqual(out, [True, .125, .625, "「一楼」", "", "按会名对照"])

    def test_use_only_unambiguous_spoken_rows_and_keep_empty_cells_empty(self):
        result = self.run_component("""
          const scene={speech_start:0,speech_end:9,item_times:[4,6],
            beats:["先准备", "第1行餐费20元", "第2行空白", "车费30元", "餐费和车费", "120元", "20 元"]
              .map((text,at)=>({at,end:at+.9,text})),
            board:{example:{kind:"grid",rows:[["餐费","20元"],["第2行","空白"],["车费","30元"]],
              empty_rows:[1],focus:2}}};
          const samples=[0,1,2,3,4,5,6,6.95].map(t=>exampleState(scene,t).focus);
          console.log(JSON.stringify([samples,exampleState(scene,2).rows[1]]))
        """)
        self.assertEqual(result, [[-1, 0, 1, 2, -1, -1, 0, -1], ["第2行", ""]])
