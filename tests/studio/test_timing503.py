"""A simulated wall clock, local byte fixtures and no live endpoints."""
import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import comfy_client, gpu_worker, motion_review, poster, shoot
from content_platform.studio.config import load_studio_config


class Clock:
    now = 100

    def sleep(self, duration):
        self.now += duration

    def monotonic(self):
        return self.now


class TimingTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cfg = load_studio_config(workspace_dir=self.root, env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_COMFY_URL": "http://localhost:12345"})
        self.clock = Clock()
        for module in (gpu_worker, comfy_client, shoot, poster):
            self.enterContext(patch.object(module, "time", self.clock))
        self.gpu = gpu_worker.Session(self.cfg)
        self.gpu.deadline = self.clock.now + 1980
        self.gpu._live = lambda: self.gpu.deadline - self.clock.now
        self.gpu.check = lambda: None
        self.gpu.client = comfy_client.ComfyClient(self.cfg, deadline=self.gpu.deadline - 60)
        self.gpu.client._checked = True
        self.addCleanup(gpu_worker.CURRENT.reset, gpu_worker.CURRENT.set(self.gpu))
        self.enterContext(patch.object(poster, "vision_route", return_value=defaultdict(str)))
        accepted = dict(image_observed=True, natural_anatomy=True, matches_action=True, consistent_identity=True,
                        dimensions=dict(anatomy=9, action=9, continuity=9))
        self.enterContext(patch.object(poster, "_parse_responses_body", return_value=[json.dumps(accepted)]))
        self.enterContext(patch.object(motion_review, "_frames", return_value=(b"strip", {})))
        self.enterContext(patch.object(comfy_client, "_check_movie"))
        self.enterContext(patch.object(comfy_client, "_png", return_value=b"frame"))
        self.jobs = []
        self.enterContext(patch.object(self.gpu.client, "_request", side_effect=self.comfy))

    def comfy(self, route, payload=None, **kwargs):
        if route == "/upload/image":
            self.clock.sleep(1)
            return dict(name=payload.split(b'filename="')[1].split(b'"')[0].decode(), type="input", subfolder="")
        if route == "/prompt":
            self.jobs.append(payload["prompt_id"])
            self.prefix = payload["prompt"]["10"]["inputs"]["filename_prefix"]
            return {"prompt_id": self.jobs[-1]}
        if route.startswith("/history/"):
            self.clock.sleep(90)
            result = dict(filename=self.prefix + "_00001_.mp4", type="output", subfolder="")
            return {self.jobs[-1]: {"status": dict(completed=True, status_str="success"),
                                    "outputs": {"10": {"images": [result]}}}}
        if route.startswith("/view?"):
            self.clock.sleep(1)
            return b"fixture"
        self.assertEqual(route, "/history")
        return {}

    def film(self, account):
        root = self.root / str(account)
        root.mkdir()
        scenes = [dict(i2v=True, narration="Raise the cup", motion_prompt="Raise the cup.",
                       negative_prompt="static") for _ in range(2)]

        def draw(session, index, number, frames):
            self.clock.sleep(20)
            path = root / f"{index}.png"
            path.write_bytes(bytes([index, number]))
            scenes[index].update(start_pose_verified=True, start_frame_sha256=shoot._digest(path))
            return path

        return shoot.Film(dict(pack_dir=str(root), aspect="9:16", scenes=scenes), draw)

    def test_slow_second_review_does_not_terminate_twelve_other_actions(self):
        packets = []

        def review(*args, data, timeout, **kwargs):
            self.assertLessEqual(timeout, 18)
            packets.append(data)
            if len(packets) == 2:
                self.clock.sleep(18)
                raise TimeoutError()
            self.clock.sleep(17 if len(packets) == 3 else 3)
            return b"fixture"

        films = [self.film(i) for i in range(7)]
        with patch.object(poster, "http_fetch", side_effect=review):
            # Keep this shared fake clock serial. Real overlap has separate wall-clock tests.
            shoot.run_rounds(self.gpu, films, pipeline=False)
        self.assertEqual(len(self.jobs), 14)
        self.assertEqual(len(packets), 15)
        self.assertEqual(packets[1], packets[2])
        self.assertIsNone(gpu_worker.SHOT.get())
        for index, film in enumerate(films):
            self.assertEqual(film.result(), (2, 9))
            timings = gpu_worker.telemetry(film.pack)
            self.assertEqual(timings["gpu_inference_s"], 180)
            self.assertEqual(timings["gpu_transfer_s"], 4)
            self.assertEqual(timings["vlm_review_s"], 41 if index == 1 else 6)
            self.assertEqual(film.seconds, 40 + sum(timings.values()))

    def test_repeated_network_failure_never_resubmits_motion(self):
        film = self.film(0)

        def fail(*args, timeout, **kwargs):
            self.clock.sleep(timeout)
            raise TimeoutError()

        with patch.object(poster, "http_fetch", side_effect=fail) as request:
            shoot.run_rounds(self.gpu, [film])
        self.assertEqual(film.error, "motion_review_failed")
        self.assertEqual(request.call_count, 4)  # two HTTP tries, then one re-audit of the same file
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(len(list(film.root.glob("*.mp4"))), 1)
        self.assertEqual(film.pack["vlm_review_s"], 78)

    def test_protected_shots_and_cleanup_limit_audit(self):
        timing = gpu_worker.ShotTiming(reserved=120)
        self.addCleanup(gpu_worker.SHOT.reset, gpu_worker.SHOT.set(timing))
        sample = self.root / "pixels.png"
        sample.write_bytes(b"fixture")
        self.gpu.deadline = self.clock.now + 60 + timing.reserved + 4
        with patch.object(poster, "http_fetch", return_value=b"fixture") as fetch:
            poster._visual(self.cfg, sample, "audit", "fixture")
            self.assertEqual(fetch.call_args.kwargs["timeout"], 4)
            self.clock.sleep(4)
            with self.assertRaisesRegex(ValueError, "vision_deadline"):
                poster._visual(self.cfg, sample, "audit", "fixture")
            self.assertEqual(fetch.call_count, 1)

    def test_tight_window_includes_cold_review_observation(self):
        budget = gpu_worker.RenderBudget(self.gpu)
        budget.record("motion", 95, gpu_worker.ShotTiming(0, 90, 2, 3))
        budget.record("motion", 130, gpu_worker.ShotTiming(0, 90, 2, 38))
        self.gpu.deadline = self.clock.now + 1227
        self.assertEqual(budget.estimate("motion"), 95)
        self.assertTrue(budget.admit(0, 12, "motion", extra=False))
        self.assertFalse(budget.admit(0, 12, "motion", extra=True))

    def test_non_gpu_queue_is_bounded_and_no_redirects(self):
        sample = self.root / "strip"
        sample.write_bytes(b"fixture")
        self.addCleanup(gpu_worker.CURRENT.reset, gpu_worker.CURRENT.set(None))
        with patch.object(poster._LIMIT, "acquire", return_value=False) as claim:
            with self.assertRaisesRegex(ValueError, "vision_transport_rejected"):
                poster._visual(self.cfg, sample, "review", "fixture")
            self.assertTrue(all(0 < c.kwargs["timeout"] <= 45 for c in claim.call_args_list))
        for url in ("https://example.invalid/responses", "file://localhost/responses"):
            with self.assertRaisesRegex(ValueError, "local_codex"):
                poster.http_fetch(url, data=b"", headers={}, timeout=1)


class StreamingTests(TestCase):
    def test_two_trickling_responses_release_both_slots(self):
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        arrived = threading.Barrier(2)
        closed = threading.Barrier(3)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                arrived.wait(2)
                try:
                    for _ in range(300):
                        self.wfile.write(b": keep-alive\n\n")
                        time.sleep(.015)
                except OSError:
                    closed.wait(2)

        server = self.enterContext(ThreadingHTTPServer(("localhost", 0), Handler))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        route = defaultdict(str, base_url=f"http://localhost:{server.server_port}/responses")
        self.enterContext(patch.object(poster, "vision_route", return_value=route))
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "sample"
        path.write_bytes(b"fixture")

        def read():
            gpu = type("Session", (), {"deadline": time.monotonic() + 60.55})
            ctx = gpu_worker.CURRENT.set(gpu)
            try:
                with self.assertRaisesRegex(ValueError, "vision_deadline"):
                    poster._visual(None, path, "review", "fixture")
            finally:
                gpu_worker.CURRENT.reset(ctx)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(read) for _ in range(2)]
            for future in futures:
                future.result(timeout=2)
        closed.wait(2)
        for _ in range(2):
            self.assertTrue(poster._LIMIT.acquire(blocking=False))
            self.addCleanup(poster._LIMIT.release)
