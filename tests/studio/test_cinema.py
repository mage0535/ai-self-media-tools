"""Studio cinema contracts, portable editing sources and actual FFmpeg signal tests."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from content_platform.studio import cinema_render as render
from content_platform.studio import cinema_review, cinema_script, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.jianying import export_jianying_draft, parse_srt_cues
from content_platform.studio.playbooks import CJK, get_playbook, validate_script


class CinemaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})

    def test_seven_scripts_and_language_contracts(self):
        self.assertEqual(len(video.VIDEO_PLATFORMS), 7)
        scripts = set()
        for topic, (account, *_) in cinema_script._BRIEFS.items():
            with self.subTest(account=account):
                preview = video.build_video_pack(self.config, topic=topic, platform=account, offline_only=True)
                self.assertFalse(preview["ok"])
                self.assertEqual(preview["files"], [])
                self.assertEqual(preview["error"], "preview_only")
                self.assertEqual(preview["mode"], "manual-handoff")
                self.assertTrue(preview["gates"]["passed"])
                self.assertEqual(Path(preview["pack_dir"]).parent.name, account)
                spec = get_playbook(account)
                self.assertEqual(preview["aspect"], "16:9" if account == "bilibili" else "9:16")
                lines = [s["narration"] for s in preview["scenes"]]
                self.assertTrue(validate_script(account, topic, lines)["passed"])
                scripts.add(preview["script"])
                expected = (spec["min_seconds"] + spec["max_seconds"]) / (2 * len(lines))
                cues = render.timeline(spec, preview["scenes"], [{"duration_s": expected} for _ in lines], account)
                self.assertGreater(len(cues), len(lines))
                self.assertEqual("".join("".join(c["text"] for c in cues).split()), "".join("".join(lines).split()))
                self.assertLessEqual(preview["scenes"][-1]["end_s"], spec["max_seconds"])
                if account in ("youtube_shorts", "tiktok"):
                    self.assertTrue(preview["voice"].startswith("en-US-"))
                    self.assertIsNone(CJK.search(Path(preview["script_path"]).read_text(encoding="utf-8")))
                    self.assertRegex(Path(preview["paste_card_path"]).read_text(encoding="utf-8"), "#[A-Za-z]+")
                    with self.assertRaises(ValueError):
                        validate_script(account, topic, lines[:-1] + ["混入中文"])
        self.assertEqual(len(scripts), 7)

    def test_chinese_narration_allows_technical_terms_but_not_english_only_shots(self):
        lines = ["先建 SQLite 测试库。", "看 EXPLAIN QUERY PLAN。", "执行 SELECT id FROM orders。", "再对比结果。"]
        self.assertTrue(validate_script("bilibili", "索引", lines)["passed"])
        for platform in ("bilibili", "douyin_ai", "douyin_pet", "shipinhao", "kuaishou"):
            with self.subTest(platform=platform), self.assertRaisesRegex(ValueError, "chinese_script_required"):
                validate_script(platform, "观察猫咪", ["先拍一张。", "Try another angle。", "对比结果。", "请咨询执业兽医。"])

    def test_english_ocr_rejects_cjk_or_incomplete_evidence_even_without_warnings(self):
        clear = dict(available=True, warnings=[], ocr_frames=5, ocr_boxes=6, ocr_cjk_chars=0)
        self.assertTrue(cinema_review._english_ocr_passed(clear))
        for change in (dict(ocr_frames=4), dict(ocr_boxes=0), dict(ocr_cjk_chars=1),
                       dict(ocr_cjk_chars=False), dict(available=False), dict(warnings=["ocr_frame_failed"])):
            with self.subTest(change=change):
                self.assertFalse(cinema_review._english_ocr_passed({**clear, **change}))
        clear.pop("ocr_cjk_chars")
        self.assertFalse(cinema_review._english_ocr_passed(clear))
        self.assertFalse(cinema_review._english_ocr_passed(None))

    def test_gated_before_speech_and_no_preview_handoff(self):
        with mock.patch.object(video, "synthesize_tts_segments") as speech:
            report = video.build_video_pack(self.config, platform="douyin_ai", topic="全网最强，100%有效", offline_only=True)
            self.assertFalse(report["ok"])
            self.assertNotIn("pack_dir", report)
            self.assertFalse(cinema_review.final_video_check(self.config, report)["passed"])
            speech.assert_not_called()
        with self.assertRaises(ValueError):
            video.build_video_pack(self.config, topic="选题", platform="../other", offline_only=True)

    def test_caption_timing_follows_speech_boundaries(self):
        shots = [{"narration": "Keep it simple. Try a new angle."} for _ in range(5)]
        cues = [{"duration_s": 6, "words": [(0, "Keep"), (.2, "it"), (.5, "simple"), (2, "Try"),
                                            (2.5, "a"), (3, "new"), (4, "angle")]} for _ in shots]
        book = get_playbook("tiktok")
        words = render.timeline(book, shots, cues, "tiktok")
        self.assertAlmostEqual(words[1]["start"], 2 + shots[0]["speech_start"])
        with self.assertRaises(ValueError):
            render.timeline(book, shots, [{"duration_s": 0.4} for _ in shots], "tiktok")

    def test_remotion_local_only_and_bounded_concurrency(self):
        from PIL import Image
        folder = self.root/"node_modules/.bin"
        folder.mkdir(parents=True)
        (folder/"remotion").touch()
        def run(cmd, **kwargs):
            self.assertIn(f"--concurrency={render.overlay_workers()}", cmd)
            self.assertIn(render.overlay_workers(), range(4, 9))
            self.assertIn("--sequence", cmd)
            dest = Path(cmd[4])
            dest.mkdir()
            image = Image.new("RGBA", (80, 100))
            image.putpixel((0, 0), (200, 200, 200, 255))
            image.save(dest/"overlay.png")
            return subprocess.CompletedProcess(cmd, 0)
        with mock.patch.dict(os.environ, {"STUDIO_REMOTION_DIR": str(self.root), "STUDIO_CHROMIUM": "browser"}), \
                mock.patch.object(subprocess, "run", side_effect=run):
            pattern, reason = render._overlay(self.root, {"frames": 1, "width": 80, "height": 100})
        self.assertTrue(pattern)
        self.assertFalse(render._WIDE.locked())
        self.assertFalse(reason)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_real_mix_render_and_movable_landscape_project(self):
        try:
            import numpy as np
            from PIL import Image
        except ImportError:
            self.skipTest("requires Pillow and numpy")
        paths, speech = [], []
        shots = []
        rng = np.random.default_rng(18)
        # Non-musical test noise: exercise both signal inputs without any network or catalog access.
        for i in range(4):
            image = self.root/f"scene{i}.png"
            Image.fromarray(rng.integers(25, 175, (108, 192, 3), dtype=np.uint8)).save(image)
            paths.append(image)
            voice = self.root/f"voice{i}.wav"
            with wave.open(str(voice), "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", ""))
                out.writeframes(rng.integers(-900, 900, (44100, 2), dtype=np.int16).tobytes())
            speech.append(voice)
            shots.append(dict(headline="核对执行计划", scene=i+1, start_s=i, end_s=i+1, duration_s=1,
                              speech_start=i, speech_end=i+1, movement=render._MOVES[i], speed=1))
        captions = [dict(text="核对查询结果", start=i, end=i+1) for i in range(4)]
        spec = get_playbook("bilibili")
        with mock.patch.dict(os.environ, {"STUDIO_REMOTION_DIR": str(self.root/"not-installed")}), \
                mock.patch.object(subprocess, "run", wraps=subprocess.run) as process:
            movie = render.render(self.root, spec, "bilibili", shots, paths, speech, speech[0], captions)
        commands = [" ".join(c.args[0]) for c in process.call_args_list]
        self.assertIn("sidechaincompress", commands[0])
        self.assertIn("loudnorm=I=-14", commands[0])
        self.assertIn("print_format=json", commands[1])
        self.assertIn("alimiter=", commands[2])
        self.assertIn("applied_db", movie["audio"]["mastering"])
        self.assertIn("xfade=", commands[3])
        self.assertIn("ass=overlay.ass", commands[3])
        self.assertEqual(movie["renderer"], "ffmpeg_enhanced")
        self.assertTrue(movie["fallback_reason"])
        probe = cinema_review.probe_video(movie["path"])
        self.assertEqual((probe["width"], probe["height"]), (1920, 1080))
        self.assertEqual((probe["sample_rate"], probe["channels"]), (44100, 2))
        self.assertAlmostEqual(probe["duration_seconds"], 4, delta=.05)
        self.assertAlmostEqual(probe["loudness_lufs"], -14, delta=1.5)
        srt = (self.root/"captions.srt").read_text(encoding="utf-8")
        draft = export_jianying_draft(self.root/"draft", draft_name="测试", visual_paths=paths, durations_s=[1]*4,
                                      audio_path=self.root/"mix.wav", srt_text=srt, width=1920, height=1080)
        moved = Path(draft["draft_dir"]).rename(self.root/"moved")
        doc = json.loads((moved/"draft_content.json").read_text(encoding="utf-8"))
        meta = json.loads((moved/"draft_meta_info.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["draft_id"], doc["id"])
        self.assertEqual(doc["canvas_config"]["ratio"], "16:9")
        tracks = {t["type"]: t["segments"] for t in doc["tracks"]}
        self.assertEqual({k:len(v) for k,v in tracks.items()}, {"video":4, "audio":1, "text":4})
        for kind in ("videos", "audios"):
            for mat in doc["materials"][kind]:
                self.assertTrue(mat["path"].startswith("./assets/"))
                self.assertGreater((moved / mat["path"]).stat().st_size, 0)
        for segment, cue in zip(tracks["text"], parse_srt_cues(srt)):
            self.assertEqual(segment["target_timerange"]["start"], cue["start_us"])
            self.assertLess(segment["clip"]["transform"]["y"], 0)
