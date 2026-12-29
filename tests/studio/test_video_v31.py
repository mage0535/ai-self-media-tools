"""Speech retry and offline OCR compatibility tests. The v4 video tests cover render and handoff."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from content_platform import video_qc_prescreen as qc
from content_platform.studio import media
from content_platform.studio.config import load_studio_config


class ManualVideoTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.config = load_studio_config(workspace_dir=workspace.name, env={})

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
        self.assertEqual(set(options), {(0, 8, 12)})  # Retry outside the network slot.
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
