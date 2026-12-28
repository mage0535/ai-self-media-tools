"""Portable manual handoffs, single-pass timing and offline OCR/voice compatibility tests."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from content_platform import video_qc_prescreen as qc
from content_platform.studio import media, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.jianying import parse_srt_cues


class ManualVideoTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.config = load_studio_config(workspace_dir=workspace.name, env={})

    def test_seven_account_previews_and_relocatable_timeline(self):
        brands = set()
        accounts = {"douyin_ai", "douyin_pet", "shipinhao", "kuaishou", "bilibili", "youtube_shorts", "tiktok"}
        self.assertEqual(set(video.VIDEO_PLATFORMS), accounts)
        for name in accounts:
            with self.subTest(name=name):
                pack = video.build_video_pack(
                    self.config, topic="观察记录", platform=name, render_video=False, use_edge_tts=False, use_llm=False,
                )
                self.assertEqual(pack["mode"], "manual-handoff")
                self.assertTrue(pack["gate_passed"])
                self.assertFalse(pack["ok"])
                self.assertEqual(pack["files"], [])
                brands.add(pack["brand"])
                self.assertEqual(Path(pack["pack_dir"]).parent.name, name)
                self.assertTrue(Path(pack["cover_path"]).is_file())
                self.assertTrue(Path(pack["outro_path"]).is_file())
                card = Path(pack["paste_card_path"]).read_text(encoding="utf-8")
                self.assertIn(pack["paste_summary"]["title"], card)
                if name in {"youtube_shorts", "tiktok"}:
                    self.assertRegex(pack["paste_summary"]["title"], "[a-zA-Z]+")
                    self.assertRegex(card, "#[A-Za-z]+")
        self.assertEqual(len(brands), len(accounts))

        root = Path(pack["jianying_draft"]["draft_dir"]).rename(Path(pack["pack_dir"]) / "moved")
        raw = (root / "draft_content.json").read_text(encoding="utf-8")
        self.assertNotIn(pack["pack_dir"], raw)
        draft = json.loads(raw)
        meta = json.loads((root / "draft_meta_info.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["draft_id"], draft["id"])
        self.assertEqual(meta["tm_duration"], draft["duration"])
        self.assertEqual(draft["canvas_config"], {"width": 1080, "height": 1920, "ratio": "9:16"})
        self.assertEqual(draft["fps"], 24)
        tracks = {t["type"]: t["segments"] for t in draft["tracks"]}
        self.assertEqual({k: len(t) for k, t in tracks.items()}, {"video": 5, "audio": 1, "text": 3})
        self.assertEqual(tracks["audio"][0]["target_timerange"], {"start": 0, "duration": draft["duration"]})
        for kind, segments in tracks.items():
            materials = {m["id"]: m for m in draft["materials"][kind + "s"]}
            for seg in segments:
                mat = materials[seg["material_id"]]
                if kind == "text":
                    data = json.loads(mat["content"])
                    self.assertEqual(data["styles"][0]["range"], [0, len(data["text"])])
                    self.assertLess(seg["clip"]["transform"]["y"], 0)
                else:
                    self.assertTrue(mat["path"].startswith("./assets/"))
                    self.assertGreater((root / mat["path"]).stat().st_size, 0)
        cues = parse_srt_cues(Path(pack["captions_path"]).read_text(encoding="utf-8"))
        self.assertEqual(cues[0]["start_us"], round(pack["intro_s"] * 1e6))
        self.assertAlmostEqual(draft["duration"] - sum((cues[-1]["start_us"], cues[-1]["duration_us"])),
                               pack["outro_s"] * 1e6, delta=500)
        for i, cue in enumerate(cues):
            target = tracks["text"][i]["target_timerange"]
            self.assertEqual(target["start"], cue["start_us"])
            self.assertAlmostEqual(target["start"], tracks["video"][i + 1]["target_timerange"]["start"], delta=500)

    def test_strategy_lessons_use_different_exercises(self):
        topics = ("用合成数据整理会议纪要", "采购申请表的 AI 脱敏检查", "用公开样例验证 AI 输出的 JSON",
                  "用开源工具定位慢查询", "用模拟工单验证分类规则", "设备巡检记录如何去重")
        scripts = []
        for topic in topics:
            scenes, card = video._copy_for("youtube_shorts", topic, {})
            self.assertIn(topic, card["title"])
            for scene in scenes:
                caption = video._wrap_caption(scene["narration"])
                self.assertNotRegex(caption, r"\n[。？！：；，]")
                self.assertEqual(caption.replace("\n", ""), scene["narration"])
            scripts.append(tuple(s["narration"] for s in scenes))
        self.assertEqual(len(set(scripts)), len(topics))
        pet = video.DEFAULT_PET_IP_PROFILES["tuanzi_orange_cat"]
        resting, _ = video._copy_for("douyin_pet", "为猫咪布置安静的休息区", pet)
        logging, _ = video._copy_for("douyin_pet", "怎样记录猫咪的日常活动", pet)
        self.assertNotEqual(resting, logging)

    def test_llm_script_is_rechecked_and_unavailable_model_uses_offline_copy(self):
        steps = [
            {"headline": "造两条记录", "narration": "先填写两笔虚构的采购单据，把第一份表格的数量留空。"},
            {"headline": "核对数量", "narration": "让工具检查两份表中的采购数量，看看空字段有没有被发现。"},
            {"headline": "保留待核对项", "narration": "把缺少数量的记录转到复核表里，别让它混进已经确认的清单。"},
        ]
        options = dict(topic="采购表复核", platform="douyin_ai", use_llm=True, render_video=False, use_edge_tts=False)
        with mock.patch.object(video, "StudioLLMClient") as cls:
            llm = cls.return_value
            llm.complete.return_value = SimpleNamespace(
                text=json.dumps({"scenes": steps}), provider="unit", model="local",
                input_tokens=10, output_tokens=12, latency_ms=13,
            )
            first = video.build_video_pack(self.config, **options)
            self.assertEqual(first["generation_mode"], "llm")
            self.assertEqual(first["scenes"][0]["narration"], steps[0]["narration"])
            self.assertEqual(first["finops"]["latency_ms"], 13)
            steps[0]["narration"] = "这套做法全网最强，保证每一笔采购清单都能正确处理。"
            llm.complete.return_value.text = json.dumps({"scenes": steps})
            rejected = video.build_video_pack(self.config, **options)
            self.assertEqual(rejected["status"], "blocked")
            self.assertNotIn("pack_dir", rejected)
            llm.complete.return_value = None
            offline = video.build_video_pack(self.config, **options)
            self.assertEqual(offline["generation_mode"], "offline")
            self.assertNotEqual(offline["pack_dir"], first["pack_dir"])
            self.assertIn("造两条记录", Path(first["script_path"]).read_text(encoding="utf-8"))

    def test_unsafe_script_never_reaches_files_or_voice(self):
        topic = "全网最强，保证100%有效"
        with mock.patch.object(video, "synthesize_tts_segments") as voice, mock.patch.object(video, "StudioLLMClient") as llm:
            result = video.build_video_pack(self.config, topic=topic)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["gate_passed"])
        self.assertNotIn(topic, json.dumps(result, ensure_ascii=False))
        self.assertFalse(list(self.config.video_dir.rglob("*")))
        voice.assert_not_called()
        llm.assert_not_called()
        with self.assertRaises(ValueError):
            video.build_video_pack(self.config, topic="正常选题", platform="../bad")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg and ffprobe required")
    def test_single_pass_and_audio_duration(self):
        try:
            import cv2  # noqa: F401
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("needs Pillow and OpenCV")
        buf = BytesIO()
        with wave.open(buf, "wb") as sound:
            sound.setparams((1, 2, 16000, 0, "NONE", ""))
            sound.writeframes((b"\x00\x10" * 19 + b"\x00\xf0" * 19) * 500)

        class Speech:
            def __init__(self, text, voice, *, max_retries):
                self.retries = max_retries

            async def stream(self):
                if self.retries > 0:
                    yield {"type": "audio", "data": buf.getvalue()}

        def detect(image):
            return SimpleNamespace(txts=["测试"], boxes=[[]], scores=[0.91])

        with mock.patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Speech)}), \
                mock.patch.object(qc, "_OCR_ENGINE", detect), \
                mock.patch.object(subprocess, "run", wraps=subprocess.run) as proc:
            pack = video.build_video_pack(self.config, topic="输入三条模拟记录", platform="douyin_ai", use_llm=False)
            commands = [c.args[0] for c in proc.call_args_list if Path(c.args[0][0]).stem == "ffmpeg"]
            self.assertEqual(len(commands), 1)
            graph = commands[0][commands[0].index("-filter_complex") + 1]
            self.assertIn("subtitles=captions.srt", graph)
            self.assertIn("asetpts=N/SR/TB", graph)
            self.assertTrue(pack["ok"], pack["qc"])
            result = qc.prescreen_video(pack["video"]["path"], max_ocr_frames=1)
            self.assertEqual(result["ocr_frames"], 1)
            self.assertEqual(result["ocr_avg_conf"], 0.91)
            self.assertEqual(result["ocr_engine"], "rapidocr")
            with wave.open(pack["tts"]["path"]) as sound:
                self.assertEqual(sound.getnframes(), round(pack["video"]["duration_s"] * 48000))
                self.assertFalse(any(sound.readframes(48000)))

    def test_retry_only_partial_or_empty_audio(self):
        calls = []
        options = []

        class Intermittent:
            def __init__(self, text, voice, *, max_retries, connect_timeout, receive_timeout):
                calls.append(text)
                options.append((max_retries, connect_timeout, receive_timeout))
                self.text = text

            async def stream(self):
                if self.text == "two" and calls.count("two") == 1:
                    yield {"type": "audio", "data": b"partial"}
                    await asyncio.sleep(3)
                elif self.text == "two" and calls.count("two") == 2:
                    yield {"type": "audio", "data": b""}
                else:
                    yield {"type": "audio", "data": self.text.encode()}

        path = self.config.video_dir / "speech.mp3"
        with mock.patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Intermittent)}), \
                mock.patch.object(media, "_TTS_ATTEMPT_SECONDS", 0.12), \
                mock.patch.object(media, "_TTS_RETRY_DELAY", 0), \
                mock.patch.object(media, "probe_duration", return_value=1.2):
            parts = [(text, "voice", 1) for text in ("one", "two", "three")]
            result, cues = media.synthesize_tts_segments(parts, path, keep_segments=True)
        self.assertCountEqual(calls, ["one", "two", "two", "two", "three"])
        self.assertEqual(set(options), {(1, 8, 12)})
        self.assertEqual([Path(p).read_bytes() for p in result["segments"]], [b"one", b"two", b"three"])
        self.assertEqual([c["start"] for c in cues], [0, 1.2, 2.4])

    def test_batch_timeout_cancels_inflight_stream(self):
        stopped = []

        class Slow:
            def __init__(self, text, voice):
                pass

            async def stream(self):
                try:
                    yield {"type": "audio", "data": b"partial"}
                    await asyncio.sleep(3)
                finally:
                    stopped.append(True)

        path = self.config.video_dir / "slow.mp3"
        with mock.patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Slow)}), \
                mock.patch.object(media, "_TTS_BATCH_SECONDS", 0.05):
            result, _ = media.synthesize_tts_segments([("x", "voice", 1)], path, keep_segments=True)
        self.assertEqual(stopped, [True])
        self.assertEqual(result["engine"], "silent_wav_fallback")
        self.assertEqual(list(path.parent.glob("*.mp3")), [])

    def test_voice_legacy_and_empty_stream(self):
        attempts = []
        class OldSpeech:
            def __init__(self, text, voice):
                attempts.append(text)
                self.text = text

            async def stream(self):
                yield {"type": "audio", "data": self.text.encode()}

        with mock.patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=OldSpeech)}), \
                mock.patch.object(media, "_TTS_RETRY_DELAY", 0), \
                mock.patch.object(media, "probe_duration", return_value=2.5):
            path = self.config.video_dir / "test.mp3"
            result, cues = media.synthesize_tts_segments([("一", "a", 1)], path, keep_segments=True)
            self.assertEqual(cues[0]["duration_s"], 2.5)
            self.assertEqual(Path(result["segments"][0]).read_bytes(), "一".encode())
            result, cues = media.synthesize_tts_segments([("", "a", 1)], path, keep_segments=True)
            self.assertEqual(result["engine"], "silent_wav_fallback")
            self.assertNotIn("segments", result)
            self.assertEqual(attempts, ["一", "", "", ""])


class OcrAdapterTests(unittest.TestCase):
    def test_both_engines_and_confidence_filtering(self):
        class Array(list):
            def __bool__(self):
                raise AssertionError("arrays cannot be truth-tested")

        boxes = Array([[], [], []])
        texts = Array(["样本", "低", "无效"])
        scores = Array([0.89, 0.2, float("nan")])

        def new(image):
            return SimpleNamespace(txts=texts, scores=scores, boxes=boxes)

        def old(image):
            return list(zip(boxes, texts, scores)), 0.3

        for name in ("rapidocr", "rapidocr_onnxruntime"):
            modules = {"rapidocr": SimpleNamespace(RapidOCR=lambda: new) if name == "rapidocr" else None,
                       "rapidocr_onnxruntime": SimpleNamespace(RapidOCR=lambda: old)}
            with self.subTest(name=name), mock.patch.dict(sys.modules, modules), \
                    mock.patch.dict(os.environ, {"STUDIO_OCR_MODEL": ""}), mock.patch.object(qc, "_OCR_ENGINE", None):
                out = qc.detect_image_text_signal(Path(__file__))
                self.assertEqual(out["engine"], name)
                self.assertEqual(out["samples"], ["样本"])
                self.assertEqual(out["boxes"], 1)
                self.assertEqual(out["cjk_chars"], 2)
                self.assertEqual(out["avg_conf"], 0.89)
                self.assertGreaterEqual(out["elapsed_s"], 0)
        self.assertEqual(qc._read_ocr(lambda im: (None, None), None, 0.6)[1], [])
        empty = SimpleNamespace(txts=None, scores=None, boxes=None)
        self.assertEqual(qc._read_ocr(lambda im: empty, None, 0.6)[1], [])

    def test_modern_mobile_profile(self):
        module = SimpleNamespace(RapidOCR=mock.Mock(), ModelType=SimpleNamespace(MOBILE="mobile"),
                                 OCRVersion=SimpleNamespace(PPOCRV5="v5"))
        with mock.patch.dict(sys.modules, {"rapidocr": module}), mock.patch.object(qc, "_OCR_ENGINE", None), \
                mock.patch.dict(os.environ, {"STUDIO_OCR_MODEL": "mobile"}):
            self.assertIsNone(qc._get_ocr_engine()[1])
            params = module.RapidOCR.call_args.kwargs["params"]
            self.assertEqual(params["Rec.model_type"], "mobile")
            self.assertEqual(params["Det.model_type"], "mobile")
