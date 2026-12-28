"""Offline cancellation and metering faults with real workflow/lease records."""
import json
import os
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from content_platform.studio import control, gpu_worker as gpu, jobs, progress, shoot
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


@skipUnless(os.name == "posix", "POSIX admission lock")
class GPUCancellation(TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.lock = root / "device.lock"
        self.lock.touch(mode=0o600)
        self.meter = root / "meter"
        command = root / "fake"
        command.touch(mode=0o700)
        cfg = self.cfg = load_studio_config(workspace_dir=root, env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_GPU_LEASE_DIR": str(root / "leases"),
            "STUDIO_GPU_CONTROL": str(command), "STUDIO_GPU_ADMISSION_LOCK": str(self.lock),
            "STUDIO_GPU_ACTIVITY_FILE": str(root / "activity"), "STUDIO_GPU_BILLING_PATH": str(self.meter),
            "STUDIO_GPU_AVATAR_URL": "http://localhost:1", "STUDIO_COMFY_URL": "http://localhost:2",
        })
        cfg.gpu_lease_dir.mkdir()
        self.ledger = StudioLedger(cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.wid, self.request = uuid.uuid4().hex, uuid.uuid4().hex
        with self.ledger._tx() as db:
            jobs._prepare(db)
            db.execute("""INSERT INTO studio_workflow_jobs
                (job_id,action,request_hash,status,owner,created_at,updated_at,client_request_ids)
                VALUES (?,'all','fixture','queued',?,?,?,?)""", (self.wid, os.getpid(), jobs._now(), jobs._now(),
                      json.dumps([jobs._client_key(self.request)])))
        self.commands, self.routes, self.statuses = [], [], []
        self.cancel_at = self.prompt = self.session = None
        self.prompts = 0
        self.missing_ack = False
        self.release_result = b"released"
        self.enterContext(patch.object(gpu, "_idle"))
        self.enterContext(patch.object(gpu.subprocess, "run", side_effect=self.controller))

    def cancel(self):
        self.ack = jobs.cancel(self.ledger, self.wid, self.request, "stop")

    def controller(self, args, **kw):
        _, action, lease = args
        self.commands.append(action)
        replies = dict(preflight=b"ready", state=b"Stopped", start=b"starting", ready=b"ready",
                       reserve=b"exclusive", check=b"exclusive", release=self.release_result)
        if action == "start":
            self.window = dict(window_id=lease, started_at=time.time(), stopped_at=None)
        if action == self.cancel_at:
            self.cancel()
        if action == "release":
            self.before_release = self.held(lease)
        return SimpleNamespace(returncode=0, stdout=replies[action])

    def held(self, lease):
        active = self.cfg.gpu_lease_dir / (lease + ".json")
        try:
            with gpu._locked(self.lock, wait=0):
                return False
        except gpu.Unavailable:
            return (json.loads(active.read_text())["expires_at"] > time.time()
                    and json.loads(self.lock.read_bytes())["lease_id"] == lease
                    and (not self.session or
                         (not self.session.stop.is_set() and self.session.thread.is_alive())))

    def transport(self, url, body=None, **options):
        self.routes.append(url)
        if url == "/system_stats":
            return {"system": {"comfyui_version": "0.50.0"}}
        if url == "/prompt":
            self.prompts += 1
            self.prompt = body["prompt_id"]
            self.cancel()
            return {"prompt_id": self.prompt}
        if url.endswith("/cancel"):
            if self.missing_ack:
                raise TimeoutError()
            return {"cancelled": True}
        self.during_poll = self.held(self.session.lease_id)
        state = self.statuses.pop(0)
        if state == "absent":
            raise RuntimeError("not_found")
        return dict(id="foreign" if state == "other" else self.prompt,
                    status="completed" if state == "other" else state)

    def status(self):
        return jobs.job_status(self.ledger, workflow_id=self.wid)

    def simulate(self):
        def staged(*args):
            with gpu.batch_session(self.cfg) as session:
                self.session = session
                with patch.object(session.client, "_request", side_effect=self.transport):
                    session.keyframe("sample", self.root / "frame.png")
            return {"ok": True}
        with patch.object(jobs, "_execute", side_effect=staged), patch("time.sleep"):
            jobs._run(self.cfg, self.ledger, self.wid, "all", {})
        self.assertEqual(self.ack["status"], "cancelling")
        self.assertTrue(self.before_release)
        self.assertEqual(self.commands.count("release"), 1)
        self.assertFalse(list(self.cfg.gpu_lease_dir.glob("*.json")))
        if self.prompt:
            self.assertEqual(self.prompts, 1)
            self.assertTrue(self.during_poll)
            job = "/api/jobs/" + self.prompt
            self.assertEqual(self.routes[:4], ["/system_stats", "/prompt", job + "/cancel", job])
            self.assertTrue(all(x in (job, job + "/cancel") for x in self.routes[2:]))
        return self.status()

    def test_20_cancel_while_waking_never_reserves(self):
        self.cancel_at = "start"
        result = self.simulate()
        self.assertEqual(self.commands, ["preflight", "state", "start", "release"])
        self.assertFalse(self.routes)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["gpu_power"], "awaiting_watchdog")

    def test_21_dequeued_prompt_requires_independent_confirmation(self):
        self.statuses = ["pending", "cancelled"]
        result = self.simulate()
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.statuses)
        self.assertIsNone(self.session.client.unconfirmed_job)
        self.assertEqual(self.routes.count(self.routes[2]), 1)

    def test_22_interrupt_running_prompt_lost_cancel_reply(self):
        self.missing_ack = True
        self.statuses = ["in_progress", "cancelled"]
        result = self.simulate()
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.statuses)
        self.assertIsNone(self.session.client.unconfirmed_job)
        self.assertEqual(self.routes.count(self.routes[2]), 2)

    def test_23_unconfirmed_prompt_waits_for_worker_cleanup(self):
        # A de-queued prompt may vanish. A 404 or a foreign result proves nothing.
        self.statuses = ["absent", "other", "absent", "absent"]
        result = self.simulate()
        self.assertEqual(self.session.client.unconfirmed_job, self.prompt)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["gpu_power"], "awaiting_watchdog")
        self.assertFalse(self.statuses)

    def test_24_cleanup_failure_is_durably_fenced(self):
        self.statuses = ["in_progress"] * 4
        self.missing_ack = True
        self.release_result = b"gpu_cleanup_failed"
        result = self.simulate()
        self.assertEqual(result["status"], "reconcile_required")
        self.assertEqual(result["gpu_power"], "cleanup_unconfirmed")
        self.assertEqual(result["reconcile_reason"], "gpu_cleanup_unconfirmed")
        with self.ledger._tx() as db:
            self.assertTrue(control.close_outbound(db, self.wid))
        self.assertNotIn("released", [e.get("state") for e in result["progress"]["events"]])
        # A later stop proves shutdown only. It cannot certify remote cleanup.
        self.meter.write_text(json.dumps(dict(self.window, stopped_at=time.time())))
        self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 1)
        observed = self.status()
        self.assertEqual(observed["status"], "reconcile_required")
        self.assertEqual(observed["gpu_power"], "stopped")
        self.assertNotIn("gpu_cost_cny", observed["progress"]["events"][-1])

    def test_25_shared_reuse_never_stops_another_holder_or_charges_its_time(self):
        self.statuses = ["cancelled"]
        outcome = self.simulate()
        self.assertEqual(outcome["gpu_power"], "awaiting_watchdog")
        self.meter.write_text(json.dumps(dict(self.window, window_id="other", stopped_at=time.time())))
        self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 0)
        self.meter.write_text(json.dumps(self.window) + "\n")
        self.lock.write_text(json.dumps(dict(owner="gateway", started_at=time.time(), pid=os.getpid())))
        self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 0)
        with gpu._locked(self.lock, wait=0):
            holder = dict(owner="gateway", started_at=time.time(), pid=os.getpid())
            self.lock.write_text(json.dumps(holder))
            before = self.commands.copy()
            self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 1)
            self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 0)
            self.assertEqual(self.status()["gpu_power"], "shared_reused")
            self.assertEqual(self.commands, before)
            self.assertEqual(json.loads(self.lock.read_bytes()), holder)
        end = time.time() + 600
        with self.meter.open("a") as f:
            f.write(json.dumps(dict(self.window, stopped_at=end)) + "\n")
        from datetime import UTC, datetime
        with patch.object(progress, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.fromtimestamp(end + 1, UTC)
            self.assertEqual(progress.record_stops(self.cfg.db_path, self.meter, self.lock), 1)
        stopped = self.status()["progress"]["events"][-1]
        self.assertEqual(stopped["state"], "stopped")
        held = stopped["lease_released_at"] - self.window["started_at"]
        self.assertEqual(stopped["gpu_cost_cny"], round(held * 2.05 / 3600, 5))
        self.assertGreater(stopped["gpu_window_s"], stopped["gpu_elapsed_s"] + 599)
        self.assertNotIn(self.window["window_id"], json.dumps(stopped))

    def test_abandoned_wake_cannot_be_replayed_after_restart(self):
        with self.ledger._tx() as db:
            db.execute("UPDATE studio_workflow_jobs SET status='running' WHERE job_id=?", (self.wid,))
        session = gpu.Session(self.cfg)
        session.acquired = time.time()
        with progress.bind(self.cfg.db_path, self.wid):
            session._register(b"Stopped")
        with self.ledger._tx() as db, patch.object(jobs, "_gone", return_value=True):
            jobs._prepare(db)
        self.assertEqual(self.status()["status"], "reconcile_required")
        self.assertFalse(self.commands)

    def test_cancel_in_keyframe_review_cannot_consume_redraw(self):
        with self.ledger._tx() as db:
            db.execute("UPDATE studio_workflow_jobs SET status='running' WHERE job_id=?", (self.wid,))
        def draw(*args):
            self.cancel()
            return None
        film = shoot.Film(dict(pack_dir=str(self.root), scenes=[{"i2v": True}] * 2), draw)
        with (progress.bind(self.cfg.db_path, self.wid), self.assertRaises(control.Cancelled)):
            shoot.run_rounds(SimpleNamespace(client=True, images=0), [film])
        events = [x for x in self.status()["progress"]["events"] if x["stage"] == "keyframe"]
        self.assertEqual([x["state"] for x in events], ["started", "cancelled"])
        self.assertEqual(events[-1]["redraws_used"], 0)
