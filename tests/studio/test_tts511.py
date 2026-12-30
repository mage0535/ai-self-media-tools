"""Offline speech admission across account workers and independent event loops."""
import asyncio
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import control, media, video
from tests.studio.test_narration501 import reviewed_examples
from content_platform.studio.config import load_studio_config
from content_platform.studio.playbooks import ACCOUNT_SEEDS


class Speech:
    def __init__(self, text, voice):
        self.text = text

    async def stream(self):
        yield {"type": "audio", "data": self.text.encode()}


class SpeechQueueTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sdk = SimpleNamespace(Communicate=Speech)
        self.enterContext(patch.dict(sys.modules, {"edge_tts": self.sdk}))
        self.enterContext(patch.object(media, "probe_duration", return_value=1.5))
        self.enterContext(patch.object(media, "_TTS_RETRY_DELAY", 0))
        self.enterContext(patch.object(media, "_TTS_BATCH_SECONDS", 4))

    def tearDown(self):
        self.assertFalse(media._TTS_WAITERS)
        for _ in range(2):
            self.assertTrue(media._TTS_SLOTS.acquire(blocking=False))
            self.addCleanup(media._TTS_SLOTS.release)
        self.assertFalse(media._TTS_SLOTS.acquire(blocking=False))

    def take(self, name, texts):
        return media.synthesize_tts_segments(
            [(t, "voice", 0.0) for t in texts], self.root / f"{name}.mp3", keep_segments=True)

    def test_four_account_loops_share_two_network_slots_and_preserve_order(self):
        start = threading.Barrier(4, timeout=3)
        counts = Counter()
        active = peak = 0
        lock = threading.Lock()

        class Slow(Speech):
            async def stream(self):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    counts[self.text] += 1
                try:
                    await asyncio.sleep(0.015)
                    yield {"type": "audio", "data": self.text.encode()}
                finally:
                    with lock:
                        active -= 1

        self.sdk.Communicate = Slow

        def account(i):
            start.wait()
            texts = [f"{i}-{j}" for j in range(6 if i == 0 else 5)]
            result, cues = self.take(i, texts)
            self.assertEqual([Path(p).read_text() for p in result["segments"]], texts)
            self.assertEqual([c["start"] for c in cues], [j * 1.5 for j in range(len(texts))])

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(account, range(4)))
        self.assertEqual((active, peak, len(counts), sum(counts.values())), (0, 2, 21, 21))

    def test_cancel_waiter_and_cancel_immediately_after_grant_preserve_fifo(self):
        order = []

        async def wait(i):
            async with media._tts_slot():
                order.append(i)

        async def scenario():
            async with media._tts_slot():
                async with media._tts_slot():
                    pending = [asyncio.create_task(wait(i)) for i in range(5)]
                    await asyncio.sleep(0)
                    self.assertEqual(len(media._TTS_WAITERS), 5)
                    pending[2].cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await pending[2]
                pending[0].cancel()
                async with asyncio.timeout(2):
                    await asyncio.gather(*pending, return_exceptions=True)

        asyncio.run(scenario())
        self.assertEqual(order, [1, 3, 4])

    def test_queue_does_not_spend_stream_time_but_counts_against_batch_deadline(self):
        async def scenario():
            async with media._tts_slot(), media._tts_slot():
                with patch.object(media, "_TTS_BATCH_SECONDS", 0.05):
                    result, _ = await asyncio.to_thread(self.take, "expired", ["late"])
                self.assertEqual(result["tts_issue"]["error"], "tts_batch_timeout")
                self.assertFalse(media._TTS_WAITERS)
                pending = asyncio.create_task(asyncio.to_thread(self.take, "waiting", ["ready"]))
                async with asyncio.timeout(2):
                    while not media._TTS_WAITERS:
                        await asyncio.sleep(0.01)
                await asyncio.sleep(0.16)
                self.assertFalse(pending.done())
            result, _ = await pending
            self.assertEqual(result["engine"], "edge-tts-concurrent")

        with patch.object(media, "_TTS_ATTEMPT_SECONDS", 0.1), patch.object(
                self.sdk, "Communicate", wraps=Speech) as sdk:
            asyncio.run(scenario())
            sdk.assert_called_once()

    def test_workflow_cancel_while_queued_never_reaches_provider(self):
        async def scenario():
            async with media._tts_slot(), media._tts_slot():
                with self.assertRaises(control.Cancelled):
                    await asyncio.to_thread(self.take, "queued", ["one", "two", "three"])
                self.assertFalse(media._TTS_WAITERS)

        with patch.object(control, "check", side_effect=control.Cancelled), patch.object(
                self.sdk, "Communicate", wraps=Speech) as sdk:
            asyncio.run(scenario())
            sdk.assert_not_called()
            self.assertEqual(list(self.root.iterdir()), [])

    def test_workflow_cancel_stops_inflight_audio_without_retry_or_silent_wav(self):
        started = threading.Event()
        closed = []

        class Running(Speech):
            async def stream(self):
                try:
                    started.set()
                    yield {"type": "audio", "data": b"partial"}
                    await asyncio.sleep(3)
                finally:
                    closed.append(self.text)

        def check():
            if started.is_set():
                raise control.Cancelled()

        self.sdk.Communicate = Running
        with patch.object(control, "check", side_effect=check), self.assertRaises(control.Cancelled):
            self.take("cancel", ["inflight"])
        self.assertEqual(closed, ["inflight"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_backoff_releases_slots_and_retries_only_the_failed_part(self):
        calls = []
        with patch.object(media, "_TTS_RETRY_DELAY", 0.4), patch.object(media.random, "uniform", return_value=1):
            self.assertEqual([media._tts_backoff(i) for i in (1, 2, 3)], [0.4, 0.8, 1.6])

        class Drop(Speech):
            async def stream(self):
                calls.append(self.text)
                if self.text == "drop" and calls.count("drop") == 1:
                    yield {"type": "WordBoundary", "text": "discard"}
                    yield {"type": "audio", "data": b"partial"}
                    raise TimeoutError()
                yield {"type": "audio", "data": self.text.encode()}

        self.sdk.Communicate = Drop
        with patch.object(media, "_tts_backoff", return_value=0.1):
            result, cues = self.take("retry", ["drop", "ok", "next"])
        self.assertEqual(calls.count("drop"), 2)
        self.assertLess(calls.index("next"), len(calls) - 1)
        self.assertEqual([Path(p).read_text() for p in result["segments"]], ["drop", "ok", "next"])
        self.assertEqual(cues[0]["words"], [])

    def test_pre_audio_close_releases_slot_before_retrying_only_affected_segment(self):
        tries = []
        class ConnectionClosedBeforeAudio(Exception):
            pass

        class EarlyClose(Speech):
            async def stream(self):
                tries.append(self.text)
                if self.text == "short" and tries.count("short") < 4:
                    raise ConnectionClosedBeforeAudio()
                yield {"type": "audio", "data": self.text.encode()}

        self.sdk.Communicate = EarlyClose
        result, _ = self.take("recover", ["short", "done"])
        self.assertEqual(tries.count("short"), 4)
        self.assertEqual(tries.count("done"), 1)
        self.assertEqual([Path(p).read_text() for p in result["segments"]], ["short", "done"])
        self.assertEqual(media._tts_error(ConnectionClosedBeforeAudio(), "stream"), "tts_closed_before_audio")

    def test_mixed_transport_faults_can_use_only_the_unused_pre_audio_budget(self):
        class ConnectionClosedBeforeAudio(Exception):
            pass
        class ConnectionTimeoutError(TimeoutError):
            pass
        attempts = []
        class Mixed(Speech):
            async def stream(self):
                attempts.append(self.text)
                if self.text == "partial":
                    yield {"type": "audio", "data": b"partial"}
                if attempts.count(self.text) <= 3:
                    if attempts.count(self.text) % 2:
                        raise ConnectionTimeoutError()
                    if self.text == "drop":
                        raise ConnectionClosedBeforeAudio()
                    raise TimeoutError()
                yield {"type": "audio", "data": self.text.encode()}

        self.sdk.Communicate = Mixed
        result, _ = self.take("resume", ["drop"])
        self.assertEqual(Path(result["segments"][0]).read_bytes(), b"drop")
        timed, _ = self.take("empty-stream", ["timeout"])
        self.assertEqual(Path(timed["segments"][0]).read_bytes(), b"timeout")
        denied, _ = self.take("stop", ["partial"])
        self.assertEqual(denied["tts_issue"]["attempt"], 3)
        self.assertNotIn("segments", denied)

    def test_missing_duration_is_a_probe_failure(self):
        with patch.object(media, "probe_duration", return_value=0):
            result, _ = self.take("invalid", ["bad"])
        self.assertEqual(result["tts_issue"], dict(error="tts_probe_failed", scene=1, attempt=3))
        self.assertNotIn("segments", result)
        self.assertFalse(list(self.root.glob("*.mp3")))

    def test_rate_limit_is_redacted_and_blocks_video_before_gpu(self):
        class RateLimited(Exception):
            status = 429

        class Blocked(Speech):
            async def stream(self):
                yield {"type": "audio", "data": b"partial"}
                raise RateLimited("do not echo this response")

        self.sdk.Communicate = Blocked
        config = load_studio_config(workspace_dir=self.root, env={"STUDIO_GPU_MODE": "auto"})
        with self.assertLogs(media._LOG) as messages, patch.object(video.progress, "emit") as emit, \
                patch.object(video.production, "batch_session") as wake, reviewed_examples("kuaishou"):
            pack = video.build_video_pack(config, platform="kuaishou", topic=ACCOUNT_SEEDS["kuaishou"][0])
        self.assertFalse(pack["gate_passed"])
        self.assertEqual(pack["error"], "speech_failed")
        issue = pack["tts_issue"]
        self.assertEqual((issue["error"], issue["attempt"]), ("tts_http_429", 3))
        emit.assert_any_call("tts", platform="kuaishou", state="blocked", **issue)
        self.assertNotIn("do not echo", str(messages.output) + str(pack))
        wake.assert_not_called()

    def test_connection_timeout_is_not_a_probe_or_stream_timeout(self):
        class ConnectionTimeoutError(TimeoutError):
            pass
        self.assertEqual(media._tts_error(ConnectionTimeoutError(), "stream"), "tts_connect_timeout")
