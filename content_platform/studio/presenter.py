"""Optional speaking presenter cut-ins via the approved local digital-human gateway.

The gateway owns admission, identity and lip-sync verification. Studio never
wakes hardware, takes another lease, or supplies a user-selected face.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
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
from .accounts import VIDEO
from .voice import local_request

_SOCKET = "STUDIO_PRESENTER_SOCKET"


# Limit verified appearances in the latest ten deliveries, never reserve a slot
# for a failed or unverified clip. English identities need a separate rollout.
_LIMIT = {name: account.presenter_limit for name, account in VIDEO.items() if account.presenter_limit}


def _recent(config, platform):
    path = getattr(config, "db_path", None)
    if not path or not Path(path).is_file():
        return []
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_archives'").fetchone():
            return []
        return [state == "verified" for state, in db.execute("""
            SELECT json_extract(detail,'$.qc.presenter_state') FROM studio_archives
             WHERE platform=? AND json_valid(detail) AND json_extract(detail,'$.archive_status')='verified'
             ORDER BY julianday(json_extract(detail,'$.created_at')) DESC, rowid DESC LIMIT 9""", (platform,))]


def intent(config, platform, topic, choice):
    """Editorial eligibility only. The gateway must still authorize the actual media."""
    from .visual_sync import DEMO, route
    if (platform not in _LIMIT or os.getenv("STUDIO_PRESENTER_ENABLED", "").lower() != "true"
            or not os.getenv(_SOCKET) or not re.fullmatch(r"[\w.-]{1,64}", os.getenv("STUDIO_PRESENTER_ID", ""))
            or route(platform, choice) != DEMO):
        return "none"
    try:
        recent = _recent(config, platform)
    except (OSError, sqlite3.Error):
        return "none"
    if sum(recent) >= _LIMIT[platform]:
        return "none"
    score = 0
    if choice["archetype"] in {"contrarian", "postmortem", "reversal"} or re.search("该不该|值不值|误区|争议|观点", topic):
        score += 3
    if re.search("避坑|职场|汇报|合同|报销|求职|面试|踩坑|沟通|周报", topic):
        score += 2
    if platform in {"shipinhao", "bilibili"}:
        score += 2
    if re.search("信任|责任|风险|核实|被骗|焦虑|误解|隐私|承诺", topic):
        score += 2
    if choice["archetype"] == "walkthrough" or re.search("教程|快捷键|一键|复制|命令|脚本", topic):
        score -= 3
    if re.search("图表|表格|对照表|公式|参数|代码|录屏", topic):
        score -= 3
    if re.search("刚刚|突发|快讯|抢时效|紧急", topic):
        return "none"
    if recent[:2] == [True, True]:
        score -= 2
    return "hook_tail" if score >= 5 else "pip" if score >= 3 else "none"


def _windows(data, fps):
    """Use complete spoken clauses. Never crop a syllable to fill an arbitrary time box."""
    first, last = data["scenes"][0], data["scenes"][-1]
    mode = first.get("presenter_intent")
    if mode not in ("hook_tail", "pip"):
        return []
    clips = []
    for scene, at_start in [(first, True), (last, False)]:
        if not at_start and (mode != "hook_tail" or scene.get("presenter_intent") != mode):
            break
        board = scene["board"]
        if board["route"] != "remotion_demo" or board.get("requires_full_frame") or board.get("kind") in (
                "command", "source_graph", "input_output", "branch", "parameters", "metric", "io", "source"):
            return []
        start, stop = scene["speech_start"], scene["speech_end"]
        marks = [b["end"] for b in scene["beats"] if re.search(r"[。！？!?；;.]\s*$", b["text"])]
        if at_start:
            ends = [t for t in marks if (3 if mode == "hook_tail" else 1.2) <= t - start <= (5 if mode == "hook_tail" else 3)]
            if not ends:
                return []
            stop = ends[0]
        else:
            starts = [t for t in [start, *marks] if 1 <= stop - t <= 4]
            if not starts:
                return []
            start = starts[0]
        a, b = math.ceil(start*fps), math.floor(stop*fps)
        if b - a < fps or (clips and a <= clips[-1][1]) or b/fps > data.get("outro", {}).get("start", math.inf):
            return []
        clips.append((a, b))
    return clips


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


def prepare(data, scratch, fps, *, config=None):
    """Attach all requested clips or none. Only cut times go into browser props."""
    if os.getenv("STUDIO_PRESENTER_ENABLED", "").lower() != "true":
        return dict(state="disabled")
    if data["account"] not in _LIMIT or any(s.get("i2v") for s in data["scenes"]):
        return dict(state="not_applicable")
    identity = os.getenv("STUDIO_PRESENTER_ID", "")
    if not os.getenv(_SOCKET) or not re.fullmatch(r"[\w.-]{1,64}", identity):
        return dict(state="not_configured")
    try:
        control.check()
        if config is not None:
            try:
                # The history may have changed while a reviewed checkpoint was waiting.
                if sum(_recent(config, data["account"])) >= _LIMIT[data["account"]]:
                    return dict(state="frequency_limit")
            except (OSError, sqlite3.Error):
                return dict(state="history_unavailable")
        bounds = _windows(data, fps)
        if not bounds:
            return dict(state="demo_only")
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
