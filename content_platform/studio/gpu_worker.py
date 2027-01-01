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

from . import control, progress
from .runtime import atomic_write_text, is_loopback_host

CURRENT = ContextVar("studio_render_session", default=None)
SHOT = ContextVar("studio_shot_timing", default=None)
PHASES = ("gpu_inference_s", "gpu_transfer_s", "vlm_review_s")
FIELDS = (*PHASES, "motion_mode", "render_backend", "i2v_shots_count", "vlm_motion_score", "gpu_elapsed_s",
          "gpu_cost_cny", "gpu_fallback_reason", "gpu_images_count", "schema_version")


def telemetry(source):
    return {k: source[k] for k in FIELDS if k in source}


def metrics(seconds=0, *, shots=0, score=None, reason="", images=0):
    return dict(render_backend="digital_24g_wan22" if shots else
                ("digital_24g_t2i" if images else "v42_fallback"),
                i2v_shots_count=shots, vlm_motion_score=score, gpu_images_count=images,
                gpu_elapsed_s=round(seconds, 3), gpu_cost_cny=round(seconds * 2.37 / 3600, 5),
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


def cleanup_reserve(session):
    """The lease includes teardown. Power-off after release is budgeted separately."""
    start = getattr(session, "started", None)
    return 60 if start is None else min(60, (session.deadline - start) * .2)


def work_deadline(session):
    return session.deadline - cleanup_reserve(session)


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
        return self.session._live() - cleanup_reserve(self.session) >= needed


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
        self.registered = self.wake_sent = self.wake_confirmed = False
        self.reused = False
        self.lease_ref = progress.lease_ref(self.lease_id)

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
            if action in ("state", "start", "ready", "reserve"):
                control.check()
            if self.closed and action != "release":
                raise Unavailable("gpu_budget_or_lease")
            if action not in ("preflight", "release"):
                remaining = self._live()
                timeout = min(timeout, remaining)
            if action == "start":
                # Recheck inside the command lock, including after a rejected-start backoff.
                from . import nightly
                if not nightly.may_wake(remaining):
                    raise Unavailable("outside_nightly_window")
                self.wake_sent = True
            try:
                result = subprocess.run([str(self.config.gpu_control), action, self.lease_id],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=timeout, check=False)
            except subprocess.TimeoutExpired:
                if action not in ("preflight", "release"):
                    self._live()
                raise
            answer = result.stdout.strip()
            if action == "start" and not result.returncode and answer == b"rejected_stopped":
                self.wake_sent = False
            if action == "start" and not result.returncode and answer in (b"starting", b"Running"):
                self.wake_confirmed = True
            if action not in ("preflight", "release"):
                self._live()
            if answer in (b"disk_low", b"gpu_batch_timeout_capped", b"gpu_cleanup_failed", b"unknown_gpu_owner"):
                self.reason = answer.decode("ascii")
                self.stop.set()
                raise Unavailable(self.reason)
            if result.returncode or answer not in expect:
                raise Unavailable("control_" + action)
            return answer

    def _start_once_or_recheck(self):
        # Only the controller can attest a definite cloud refusal with no open
        # billing interval. A timeout or malformed response is never replayed.
        for attempt in range(2):
            result = self._control("start", {b"starting", b"Running", b"rejected_stopped"}, timeout=20)
            if result != b"rejected_stopped":
                return
            if attempt or not self.config.gpu_retry_rejected_start or self._live() <= 25:
                raise Unavailable("control_start")
            if self.stop.wait(5):
                raise Unavailable(self.reason or "gpu_budget_or_lease")
            control.check()
            with _locked(self.guard):
                if _foreign(self.config.gpu_lease_dir, self.path):
                    raise Unavailable("foreign_lease")
                self._control("state", {b"Stopped"})
                self._live()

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
                if self.client is not None and not self.closed:
                    try:
                        self._check_lease()
                    except Unavailable:
                        # Draining can race this health probe. Keep renewing
                        # through the controller's independent stop check.
                        if not self.closed:
                            raise
            except Exception as exc:
                reason = str(exc) if isinstance(exc, Unavailable) else "heartbeat_interrupted"
                self.reason = self.reason or reason
                self.stop.set()
                return

    def _uncertain(self):
        self.reason = self.reason or "comfy_cancel_unconfirmed"
        # On owner cancellation the foreground unwinds the worker. Do not
        # turn off the heartbeat while scoped interruption is being settled.
        if not control.requested():
            self.stop.set()

    def check(self):
        control.check()
        self._check_lease()
        control.check()

    def _check_lease(self):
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
                self.reason = self.reason or str(exc)
                self.stop.set()
                raise Unavailable(self.reason) from None
            if time.monotonic() >= self.deadline:
                self.reason = "gpu_batch_timeout_capped"
                self.stop.set()
                raise Unavailable(self.reason) from None
            raise
        control.check()
        self._live()
        return result

    def _register(self, state):
        # Committed before the first possible wake. A killed process leaves
        # a durable unresolved operation; a lost reply is never permission to retry.
        self.reused = state == b"Running"
        with control.transaction(write=True) as db:
            control.check(db)
            if db is not None:
                wid = control.workflow_id()
                db.execute("""INSERT INTO studio_outbound(kind,identity,workflow_id,platform,state)
                              VALUES ('gpu',?,?,'','sending')""", (self.lease_ref, wid))
                progress.append(db, wid, "gpu", state="already_running" if self.reused else "wake_requested",
                                lease_ref=self.lease_ref, lease_started_at=self.acquired)
        self.registered = True

    def open(self):
        control.check()
        cfg = self.config
        if cfg.gpu_mode != "auto":
            raise Unavailable("off")
        # A long voice or script preparation may have crossed the local morning cutoff.
        from . import nightly
        if not nightly.may_wake():
            raise Unavailable("outside_nightly_window")
        if not (cfg.gpu_lease_dir and cfg.gpu_admission_lock and cfg.gpu_activity_file and cfg.gpu_control
                and _local(cfg.gpu_avatar_url) and _local(cfg.studio_comfy_url)):
            raise Unavailable("not_configured")
        budget = min(2700, cfg.gpu_budget_seconds, cfg.gpu_max_batch_seconds)
        if budget <= 0:
            raise Unavailable("budget")
        if not nightly.may_wake(budget):
            raise Unavailable("nightly_budget_insufficient")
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
        control.check()
        self._control("preflight", {b"ready"})
        control.check()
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
        with self.close_lock:
            self._live()
            self._register(state)
        if state == b"Stopped":
            self._start_once_or_recheck()
        # A cold worker may finish warming its own engines after HTTP
        # readiness. Draining them still counts against this batch.
        until = min(self.deadline, self.started + 480)
        while time.monotonic() < until and not self.stop.is_set():
            if _foreign(cfg.gpu_lease_dir, self.path):
                raise Unavailable("foreign_lease")
            if self._control("ready", {b"starting", b"ready"}) == b"ready":
                control.check()
                _idle(cfg, own_lock=True)
                left = until - time.monotonic()
                if left <= 0:
                    break
                self._control("reserve", {b"exclusive"}, timeout=min(left, 150))
                self.check()
                from .comfy_client import ComfyClient
                # Stop issuing remote work before the physical lease deadline.
                self.client = ComfyClient(cfg, deadline=work_deadline(self),
                                          cancelled=lambda: self.stop.is_set() or self.closed,
                                          on_uncertain=self._uncertain, can_settle=lambda: not self.closed)
                progress.emit("gpu", state="ready")
                return
            self.stop.wait(2)
        self._live()
        raise Unavailable("startup_timeout")

    def _watch_deadline(self):
        # Reserve time inside the hard cap for controller teardown, even
        # when the foreground is blocked on an unrelated network call.
        interrupted = self.stop.wait(max(0, work_deadline(self) - time.monotonic()))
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
            if not self.registered:
                return
            if self.wake_sent and not self.wake_confirmed and control.workflow_id():
                raise Unavailable("wake_unconfirmed")
            try:
                self.path.lstat()
            except FileNotFoundError:
                pass
            else:
                raise Unavailable("lease_cleanup_unconfirmed")
            state = "released" if self.reused else "awaiting_watchdog" if self.wake_sent else "not_started"
            with control.transaction(write=True) as db:
                if db is not None:
                    control.settle(db, self.lease_ref, kind="gpu")
                    wid = control.workflow_id()
                    progress.append(db, wid, "gpu_cleanup", state="released", error=self.reason,
                                    lease_ref=self.lease_ref)
                    progress.append(db, wid, "gpu_power", state=state, lease_ref=self.lease_ref,
                                    lease_started_at=self.acquired, lease_released_at=self.released_at)
        except Exception:
            # The private admission fence persists independently of the
            # workflow process. Do not claim that a failed teardown was safe.
            progress.emit("gpu_cleanup", state="failed", error="gpu_cleanup_failed")
            progress.emit("gpu_power", state="cleanup_unconfirmed", lease_ref=self.lease_ref,
                          lease_started_at=self.acquired, lease_released_at=getattr(self, "released_at", None))
            control.require_reconcile("gpu_cleanup_unconfirmed")
            raise

    def _cleanup(self):
        # During normal and cooperative cancellation keep renewing the
        # lease while the controller verifies termination AND batch cleanup.
        # A failed controller hands off to its durable remote fence; only
        # once the local flock is gone can its orphan watchdog reconcile it.
        self.closed = True
        try:
            if self.watch is not None:
                self._control("release", {b"released"}, timeout=45)
        finally:
            self.stop.set()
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
                    self.released_at = time.time()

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
