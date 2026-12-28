"""Offline workflow events: real temporary ledgers with isolated transport stubs."""

import json
import os
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from content_platform.studio import delivery, gpu_worker, jobs, operations, production, progress, publishers, shoot, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class EventTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.control = self.root / "control"
        self.control.touch(mode=0o700)
        lock = self.root / "admission.lock"
        lock.touch(mode=0o600)
        self.cfg = load_studio_config(workspace_dir=self.root, env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_GPU_LEASE_DIR": str(self.root / "leases"),
            "STUDIO_GPU_CONTROL": str(self.control), "STUDIO_GPU_ADMISSION_LOCK": str(lock),
            "STUDIO_GPU_ACTIVITY_FILE": str(self.root / "activity"),
            "STUDIO_GPU_AVATAR_URL": "http://localhost:1", "STUDIO_COMFY_URL": "http://localhost:2",
        })
        self.cfg.gpu_lease_dir.mkdir()
        self.ledger = StudioLedger(self.cfg.db_path)
        self.addCleanup(self.ledger.close)
        self.wid = uuid.uuid4().hex
        with self.ledger._tx() as db:
            jobs._prepare(db)
            db.execute("""INSERT INTO studio_workflow_jobs
                (job_id,action,request_hash,status,owner,created_at,updated_at)
                VALUES (?,'all','fixture','running',?,?,?)""", (self.wid, os.getpid(), jobs._now(), jobs._now()))
        self.enterContext(progress.bind(self.cfg.db_path, self.wid))

    def events(self, stage=None):
        record = jobs.job_status(self.ledger, workflow_id=self.wid)
        self.assertEqual(record["status"], "running")
        return [e for e in record["progress"]["events"] if stage is None or e["stage"] == stage]

    def states(self, stage):
        return [e["state"] for e in self.events(stage)]

    def server(self, release=True):
        self.enterContext(patch.object(gpu_worker, "_idle"))
        responses = dict(preflight=b"ready", state=b"Stopped", start=b"starting", ready=b"ready",
                         reserve=b"exclusive", check=b"exclusive", release=b"released" if release else b"failed")

        def controller(args, **kwargs):
            self.assertEqual(args[0], str(self.control))
            return SimpleNamespace(returncode=0, stdout=responses[args[1]])
        self.enterContext(patch.object(gpu_worker.subprocess, "run", side_effect=controller))

    def film(self, platform):
        root = self.root / platform
        root.mkdir()
        scenes = [dict(i2v=i in (0, 2), motion_prompt="Raise a cup", negative_prompt="static") for i in range(4)]

        def draw(gpu, index, attempt, frames):
            path = root / f"{index}.png"
            path.write_bytes(bytes([index, attempt]))
            scenes[index].update(start_pose_verified=True, start_frame_sha256=shoot._digest(path))
            return path

        return shoot.Film(dict(pack_dir=str(root), platform=platform, aspect="9:16", scenes=scenes), draw)

    @skipUnless(os.name == "posix", "POSIX flock")
    def test_fourteen_shots_visible_in_flight_and_no_invented_shutdown(self):
        self.server()
        films = [self.film(platform) for platform in video.VIDEO_PLATFORMS]
        accepted = dict(passed=True, score=9, dimensions=dict(anatomy=9.5, action=9, continuity=8.5))
        checks = [dict(error="motion_review_unavailable"),
                  dict(passed=False, feedback="Lift the cup higher.", score=8,
                       dimensions=dict(anatomy=9, action=6, continuity=9))]
        checks.extend([accepted.copy() for _ in range(14)])
        with gpu_worker.batch_session(self.cfg) as session:
            self.assertEqual(self.states("gpu"), ["wake_requested", "ready"])
            with patch.object(session, "motion") as render, patch.object(shoot, "review_motion", side_effect=checks):
                shoot.run_rounds(session, films)
                self.assertEqual(render.call_count, 15)
            self.assertEqual(self.states("gpu_cleanup"), [])
            self.assertEqual(self.states("motion").count("review_retry"), 1)
            rejected, = [e for e in self.events("motion") if e["state"] == "rejected"]
            self.assertEqual(rejected["action"], 6)
            passed = [e for e in self.events("motion") if e["state"] == "passed"]
            self.assertEqual(len(passed), 14)
            self.assertEqual({(e["platform"], e["shot"]) for e in passed},
                             {(p, shot) for p in video.VIDEO_PLATFORMS for shot in (1, 2)})
            self.assertEqual(self.states("keyframe").count("passed"), 14)
            self.assertEqual([passed[-1][k] for k in ("completed", "total", "attempt", "redraws_used")], [14, 14, 2, 1])
            self.assertEqual([passed[-1][k] for k in ("anatomy", "action", "continuity")], [9.5, 9, 8.5])
            self.assertNotIn("cup", json.dumps(self.events()))
        self.assertEqual(self.states("gpu_cleanup"), ["released"])
        self.assertEqual(self.states("gpu_power"), ["awaiting_watchdog"])
        self.assertFalse(session.path.exists())

    @skipUnless(os.name == "posix", "POSIX flock")
    def test_failed_cleanup_cannot_claim_release(self):
        self.server(release=False)
        with self.assertRaises(gpu_worker.Unavailable), gpu_worker.batch_session(self.cfg):
            pass
        self.assertEqual(self.states("gpu_cleanup"), ["failed"])
        self.assertEqual(self.states("gpu_power"), ["cleanup_unconfirmed"])

    def test_budget_denied_redraw_does_not_consume_an_attempt(self):
        first, second = self.film("douyin_ai"), self.film("shipinhao")
        first.draw = lambda *args: None
        gpu = SimpleNamespace(client=True, config=self.cfg, images=0, motion=lambda *a, **kw: None)
        with (patch.object(gpu_worker.RenderBudget, "admit", side_effect=lambda *a, extra: not extra),
              patch.object(shoot, "review_motion", return_value={"passed": True, "score": 9})):
            shoot.run_rounds(gpu, [first, second])
        self.assertEqual(first.error, "gpu_budget_exhausted")
        self.assertEqual(len(second.accepted), 2)
        self.assertEqual({e["redraws_used"] for e in self.events("motion")}, {0})

    def test_final_review_rejection_is_distinct_from_local_success(self):
        pack = dict(ok=True, gate_passed=True, status="manual_pack_ready", platform="shipinhao",
                    render_backend="digital_24g_wan22", i2v_shots_count=2, vlm_motion_score=9)
        with patch.object(operations.gates, "final_video_check", return_value={"passed": False}):
            result = operations._deliver_video(self.cfg, self.ledger, pack, "sample", "shipinhao", True)
        self.assertFalse(result["ok"])
        self.assertEqual(self.states("cinema_final"), ["started", "rejected"])
        self.assertFalse(self.events("onedrive"))

    def test_delivery_rejects_missing_or_mismatched_proof(self):
        slot = dict(platform="juejin", topic="sample", time="", angle="", title_pattern="",
                    pillar="opensource_automation", content_style="")
        plan = dict(version=1, calendar=dict.fromkeys(operations.DAYS, [slot]))
        receipt = dict(ok=True, archive_status="verified", status="draft_saved",
                       external_id="juejin:42", readback={"verified": True})
        with (patch.object(operations, "current_strategy", return_value=plan),
              patch.object(operations, "_preflight", return_value=""),
              patch.object(operations, "compose_master_and_adaptations") as compose,
              patch.object(production, "run_batch"), patch.object(operations, "push_platform_draft") as send):
            compose.return_value.ready = True
            compose.return_value.error = None
            compose.return_value.result = dict(job_id="abcd1234abcd", gate_passed=True)
            for platform, changes in (("juejin", dict(status=None)), ("juejin", dict(status="manual_pack_ready")),
                                      ("juejin", dict(external_id="")), ("juejin", dict(readback={})),
                                      ("juejin", dict(platform="wechat")), (operations.XHS, {})):
                with self.subTest(platform=platform, changes=changes):
                    slot["platform"] = platform
                    send.return_value = {**receipt, **changes}
                    result = operations.run_workflow(self.cfg, self.ledger)
                    self.assertFalse(result["ok"])
                    self.assertEqual(self.states("delivery")[-1], "blocked")

    def test_finishing_workers_share_the_same_progress_binding(self):
        def finish(platform):
            yield
            yield
            return progress.emit("compose", state="started", platform=platform)
        tasks = [production.Production(finish(p)) for p in video.VIDEO_PLATFORMS]
        with patch.object(production, "batch_session"):
            self.assertEqual(production.run_batch(self.cfg, tasks), [True] * len(tasks))
        self.assertEqual({e["platform"] for e in self.events("compose")}, set(video.VIDEO_PLATFORMS))

    def test_uncertain_write_reconciles_by_original_id_and_never_reposts(self):
        job_id = self.ledger.record_job(topic="Fixture", pillar="opensource_automation", status="prepared")
        files = {"cover.png": self.control}
        images = [self.root / f"slot{i}.png" for i in range(3)]
        urls = [f"https://a.juejin.cn/{n}" for n in range(4)]
        md = "Long text. " * 200 + "".join(f"![figure](./juejin/{p.name})" for p in images)
        packet = dict(title="A sample", markdown=md, inline_image_paths=images,
                      asset_hashes={"cover.png": publishers.digest(self.control.read_bytes())})
        sent, saved = [], {}

        def transport(url, data, **kwargs):
            action = url.rsplit("/", 1)[1]
            sent.append((action, self.states("draft_readback")))
            if action == "create":
                saved.update(json.loads(data))
                return b'{"err_no":0,"data":{"id":"123"}}'
            self.assertEqual(json.loads(data), {"draft_id": "123"})
            if len(sent) == 2:
                raise TimeoutError()
            return json.dumps({"err_no": 0, "data": {"article_draft": dict(saved, id="123")}}).encode()

        def dispatch():
            return publishers._push_reviewed(self.cfg, self.ledger, platform="juejin", packet=packet,
                    pkt_path=self.root / "packet.json", files=files, bundle=dict(job_id=job_id, topic="Fixture"),
                    checks={}, scores=[])

        with (patch.object(publishers, "_resolve_cookie_storage", return_value=(True, True)),
              patch.object(publishers, "run_in_browser", return_value=urls),
              patch.object(publishers, "http_fetch", side_effect=transport),
              patch.object(publishers, "verify_remote", return_value=dict(
                  verified=True, cover_verified=True, body_chars=1900, remote_images=3)),
              patch.object(publishers.gates, "acceptance", return_value={"passed": True}),
              patch.object(publishers, "archive", return_value={}) as archive):
            self.assertEqual(dispatch()["status"], "unconfirmed")
            archive.assert_not_called()
            self.assertEqual(self.states("draft_readback"), ["started", "unconfirmed"])
            self.assertEqual(dispatch()["status"], "draft_saved")
            archive.assert_not_called()
            self.assertEqual(dispatch()["mode"], "draft-reused")
        self.assertEqual(sent, [("create", []), ("detail", ["started"]),
                                ("detail", ["started", "unconfirmed", "readback_only"])])
        self.assertEqual(self.states("draft_save"), ["started", "reference_saved"])
        self.assertEqual(self.states("draft_readback")[-3:], ["readback_only", "verified", "reused_verified"])
        self.assertNotIn("juejin:123", json.dumps(self.events()))

    def test_cloud_receipt_marks_manifest_only(self):
        source = self.root / "manual.md"
        source.write_text("sample")
        with patch.object(delivery, "sync_to_onedrive", side_effect=[dict(synced=False), dict(synced=True)]):
            for _ in range(2):
                delivery.archive(self.cfg, self.ledger, job_id="a" * 12, platform="xiaohongshu",
                                 topic="manual", title="sample", status="manual_pack_ready",
                                 gates=[dict(passed=True)], files={"manual.md": source})
        self.assertEqual(self.states("onedrive"), ["started", "pending", "started", "manifest_verified"])
