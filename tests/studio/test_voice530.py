"""Offline CPU speech, Edge fallback, caption and cut-audio checks."""
import base64
import os
import socket
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from content_platform.studio import cinema_render, control, media, voice


class SpeechTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.out = self.path / "take.mp3"
        self.segments = [("查找，来源。", "zh-CN-demo", 0.)] * 2
        self.pcm = np.repeat([0, 400, 0, 450, 0], [4800, 9600, 12000, 9600, 4800]).astype("<i2").tobytes()
        self.reply = dict(voice_id="example", engine="cosyvoice", approved=True, cpu_only=True,
                          format="s16le", sample_rate=24000, channels=1, words=[[.2, "查找"], [1.1, "来源"]],
                          pcm=base64.b64encode(self.pcm).decode())
        self.enterContext(patch.dict(os.environ, STUDIO_TTS_VOICE_ID="example"))

    def test_pause_edit_maps_words_and_same_engine_take(self):
        with patch.object(voice, "local_request", return_value=self.reply) as endpoint:
            result, cues = voice.synthesize(SimpleNamespace(tts_engine="cosyvoice"), None, self.segments,
                                             self.out, "+4%")
        self.assertEqual("cosyvoice", result["engine"])
        for call in endpoint.call_args_list:
            self.assertTrue(call.args[1]["cpu_only"])
            self.assertFalse(call.args[1]["wake_gpu"])
        self.assertEqual(cues[0]["pause_cut_ms"], 550)
        np.testing.assert_allclose([t for t, _ in cues[0]["words"]], [.06, .66])
        self.assertEqual(cues[1]["start"], cues[0]["end"])
        with wave.open(result["segments"][0], "rb") as wav:
            self.assertEqual(cues[0]["duration_s"], wav.getnframes() / wav.getframerate())
        with self.assertRaisesRegex(ValueError, "empty_voice"):
            voice._trim(bytes(48000), [], "", self.out)

    def test_review_binds_real_voice_to_record_and_each_scene(self):
        cfg = SimpleNamespace(tts_engine="cosyvoice")
        spec = dict(voice="zh-CN-demo")
        timing = dict(engine="cosyvoice", alignment="word", word_marks=2)
        pack = dict(voice="approved-local", tts=dict(engine="cosyvoice", voice="approved-local"),
                    scenes=[dict(speech_timing=timing)])
        record = dict(voice="approved-local", audio=dict(speech=[timing]))
        self.assertTrue(voice.verified_take(cfg, spec, pack, record))
        self.assertFalse(voice.verified_take(SimpleNamespace(), spec, pack, record))
        self.assertFalse(voice.verified_take(cfg, spec, pack, dict(record, voice=spec["voice"])))
        self.assertFalse(voice.verified_take(cfg, spec, pack, dict(record, audio=dict(speech=[]))))
        self.assertFalse(voice.verified_take(cfg, spec, pack, dict(record, audio=dict(
            speech=[dict(timing, engine="indextts")]))))
        pack.update(voice=spec["voice"], tts=dict(engine="edge-tts-concurrent", voice=spec["voice"]))
        record.update(voice=spec["voice"], audio=dict(speech=[dict(timing, engine="edge-tts-concurrent")]))
        self.assertTrue(voice.verified_take(cfg, spec, pack, record))
        self.assertFalse(voice.verified_take(cfg, dict(voice="zh-Other"), pack, record))

    def test_bad_bridge_returns_entire_take_to_edge(self):
        for issue in [TimeoutError(), dict(approved=False), dict(cpu_only=False), dict(words=[[0, "错音"]]),
                      dict(voice_id="other"), dict(words=[[.8, "查找"], [.5, "来源"]])]:
            reply = self.reply | issue if isinstance(issue, dict) else issue
            edge = Mock(return_value=({}, []))
            with patch.object(voice, "local_request", side_effect=[self.reply, reply]):
                result, _ = voice.synthesize(SimpleNamespace(tts_engine="cosyvoice"), edge, self.segments,
                                              self.out, "+4%")
            self.assertEqual("local_voice_unavailable", result["fallback"])
            self.assertEqual(self.segments, edge.call_args.args[0])
            self.assertLess(edge.call_args.kwargs["budget_s"], media._TTS_BATCH_SECONDS)

    def test_english_and_auto_never_contact_bridge(self):
        for engine, locale in [("cosyvoice", "en-US-voice"), ("auto", "zh-CN-voice")]:
            with patch.object(voice, "local_request") as endpoint:
                voice.synthesize(SimpleNamespace(tts_engine=engine), Mock(return_value=({}, [])),
                                 [("hello", locale, 0)], self.out, "+0%")
                endpoint.assert_not_called()

    def test_cancellation_propagates(self):
        with patch.object(voice, "local_request", side_effect=control.Cancelled), self.assertRaises(control.Cancelled):
            voice.synthesize(SimpleNamespace(tts_engine="indextts"), None, self.segments, self.out, "+4%")

    def test_bridge_rejects_public_socket(self):
        dest = self.path / "local.sock"
        with socket.socket(socket.AF_UNIX) as server, patch.dict(os.environ, STUDIO_TTS_SOCKET=str(dest)):
            server.bind(str(dest))
            dest.chmod(0o666)
            with self.assertRaisesRegex(ValueError, "voice_endpoint"):
                voice.local_request("STUDIO_TTS_SOCKET", {}, 1)

    def test_edge_requests_marks_and_varies_prosody(self):
        calls = []

        class MockSpeech:
            def __init__(self, text, voice, *, rate, pitch, boundary):
                calls.append((rate, pitch, boundary))

            async def stream(self):
                yield {"type": "audio", "data": b"MP3"}
                yield {"type": "WordBoundary", "text": "查找", "offset": 2_000_000}
                yield {"type": "WordBoundary", "text": "来源", "offset": 11_000_000}

        with patch.dict(sys.modules, edge_tts=SimpleNamespace(Communicate=MockSpeech)), \
                patch.object(media, "probe_duration", return_value=1.7), \
                patch.object(voice.subprocess, "run", return_value=SimpleNamespace(stdout=self.pcm)):
            result, cues = voice.synthesize(SimpleNamespace(), media.synthesize_tts_segments, self.segments,
                                             self.out, "+4%")
        self.assertEqual(result["engine"], "edge-tts-concurrent")
        self.assertCountEqual(calls, [("+6%", "+3Hz", "WordBoundary"), ("+2%", "-2Hz", "WordBoundary")])
        self.assertEqual(cues[-1]["words"][-1], (.66, "来源"))
        self.assertFalse(list(self.path.glob("*.mp3")))

    def test_subtitles_follow_real_boundaries_and_preserve_copy(self):
        text = "你知道，来源在哪？"
        tokens = cinema_render._karaoke(text, 0., 6., {0: 0, 1: .4, 3: 2., 5: 4.}, 0, 0, False)
        self.assertEqual([t["word"] for t in tokens], ["你", "知道", "来源", "在哪"])
        cues = list(cinema_render._beats(tokens, 6.))
        self.assertEqual("".join(c["text"] for c in cues), text)
        self.assertTrue(all(c["end"]-c["start"] <= 3.5 for c in cues))
        self.assertEqual(next(t["start"] for t in tokens if t["word"].startswith("来")), 2.)

    def test_ui_track_contains_only_short_cut_bursts(self):
        dest = self.path / "ui.wav"
        events = voice.transition_track([dict(start_s=i) for i in range(4)], dest, 44100*4)
        self.assertEqual([e["kind"] for e in events], ["click", "whoosh", "pop"])
        with wave.open(str(dest), "rb") as wav:
            pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(4, -1)
        self.assertFalse(pcm[0].any())
        self.assertTrue(all(row[:1000].any() and not row[8000:].any() for row in pcm[1:]))
