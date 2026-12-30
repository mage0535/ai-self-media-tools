"""Private, content-addressed checkpoint fragments for completed Edge segments."""
from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import tempfile
import time
from importlib import metadata
from pathlib import Path

from ..asset_cache import build_cache_key
from .runtime import assert_in_workspace


def signature(config, compiler):
    try:
        version = metadata.version("edge-tts")
    except metadata.PackageNotFoundError:
        version = "unavailable"
    # Only hashes leave the private workspace. Increment the authorization revision
    # to invalidate all fragments after a rights change even for the same voice.
    return build_cache_key("asset", {
        "revision": "speech-v1", "rules": compiler.rules, "dictionary": compiler.revision, "edge": version,
        "configured": getattr(config, "tts_engine", "auto"),
        "voice_id": os.getenv("STUDIO_TTS_VOICE_ID", ""),
        "rights": os.getenv("STUDIO_TTS_AUTHORIZATION_REVISION", ""),
    })


class Segments:
    """One immutable audio+timing record per key, never copied into a delivery."""
    MAX = 2_000_000
    DAYS = 14

    def __init__(self, config, compiler, platform, plans, parts):
        self.root = None
        self.hits = [False] * len(parts)
        self.attempts = [0] * len(parts)
        self.keys = []
        if not getattr(config, "workspace_dir", None):
            return
        root = Path(config.workspace_dir).expanduser().resolve() / ".speech-cache"
        if root.is_symlink() or assert_in_workspace(root, config) != root:
            raise ValueError("speech_cache_boundary")
        try:
            root.mkdir(parents=True, mode=0o700, exist_ok=True)
            st = root.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                return
        except OSError:
            return
        self.root = root
        policy = signature(config, compiler)
        for (speech, voice, _), plan in zip(parts, plans, strict=True):
            self.keys.append(build_cache_key("asset", dict(
                policy=policy, provider="edge", platform=platform, speech=speech, voice=voice,
                display=plan["text"], rate=plan["rate"], pitch=plan["pitch"], pause=plan["pause_after_ms"])))

    def report(self):
        return dict(hits=self.hits, attempts=self.attempts)

    def read(self, i):
        if not self.root:
            return None
        key = self.keys[i]
        try:
            f = self.root / key
            info = f.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > self.MAX
                    or info.st_uid != os.getuid() or info.st_mode & 0o077
                    or not 0 <= time.time() - info.st_mtime <= self.DAYS * 86400):
                return None
            with os.fdopen(os.open(f, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
                raw = handle.read(self.MAX + 1)
            if len(raw) != info.st_size or raw[:32] != hashlib.sha256(key.encode() + raw[32:]).digest():
                return None
            cues, audio = raw[32:].split(b"\n", 1)
            marks = [(float(t), s) for t, s in json.loads(cues)]
            if not audio or any(not math.isfinite(t) or t < 0 or not isinstance(s, str) for t, s in marks):
                return None
            return marks, audio
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            return None

    def save(self, i, marks, mp3):
        if not self.root:
            return
        key = self.keys[i]
        tmp = None
        try:
            header = json.dumps(marks, allow_nan=False).encode()
            if len(header) + mp3.stat().st_size + 33 > self.MAX:
                return
            payload = header + b"\n" + mp3.read_bytes()
            with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as handle:
                tmp = Path(handle.name)
                handle.write(hashlib.sha256(key.encode() + payload).digest() + payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.root / key)
        except (OSError, ValueError):
            # A full cache must not cause a second network request for valid audio.
            pass
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
