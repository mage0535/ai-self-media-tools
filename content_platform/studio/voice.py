"""Video speech takes, sample-accurate pause edits and short transition effects."""
from __future__ import annotations

import base64
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import struct
import subprocess
import time
import wave

from . import control

_RATE = 24000
_LOCAL = ("indextts", "cosyvoice")
ENGINES = ("edge-tts-concurrent", *_LOCAL)


def _profile(index, total, text, rate):
    # Small changes around the account rate preserve the original voice.
    opening = index == 0
    question = any(q in text for q in "？?")
    closing = index == total - 1
    change = 2 if opening else -2 if closing else 1 if index % 2 else 0
    speed = min(14, max(-14, int(rate.rstrip("%")) + change))
    pitch = 3 if opening or question else -2 if closing else 0
    return {"rate": f"{speed:+d}%", "pitch": f"{pitch:+d}Hz"}


def local_request(endpoint, request, deadline, limit=4_000_000):
    """One bounded JSON line each way over a private Unix socket, never over HTTP."""
    path = Path(os.environ[endpoint])
    info = path.lstat()
    trusted = (0, os.getuid())
    if (not path.is_absolute() or path.resolve() != path or not stat.S_ISSOCK(info.st_mode)
            or info.st_uid not in trusted or info.st_mode & 0o002):
        raise ValueError("voice_endpoint")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(max(0, deadline - time.monotonic()))
        connection.connect(str(path))
        _, uid, _ = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid not in trusted:
            raise ValueError("voice_peer")
        connection.sendall(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        buf = bytearray()
        while len(buf) < limit:
            control.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            connection.settimeout(min(.5, remaining))
            try:
                chunk = connection.recv(min(65536, limit - len(buf)))
            except TimeoutError:
                continue
            if not chunk:
                break
            buf.extend(chunk)
            if buf.endswith(b"\n"):
                try:
                    return json.loads(buf)
                except RecursionError as exc:
                    raise ValueError("bridge_nesting") from exc
    raise ValueError("voice_reply")


def _cpu_take(engine, segments, profiles, dst):
    voice = os.environ["STUDIO_TTS_VOICE_ID"]
    if not re.fullmatch(r"[\w.-]{1,64}", voice):
        raise ValueError("voice_profile")
    deadline = time.monotonic() + 18
    pieces, cues = [], []
    for i, ((text, _, _), profile) in enumerate(zip(segments, profiles, strict=True)):
        control.check()
        response = local_request("STUDIO_TTS_SOCKET", dict(
                               engine=engine, voice_id=voice, text=text, **profile,
                               format="s16le", sample_rate=_RATE, channels=1, cpu_only=True,
                               wake_gpu=False, word_boundaries=True), deadline)
        if (response["engine"] != engine or response["voice_id"] != voice
                or response["approved"] is not True or response["cpu_only"] is not True
                or response["sample_rate"] != _RATE or response["channels"] != 1
                or response["format"] != "s16le"):
            raise ValueError("voice_contract")
        pcm = base64.b64decode(response["pcm"], validate=True)
        words = [(float(t), w) for t, w in response["words"]]
        duration = len(pcm) / (2 * _RATE)
        if (not words or not 0 < duration <= 45 or len(pcm) % 2
                or any(not 0 <= t < duration or not w for t, w in words)
                or any(a[0] >= b[0] for a, b in zip(words, words[1:]))
                or _lex("".join(w for _, w in words)) != _lex(text)):
            raise ValueError("voice_timing")
        path = dst.with_name(f"{dst.stem}_cpu_{i}.wav")
        cue = _trim(pcm, words, text, path)
        if not cue["words"]:
            raise ValueError("voice_timing")
        cues.append(cue)
        pieces.append(str(path))
    return dict(ok=True, engine=engine, segments=pieces), _positioned(cues)


def _lex(text):
    return re.sub(r"\W+", "", text).casefold()


def _positioned(cues):
    cursor = 0.
    for cue in cues:
        cue.update(start=cursor, end=cursor+cue["duration_s"])
        cursor = cue["end"]
    return cues


def synthesize(config, edge, segments, out, rate):
    """Use one engine for the whole take. A failed bridge never mixes voices."""
    from .media import _TTS_BATCH_SECONDS
    start = time.monotonic()
    profiles = [_profile(i, len(segments), s[0], rate) for i, s in enumerate(segments)]
    engine = getattr(config, "tts_engine", "auto")
    fallback = False
    if engine in _LOCAL and all(s[1].startswith("zh-") for s in segments):
        try:
            return _cpu_take(engine, segments, profiles, out)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            fallback = True
    control.check()
    speech, cues = edge(segments, out, use_edge_tts=True, keep_segments=True, rate=rate,
                        prosody=profiles, budget_s=max(0, _TTS_BATCH_SECONDS - (time.monotonic() - start)))
    if fallback:
        speech["fallback"] = "local_voice_unavailable"
    return speech, cues


def verified_take(config, spec, pack, record):
    """Check the actual take, without exporting a private voice ID as an Edge voice."""
    engine = pack["tts"].get("engine", "edge-tts-concurrent")
    if record["voice"] != pack["voice"] or record["voice"] != pack["tts"]["voice"]:
        return False
    if engine == "edge-tts-concurrent":
        return record["voice"] == spec["voice"]
    speech = record["audio"].get("speech") or []
    return (engine in _LOCAL and engine == getattr(config, "tts_engine", None)
            and spec["voice"].startswith("zh-") and record["voice"] == "approved-local"
            and not pack["tts"].get("fallback") and len(speech) == len(pack["scenes"]) > 0
            and all(cue.get("engine") == engine and cue.get("alignment") == "word"
                    and cue.get("word_marks", 0) > 0 and cue == scene.get("speech_timing")
                    for cue, scene in zip(speech, pack["scenes"])))


def _trim(pcm, words, text, dest):
    """Delete only sustained quiet samples and map all marks over the very same cuts."""
    import numpy as np
    data = np.frombuffer(pcm, dtype="<i2")
    step = _RATE // 100
    blocks = data[:len(data)//step*step].reshape(-1, step).astype("int32")
    quiet = np.abs(blocks).max(axis=1) <= 100
    if not len(blocks) or quiet.all():
        raise ValueError("empty_voice")
    ranges = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    cuts = []
    for a, b in ranges.tolist():
        if not a and b > 12:  # retain 60 ms before speech
            cuts.append((0, (b - 6)*step))
        elif b == len(blocks) and b - a > 18:
            cuts.append(((a + 9)*step, b*step))
        elif b - a >= 36:
            cuts.append(((a + 10)*step, (b - 10)*step))
    kept = np.ones(len(data), dtype=bool)
    for a, b in cuts:
        kept[a:b] = False
    shortened = data[kept]
    with wave.open(str(dest), "wb") as handle:
        handle.setparams((1, 2, _RATE, 0, "NONE", ""))
        handle.writeframes(shortened.tobytes())
    duration = len(shortened) / _RATE
    def mapped(t):
        position = round(t*_RATE)
        return (position - sum(max(0, min(position, b) - a) for a, b in cuts)) / _RATE

    adjusted = [(mapped(t), w) for t, w in words]
    if (any(not 0 <= t < duration for t, _ in adjusted)
            or any(a[0] >= b[0] for a, b in zip(adjusted, adjusted[1:]))):
        adjusted = []
    return dict(text=text, words=adjusted, duration_s=duration,
                pause_cut_ms=round((len(data) - len(shortened))*1000/_RATE))


def compact_edge(segments, marks, files):
    paths, cues = [], []
    for (text, _, _), words, path in zip(segments, marks, files, strict=True):
        control.check()
        audio = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "mp3", "-i", str(path),
                                "-ac", "1", "-ar", str(_RATE), "-f", "s16le", "pipe:1"],
                               capture_output=True, timeout=10, check=True)
        wav = path.with_suffix(".wav")
        cues.append(_trim(audio.stdout, words, text, wav))
        paths.append(str(wav))
    return {"ok": True, "engine": "edge-tts-concurrent", "segments": paths}, _positioned(cues)


def transition_track(scenes, path, total):
    """Brief non-musical UI sounds at actual cuts, with a bounded mix level."""
    import numpy as np
    rng = np.random.default_rng(530)
    signal = np.zeros(total, dtype=np.float32)
    events = []
    for i, scene in enumerate(scenes[1:]):
        name = ("click", "whoosh", "pop")[i % 3]
        start = round(scene["start_s"] * 44100)
        count = round(44100 * {"click": .035, "whoosh": .17, "pop": .075}[name])
        t = np.arange(count) / count
        noise = rng.uniform(-1, 1, count)
        if name == "click":
            wavelet = noise * np.exp(-10*t)
        elif name == "whoosh":
            wavelet = np.convolve(noise, np.hanning(23), mode="same") * np.sin(math.pi*t)**2
        else:
            wavelet = np.sin(2*math.pi*(52*t - 19*t*t)) * np.exp(-6*t)
        wavelet *= np.minimum(1, 100*t)
        signal[start:start+count] += .07 * wavelet[:max(0, total-start)] / np.max(np.abs(wavelet))
        events.append(dict(kind=name, at_s=round(start/44100, 4)))
    with wave.open(str(path), "wb") as handle:
        handle.setparams((1, 2, 44100, 0, "NONE", ""))
        handle.writeframes((signal*32767).astype("<i2").tobytes())
    return events
