"""Optional speaking presenter cut-ins via the approved local digital-human gateway.

The gateway owns admission, identity and lip-sync verification. Studio never
wakes hardware, takes another lease, or supplies a user-selected face.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import subprocess
import time
import uuid
import wave

from . import control
from .voice import local_request

_ACCOUNTS = {"douyin_ai", "shipinhao", "bilibili", "youtube_shorts", "tiktok"}
_SOCKET = "STUDIO_PRESENTER_SOCKET"


def _windows(data, fps):
    first, last = data["scenes"][0], data["scenes"][-1]
    start = math.ceil(first["speech_start"] * fps)
    stop = math.floor(last["speech_end"] * fps)
    head = max(start + 3*fps, min(start + 5*fps, round(first["speech_end"] * fps)))
    tail = max(math.ceil(last["speech_start"] * fps), stop - 4*fps)
    if head >= tail or stop - tail < fps or stop / fps > data.get("outro", {}).get("start", math.inf):
        raise ValueError("presenter_window")
    return [(start, head), (tail, stop)]


def _read_audio(path, bounds, fps):
    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) != (44100, 2, 2):
            raise ValueError("presenter_audio")
        for first, last in bounds:
            a, b = (round(t*44100/fps) for t in (first, last))
            wav.setpos(a)
            pcm = wav.readframes(b - a)
            if len(pcm) != (b - a)*4 or not any(pcm):
                raise ValueError("presenter_audio")
            yield dict(frames=last-first, sha256=hashlib.sha256(pcm).hexdigest(),
                       pcm=base64.b64encode(pcm).decode("ascii"))


def _check_video(path, fps, frames, deadline):
    """Validate the actual silent square video, not just bridge metadata."""
    import numpy as np
    flags = ["-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-i", str(path)]
    probe = subprocess.run(["ffprobe", *flags, "-show_entries",
                            "stream=codec_name,width,height,avg_frame_rate,nb_frames,duration", "-of", "json"],
                           capture_output=True, check=True, timeout=max(0, deadline-time.monotonic()))
    stream, = json.loads(probe.stdout)["streams"]
    if (stream["codec_name"] != "h264" or not 256 <= stream["width"] == stream["height"] <= 1080
            or stream["avg_frame_rate"] != f"{fps}/1" or int(stream["nb_frames"]) != frames
            or not abs(float(stream["duration"]) - frames/fps) < .001):
        raise ValueError("presenter_timing")
    decoded = subprocess.run(["ffmpeg", "-nostdin", "-xerror", *flags, "-an", "-vf", "scale=64:64,format=gray",
                              "-frames:v", str(frames+1), "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                             capture_output=True, check=True, timeout=max(0, deadline-time.monotonic()))
    images = np.frombuffer(decoded.stdout, np.uint8).reshape(frames, 64, 64)
    changes = np.diff(images[:, 30:50, 20:44].astype("int16"), axis=0)
    if np.count_nonzero(np.abs(changes).mean(axis=(1, 2)) > .8) < 3:
        raise ValueError("presenter_frozen")


def prepare(data, scratch, fps):
    """Attach both verified clips or neither. Only cut times go into browser props."""
    if os.getenv("STUDIO_PRESENTER_ENABLED", "").lower() != "true":
        return dict(state="disabled")
    if data["account"] not in _ACCOUNTS or any(s.get("i2v") for s in data["scenes"]):
        return dict(state="not_applicable")
    identity = os.getenv("STUDIO_PRESENTER_ID", "")
    if not os.getenv(_SOCKET) or not re.fullmatch(r"[\w.-]{1,64}", identity):
        return dict(state="not_configured")
    try:
        control.check()
        deadline = time.monotonic() + 25
        request = dict(request_id=uuid.uuid4().hex, presenter_id=identity, account=data["account"],
                       wake_gpu=False, queue=False)
        status = local_request(_SOCKET, dict(op="readiness", **request), deadline, limit=8192)
        if status.get("busy") is True:
            return dict(state="busy")
        if (status["busy"] is not False or status["approved"] is not True
                or status["presenter_id"] != identity or status["request_id"] != request["request_id"]
                or status["ready"] is not True):
            return dict(state="not_authorized")
        control.check()
        bounds = _windows(data, fps)
        sounds = list(_read_audio(scratch / "voice_check.wav", bounds, fps))
        response = local_request(_SOCKET, dict(op="speak", **request, fps=fps, clips=sounds,
                                 format="s16le", sample_rate=44100, channels=2), deadline, limit=16_000_000)
        if response.get("busy") is True:
            return dict(state="busy")
        if (response["request_id"] != request["request_id"] or response["presenter_id"] != identity
                or response["admitted"] is not True or response["approved"] is not True):
            return dict(state="not_authorized")
        evidence = []
        for i, (clip, sound) in enumerate(zip(response["clips"], sounds, strict=True)):
            control.check()
            video = base64.b64decode(clip["mp4"], validate=True)
            if (clip["audio_sha256"] != sound["sha256"] or clip["video_sha256"] != hashlib.sha256(video).hexdigest()
                    or clip["identity_verified"] is not True or clip["lip_sync_verified"] is not True
                    or clip["artifact_free"] is not True or not abs(float(clip["sync_offset_ms"])) <= 80):
                raise ValueError("presenter_evidence")
            path = scratch / f"presenter-{i}.mp4"
            path.write_bytes(video)
            _check_video(path, fps, sound["frames"], deadline)
            evidence.append(dict(audio_sha256=sound["sha256"], video_sha256=clip["video_sha256"],
                                 sync_offset_ms=float(clip["sync_offset_ms"])))
        data["presenter"] = [dict(start=a/fps, end=b/fps) for a, b in bounds]
        return dict(state="verified", windows=data["presenter"], clips=evidence)
    except (TimeoutError, subprocess.TimeoutExpired):
        return dict(state="timeout")
    except (OSError, subprocess.SubprocessError, wave.Error, TypeError, ValueError, KeyError,
            AttributeError, OverflowError, EOFError):
        return dict(state="invalid_or_unavailable")


def composite(args, filters, data, scratch, index, prev):
    """Reserve a circular speaking inset away from the caption and disclosure areas."""
    w, h = data["width"], data["height"]
    x, y, diameter = (.76*w, .38*h, .24*h) if w > h else (.1*w, .51*h, .23*w)
    d = 2 * int(diameter / 2)
    for i, window in enumerate(data.get("presenter", [])):
        start, end = window["start"], window["end"]
        args += ["-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0",
                 "-threads", "1", "-i", str(scratch / f"presenter-{i}.mp4")]
        filters += [
            f"[{index+i}:v]scale={d}:{d},setsar=1,format=yuva444p,"
            "geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='if(lt(hypot(X-W/2,Y-H/2),W/2),255,0)',"
            f"setpts=PTS-STARTPTS+{start:.8f}/TB[pip{i}]",
            f"[{prev}][pip{i}]overlay={int(x)}:{int(y)}:repeatlast=0:eof_action=pass:"
            f"enable='gte(t,{start:.8f})*lt(t,{end:.8f})'[speaker{i}]",
        ]
        prev = f"speaker{i}"
    return prev
