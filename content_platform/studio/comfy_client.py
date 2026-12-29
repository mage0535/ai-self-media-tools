"""Bounded, per-prompt ComfyUI calls through a private loopback tunnel."""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import math
import os
import re
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from . import control, progress
from .config import PolicyViolationError, StudioConfig
from .gpu_worker import SHOT, measure_phase
from .runtime import assert_in_workspace, is_loopback_host

_TEMPLATES = Path(__file__).with_name("workflows")
_VIDEO = "i2v_action_clip"
_LIMIT = 16 * 1024 * 1024
_TRANSIENT_HTTP = (408, 429, 500, 502, 503, 504)
_READ_FAILURES = {"comfy_transport_http_" + str(code) for code in _TRANSIENT_HTTP} | {
    "comfy_transport_" + name for name in (
        "ConnectionError", "ConnectionRefusedError", "ConnectionResetError", "ConnectionAbortedError",
        "RemoteDisconnected", "BrokenPipeError", "IncompleteRead", "OSError",
    )
}

WAN_SIZE = (480, 832)
WAN_FRAMES = 49
WAN_FPS = 16


def wan_steps(*, production=False):
    value = os.environ.get("STUDIO_WAN_STEPS", "4")
    if value not in {"4", "6"} or (production and value != "4"):
        raise ValueError("invalid_wan_steps")
    return int(value)


def wan_stream(stream, expected):
    return (stream["codec_type"] == "video" and stream["codec_name"] == "h264"
            and expected in (WAN_SIZE, WAN_SIZE[::-1])
            and (stream["width"], stream["height"]) == expected
            and int(stream["nb_frames"]) == int(stream["nb_read_frames"]) == WAN_FRAMES
            and Fraction(stream["avg_frame_rate"]) == Fraction(stream["r_frame_rate"]) == WAN_FPS
            and abs(float(stream["duration"]) - WAN_FRAMES / WAN_FPS) < .001)


def _graph(kind, prompt, *, wide, seed, prefix, image="", negative_prompt="", production=False):
    if kind not in {"t2i_keyframe", "t2i_poster", _VIDEO} or not prompt.strip():
        raise ValueError("invalid_comfy_workflow")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("invalid_comfy_seed")
    graph = json.loads((_TEMPLATES / f"{kind}.json").read_bytes())
    graph["5"]["inputs"]["text"] = prompt
    graph["10"]["inputs"]["filename_prefix"] = prefix
    size = graph["7"]["inputs"]
    if wide:
        size["width"], size["height"] = size["height"], size["width"]
    if kind == _VIDEO:
        if not image:
            raise ValueError("missing_motion_input")
        if ((size["width"], size["height"]) != (WAN_SIZE[::-1] if wide else WAN_SIZE)
                or size["length"] != WAN_FRAMES or graph["17"]["inputs"]["fps"] != WAN_FPS):
            raise ValueError("invalid_wan_template")
        # The 16/4 temporal tiles restart the causal decoder every 12 frames,
        # including frame 24. Decode all 13 temporal latents in one window.
        # Keep spatial tiling for memory safety. This does not add output frames.
        graph["9"]["inputs"]["temporal_size"] = 64
        # The low-noise expert continues the same schedule without adding new noise.
        steps = wan_steps(production=production)
        graph["8"]["inputs"].update(steps=steps, start_at_step=0, end_at_step=steps // 2)
        graph["16"]["inputs"].update(steps=steps, start_at_step=steps // 2, end_at_step=steps)
        graph["4"]["inputs"]["image"] = image
        graph["8"]["inputs"]["noise_seed"] = seed
        if negative_prompt:
            graph["6"]["inputs"]["text"] += ", " + negative_prompt
    else:
        graph["8"]["inputs"]["seed"] = seed
        if image:
            # Reuse the approved character frame in latent space, not just its seed.
            graph["11"] = {"class_type": "LoadImage", "inputs": {"image": image}}
            graph["12"] = {"class_type": "ImageScale", "inputs": {
                "image": ["11", 0], "upscale_method": "lanczos", "crop": "center",
                "width": size["width"], "height": size["height"]}}
            graph["7"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["12", 0], "vae": ["3", 0]}}
            graph["8"]["inputs"]["denoise"] = 0.62
    return graph, (size["width"], size["height"])


def _png(raw: bytes, expected=None) -> bytes:
    # Strip EXIF, paths and generation metadata in both directions.
    with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as image:
        if (image.width * image.height > 16_000_000 or min(image.size) < 128
                or getattr(image, "n_frames", 1) != 1
                or expected and (image.format != "PNG" or image.size != expected)):
            raise ValueError("invalid_comfy_image")
        data = io.BytesIO()
        image = image.convert("RGB")
        image.info.clear()
        image.save(data, format="PNG")
        return data.getvalue()


def _check_movie(path, expected, timeout):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
         "-count_frames", "-show_streams", "-of", "json", str(path)],
        capture_output=True, timeout=timeout, check=True)
    stream, = json.loads(result.stdout)["streams"]
    if result.stderr or not wan_stream(stream, expected):
        raise ValueError("invalid_comfy_video")


class ComfyClient:
    """One leased batch. Never start a GPU, retry a submission or cancel another job here."""

    def __init__(self, config: StudioConfig, *, deadline: float, cancelled: Callable[[], bool] | None = None,
                 on_uncertain: Callable[[], None] | None = None,
                 can_settle: Callable[[], bool] | None = None):
        address = urlsplit(config.studio_comfy_url)
        if (config.gpu_mode != "auto" or address.scheme != "http" or not address.hostname
                or not is_loopback_host(address.hostname) or not address.port or address.username is not None
                or address.path not in ("", "/") or address.query or address.fragment):
            raise PolicyViolationError("invalid_comfy_endpoint")
        if not math.isfinite(deadline):
            raise ValueError("invalid_gpu_deadline")
        self.config = config
        self._address = address
        self.deadline = deadline
        self._cancelled = cancelled
        self._checked = False
        self._on_uncertain = on_uncertain
        self._can_settle = can_settle
        self.unconfirmed_job = None

    def _remaining(self):
        if self.unconfirmed_job:
            raise RuntimeError("comfy_cancel_unconfirmed")
        if self._cancelled and self._cancelled():
            raise RuntimeError("comfy_lease_interrupted")
        # Business cancellation does not invalidate the lease: the owner must
        # still be able to cancel this exact prompt and observe its terminal state.
        control.check()
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("gpu_deadline")
        return seconds

    def _read_window(self):
        seconds = self._remaining() - getattr(SHOT.get(), "reserved", 0)
        if seconds <= 0:
            raise RuntimeError("gpu_budget_exhausted")
        return seconds

    def _request(self, route, payload=None, *, content_type="application/json", download=False, cleanup_until=None):
        # A direct connection ignores environment proxies and never follows redirects.
        if cleanup_until is not None and self._can_settle and not self._can_settle():
            raise RuntimeError("comfy_session_closed")
        limit = 4 * _LIMIT if download else 2 * 1024 * 1024
        timeout = cleanup_until - time.monotonic() if cleanup_until is not None else min(30, self._remaining())
        output = download or route.startswith("/history/")
        if output:
            timeout = min(timeout, self._read_window(), 30 if download else 5)
        if timeout <= 0:
            raise TimeoutError("comfy_timeout")
        body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
        try:
            with contextlib.closing(http.client.HTTPConnection(
                    self._address.hostname, self._address.port, timeout=timeout)) as conn:
                conn.request("GET" if body is None else "POST", route, body, {"Content-Type": content_type})
                with conn.getresponse() as response:
                    if response.status in _TRANSIENT_HTTP:
                        raise RuntimeError(f"comfy_transport_http_{response.status}")
                    if response.status != 200:
                        raise RuntimeError("comfy_request_rejected")
                    data = bytearray()
                    while part := response.read1(256 * 1024):
                        if output:
                            remaining = self._read_window()
                            if conn.sock is not None:
                                conn.sock.settimeout(min(timeout, remaining))
                        elif cleanup_until is None:
                            self._remaining()
                        elif time.monotonic() >= cleanup_until:
                            raise TimeoutError("comfy_timeout")
                        data.extend(part)
                        if len(data) > limit:
                            raise RuntimeError("oversize_comfy_response")
                    if response.length:
                        raise RuntimeError("comfy_transport_IncompleteRead")
            if download:
                return bytes(data)
            if route == "/history":
                return
            parsed = json.loads(data)
            if not isinstance(parsed, dict):
                raise RuntimeError("invalid_comfy_response")
            return parsed
        except TimeoutError:
            raise TimeoutError("comfy_timeout") from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise RuntimeError("comfy_transport_" + type(exc).__name__) from None

    def _read_output(self, route, *, download=False, retries=None):
        """Reread the same private history/output. No upload, submit, or lease mutations."""
        phase = "view" if download else "history"
        if retries is None:
            retries = iter(range(2))
        while True:
            self._read_window()
            try:
                result = self._request(route, download=download)
                self._read_window()
                return result
            except (ConnectionError, TimeoutError, RuntimeError) as exc:
                if isinstance(exc, RuntimeError) and str(exc) not in _READ_FAILURES:
                    raise
                cause = "timeout" if isinstance(exc, TimeoutError) else "transport"
                code = f"comfy_{phase}_{cause}"
                attempt = next(retries, None)
                if attempt is None:
                    raise RuntimeError(code) from None
                delay = .25 * 2 ** attempt
                # Client deadline already excludes controller teardown. Protect
                # mandatory shots as well, without extending this batch's lease.
                spare = self._remaining() - getattr(SHOT.get(), "reserved", 0)
                if spare <= delay + (30 if download else 5):
                    raise RuntimeError(code) from None
                progress.emit("comfy", state="read_retry", attempt=attempt + 2, error=code)
                time.sleep(delay)
                self._remaining()

    def _settle(self, job, finished):
        # A cancel acknowledgement is only a dispatch. An unknown ID can be a
        # late submission, so it must never be treated as proof of termination.
        # The host controller tears down the isolated worker at the hard deadline.
        # Do not send a late cleanup call through a recycled tunnel.
        until = min(self.deadline, time.monotonic() + 3)
        if not finished:
            sent = False
            for attempt in range(4):
                if time.monotonic() >= until:
                    break
                if not sent:
                    with contextlib.suppress(OSError, RuntimeError):
                        # A dropped acknowledgement must not consume the entire
                        # window reserved for independent status confirmation.
                        ack = self._request(f"/api/jobs/{job}/cancel", {},
                                            cleanup_until=min(until, time.monotonic() + .6))
                        sent = ack.get("cancelled") is True
                with contextlib.suppress(OSError, RuntimeError):
                    result = self._request(f"/api/jobs/{job}", cleanup_until=min(until, time.monotonic() + .6))
                    if result.get("id") == job:
                        if result.get("status") in ("cancelled", "failed"):
                            return  # Preserve failed/interrupted histories for diagnosis.
                        if result.get("status") == "completed":
                            finished = True
                            break
                if attempt < 3:
                    time.sleep(max(0, min(.25, until - time.monotonic())))
        if finished:
            if time.monotonic() >= until:
                return
            with contextlib.suppress(OSError, RuntimeError):
                self._request("/history", {"delete": [job]}, cleanup_until=until)
        else:
            self.unconfirmed_job = job
            if self._on_uncertain:
                self._on_uncertain()

    def _upload(self, source: Path, prefix: str) -> None:
        path = assert_in_workspace(source, self.config)
        if source.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT:
            raise ValueError("invalid_comfy_reference")
        raw = _png(path.read_bytes())
        name = prefix + ".png"
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                'Content-Type: image/png\r\n\r\n').encode() + raw + f"\r\n--{boundary}--\r\n".encode()
        with measure_phase("gpu_transfer_s"):
            result = self._request("/upload/image", body, content_type=f"multipart/form-data; boundary={boundary}")
        if result.get("name") != name or result.get("subfolder") != "" or result.get("type") != "input":
            raise RuntimeError("comfy_upload_mismatch")

    def _generate(self, kind, prompt, output, wide, seed, source, negative_prompt=""):
        target = assert_in_workspace(output, self.config)
        suffix = ".mp4" if kind == _VIDEO else ".png"
        if Path(output).is_symlink() or target.suffix.lower() != suffix:
            raise ValueError("invalid_comfy_target")
        self._remaining()
        if not self._checked:
            # Require client-chosen IDs and the atomic, per-job cancellation endpoint.
            version = self._request("/system_stats").get("system", {}).get("comfyui_version", "")
            if not re.fullmatch(r"\d+\.\d+\.\d+", version) or tuple(map(int, version.split("."))) < (0, 30, 0):
                raise RuntimeError("unsupported_comfy_version")
            self._checked = True
        key = uuid.uuid4()
        job, prefix = str(key), "studio_" + key.hex
        graph, size = _graph(kind, prompt, wide=wide, seed=seed, prefix=prefix,
                             image=prefix + ".png" if source else "", negative_prompt=negative_prompt, production=True)
        if source:
            self._upload(Path(source), prefix)
        control.check()
        finished = False
        try:
            # Wall time from submission to observed completion, including polling.
            with measure_phase("gpu_inference_s"):
                reply = self._request("/prompt", {"prompt": graph, "prompt_id": job})
                if reply.get("prompt_id") != job or reply.get("node_errors"):
                    raise RuntimeError("comfy_prompt_rejected")
                retries = iter(range(2))
                while True:
                    control.check()
                    history = self._read_output("/history/" + job, retries=retries)
                    if history and set(history) != {job}:
                        raise RuntimeError("comfy_history_mismatch")
                    item = history.get(job)
                    if item is not None:
                        break
                    time.sleep(min(1, self._read_window()))
                status = item["status"]
                if status.get("status_str") != "success" or status.get("completed") is not True:
                    raise RuntimeError("comfy_render_failed")
                finished = True
            files = item["outputs"]["10"]["images"]
            if len(files) != 1:
                raise RuntimeError("unexpected_comfy_output_count")
            name = files[0]["filename"]
            if (files[0].get("type") != "output" or files[0].get("subfolder") != ""
                    or not re.fullmatch(prefix + r"_\d+_" + re.escape(suffix), name)):
                raise RuntimeError("comfy_output_mismatch")
            with measure_phase("gpu_transfer_s"):
                raw = self._read_output("/view?type=output&filename=" + name, download=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
                ready = Path(scratch) / ("checked" + suffix)
                if kind == _VIDEO:
                    ready.write_bytes(raw)
                    _check_movie(ready, size, min(25, self._remaining()))
                else:
                    ready.write_bytes(_png(raw, expected=size))
                self._remaining()
                ready.replace(target)
            return target
        finally:
            # Even when the submit response was lost, we already know the assigned ID.
            # Never use global /interrupt, queue clearing, model eviction or server shutdown.
            self._settle(job, finished)

    def keyframe(self, prompt: str, output: Path, *, wide=False, reference: Path | None = None,
                 poster=False, seed=0) -> Path:
        kind = "t2i_poster" if poster and self.config.gpu_poster_model == "qwen_image" else "t2i_keyframe"
        return self._generate(kind, prompt, output, wide, seed, reference)

    def motion(self, prompt: str, source: Path, output: Path, *, wide=False, seed=0, negative_prompt="") -> Path:
        return self._generate(_VIDEO, prompt, output, wide, seed, source, negative_prompt)
