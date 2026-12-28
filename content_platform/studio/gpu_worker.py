"""One renewable, watchdog-compatible lease for an entire Studio batch.

A shutdown lease is NOT an admission lock. The private control adapter must
also certify and hold exclusive admission at the actual inference worker.
"""
from __future__ import annotations

import http.client
import math
import json
import os
import stat
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from statistics import median
from urllib.parse import urlsplit

from . import progress
from .runtime import atomic_write_text, is_loopback_host

CURRENT = ContextVar("studio_render_session", default=None)
SHOT = ContextVar("studio_shot_timing", default=None)
PHASES = ("gpu_inference_s", "gpu_transfer_s", "vlm_review_s")
FIELDS = (*PHASES, "render_backend", "i2v_shots_count", "vlm_motion_score", "gpu_elapsed_s",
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


def _idle(config, *, own_lock=False):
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
                and data.get("ok") is True and type(data.get("active_jobs")) is int):
            if own_lock:
                if (data.get("busy") is True and data["active_jobs"] == 1 and data.get("owner") == "studio"
                        and type(data.get("owner_pid")) is int and data["owner_pid"] == os.getpid()):
                    return
            elif data.get("busy") is False and data["active_jobs"] == 0:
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


@dataclass
class ShotTiming:
    """One scheduler attempt. A review may use only time above the protected reserve."""
    reserved: float
    gpu_inference_s: float = 0
    gpu_transfer_s: float = 0
    vlm_review_s: float = 0


@contextmanager
def measure_phase(field):
    timing = SHOT.get()
    if timing is None:
        yield
        return
    start = time.monotonic()
    try:
        yield
    finally:
        setattr(timing, field, getattr(timing, field) + time.monotonic() - start)


class RenderBudget:
    """Price remaining work independently from network spikes already spent."""
    def __init__(self, session):
        self.session = session
        self.observed = {"image": [], "motion": []}

    def record(self, kind, elapsed, timing=None):
        timing = timing or ShotTiming(0)
        core = max(0, elapsed - timing.vlm_review_s - timing.gpu_transfer_s)
        self.observed[kind].append((core, timing.gpu_transfer_s, timing.vlm_review_s))

    def estimate(self, kind):
        samples = self.observed[kind]
        cold = 42 if kind == "image" else 95
        if not samples:
            return cold
        # The first sample can include model loading. Forecast transfer and
        # broker latency separately. Avoid extrapolating a single network stall
        # over every pending shot before a third warm observation is available.
        if len(samples) == 1:
            return min(sum(samples[0]), cold)
        core, transfer, review = zip(*samples[1:][-6:])
        # Model loading affects computation, not broker latency. Include the
        # first network observation while a single slow review could otherwise
        # set the forecast for the entire remaining batch.
        if len(core) < 3:
            io = min(5, samples[0][1], *transfer)
            vlm = min(20 if kind == "image" else 10, samples[0][2], *review)
        else:
            io, vlm = median(transfer), median(review)
        return max(1, sum(core) / len(core) + io + vlm)

    def reserve(self, frames, motions):
        return frames * self.estimate("image") + motions * self.estimate("motion")

    def admit(self, frames, motions, kind, *, extra):
        if not isinstance(self.session, Session):
            return True
        needed = self.reserve(frames, motions)
        if extra:
            needed += self.estimate(kind)
        return self.session._live() >= needed + 60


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
        self.admission = None
        self.command_lock = threading.Lock()
        self.close_lock = threading.Lock()
        self.cleanup_error = None
        self.watch = None

    def _admit(self, budget):
        import fcntl
        path = self.config.gpu_admission_lock
        # Provisioned once by the host. Never create a second inode on a typo.
        if path.suffix != ".lock" or path in (self.guard, self.config.gpu_control, self.config.gpu_activity_file):
            raise Unavailable("unsafe_configuration")
        stream = os.fdopen(os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK), "r+b")
        try:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022:
                raise Unavailable("unsafe_configuration")
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Unavailable("admission_busy") from None
            self.started = time.monotonic()
            self.acquired = time.time()
            self.deadline = self.started + budget
            payload = dict(owner="studio", pid=os.getpid(), lease_id=self.lease_id,
                           started_at=self.acquired, deadline=self.acquired + budget,
                           monotonic_deadline=self.deadline)
            stream.truncate(0)
            stream.write(json.dumps(payload).encode())
            stream.flush()
            self.admission = stream
        except BaseException:
            stream.close()
            raise

    def _live(self):
        if self.stop.is_set():
            raise Unavailable(self.reason or "gpu_budget_or_lease")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.reason = "gpu_batch_timeout_capped"
            self.stop.set()
            raise Unavailable(self.reason)
        try:
            stat_fd = os.fstat(self.admission.fileno())
            if stat_fd.st_nlink == 1 and os.path.samestat(stat_fd, self.config.gpu_admission_lock.lstat()):
                return remaining
        except (OSError, ValueError, AttributeError):
            pass
        self.reason = "admission_lost"
        self.stop.set()
        raise Unavailable(self.reason)

    def _control(self, action, expect, timeout=15):
        # Serialize controller mutations with the out-of-band deadline shutdown.
        with self.command_lock:
            if action not in ("preflight", "release"):
                timeout = min(timeout, self._live())
            try:
                result = subprocess.run([str(self.config.gpu_control), action, self.lease_id],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=timeout, check=False)
            except subprocess.TimeoutExpired:
                if action not in ("preflight", "release"):
                    self._live()
                raise
            if action not in ("preflight", "release"):
                self._live()
            answer = result.stdout.strip()
            if answer in (b"disk_low", b"gpu_batch_timeout_capped", b"gpu_cleanup_failed"):
                self.reason = answer.decode("ascii")
                self.stop.set()
                raise Unavailable(self.reason)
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
                    self._live()
                    if not self._owned() or _foreign(self.path.parent, self.path):
                        raise Unavailable("budget_or_contention")
                    self._refresh()
                if self.client is not None:
                    self.check()
            except Exception:
                self.reason = self.reason or "heartbeat_interrupted"
                self.stop.set()
                return

    def _uncertain(self):
        self.reason = self.reason or "comfy_cancel_unconfirmed"
        self.stop.set()

    def check(self):
        self._live()
        if not self._owned() or _foreign(self.path.parent, self.path):
            raise Unavailable("foreign_lease")
        _idle(self.config, own_lock=True)
        self._control("check", {b"exclusive"})

    def keyframe(self, *args, **kwargs):
        self.check()
        result = self._render(self.client.keyframe, *args, **kwargs)
        self.images += 1
        return result

    def motion(self, *args, **kwargs):
        self.check()
        return self._render(self.client.motion, *args, **kwargs)

    def _render(self, render, *args, **kwargs):
        try:
            result = render(*args, **kwargs)
        except Exception as exc:
            if isinstance(exc, RuntimeError) and str(exc) in (
                    "comfy_render_failed", "unsupported_comfy_version", "comfy_prompt_rejected"):
                self.reason = "motion_unavailable"
                self.stop.set()
                raise Unavailable(self.reason) from None
            if time.monotonic() >= self.deadline:
                self.reason = "gpu_batch_timeout_capped"
                self.stop.set()
                raise Unavailable(self.reason) from None
            raise
        self._live()
        return result

    def open(self):
        cfg = self.config
        if cfg.gpu_mode != "auto":
            raise Unavailable("off")
        if not (cfg.gpu_lease_dir and cfg.gpu_admission_lock and cfg.gpu_activity_file and cfg.gpu_control
                and _local(cfg.gpu_avatar_url) and _local(cfg.studio_comfy_url)):
            raise Unavailable("not_configured")
        budget = min(2700, cfg.gpu_budget_seconds, cfg.gpu_max_batch_seconds)
        if budget <= 0:
            raise Unavailable("budget")
        for path in (cfg.gpu_lease_dir, cfg.gpu_activity_file, cfg.gpu_control, cfg.gpu_admission_lock):
            if not path.is_absolute() or path.resolve() != path:
                raise Unavailable("unsafe_configuration")
        if not cfg.gpu_control.is_file() or cfg.gpu_control.stat().st_mode & 0o022:
            raise Unavailable("unsafe_control")
        from .config import assert_not_in_kmm_dir
        assert_not_in_kmm_dir(cfg.gpu_activity_file, cfg)
        assert_not_in_kmm_dir(cfg.gpu_lease_dir, cfg)
        assert_not_in_kmm_dir(cfg.gpu_admission_lock, cfg)
        self.guard = cfg.gpu_lease_dir / ".watchdog.lock"
        self.path = cfg.gpu_lease_dir / (self.lease_id + ".json")
        self._control("preflight", {b"ready"})
        self._admit(budget)
        with _locked(self.guard):
            if _foreign(cfg.gpu_lease_dir, self.path):
                raise Unavailable("foreign_lease")
            state = self._control("state", {b"Stopped", b"Running"})
            if state == b"Running":
                _idle(cfg, own_lock=True)
            self._live()
            self._refresh()
        # An unrelated VLM call can block the foreground thread past the deadline.
        self.watch = threading.Thread(target=progress.wrap(self._watch_deadline), name="studio-cutoff", daemon=True)
        self.watch.start()
        self.thread = threading.Thread(target=self._beat, name="studio-lease", daemon=True)
        self.thread.start()
        if state == b"Stopped":
            progress.emit("gpu", state="wake_requested")
            self._control("start", {b"starting", b"Running"}, timeout=20)
        else:
            progress.emit("gpu", state="already_running")
        # A cold worker may finish warming its own engines after HTTP
        # readiness. Draining them still counts against this batch.
        until = min(self.deadline, self.started + 480)
        while time.monotonic() < until and not self.stop.is_set():
            if _foreign(cfg.gpu_lease_dir, self.path):
                raise Unavailable("foreign_lease")
            if self._control("ready", {b"starting", b"ready"}) == b"ready":
                _idle(cfg, own_lock=True)
                left = until - time.monotonic()
                if left <= 0:
                    break
                self._control("reserve", {b"exclusive"}, timeout=min(left, 150))
                self.check()
                from .comfy_client import ComfyClient
                # Stop issuing remote work before the physical lease deadline.
                reserve = min(60, budget * .2)
                self.client = ComfyClient(cfg, deadline=self.deadline - reserve, cancelled=self.stop.is_set,
                                          on_uncertain=self._uncertain)
                progress.emit("gpu", state="ready")
                return
            self.stop.wait(2)
        self._live()
        raise Unavailable("startup_timeout")

    def _watch_deadline(self):
        interrupted = self.stop.wait(max(0, self.deadline - time.monotonic()))
        with self.close_lock:
            if not self.closed:
                if not interrupted:
                    self.reason = "gpu_batch_timeout_capped"
                try:
                    self._release()
                except Exception:
                    # Surface asynchronous cleanup failure on exit from the batch.
                    self.cleanup_error = "gpu_cleanup_failed"

    def _release(self):
        # Report only after the controller, lease and flock have been released.
        # The watchdog's later shutdown requires separate power evidence.
        try:
            self._cleanup()
        except Exception:
            progress.emit("gpu_cleanup", state="failed", error="gpu_cleanup_failed")
            raise
        if self.watch is not None:
            try:
                self.path.lstat()
            except FileNotFoundError:
                progress.emit("gpu_cleanup", state="released", error=self.reason)
                progress.emit("gpu_power", state="awaiting_watchdog")
                return
            except OSError:
                pass
            progress.emit("gpu_cleanup", state="unconfirmed")

    def _cleanup(self):
        self.closed = True
        self.stop.set()
        try:
            if self.watch is not None:
                self._control("release", {b"released"}, timeout=45)
        finally:
            try:
                if hasattr(self, "thread") and self.thread.is_alive():
                    self.thread.join(8)
                if self._owned(require_live=False):
                    try:
                        with _locked(self.guard, wait=15):
                            atomic_write_text(self.config.gpu_activity_file, str(time.time()))
                    finally:
                        if self._owned(require_live=False):
                            self.path.unlink(missing_ok=True)
            finally:
                self.elapsed = time.monotonic() - self.started
                # Truncate only our locked inode, never unlink a shared flock.
                with self.admission:
                    self.admission.truncate(0)

    def close(self):
        with self.close_lock:
            if self.cleanup_error:
                raise Unavailable(self.cleanup_error)
            if self.admission is not None and not self.closed:
                self._release()


@contextmanager
def batch_session(config):
    """Do not catch errors from the batch body or replay work on exit."""
    session = Session(config)
    try:
        try:
            session.open()
        except (Unavailable, OSError, ValueError, subprocess.SubprocessError, ImportError) as exc:
            session.reason = session.reason or (str(exc) if isinstance(exc, Unavailable) else "gpu_unavailable")
            session.close()
            progress.emit("gpu", state="blocked", error=session.reason)
            session.started = None
        token = CURRENT.set(session if session.client else None)
        try:
            yield session
        finally:
            CURRENT.reset(token)
    finally:
        session.close()
