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
                cover.write_bytes(b"offline")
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

    def test_english_cover_reuses_a_coherent_case_and_never_fills_a_missing_value(self):
        def scene(case):
            return dict(narration="Find the mismatch", headline="Check the list",
                        board=dict(items=["Read the source", "Compare entries"], example=case))

        compact = scene(dict(kind="grid", rows=[["Booking", "Train A 9:00"], ["AI plan", "Train B 9:30"]], focus=1))
        longer = scene(dict(kind="diff", rows=[["A", "9:00"], ["B", "9:30"], ["Gap", "30 minutes"]], focus=2))
        self.assertIs(poster._cover_example("youtube_shorts", [longer, compact]), compact["board"]["example"])
        simple = scene(dict(kind="list", rows=[["Color", "Blue"], ["Material", "Cotton"]], focus=0))
        diff = scene(dict(kind="diff", rows=[["Draft departure", "8:40"], ["Train departure", "8:10"]], focus=1))
        missing = scene(dict(kind="grid", rows=[["Source", "Blue tee, small"], ["List", "Blue tee"],
                                                ["Size", "Blank"]], empty_rows=[2], focus=2))
        with TemporaryDirectory() as folder:
            image = Path(folder) / "photo.png"
            Image.new("RGB", (1024, 1024), (87, 128, 132)).save(image)
            for account, scenes, expected, absent in (
                    ("tiktok", [simple, missing], ["Blue tee, small", "<i></i>"], ["Blank", "Cotton"]),
                    ("youtube_shorts", [simple, diff], ["8:40", "8:10"], ["Cotton", "Blue tee"])):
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

    def test_grid_and_diff_keep_label_and_value_in_the_same_record(self):
        fields = self.run_component("""
          const inputs=["旧版晨会","新版晨会","附件甲·旧版晨会","附件乙·新版晨会","输出晨会",
                        "Draft Cloud Tee","Order Cloud Tee","Notes A task","A: 08:30","9点→10点","A·B·C"];
          console.log(JSON.stringify(inputs.map(evidenceFields)));
        """)
        self.assertEqual(fields, [["旧版", "晨会"], ["新版", "晨会"], ["附件甲", "旧版晨会"],
                                  ["附件乙", "新版晨会"], ["输出", "晨会"], ["Draft", "Cloud Tee"],
                                  ["Order", "Cloud Tee"], ["Notes A", "task"], ["A: 08:30"], ["9点→10点"], ["A·B·C"]])

    def test_contrast_matrix_preserves_sources_missing_values_and_shared_subject(self):
        result = self.run_component("""
          console.log(JSON.stringify([
            contrastMatrix([["Names match","Cloud Tee"],["Order size","medium"],["Draft size","Missing"]],true),
            contrastMatrix([["Task","Send the draft"],["Notes A deadline","Not stated"],
                            ["AI summary B due","Added: Friday"]],true),
            contrastMatrix([["对照项目","晨会楼层"],["旧通知地点","一楼"],["新通知地点","二楼"]],false),
            contrastMatrix([["SKU","42"],["Shop A cost","9.99"],["Draft price","10.99"]],true),
            contrastMatrix([["Task","Call"],["Notes due","Monday"],["Notes deadline","Tuesday"]],true)
          ]))
        """)
        self.assertEqual(result[0], [["Field", "Order", "Draft"], ["Names match", "Cloud Tee", "Cloud Tee"],
                                     ["Size", "medium", "Missing"]])
        self.assertEqual(result[1], [["Field", "Notes A", "AI summary B"], ["Task", "Send the draft", "Send the draft"],
                                     ["Deadline", "Not stated", "Added: Friday"]])
        self.assertEqual(result[2], [["核验字段", "旧通知", "新通知"], ["对照项目", "晨会楼层", "晨会楼层"],
                                     ["地点", "一楼", "二楼"]])
        self.assertEqual(result[3], [["Field", "Shop A cost", "Draft price"], ["SKU", "42", "42"],
                                     ["Value", "9.99", "10.99"]])
        self.assertEqual(result[4][0], ["Field", "Notes due", "Notes deadline"])

    def test_contrast_follows_actual_speech_in_both_directions(self):
        result = self.run_component("""
          const scene={speech_start:3,speech_end:9,item_times:[3,8],beats:[]};
          function focus(rows,english,words,times) {
            const tokens=words.map(([start,word])=>({start,word}));
            const m=contrastMatrix(rows,english);
            return times.map(t=>contrastFocus(m,scene,t,[{tokens}]));
          }
          const item=[["Names match","Cloud Tee"],["Order size","medium"],["Draft size","Missing"]];
          console.log(JSON.stringify([
            focus(item,true,[[1,"Missing"],[3,"Name"],[4,"sizes"],[5,"Cloud"],[7,"medium"]],[3,3.99,4,5,7]),
            focus([["Task","Send the draft"],["Notes A deadline","Not stated"],["AI summary B due","Added: Friday"]],
                  true,[[3,"deadlines"],[5,"send"],[7.25,"Friday"]],[4,5,7.24,7.25]),
            focus([["项目","晨会"],["旧通知地点","一楼"],["新通知地点","二楼"]],false,
                  [[3,"晨"],[3.2,"会"],[5.5,"一"],[5.7,"楼"],[6,"二楼"]],[3,5.49,5.5,8]),
            focus([["项目","会议地点"],["旧通知地点","一楼"],["新通知地点","二楼"]],false,
                  [[3,"核对会议地点"],[7,"改在二楼开会"]],[3,6.8,7]),
            focus(item,true,[],[3,5,6,8]),
            focus([["Code","10"],["Shop A size","1"],["Shop B size","2"]],true,
                  [[3,"10"],[7,"1"]],[3,6.99,7])
          ]))
        """)
        self.assertEqual(result, [[0, 0, 1, 0, 1], [1, 0, 0, 1], [0, 0, 1, 1], [0, 0, 1], [0, 0, 1, 1], [0, 0, 1]])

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
