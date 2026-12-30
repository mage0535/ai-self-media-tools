"""Exercise actual local lease files and flock, without a cloud account or inference worker."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import gpu_worker as gpu
from content_platform.studio.config import load_studio_config


@unittest.skipUnless(os.name == "posix", "The shared worker uses POSIX flock")
class LeaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.leases = self.root / "leases"
        self.leases.mkdir()
        self.avatar = dict(ok=True, busy=True, active_jobs=1, owner="studio", owner_pid=os.getpid())
        self.admission = self.root / "admission.lock"
        self.admission.touch(mode=0o600)
        self.probes = []
        self.actions = []
        self.responses = dict(preflight=b"ready", state=b"Stopped", start=b"starting", ready=b"ready",
                              reserve=b"exclusive", check=b"exclusive", release=b"released")
        case = self

        class Avatar(BaseHTTPRequestHandler):
            def do_GET(self):
                case.probes.append(self.path)
                raw = json.dumps(case.avatar).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        http = HTTPServer(("localhost", 0), Avatar)
        self.addCleanup(http.server_close)
        thread = threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        control = self.root / "control"
        control.touch(mode=0o700)
        self.cfg = load_studio_config(workspace_dir=self.root / "workspace", env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_GPU_LEASE_DIR": str(self.leases),
            "STUDIO_GPU_CONTROL": str(control), "STUDIO_GPU_ACTIVITY_FILE": str(self.root / "activity"),
            "STUDIO_GPU_ADMISSION_LOCK": str(self.admission),
            "STUDIO_GPU_AVATAR_URL": f"http://localhost:{http.server_port}",
            "STUDIO_COMFY_URL": "http://localhost:12345", "STUDIO_GPU_BUDGET_SECONDS": "45",
        })
        self.enterContext(patch.object(gpu.subprocess, "run", side_effect=self.control))

    def control(self, args, **options):
        executable, action, key = args
        self.assertEqual(executable, str(self.cfg.gpu_control))
        self.assertGreater(options["timeout"], 0)
        self.actions.append(action)
        if action != "preflight":
            lock = getattr(self, "current_lock", self.admission)
            holder = json.loads(lock.read_bytes())
            self.assertEqual(holder["lease_id"], key)
            self.assertEqual(holder["owner"], "studio")
            self.assertEqual(holder["pid"], os.getpid())
            with self.assertRaisesRegex(gpu.Unavailable, "lock_busy"):
                with gpu._locked(lock, wait=0):
                    self.fail("controller must execute under the common lock")
        if action in ("start", "reserve", "check"):
            lease = json.loads((self.leases / f"{key}.json").read_bytes())
            self.assertEqual(lease["lease_id"], key)
            self.assertEqual(lease["pid"], os.getpid())
            self.assertGreater(lease["expires_at"], time.time())
        answer = self.responses[action]
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(args, 0, stdout=answer)

    def assert_fallback(self, cfg, reason=None):
        previous = gpu.CURRENT.get()
        with gpu.batch_session(cfg) as session:
            self.assertIsNone(gpu.CURRENT.get())
            self.assertIsNone(session.client)
            self.assertTrue(session.reason)
            if reason:
                self.assertEqual(session.reason, reason)
        self.assertIs(gpu.CURRENT.get(), previous)
        self.assertFalse(list(self.leases.glob("studio_*.json")))

    def test_off_invalid_or_zero_budget_cannot_wake(self):
        self.assert_fallback(replace(self.cfg, gpu_mode="off"), "off")
        for raw in ("0", "-1", "NaN", "1.25", "", "infinite"):
            with self.subTest(raw=raw):
                cfg = load_studio_config(env={"STUDIO_GPU_MODE": "auto", "STUDIO_GPU_BUDGET_SECONDS": raw})
                self.assertEqual(cfg.gpu_budget_seconds, 0)
                self.assert_fallback(replace(self.cfg, gpu_budget_seconds=cfg.gpu_budget_seconds), "budget")
        self.assertFalse(self.actions)
        self.assertFalse(self.probes)

    def test_incomplete_unsafe_and_read_only_configuration_is_blocked_before_wake(self):
        alias = self.root / "alias"
        alias.symlink_to(self.leases)
        for invalid in (dict(gpu_control=None), dict(gpu_avatar_url="https://example.org"),
                        dict(studio_comfy_url="http://example.org:1234"), dict(gpu_lease_dir=alias),
                        dict(kmm_notes_dir=self.leases), dict(kmm_notes_dir=self.root)):
            self.assert_fallback(replace(self.cfg, **invalid))
        self.cfg.gpu_control.chmod(0o777)
        self.assert_fallback(self.cfg, "unsafe_control")
        self.assertFalse(self.actions)
        self.assertFalse(list(self.leases.iterdir()))
        self.assertFalse(self.cfg.gpu_activity_file.exists())

    def test_flock_rejects_concurrent_owner_and_unlocks_after_exception(self):
        guard = self.leases / ".watchdog.lock"
        with self.assertRaisesRegex(RuntimeError, "aborted"):
            with gpu._locked(guard):
                with self.assertRaisesRegex(gpu.Unavailable, "lock_busy"):
                    with gpu._locked(guard, wait=0):
                        self.fail("concurrent entry")
                raise RuntimeError("aborted")
        with gpu._locked(guard, wait=0):
            self.assertTrue(guard.is_file())

    def test_foreign_or_malformed_lease_protects_avatar_and_is_never_removed(self):
        other = self.leases / "avatar.json"
        for raw in (json.dumps({"expires_at": time.time() + 60}), "{}", "{",
                    '{"expires_at": NaN}', '{"expires_at": false}'):
            other.write_text(raw)
            self.assert_fallback(self.cfg, "foreign_lease")
            self.assertEqual(other.read_text(), raw)
        self.assertNotIn("start", self.actions)
        self.assertNotIn("reserve", self.actions)
        other.write_text(json.dumps({"expires_at": time.time() - 1}))
        with gpu.batch_session(self.cfg) as session:
            self.assertIsNotNone(session.client)
        self.assertTrue(other.exists())

    def test_busy_missing_or_mistyped_health_never_admits_running_card(self):
        self.responses["state"] = b"Running"
        for item in (dict(busy=True, active_jobs=0), dict(busy=False, active_jobs=1),
                     dict(busy=False, active_jobs=False), dict(busy=0, active_jobs=0), dict(busy=False),
                     dict(busy=False, active_jobs=0, ok=False), {}, None):
            with self.subTest(health=item):
                self.avatar = item
                self.assert_fallback(self.cfg, "avatar_busy_or_unknown")
        self.assertEqual(set(self.probes), {"/health"})
        self.assertNotIn("reserve", self.actions)
        self.assertNotIn("start", self.actions)
        self.assertFalse(self.cfg.gpu_activity_file.exists())

    def test_single_wake_for_multiple_renders_and_nested_conflict(self):
        with gpu.batch_session(self.cfg) as session:
            self.assertIs(gpu.CURRENT.get(), session)
            self.assertTrue(session.thread.is_alive())
            self.assertGreater(float(self.cfg.gpu_activity_file.read_text()), 0)
            with gpu.batch_session(self.cfg) as second:
                self.assertIsNone(gpu.CURRENT.get())
                self.assertIsNone(second.client)
                self.assertEqual(second.reason, "admission_busy")
                self.assertTrue(session.path.is_file())
            self.assertIs(gpu.CURRENT.get(), session)
            with patch.object(session.client, "keyframe", return_value="frame") as keyframe, \
                    patch.object(session.client, "motion", return_value="clip") as motion:
                for i in range(3):
                    self.assertEqual(session.keyframe(i), "frame")
                    self.assertEqual(session.motion(i), "clip")
                self.assertEqual((keyframe.call_count, motion.call_count, session.images), (3, 3, 3))
            self.assertNotIn("release", self.actions)
        self.assertIsNone(gpu.CURRENT.get())
        self.assertEqual(self.actions.count("start"), 1)
        self.assertEqual(self.actions.count("reserve"), 1)
        self.assertEqual(self.actions.count("release"), 1)
        self.assertFalse(session.path.exists())
        self.assertFalse(session.thread.is_alive())

    def test_two_concurrent_batches_have_only_one_owner(self):
        sync = threading.Barrier(2, timeout=5)

        def run():
            sync.wait()
            with gpu.batch_session(self.cfg) as session:
                # Hold the admitted session until both callers have a decision.
                sync.wait()
                self.assertEqual(gpu.CURRENT.get() is session, session.client is not None)
                return session.reason or "owner"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(run) for _ in range(2)]
            self.assertCountEqual([f.result() for f in results], ["owner", "admission_busy"])
        self.assertEqual(self.actions.count("start"), 1)
        self.assertEqual(self.actions.count("reserve"), 1)
        self.assertEqual(self.actions.count("release"), 1)
        self.assertFalse(list(self.leases.glob("studio_*.json")))

    def test_running_idle_worker_is_reused_and_body_error_not_replayed(self):
        self.responses["state"] = b"Running"
        with self.assertRaisesRegex(RuntimeError, "renderer_error"):
            with gpu.batch_session(self.cfg) as session:
                with patch.object(session.client, "keyframe", side_effect=RuntimeError("renderer_error")) as generate:
                    session.keyframe()
        generate.assert_called_once()
        self.assertEqual(session.images, 0)
        self.assertNotIn("start", self.actions)
        self.assertEqual(self.actions.count("release"), 1)
        self.assertIsNone(gpu.CURRENT.get())
        self.assertFalse(session.path.exists())
        self.assertFalse(session.thread.is_alive())

    def test_startup_failure_cleans_lease_even_on_lost_reservation_response(self):
        for action in ("preflight", "state", "start", "ready", "reserve", "check"):
            with self.subTest(failure_at=action), patch.dict(
                    self.responses, {action: subprocess.TimeoutExpired(action, 1)}):
                self.actions.clear()
                self.assert_fallback(self.cfg)
                self.assertEqual(self.actions.count("start"), int(action not in ("preflight", "state")))
                self.assertEqual(self.actions.count("release"), int(action not in ("preflight", "state")))

    def test_after_wake_busy_health_rejects_reservation(self):
        self.avatar["owner"] = "avatar"
        self.assert_fallback(self.cfg, "avatar_busy_or_unknown")
        self.assertNotIn("reserve", self.actions)

    def test_budget_contention_and_avatar_activity_stop_work_before_next_frame(self):
        with gpu.batch_session(self.cfg) as session, patch.object(session.client, "motion") as render:
            self.avatar["owner"] = "avatar"
            with self.assertRaisesRegex(gpu.Unavailable, "avatar_busy_or_unknown"):
                session.motion()
            self.avatar["owner"] = "studio"
            foreign = self.leases / "other.json"
            foreign.write_text(json.dumps({"expires_at": time.time() + 60}))
            with self.assertRaises(gpu.Unavailable):
                session.motion()
            foreign.unlink()
            session.deadline = time.monotonic() - 1
            with self.assertRaises(gpu.Unavailable):
                session.motion()
            render.assert_not_called()
        self.assertEqual(self.actions.count("release"), 1)
        self.assertFalse(session.path.exists())

    def test_heartbeat_refreshes_expiry_then_interrupts_on_conflict(self):
        # Drive real heartbeat iterations synchronously so the test needs no timer sleeps.
        beat = gpu.Session._beat
        with patch.object(gpu.Session, "_beat"), gpu.batch_session(self.cfg) as session:
            session.thread.join(1)
            initial = json.loads(session.path.read_bytes())
            with patch.object(session.stop, "wait", side_effect=[False, True]), patch.object(
                    gpu.time, "time", return_value=initial["updated_at"] + 0.5):
                beat(session)
            refreshed = json.loads(session.path.read_bytes())
            self.assertEqual(refreshed["started_at"], initial["started_at"])
            self.assertGreater(refreshed["expires_at"], initial["expires_at"])
            self.assertEqual(refreshed["updated_at"], float(self.cfg.gpu_activity_file.read_text()))
            other = self.leases / "other.json"
            other.write_text(json.dumps({"expires_at": time.time() + 40}))
            with patch.object(session.stop, "wait", side_effect=[False, True]):
                beat(session)
            self.assertTrue(session.stop.is_set())
            self.assertTrue(session.reason)
            with self.assertRaisesRegex(RuntimeError, "comfy_lease_interrupted"):
                session.client._remaining()
            session.watch.join(2)
            self.assertFalse(session.path.exists())
        self.assertTrue(other.exists())
        self.assertFalse(session.path.exists())

    def test_removed_expired_or_wrong_owner_lease_blocks_next_render(self):
        with gpu.batch_session(self.cfg) as session, patch.object(session.client, "motion") as render:
            data = json.loads(session.path.read_bytes())
            for change in ({"pid": os.getpid() + 1}, {"expires_at": time.time() - 1}, {"lease_id": "other"}):
                session.path.write_text(json.dumps({**data, **change}))
                with self.assertRaises(gpu.Unavailable):
                    session.motion()
            session.path.unlink()
            with self.assertRaises(gpu.Unavailable):
                session.motion()
            render.assert_not_called()
        self.assertFalse(session.path.exists())
        self.assertEqual(self.actions.count("release"), 1)

    def test_startup_budget_expiry_uses_no_second_wake_and_retains_cost(self):
        clock_start = time.monotonic()
        with patch.object(gpu, "time", wraps=time) as clock:
            clock.monotonic.side_effect = lambda: clock_start + (46 if "start" in self.actions else 0)
            with gpu.batch_session(self.cfg) as session:
                self.assertIsNone(gpu.CURRENT.get())
                self.assertIsNone(session.client)
                self.assertEqual(session.reason, "gpu_batch_timeout_capped")
                self.assertGreaterEqual(session.elapsed, self.cfg.gpu_budget_seconds)
        self.assertFalse(session.path.exists())
        self.assertEqual(self.actions.count("start"), 1)
        self.assertNotIn("reserve", self.actions)

    def test_refuses_health_redirect_without_following_it(self):
        self.responses["state"] = b"Running"
        with patch.object(gpu.http.client, "HTTPConnection") as http:
            response = http.return_value.getresponse.return_value
            response.status = 302
            self.assert_fallback(self.cfg, "avatar_busy_or_unknown")
            http.return_value.request.assert_called_once_with("GET", "/health")
            http.return_value.close.assert_called_once()
        self.assertNotIn("reserve", self.actions)

    def test_unconfirmed_job_stops_session_and_releases_only_its_own_lease(self):
        other = self.leases / "expired.json"
        other.write_text(json.dumps({"expires_at": time.time() - 10}))
        target = self.cfg.workspace_dir / "frame.png"
        with gpu.batch_session(self.cfg) as session, patch("time.sleep"):
            def on_request(route, payload=None, **options):
                if route == "/system_stats":
                    return {"system": {"comfyui_version": "0.50.0"}}
                if route == "/prompt":
                    self.job = payload["prompt_id"]
                else:
                    self.assertIn(route, (f"/api/jobs/{self.job}/cancel", f"/api/jobs/{self.job}"))
                raise TimeoutError()

            with patch.object(session.client, "_request", side_effect=on_request) as http:
                with self.assertRaises(TimeoutError):
                    session.keyframe("test", target)
                self.assertTrue(session.stop.is_set())
                self.assertEqual(session.reason, "comfy_cancel_unconfirmed")
                self.assertEqual(session.client.unconfirmed_job, self.job)
                initial = http.call_count
                for render in (session.keyframe, session.motion):
                    with self.assertRaises(gpu.Unavailable):
                        render()
                self.assertEqual(http.call_count, initial)
                session.watch.join(2)
                self.assertFalse(session.path.exists())
        self.assertFalse(session.path.exists())
        self.assertTrue(other.exists())
        self.assertFalse(session.thread.is_alive())
        self.assertEqual(self.actions.count("release"), 1)

    def test_failed_release_is_visible_and_not_replayed(self):
        self.responses["release"] = b"unknown"
        with self.assertRaises(gpu.Unavailable):
            with gpu.batch_session(self.cfg) as session:
                self.assertIsNotNone(session.client)
        self.assertFalse(session.path.exists())
        self.assertFalse(session.thread.is_alive())
        self.assertIsNone(gpu.CURRENT.get())
        session.close()
        self.assertEqual(self.actions.count("release"), 1)

    def test_admission_requires_explicit_file_and_private_bill_config(self):
        default = load_studio_config(env={})
        self.assertEqual(default.gpu_max_batch_seconds, 2700)
        self.assertIsNone(default.gpu_billing_path)
        self.assertFalse(default.require_wan_motion)
        cfg = load_studio_config(env={"STUDIO_GPU_BILLING_PATH": str(self.root / "billing"),
                                      "STUDIO_GPU_MAX_BATCH_SECONDS": "9999", "STUDIO_REQUIRE_WAN_MOTION": "true"})
        self.assertEqual(cfg.gpu_max_batch_seconds, 2700)
        self.assertEqual(cfg.gpu_billing_path, self.root / "billing")
        self.assertTrue(cfg.require_wan_motion)
        for raw in ("", "0", "-1", "NaN", "1.5"):
            invalid = load_studio_config(env={"STUDIO_GPU_MAX_BATCH_SECONDS": raw})
            self.assert_fallback(replace(self.cfg, gpu_max_batch_seconds=invalid.gpu_max_batch_seconds), "budget")
        self.assert_fallback(replace(self.cfg, gpu_admission_lock=None), "not_configured")
        missing = self.root / "absent.lock"
        self.assert_fallback(replace(self.cfg, gpu_admission_lock=missing))
        self.assertFalse(missing.exists())
        link = self.root / "symlink.lock"
        link.symlink_to(self.admission)
        self.assert_fallback(replace(self.cfg, gpu_admission_lock=link))
        link.unlink()
        link.hardlink_to(self.admission)
        self.assert_fallback(self.cfg, "unsafe_configuration")
        self.assertNotIn("state", self.actions)
        self.assertNotIn("start", self.actions)

    def test_idle_and_own_lock_require_exact_health_types_and_matching_owner(self):
        self.avatar = dict(ok=True, busy=False, active_jobs=0)
        gpu._idle(self.cfg)
        with self.assertRaises(gpu.Unavailable):
            gpu._idle(self.cfg, own_lock=True)
        self.avatar.pop("ok")
        with self.assertRaises(gpu.Unavailable):
            gpu._idle(self.cfg)
        owner = dict(ok=True, busy=True, active_jobs=1, owner="studio", owner_pid=os.getpid())
        for bad in (dict(active_jobs=True), dict(active_jobs=2), dict(busy=1), dict(owner="avatar"),
                    dict(owner_pid=os.getpid() + 1), dict(owner_pid=float(os.getpid())), dict(ok=1)):
            self.avatar = {**owner, **bad}
            with self.assertRaises(gpu.Unavailable):
                gpu._idle(self.cfg, own_lock=True)
        self.avatar = owner
        gpu._idle(self.cfg, own_lock=True)
        with self.assertRaises(gpu.Unavailable):
            gpu._idle(self.cfg)

    def test_flock_is_cross_process_and_the_same_inode_survives_release(self):
        import sys
        child = """
import fcntl, sys
with open(sys.argv[1], 'r+') as f:
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(3)
    print('locked', flush=True)
    sys.stdin.readline()
"""
        def second_process():
            return subprocess.Popen([sys.executable, "-I", "-c", child, str(self.admission)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        inode = self.admission.stat().st_ino
        with second_process() as other:
            self.assertEqual(other.stdout.readline().strip(), b"locked")
            self.assert_fallback(self.cfg, "admission_busy")
            self.assertNotIn("state", self.actions)
            other.communicate(timeout=2)
        with gpu.batch_session(self.cfg) as session:
            with second_process() as other:
                other.communicate(timeout=2)
                self.assertEqual(other.returncode, 3)
            self.assertIsNotNone(session.client)
        with second_process() as other:
            self.assertEqual(other.stdout.readline().strip(), b"locked")
            other.communicate(timeout=2)
        self.assertEqual(inode, self.admission.stat().st_ino)
        self.assertEqual(self.admission.read_bytes(), b"")

    def test_admission_replacement_prevents_further_gpu_calls(self):
        locked = self.root / "locked"
        with gpu.batch_session(self.cfg) as session, patch.object(session.client, "motion") as render:
            self.current_lock = locked
            self.admission.rename(locked)
            self.admission.touch(mode=0o600)
            try:
                with self.assertRaisesRegex(gpu.Unavailable, "admission_lost"):
                    session.motion()
                render.assert_not_called()
            finally:
                session.watch.join(2)
                locked.replace(self.admission)
        self.assertFalse(session.path.exists())

    def test_deadline_releases_during_a_blocked_foreground_call(self):
        # The foreground can be waiting for an unrelated model with a longer timeout.
        with gpu.batch_session(replace(self.cfg, gpu_max_batch_seconds=1)) as session:
            self.assertIsNotNone(session.client)
            self.assertAlmostEqual(session.deadline - session.started, 1)
            session.watch.join(3)
            self.assertTrue(session.closed)
            self.assertEqual(self.actions.count("release"), 1)
            self.assertFalse(session.path.exists())
            self.assertFalse(session.thread.is_alive())
            self.assertEqual(session.reason, "gpu_batch_timeout_capped")
            with gpu._locked(self.admission, wait=0):
                with self.assertRaisesRegex(gpu.Unavailable, "gpu_batch_timeout_capped"):
                    session.motion()
        self.assertEqual(self.actions.count("release"), 1)

    def test_cap_applies_even_to_an_overridden_config_and_respects_a_lower_budget(self):
        for budget, cap, limit in ((14400, 99999, 2700), (12, 60, 12), (60, 12, 12)):
            with gpu.batch_session(replace(self.cfg, gpu_budget_seconds=budget,
                                           gpu_max_batch_seconds=cap)) as session:
                # Compare exact deadlines. Subtracting two floating clock readings
                # can lose a bit across a power-of-two boundary in host uptime.
                self.assertEqual(session.deadline, session.started + limit)
                holder = json.loads(self.admission.read_bytes())
                self.assertEqual(holder["deadline"], holder["started_at"] + limit)

    def test_disk_low_blocks_bootstrap_or_next_render_and_is_never_silenced(self):
        for action in ("ready", "reserve", "check"):
            with patch.dict(self.responses, {action: b"disk_low"}):
                self.actions.clear()
                self.assert_fallback(self.cfg, "disk_low")
                self.assertEqual(self.actions.count("release"), 1)
                self.assertEqual(self.admission.read_bytes(), b"")
        with gpu.batch_session(self.cfg) as session, patch.object(session.client, "motion") as render:
            with patch.dict(self.responses, {"check": b"disk_low"}):
                with self.assertRaisesRegex(gpu.Unavailable, "disk_low"):
                    session.motion()
            self.assertTrue(session.stop.is_set())
            session.watch.join(2)
            self.assertFalse(session.path.exists())
            with self.assertRaisesRegex(gpu.Unavailable, "disk_low"):
                session.motion()
            render.assert_not_called()
        self.assertFalse(session.path.exists())
        self.assertEqual(session.reason, "disk_low")

    def test_timeout_receipt_propagates_to_every_unfinished_title(self):
        from content_platform.studio import production

        def work(index):
            folder = self.root / str(index)
            folder.mkdir()
            # Only real Film requests may enter a shared session.
            def draw(session, *args):
                session.keyframe()
                self.fail("timeout should precede rendering")

            yield production.Film(dict(pack_dir=str(folder), scenes=[{"i2v": True}] * 2), draw)
            yield
            return {"ok": False}

        jobs = [production.Production(work(i)) for i in range(3)]
        original = self.control

        def override(args, **options):
            if args[1] == "check" and "check" in self.actions:
                self.responses["check"] = b"gpu_batch_timeout_capped"
            return original(args, **options)

        with patch.object(gpu.subprocess, "run", side_effect=override):
            results = production.run_batch(replace(self.cfg, gpu_budget_seconds=2700), jobs)
        self.assertEqual([r["gpu_fallback_reason"] for r in results], ["gpu_batch_timeout_capped"] * 3)
        self.assertEqual(self.actions.count("check"), 2)
        self.assertEqual(self.actions.count("release"), 1)

    def test_metrics_show_real_backend_cost_and_only_public_fields(self):
        self.assertEqual(gpu.metrics(reason="budget")["render_backend"], "v42_fallback")
        self.assertEqual(gpu.metrics(30, images=1)["render_backend"], "digital_24g_t2i")
        result = gpu.metrics(1800, shots=3, score=9.1, images=4)
        self.assertEqual(result["render_backend"], "digital_24g_wan22")
        self.assertAlmostEqual(result["gpu_cost_cny"], 1.185)
        self.assertEqual(gpu.telemetry({**result, "raw_response": "ignored"}), result)
