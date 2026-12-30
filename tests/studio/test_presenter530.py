"""Synthetic offline bridge responses only. No identity, cloud service or GPU required."""
import base64
import hashlib
import os
import shutil
import subprocess
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from content_platform.studio import control, presenter


class PresenterTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, STUDIO_PRESENTER_ENABLED="true",
                                    STUDIO_PRESENTER_SOCKET="mock", STUDIO_PRESENTER_ID="example"))
        self.data = dict(account="douyin_ai", width=360, height=640, scenes=[
            dict(speech_start=.5, speech_end=4.5), dict(speech_start=5., speech_end=9.)])
        for scene in self.data["scenes"]:
            scene.update(board=dict(route="remotion_demo", kind="compare"), presenter_intent="hook_tail",
                         beats=[dict(text="先核对来源。", end=scene["speech_end"])])
        with wave.open(str(self.path / "voice_check.wav"), "wb") as voice:
            voice.setparams((2, 2, 44100, 0, "NONE", ""))
            voice.writeframes(b"\x10\x01\x10\x01" * (10*44100))
        self.video = b"sample"
        self.bad = {}
        self.reply = self.enterContext(patch.object(presenter, "local_request", side_effect=self.bridge))

    def bridge(self, endpoint, req, deadline, limit):
        self.assertFalse(req["wake_gpu"] or req["queue"])
        ack = {k: req[k] for k in ("request_id", "presenter_id")}
        if req["op"] == "readiness":
            self.assertNotIn("clips", req)
            return dict(**ack, approved=True, ready=True, busy=False)
        self.assertEqual("speak", req["op"])
        clips = []
        for part in req["clips"]:
            self.assertEqual(part["sha256"], hashlib.sha256(base64.b64decode(part["pcm"])).hexdigest())
            self.assertEqual(96, part["frames"])
            clips.append(dict(mp4=base64.b64encode(self.video).decode(), audio_sha256=part["sha256"],
                              video_sha256=hashlib.sha256(self.video).hexdigest(), identity_verified=True,
                              lip_sync_verified=True, artifact_free=True, sync_offset_ms=15) | self.bad)
        return dict(**ack, approved=True, admitted=True, clips=clips)

    def state(self):
        return presenter.prepare(self.data, self.path, 24)["state"]

    def test_explicit_opt_in_knowledge_only(self):
        with patch.dict(os.environ, STUDIO_PRESENTER_ENABLED="false"):
            self.assertEqual(self.state(), "disabled")
        with patch.dict(os.environ, STUDIO_PRESENTER_ID=""):
            self.assertEqual(self.state(), "not_configured")
        with patch.dict(self.data, account="douyin_pet"):
            self.assertEqual(self.state(), "not_applicable")
        self.data["scenes"][0]["i2v"] = True
        self.assertEqual(self.state(), "not_applicable")
        self.reply.assert_not_called()

    def test_unauthorized_busy_or_timeout_never_sends_audio(self):
        for ack, state in [({"busy": True}, "busy"), (TimeoutError(), "timeout"),
                           (dict(busy=False, approved=False), "not_authorized"),
                           (dict(busy=False, approved=True, presenter_id="other"), "not_authorized")]:
            self.reply.reset_mock()
            self.reply.side_effect = [ack]
            self.assertEqual(self.state(), state)
            self.assertEqual(1, self.reply.call_count)
            self.assertEqual("readiness", self.reply.call_args.args[1]["op"])
            self.assertNotIn("presenter", self.data)

    def test_bad_proofs_reject_both_segments(self):
        for issue in [dict(identity_verified=False), dict(lip_sync_verified=False), dict(sync_offset_ms=100),
                      dict(audio_sha256="tampered"), dict(video_sha256="tampered"), dict(artifact_free=False)]:
            self.bad = issue
            with patch.object(presenter, "_check_video") as check:
                self.assertEqual("invalid_or_unavailable", self.state())
                check.assert_not_called()
            self.assertNotIn("presenter", self.data)

    def test_cancel_not_swallowed(self):
        self.reply.side_effect = control.Cancelled
        with self.assertRaises(control.Cancelled):
            self.state()

    @skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "media tools")
    def test_mock_cut_ins_real_ffmpeg_composite_and_frozen_rejection(self):
        source = self.path / "sample.mp4"
        encode = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i"]
        args = ["-t", "4", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-threads", "1", str(source)]
        subprocess.run(encode + ["color=black:size=256x256:rate=24"] + args, check=True)
        with self.assertRaisesRegex(ValueError, "presenter_frozen"):
            presenter._check_video(source, 24, 96, time.monotonic()+10)
        subprocess.run(encode + ["testsrc2=size=256x256:rate=24"] + args, check=True)
        self.video = source.read_bytes()
        self.assertEqual("verified", self.state())
        self.assertEqual([dict(start=.5, end=4.5), dict(start=5., end=9.)], self.data["presenter"])
        inputs = encode + ["color=black:size=360x640:rate=24:duration=10"]
        graph = []
        track = presenter.composite(inputs, graph, self.data, self.path, 1, "0:v")
        raw = subprocess.run(inputs + ["-filter_complex_threads", "1", "-filter_complex", ";".join(graph),
                             "-map", f"[{track}]", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                             capture_output=True, check=True, timeout=15).stdout
        size = 360*640
        self.assertEqual(len(raw), size*240)
        for frame, visible in [(0, False), (30, True), (111, False), (192, True), (220, False)]:
            centre = frame*size + 368*360+77
            self.assertEqual(max(raw[centre-20:centre+20]) > 0, visible)
