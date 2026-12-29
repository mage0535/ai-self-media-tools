"""Offline end-to-end tests against a real loopback server and isolated WAL ledger."""
from __future__ import annotations

import http.client
import json
import os
import secrets
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import jobs
from content_platform.studio.config import load_studio_config
from content_platform.studio.http_service import make_studio_http_server
from content_platform.studio.ledger import StudioLedger

_BASE = "/api/dashboard/"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self._access = secrets.token_urlsafe()
        credential = root / "access"
        credential.write_text(self._access)
        status = root / "status.json"
        status.write_text(json.dumps({"juejin": {"days_left": 2}, "zhihu": {"days_left": 12}}))
        self.config = load_studio_config(workspace_dir=root / "workspace", kmm_notes_dir=root / "notes",
            env={"STUDIO_HTTP_HOST": "localhost", "STUDIO_HTTP_PORT": "0",
                 "STUDIO_AUTH_TOKEN_FILE": str(credential), "STUDIO_COOKIE_STATUS_FILE": str(status)})
        env = patch.dict(os.environ, {"STUDIO_AUTH_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)
        self.server = make_studio_http_server(self.config)
        self.ledger = self.server.studio_ledger
        worker = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, data=None, *, headers=None, expected=200, bearer=True):
        h = {"Authorization": "Bearer " + self._access} if bearer else {}
        h.update(headers or {})
        body = None if data is None else json.dumps(data).encode()
        client = http.client.HTTPConnection(*self.server.server_address[:2], timeout=5)
        try:
            client.request("POST" if body is not None else "GET", path, body=body, headers=h)
            response = client.getresponse()
            payload = response.read()
            self.assertEqual(response.status, expected, path)
            self.assertFalse(self._access.encode() in payload)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.headers = response.headers
            if response.getheader("Content-Type", "").startswith("application/json"):
                return json.loads(payload)
            return payload
        finally:
            client.close()

    def test_auth_session_csrf_and_immediate_logout(self):
        self.assertIn(b'type="password"', self.request("/dashboard", bearer=False, expected=401))
        for api in ("overview", "deliveries", "metrics", "strategy", "audit", "jobs", "jobs/unknown",
                    "thumbnail/job/avatar", "not-found"):
            self.request(_BASE + api, bearer=False, expected=401)
        for api in ("login", "logout", "strategy", "jobs", "published", "metrics"):
            self.request(_BASE + api, {}, bearer=False, expected=401)
        self.request(_BASE + "login", {}, headers={"Origin": "https://example.invalid"}, expected=403)
        self.request(_BASE + "login", {})
        cookie = self.headers["Set-Cookie"]
        self.assertTrue(all(s in cookie for s in ("HttpOnly", "SameSite=Strict", "Max-Age=")))
        self.assertFalse(self._access in cookie)
        headers = {"Cookie": cookie.split(";")[0]}
        shell = self.request("/dashboard", bearer=False, headers=headers)
        self.assertIn("自媒体工坊".encode(), shell)
        self.assertIn("frame-ancestors 'none'", self.headers["Content-Security-Policy"])
        self.request("/mcp", {"method": "ping"}, bearer=False, headers=headers, expected=401)
        self.request(_BASE + "metrics", {}, bearer=False, headers=headers, expected=403)
        headers["X-Studio-Request"] = "dashboard"
        self.request(_BASE + "logout", {}, bearer=False, headers={**headers, "Origin": "null"}, expected=403)
        self.request(_BASE + "overview", bearer=False, headers=headers)
        self.request(_BASE + "logout", {}, bearer=False, headers=headers)
        self.request(_BASE + "overview", bearer=False, headers=headers, expected=401)
        self.request(_BASE + "unknown", expected=404)
        self.request(_BASE + "jobs/unknown", expected=404)

    def test_binding_and_fail_closed(self):
        for host in ("", "example.invalid", "0", "*"):
            with self.assertRaises(ValueError):
                make_studio_http_server(replace(self.config, http_host=host))
        from content_platform.studio.http_service import _is_authorized
        self.assertFalse(_is_authorized({}, ""))

    def test_real_overview_and_gate_audit(self):
        for client in ("openmausbot", "hermes", "relay-hermes"):
            self.request("/mcp", {"id": 1, "method": "initialize"}, headers={"X-Studio-Client": client})
        self.ledger.record_finops(job_id="", stage="compose", provider="local", model="sample", input_tokens=17)
        bundle = self.config.drafts_dir / "demo"
        bundle.mkdir(parents=True)
        jid = self.ledger.record_job(topic="公开技术话题", pillar="opensource_automation",
                                     bundle_dir=str(bundle), status="blocked", gate_passed=False)
        from content_platform.studio.gates import run_all_gates
        report = run_all_gates("演示", platform="douyin_pet").to_dict()
        report["redacted_text"] = self._access
        (bundle / "bundle.json").write_text(json.dumps({"job_id": jid, "gates": {"douyin_pet": report}}))
        overview = self.request(_BASE + "overview")
        self.assertEqual(overview["success_rate"], 0)
        self.assertIsNone(overview["cost_usd_24h"])
        self.assertIsNone(overview["finops"][0]["cost_usd"])
        self.assertEqual(overview["finops"][0]["tokens"], 17)
        self.assertEqual(len(overview["cookie_check"]["items"]), 2)
        self.assertEqual(sum(bool(c["last_seen"]) for c in overview["clients"]), 3)
        audit = self.request(_BASE + "audit")["items"][0]
        self.assertEqual(len(audit["gates"]), 5)
        self.assertNotIn("bundle_dir", audit)
        self.assertTrue(any(not x["passed"] for x in audit["gates"]))

    def test_metrics_and_strategy_versions(self):
        record = {"platform": "douyin_pet", "title": "观察日记", "views": 52, "completion_rate": 53.5}
        self.assertEqual(1, self.request(_BASE + "metrics", {"records": [record]})["inserted"])
        stats = self.request(_BASE + "metrics")
        self.assertEqual(stats["top"][0]["views"], 52)
        self.assertEqual(stats["groups"][0]["completion_rate"], 53.5)
        self.assertTrue(stats["trend"] and stats["weights"])
        current = self.request(_BASE + "strategy")["current"]
        body = {"version": current["version"], "strategy": {"experiments": current["experiments"]}}
        updated = self.request(_BASE + "strategy", body)
        self.assertGreater(updated["version"], current["version"])
        self.request(_BASE + "strategy", body, expected=409)
        self.assertGreaterEqual(len(self.request(_BASE + "strategy")["history"]), 2)
        self.request(_BASE + "metrics", {"records": []}, expected=400)
        self.request(_BASE + "strategy", {"version": updated["version"], "strategy": {"auto_publish": True}}, expected=400)

    def test_jobs_isolation_and_duplicate_submissions(self):
        for data in ({"action": "publish"}, {"action": "today", "auto_publish": True}):
            self.request(_BASE + "jobs", data, expected=400)
        with self.assertRaises(ValueError):
            jobs.enqueue(self.config, self.ledger, "all", {"dry_run": False})
        release = threading.Event()
        began = threading.Event()

        def work(*args):
            began.set()
            release.wait(5)
            return {"ok": True, "token": self._access, "summary": "ok"}

        with patch.object(jobs, "_execute", side_effect=work) as execute:
            try:
                data = self.request(_BASE + "jobs", {"action": "today"}, expected=202)
                self.assertTrue(began.wait(3))
                with ThreadPoolExecutor(max_workers=4) as pool:
                    repeats = list(pool.map(lambda _: jobs.enqueue(self.config, self.ledger, "today"), range(4)))
                self.assertTrue(all(x["job_id"] == data["job_id"] for x in repeats))
                other = jobs.enqueue(self.config, self.ledger, "today", {"topic": "另一篇公开技术笔记"})
                self.assertNotEqual(other["job_id"], data["job_id"])
            finally:
                release.set()
                jobs.drain()
            self.assertEqual(execute.call_count, 2)
        status = self.request(_BASE + "jobs/" + data["job_id"])
        self.assertEqual(status["result"], {"ok": True, "summary": "ok"})
        self.assertEqual(status["status"], "succeeded")
        self.assertEqual(len(self.request(_BASE + "jobs")["items"]), 2)
        self.assertEqual(jobs.job_status(StudioLedger(self.config.db_path), data["job_id"]), status)
        with patch.object(jobs, "_execute", side_effect=RuntimeError(self._access)):
            failed = self.request(_BASE + "jobs", {"action": "sync_metrics"}, expected=202)
            jobs.drain()
        self.assertEqual(self.request(_BASE + "jobs/" + failed["job_id"])["status"], "failed")

    def test_dashboard_workflow_events_are_typed_and_redacted(self):
        key = "b" * 32
        events = [
            dict(stage="topic_fallback", state="retry", platform="wechat", attempt=1, error="duplicate_draft",
                 title=self._access, at="2026-01-01T17:02:03Z", seq=1),
            dict(stage="gpu", state="wake_requested", lease_ref=self._access, seq=2),
            dict(stage="keyframe", state="passed", platform="douyin_pet", shot=1, scene=3, seq=3,
                 completed=2, total=6, keyframe_redraws_used=2, relevance=0.96, prompt=self._access),
            dict(stage="motion", state="rejected", shot=1, attempt=2, action=7.5, anatomy=9,
                 continuity=9.5, redraws_used=1, gpu_inference_s=94.51, error="motion_rejected", seq=4),
            dict(stage="motion", state=self._access, error=self._access, at=self._access, platform=self._access,
                 feedback=self._access, shot=False, attempt=-1, content_id=self._access, total=1e15, seq=5),
            dict(stage="motion", state="passed", seq=5),
            dict(stage=self._access, state="failed", seq=6),
        ]
        with self.ledger._tx() as db:
            jobs._prepare(db)
            db.execute("""INSERT INTO studio_workflow_jobs
                (job_id,action,request_hash,status,owner,created_at,updated_at,progress)
                VALUES (?,'all','sample','running',?,'now','now',?)""",
                       (key, os.getpid(), json.dumps(dict(events=events, title=self._access))))
        listed = self.request(_BASE + "jobs")["items"][0]
        detail = self.request(_BASE + "jobs/" + key)
        self.assertEqual(listed["progress"], detail["progress"])
        shown = detail["progress"]["events"]
        self.assertEqual([r["seq"] for r in shown], [1, 2, 3, 4, 5])
        self.assertEqual(shown[0]["error"], "duplicate_draft")
        self.assertEqual(shown[0]["at"], "2026-01-01T17:02:03.000+00:00")
        self.assertEqual(shown[2]["keyframe_redraws_used"], 2)
        self.assertEqual(shown[2]["relevance"], .96)
        self.assertEqual(shown[3]["action"], 7.5)
        self.assertEqual(shown[4], {"stage": "motion", "seq": 5})
        self.assertNotIn("lease_ref", shown[1])

    def test_delivery_thumbnail_and_mark_only(self):
        cover = self.config.workspace_dir / "cover.png"
        cover.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        Image.new("RGB", (8, 8)).save(cover)
        item = {"job_id": "demo", "platform": "zhihu", "title": "技术笔记", "archive_status": "verified",
                "cover_path": str(cover), "draft_url": "javascript:void(0)", "paste_card": "学习笔记"}
        with patch("content_platform.studio.dashboard.Dashboard._deliveries", return_value=[item]):
            row = self.request(_BASE + "deliveries")["items"][0]
            self.assertEqual(row["draft_url"], "")
            self.assertNotIn("cover_path", row)
            self.assertEqual(self.request(_BASE + "thumbnail/demo/zhihu"), cover.read_bytes())
            item["cover_path"] = str(self.config.auth_token_file)
            self.request(_BASE + "thumbnail/demo/zhihu", expected=404)
            self.request(_BASE + "thumbnail/demo/elsewhere", expected=404)
        with patch("content_platform.studio.operations.mark_published", return_value={"ok": True}) as mark:
            key = {"job_id": "demo", "platform": "zhihu"}
            self.request(_BASE + "published", {**key, "auto_publish": True}, expected=400)
            mark.assert_not_called()
            self.request(_BASE + "published", {**key, "metrics": {"views": 357}})
            mark.assert_called_once_with(self.config, self.ledger, "demo", "zhihu", metrics={"views": 357})


    def test_archive_audit_and_published_confirmation(self):
        from content_platform.studio.delivery import remember

        jid = self.ledger.record_job(topic="离线样例", pillar="douyin_pet", status="not_ready", gate_passed=True)
        detail = {"job_id": jid, "platform": "douyin_pet", "title": "离线样例", "status": "not_ready",
                  "archive_status": "blocked", "gates": [{"name": "pet_safety", "passed": True,
                                                            "score": 95, "findings": []}]}
        remember(self.ledger, detail)
        self.ledger.record_finops(job_id=jid, stage="compose", provider="local", model="demo", cost_usd=0.05)
        overview = self.request(_BASE + "overview")
        self.assertEqual(overview["success_rate"], 0)
        self.assertEqual(overview["cost_usd_24h"], 0.05)
        audit = self.request(_BASE + "audit")["items"][0]
        self.assertEqual(audit["gates"][0]["name"], "pet_safety")
        params = {"job_id": jid, "platform": detail["platform"], "metrics": {"completion_rate": 75}}
        self.request(_BASE + "published", params, expected=400)
        remember(self.ledger, {**detail, "status": "manual_pack_ready", "archive_status": "verified"})
        self.assertTrue(self.request(_BASE + "published", params)["local_only"])
        self.assertTrue(self.request(_BASE + "deliveries")["items"][0]["published"])
        self.assertEqual(self.request(_BASE + "metrics")["top"][0]["completion_rate"], 75)

    @unittest.skipUnless(os.name == "posix", "process liveness detection is POSIX-specific")
    def test_interrupted_job_is_not_replayed(self):
        self.assertEqual(jobs.list_jobs(self.ledger), [])
        with self.ledger._tx() as db:
            jobs._prepare(db)
            db.execute("""INSERT INTO studio_workflow_jobs
                (job_id,action,request_hash,status,owner,created_at,updated_at,result,error) VALUES (
                'cancelled','today','empty','running',?,'','','','')""", (os.getpid()+1,))
        with patch.object(jobs.os, "kill", side_effect=ProcessLookupError), patch.object(jobs, "_execute") as execute:
            self.assertEqual(jobs.job_status(self.ledger, "cancelled")["status"], "interrupted")
            execute.assert_not_called()
