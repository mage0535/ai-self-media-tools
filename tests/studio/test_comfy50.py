"""Isolated HTTP and media checks for Studio's private ComfyUI client."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from content_platform.studio.comfy_client import ComfyClient, _graph
from content_platform.studio.config import PolicyViolationError, load_studio_config


def png(size):
    buffer = io.BytesIO()
    Image.new("RGB", size, "orange").save(buffer, format="PNG")
    return buffer.getvalue()


class ComfyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load_studio_config(workspace_dir=self.root, env={"STUDIO_GPU_MODE": "auto",
                                      "STUDIO_COMFY_URL": "http://localhost:12345"})
        self.dest = self.root / "frame.png"

    def client(self):
        return ComfyClient(self.cfg, deadline=time.monotonic() + 30)

    def test_whole_take_decode_without_temporal_seams_or_extra_frames(self):
        for wide in (True, False):
            graph, _ = _graph("i2v_action_clip", "one turn", wide=wide, seed=9,
                              prefix="shot", image="pose.png", production=True)
            decoded = graph["9"]["inputs"]
            self.assertEqual((decoded["tile_size"], decoded["overlap"]), (512, 64))
            frames = graph["7"]["inputs"]["length"]
            self.assertEqual(frames, 49)
            self.assertGreaterEqual(decoded["temporal_size"] // 4, 1 + (frames - 1) // 4)
            self.assertEqual(decoded["samples"], ["16", 0])
            self.assertEqual(graph["17"]["inputs"]["images"], ["9", 0])

    def test_dual_experts_loras_reference_and_aspect(self):
        for wide in (False, True):
            for kind in ("t2i_keyframe", "t2i_poster", "i2v_action_clip"):
                with self.subTest(kind=kind, wide=wide):
                    graph, size = _graph(kind, "orange cat", seed=23, wide=wide, prefix="scene",
                                         image="ref.png", negative_prompt="shaking")
                    self.assertEqual(graph["5"]["inputs"]["text"], "orange cat")
                    for node in graph.values():
                        for edge in node["inputs"].values():
                            if isinstance(edge, list):
                                self.assertIn(edge[0], graph)
                    if kind == "i2v_action_clip":
                        self.assertEqual(size, (832, 480) if wide else (480, 832))
                        self.assertEqual(graph["7"]["inputs"]["length"], 49)
                        self.assertEqual(graph["17"]["inputs"]["fps"], 16)
                        self.assertIn("shaking", graph["6"]["inputs"]["text"])
                        self.assertEqual(graph["4"]["inputs"]["image"], "ref.png")
                        for stage, index in (("high", "8"), ("low", "16")):
                            sample = graph[index]["inputs"]
                            model = graph[sample["model"][0]]["inputs"]
                            adapter = graph[model["model"][0]]["inputs"]
                            unet = graph[adapter["model"][0]]["inputs"]
                            self.assertIn(stage + "_noise", unet["unet_name"])
                            self.assertIn(stage + "_noise", adapter["lora_name"])
                            self.assertEqual(sample["steps"], 4)
                            self.assertEqual((sample["start_at_step"], sample["end_at_step"]),
                                             (0, 2) if stage == "high" else (2, 4))
                            self.assertEqual(sample["cfg"], 1.0)
                            self.assertEqual(model["shift"], 5.0)
                        self.assertEqual(graph["16"]["inputs"]["latent_image"], ["8", 0])
                        self.assertEqual(graph["8"]["inputs"]["end_at_step"], graph["16"]["inputs"]["start_at_step"])
                    else:
                        self.assertEqual(size[0] * (9 if wide else 16), size[1] * (16 if wide else 9))
                        self.assertEqual(graph["7"]["class_type"], "VAEEncode")
                        self.assertLess(graph["8"]["inputs"]["denoise"], 1)
                        self.assertEqual(graph["11"]["inputs"]["image"], "ref.png")
                        self.assertEqual(graph["8"]["inputs"]["steps"], 20 if kind == "t2i_poster" else 8)

    def test_wan_sampling_schedule_is_shared_by_both_experts(self):
        kwargs = dict(seed=23, wide=True, prefix="one", image="ref.png")
        for steps in (4, 6):
            with patch.dict(os.environ, STUDIO_WAN_STEPS=str(steps)):
                graph, _ = _graph("i2v_action_clip", "turn the page", **kwargs)
                for node, start, stop in (("8", 0, steps//2), ("16", steps//2, steps)):
                    values = graph[node]["inputs"]
                    self.assertEqual((values["steps"], values["start_at_step"], values["end_at_step"]),
                                     (steps, start, stop))
                    self.assertEqual((values["cfg"], values["sampler_name"], values["scheduler"]), (1, "euler", "simple"))
                    self.assertEqual(graph[values["model"][0]]["inputs"]["shift"], 5)
                self.assertEqual(graph["9"]["class_type"], "VAEDecodeTiled")
        with patch.dict(os.environ, STUDIO_WAN_STEPS="5"), self.assertRaisesRegex(ValueError, "invalid_wan_steps"):
            _graph("i2v_action_clip", "turn the page", **kwargs)

    def test_private_endpoint_and_workspace_only(self):
        for bad in ("", "http://example.org:1234", "http://localhost", "http://localhost:1234/redirect",
                    "http://localhost:1234?url=x", "http://someone@localhost:1234"):
            with self.assertRaises(PolicyViolationError):
                ComfyClient(replace(self.cfg, studio_comfy_url=bad), deadline=time.monotonic() + 5)
        with self.assertRaises(PolicyViolationError):
            ComfyClient(replace(self.cfg, gpu_mode="off"), deadline=time.monotonic() + 5)
        with self.assertRaises(PolicyViolationError):
            self.client().keyframe("frame", self.root.parent / "outside.png")
        with self.assertRaises(TimeoutError):
            ComfyClient(self.cfg, deadline=time.monotonic()).keyframe("frame", self.dest)

    def test_late_submission_retries_only_scoped_cancel_and_waits_for_terminal_state(self):
        calls = self.serve(lost_submit=["unknown", "pending", "in_progress", "cancelled"])
        client = self.client()
        with patch("time.sleep"), self.assertRaisesRegex(RuntimeError, "comfy_transport"):
            client.keyframe("test", self.dest)
        url = "/api/jobs/" + calls[1][1]["prompt_id"]
        self.assertEqual([c[0] for c in calls], ["/system_stats", "/prompt", url+"/cancel", url,
                                                 url+"/cancel", url, url, url])
        self.assertIsNone(client.unconfirmed_job)
        self.assertFalse(self.dest.exists())

    def test_cancel_ack_never_proves_completion_and_unknown_job_seals_client(self):
        for status in ("pending", "in_progress", "foreign", "unknown"):
            with self.subTest(status=status), patch("time.sleep"):
                calls = self.serve(lost_submit=[status] * 4)
                client = self.client()
                with self.assertRaisesRegex(RuntimeError, "comfy_transport"):
                    client.keyframe("test", self.dest)
                job = calls[1][1]["prompt_id"]
                self.assertEqual(client.unconfirmed_job, job)
                n = len(calls)
                self.assertEqual(n, 10 if status == "unknown" else 7)
                self.assertTrue(all(c[0] in (f"/api/jobs/{job}", f"/api/jobs/{job}/cancel") for c in calls[2:]))
                with self.assertRaisesRegex(RuntimeError, "comfy_cancel_unconfirmed"):
                    client.keyframe("new", self.dest)
                self.assertEqual(len(calls), n)
                self.assertFalse(self.dest.exists())

    def test_lost_cancel_response_reconciles_only_completed_history(self):
        for status in ("completed", "failed", "cancelled"):
            calls = self.serve(lost_submit=[status], lost_cancel=True)
            client = self.client()
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, "comfy_transport"):
                client.keyframe("test", self.dest)
            self.assertIsNone(client.unconfirmed_job)
            self.assertEqual(len(calls), 4 + int(status == "completed"))
            if status == "completed":
                self.assertEqual(calls[-1], ("/history", {"delete": [calls[1][1]["prompt_id"]]}))

    def test_lease_loss_during_inference_cancels_the_submitted_job(self):
        cancelled = threading.Event()
        client = ComfyClient(self.cfg, deadline=time.monotonic() + 30, cancelled=cancelled.is_set)
        operations, submitted = [], []

        def on_request(route, payload=None, **kwargs):
            operations.append(route)
            if route == "/system_stats":
                return {"system": {"comfyui_version": "0.50.0"}}
            if route == "/prompt":
                submitted.append(payload["prompt_id"])
                cancelled.set()
                return {"prompt_id": payload["prompt_id"]}
            if route.startswith("/history/"):
                return {}
            if route.endswith("/cancel"):
                return {"cancelled": True}
            return {"id": route.split("/")[-1], "status": "cancelled"}

        with patch.object(client, "_request", side_effect=on_request):
            with self.assertRaisesRegex(RuntimeError, "comfy_lease_interrupted"):
                client.keyframe("test", self.dest)
        self.assertEqual(len(submitted), 1)
        status = "/api/jobs/" + submitted[0]
        self.assertEqual(operations, ["/system_stats", "/prompt", status + "/cancel", status])
        self.assertFalse(self.dest.exists())

    def test_no_submission_on_old_backend(self):
        client = self.client()
        with patch.object(client, "_request", return_value={"system": {"comfyui_version": "0.20.0"}}) as http:
            with self.assertRaisesRegex(RuntimeError, "unsupported_comfy_version"):
                client.keyframe("test", self.dest)
            self.assertEqual(http.call_count, 1)

    def serve(self, media=None, *, wrong_output=False, lost_submit=None, lost_cancel=False):
        calls = []
        server_jobs = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/upload/image":
                    name = raw.split(b'filename="')[1].split(b'"')[0].decode()
                    calls.append((self.path, name))
                    return self.reply({"type": "input", "name": name, "subfolder": ""})
                body = json.loads(raw)
                calls.append((self.path, body))
                if self.path.endswith("/cancel"):
                    if lost_cancel:
                        return  # Simulate a dropped response.
                    return self.reply({"cancelled": lost_submit[0] != "unknown"})
                if self.path == "/prompt":
                    if lost_submit is not None:
                        return  # Server accepted the bytes, client received no prompt ID.
                    job = body["prompt_id"]
                    node = body["prompt"]["10"]
                    suffix = ".mp4" if node["class_type"] == "SaveVideo" else ".png"
                    prefix = "another" if wrong_output else node["inputs"]["filename_prefix"]
                    server_jobs[job] = {"status": {"status_str": "success", "completed": True},
                                        "outputs": {"10": {"images": [{"type": "output", "subfolder": "",
                                                                       "filename": prefix + "_00001_" + suffix}]}}}
                    return self.reply({"prompt_id": job, "node_errors": {}})
                self.reply({})

            def do_GET(self):
                calls.append((self.path, None))
                if self.path == "/system_stats":
                    return self.reply({"system": {"comfyui_version": "0.50.0"}})
                if self.path.startswith("/api/jobs/"):
                    state = lost_submit.pop(0)
                    if state == "unknown":
                        return self.reply({}, 404)
                    if state == "foreign":
                        return self.reply({"id": "other", "status": "completed"})
                    return self.reply({"id": self.path.split("/")[-1], "status": state})
                if self.path.startswith("/history/"):
                    job = self.path.split("/")[-1]
                    return self.reply({job: server_jobs[job]})
                self.reply(media)

            def reply(self, body, status=200):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("localhost", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.cfg = replace(self.cfg, studio_comfy_url=f"http://localhost:{server.server_port}")
        return calls

    def test_keyframe_upload_and_poster_choice_over_http(self):
        for model, expected in (("z_image", (720, 1280)), ("qwen_image", (1008, 1792))):
            calls = self.serve(png(expected))
            ref = self.root / "subject.png"
            ref.write_bytes(png((320, 480)))
            self.cfg = replace(self.cfg, gpu_poster_model=model)
            result = self.client().keyframe("orange cat", self.dest, reference=ref, poster=True)
            self.assertEqual(result, self.dest)
            self.assertEqual(calls[1][0], "/upload/image")
            self.assertEqual(calls[2][1]["prompt"]["11"]["inputs"]["image"], calls[1][1])
            self.assertEqual(calls[-1], ("/history", {"delete": [calls[2][1]["prompt_id"]]}))
            with Image.open(result) as img:
                self.assertEqual(img.size, expected)

    def test_mismatch_does_not_replace_previous_media(self):
        self.dest.write_bytes(b"keep")
        for wrong in (False, True):
            calls = self.serve(png((320, 180)), wrong_output=wrong)
            with self.assertRaisesRegex((RuntimeError, ValueError), "comfy_output_mismatch|invalid_comfy_image"):
                self.client().keyframe("orange cat", self.dest)
            self.assertEqual(self.dest.read_bytes(), b"keep")
            self.assertEqual(any(c[0].startswith("/view") for c in calls), not wrong)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_49_frame_container_validation(self):
        self.dest.write_bytes(png((1280, 720)))
        fixture = self.root / "fixture.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=832x480:rate=16",
                        "-frames:v", "49", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", str(fixture)],
                       check=True, timeout=30)
        calls = self.serve(fixture.read_bytes())
        out = self.root / "clip.mp4"
        self.assertEqual(self.client().motion("a cat turns", self.dest, out, wide=True), out)
        self.assertEqual(out.read_bytes(), fixture.read_bytes())
        self.assertEqual(calls[2][1]["prompt"]["4"]["inputs"]["image"], calls[1][1])
        with self.assertRaisesRegex(ValueError, "invalid_comfy_video"):
            self.client().motion("a cat turns", self.dest, out, wide=False)
