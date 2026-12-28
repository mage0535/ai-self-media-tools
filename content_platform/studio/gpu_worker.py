"""One renewable, watchdog-compatible lease for an entire Studio batch.

A shutdown lease is NOT an admission lock. The private control adapter must
also certify and hold exclusive admission at the actual inference worker.
"""
from __future__ import annotations

import http.client
import math
import json
import os
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from .runtime import atomic_write_text, is_loopback_host

CURRENT = ContextVar("studio_render_session", default=None)
FIELDS = ("render_backend", "i2v_shots_count", "vlm_motion_score", "gpu_elapsed_s",
          "gpu_cost_cny", "gpu_fallback_reason", "gpu_images_count")


def telemetry(source):
    return {k: source[k] for k in FIELDS if k in source}


def metrics(seconds=0, *, shots=0, score=None, reason="", images=0):
    return dict(render_backend="digital_24g_wan22" if shots else
                ("digital_24g_t2i" if images else "v42_fallback"),
                i2v_shots_count=shots, vlm_motion_score=score, gpu_images_count=images,
                gpu_elapsed_s=round(seconds, 3), gpu_cost_cny=round(seconds * 2.05 / 3600, 5),
                gpu_fallback_reason=reason)


class Unavailable(Exception):
    """Only fixed reason codes may reach receipts."""


def _local(url):
    addr = urlsplit(url)
    return (addr.scheme == "http" and addr.hostname and is_loopback_host(addr.hostname)
            and addr.port and not any((addr.path, addr.query, addr.fragment, addr.username, addr.password)))


def _idle(config):
    try:
        addr = urlsplit(config.gpu_avatar_url)
        conn = http.client.HTTPConnection(addr.hostname, addr.port, timeout=3)
        try:
            conn.request("GET", "/health")
            response = conn.getresponse()
            if response.status != 200:
                raise Unavailable("avatar_busy_or_unknown")
            data = json.loads(response.read(65536))
        finally:
            conn.close()
        if (isinstance(data, dict) and not data.get("error") and not data.get("errors")
                and data.get("ok", True) is True and data.get("busy") is False
                and type(data.get("active_jobs")) is int and data["active_jobs"] == 0):
            return
    except (OSError, TypeError, ValueError, http.client.HTTPException):
        pass
    raise Unavailable("avatar_busy_or_unknown")


@contextmanager
def _locked(path, wait=5):
    import fcntl
    cutoff = time.monotonic() + wait
    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+") as f:
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= cutoff:
                    raise Unavailable("lock_busy") from None
                time.sleep(.1)
        yield


def _foreign(directory, own):
    for path in directory.glob("*.json"):
        if path == own or path.name.startswith("."):
            continue
        try:
            if path.is_symlink() or not path.is_file():
                return True
            expiry = json.loads(path.read_bytes())["expires_at"]
            if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry > time.time():
                return True
        except FileNotFoundError:
            continue
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            return True
    return False


class Session:
    def __init__(self, config):
        self.config = config
        self.lease_id = "studio_" + uuid.uuid4().hex
        self.elapsed = 0
        self.closed = False
        self.started = None
        self.deadline = 0
        self.reason = ""
        self.stop = threading.Event()
        self.client = None
        self.images = 0
        self.reserved = False

    def _control(self, action, expect, timeout=10):
        result = subprocess.run([str(self.config.gpu_control), action, self.lease_id],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        answer = result.stdout.strip()
        if result.returncode or answer not in expect:
            raise Unavailable("control_" + action)
        return answer

    def _refresh(self):
        now = time.time()
        atomic_write_text(self.path, json.dumps(dict(pid=os.getpid(), lease_id=self.lease_id,
                          started_at=self.acquired, updated_at=now, expires_at=now + 90)))
        atomic_write_text(self.config.gpu_activity_file, str(now))

    def _owned(self, *, require_live=True):
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return False
            info = json.loads(self.path.read_bytes())
            return (info["lease_id"] == self.lease_id and info["pid"] == os.getpid()
                    and (not require_live or time.time() < info["expires_at"] <= time.time() + 91))
        except (ValueError, KeyError, TypeError, OSError):
            return False

    def _beat(self):
        while not self.stop.wait(15):
            try:
                with _locked(self.guard):
                    if not self._owned() or time.monotonic() >= self.deadline or _foreign(self.path.parent, self.path):
                        raise Unavailable("budget_or_contention")
                    self._refresh()
                if self.client is not None:
                    self.check()
            except Exception:
                self.reason = "heartbeat_interrupted"
                self.stop.set()
                return

    def _uncertain(self):
        self.reason = "comfy_cancel_unconfirmed"
        self.stop.set()

    def check(self):
        if self.stop.is_set() or time.monotonic() >= self.deadline:
            raise Unavailable("gpu_budget_or_lease")
        if not self._owned() or _foreign(self.path.parent, self.path):
            raise Unavailable("foreign_lease")
        _idle(self.config)
        self._control("check", {b"exclusive"})

    def keyframe(self, *args, **kwargs):
        self.check()
        result = self.client.keyframe(*args, **kwargs)
        self.images += 1
        return result

    def motion(self, *args, **kwargs):
        self.check()
        return self.client.motion(*args, **kwargs)


    def open(self):
        cfg = self.config
        if cfg.gpu_mode != "auto":
            raise Unavailable("off")
        if cfg.gpu_budget_seconds <= 0:
            raise Unavailable("budget")
        if not (cfg.gpu_lease_dir and cfg.gpu_activity_file and cfg.gpu_control
                and _local(cfg.gpu_avatar_url) and _local(cfg.studio_comfy_url)):
            raise Unavailable("not_configured")
        for path in (cfg.gpu_lease_dir, cfg.gpu_activity_file, cfg.gpu_control):
            if not path.is_absolute() or path.resolve() != path:
                raise Unavailable("unsafe_configuration")
        if not cfg.gpu_control.is_file() or cfg.gpu_control.stat().st_mode & 0o022:
            raise Unavailable("unsafe_control")
        from .config import assert_not_in_kmm_dir
        assert_not_in_kmm_dir(cfg.gpu_activity_file, cfg)
        assert_not_in_kmm_dir(cfg.gpu_lease_dir, cfg)
        self.guard = cfg.gpu_lease_dir / ".watchdog.lock"
        self.path = cfg.gpu_lease_dir / (self.lease_id + ".json")
        self._control("preflight", {b"ready"})
        with _locked(self.guard):
            if _foreign(cfg.gpu_lease_dir, self.path):
                raise Unavailable("foreign_lease")
            state = self._control("state", {b"Stopped", b"Running"})
            if state == b"Running":
                _idle(cfg)
            self.acquired = time.time()
            self.started = time.monotonic()
            self.deadline = self.started + cfg.gpu_budget_seconds
            self._refresh()
        self.thread = threading.Thread(target=self._beat, name="studio-lease", daemon=True)
        self.thread.start()
        if state == b"Stopped":
            self._control("start", {b"starting", b"Running"}, timeout=min(20, cfg.gpu_budget_seconds))
        until = min(self.deadline, self.started + 180)
        while time.monotonic() < until and not self.stop.is_set():
            if _foreign(cfg.gpu_lease_dir, self.path):
                raise Unavailable("foreign_lease")
            if self._control("ready", {b"starting", b"ready"}) == b"ready":
                _idle(cfg)
                self.reserved = True
                self._control("reserve", {b"exclusive"})
                self.check()
                from .comfy_client import ComfyClient
                self.client = ComfyClient(cfg, deadline=self.deadline, cancelled=self.stop.is_set,
                                          on_uncertain=self._uncertain)
                return
            self.stop.wait(2)
        raise Unavailable("startup_timeout")

    def close(self):
        if self.started is None or self.closed:
            return
        self.closed = True
        try:
            if self.reserved:
                self._control("release", {b"released"}, timeout=30)
        finally:
            self.stop.set()
            if hasattr(self, "thread") and self.thread.is_alive():
                self.thread.join(8)
            try:
                with _locked(self.guard, wait=15):
                    atomic_write_text(self.config.gpu_activity_file, str(time.time()))
            finally:
                self.elapsed = time.monotonic() - self.started
                if self._owned(require_live=False):
                    self.path.unlink(missing_ok=True)


@contextmanager
def batch_session(config):
    """Do not catch errors from the batch body or replay work on exit."""
    session = Session(config)
    try:
        try:
            session.open()
        except (Unavailable, OSError, ValueError, subprocess.SubprocessError, ImportError) as exc:
            session.reason = str(exc) if isinstance(exc, Unavailable) else "gpu_unavailable"
            session.close()
            session.started = None
        token = CURRENT.set(session if session.client else None)
        try:
            yield session
        finally:
            CURRENT.reset(token)
    finally:
        session.close()
