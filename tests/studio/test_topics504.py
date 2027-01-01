"""No live generation, network, credentials, paid calls or remote writes."""
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tests.studio.approvals import approve
from content_platform.studio import articles, audit_download, delivery, jobs, operations, production, sync
from content_platform.studio.cli import build_studio_parser, dispatch_studio_cli
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.mcp_server import call_tool
from content_platform.studio.strategy import current_strategy


class TopicHandoff(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.cfg = load_studio_config(workspace_dir=root / "workspace", env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_RCLONE_REMOTE": "test:archive"})
        self.ledger = StudioLedger(self.cfg.db_path)
        self.handoff = root / "topic-8.json"
        self.request = dict(topic="公共规划中的人工智能应用", topic_version="topic-8-v2",
                            evidence_urls=["https://docs.example.org/notices/plan.html"])
        self.approval = dict(id=8, title=self.request["topic"], topic_version=self.request["topic_version"],
                             approved_at_cst=datetime.now(UTC).isoformat(), status="approved_for_media",
                             production_authorized=True, source_verified=True,
                             evidence_urls=self.request["evidence_urls"])
        self.enterContext(patch.dict(os.environ, STUDIO_APPROVED_TOPICS_DIR=str(root),
                                     STUDIO_TRUSTED_SOURCE_HOSTS="docs.example.org"))
        self.cards = root / "cards.sqlite"
        os.environ["STUDIO_APPROVED_TOPICS_DB"] = str(self.cards)
        self.write()

    def write(self, **overrides):
        record = {**self.approval, **overrides}
        self.handoff.write_text(json.dumps(record), encoding="utf-8")
        approve(self.cards, record)

    def test_require_matching_authorized_current_record(self):
        def ready(**change):
            return articles.zhihu_source_ready(self.cfg, **{**self.request, **change})

        self.assertTrue(ready())
        self.assertFalse(ready(topic_version="topic-8-v1"))
        self.assertFalse(ready(topic="另一份批准稿"))
        self.assertFalse(ready(evidence_urls=["https://docs.example.org/other.html"]))
        now = datetime.now(UTC)
        for fields in [
            {"id": 9}, {"title": "旧版"}, {"topic_version": "topic-8-v3"}, {"status": "pending_study"},
            {"production_authorized": False}, {"production_authorized": 1}, {"source_verified": False},
            {"approved_at_cst": (now - timedelta(days=8)).isoformat()},
            {"approved_at_cst": (now + timedelta(hours=1)).isoformat()},
            {"approved_at_cst": now.replace(tzinfo=None).isoformat()},
        ]:
            with self.subTest(fields=fields):
                self.write(**fields)
                self.assertFalse(ready())
        self.write()
        other = self.handoff.rename(self.handoff.with_suffix(".old"))
        self.assertFalse(ready())
        self.handoff.symlink_to(other)
        self.assertFalse(ready())

    def test_stale_export_cannot_revive_revoked_or_changed_approval(self):
        path = self.handoff.with_suffix(".sqlite")
        os.environ["STUDIO_APPROVED_TOPICS_DB"] = str(path)
        self.assertFalse(articles.zhihu_source_ready(self.cfg, **self.request))
        self.assertFalse(path.exists())
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE selfmedia_topic_cards (
            id INTEGER PRIMARY KEY, status TEXT, title TEXT, topic_version TEXT, approved_at_cst TEXT,
            evidence_urls TEXT, production_authorized INTEGER, source_verified INTEGER)""")
        values = dict(self.approval, evidence_urls=json.dumps(self.request["evidence_urls"]))
        db.execute("""INSERT INTO selfmedia_topic_cards VALUES
            (:id, :status, :title, :topic_version, :approved_at_cst, :evidence_urls,
             :production_authorized, :source_verified)""", values)
        db.commit()
        self.assertTrue(articles.zhihu_source_ready(self.cfg, **self.request))
        for field, changed in (("title", "revised"), ("topic_version", "topic-8-v3"), ("status", "pending_study"),
                               ("production_authorized", 0), ("source_verified", 0), ("evidence_urls", "[]"),
                               ("approved_at_cst", "")):
            with self.subTest(field=field):
                db.execute(f"UPDATE selfmedia_topic_cards SET {field}=?", (changed,))
                db.commit()
                self.assertFalse(articles.zhihu_source_ready(self.cfg, **self.request))
                db.execute(f"UPDATE selfmedia_topic_cards SET {field}=?", (values[field],))
                db.commit()

    def test_reject_fake_hosts_ports_redirects_and_empty_sources(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("No network lookup")):
            for url in ("https://docs.example.org.evil.example/policy", "https://docs.example.org:443/policy",
                        "https://docs.example.org@evil.example/policy", "http://docs.example.org/policy",
                        "https://docs.example.org/../plan", "https://docs.example.org/%2e%2e/plan",
                        "https://docs.example.org/open?url=other", "https://docs.example.org/"):
                with self.subTest(url=url):
                    self.write(evidence_urls=[url])
                    self.assertFalse(articles.zhihu_source_ready(self.cfg, self.request["topic"], [url],
                                                                  self.request["topic_version"]))
        self.assertFalse(articles.zhihu_source_ready(self.cfg, "如何核验 AI 周报", external=True))

    def test_external_topic_rejection_precedes_all_account_work(self):
        self.write(production_authorized=False)
        with (patch("content_platform.studio.publishers._wechat_qr_hash", return_value="ok"),
              patch("content_platform.studio.draft_media.official_target", return_value="ok"),
              patch("content_platform.studio.publishers.check_wechat_token_health") as access,
              patch.object(operations, "build_video_pack") as video,
              patch.object(operations, "compose_master_and_adaptations") as article,
              patch.object(production, "batch_session") as lease,
              patch.object(operations, "push_platform_draft") as send):
            for scope in ("today", "all"):
                result = operations.run_workflow(self.cfg, self.ledger, scope, **self.request)
                self.assertEqual(result["error"], "zhihu_evidence_required")
                self.assertEqual(result["succeeded"], 0)
            for method in (access, article, video, lease, send):
                method.assert_not_called()

    def _mock_dependencies(self):
        package = self.handoff.parent / "renderer"
        binary = package / "node_modules/.bin/remotion"
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o700)
        (package / "index.jsx").touch()
        self.enterContext(patch.dict(os.environ, STUDIO_REMOTION_DIR=str(package)))
        self.enterContext(patch("shutil.which", return_value=str(binary)))
        self.enterContext(patch("content_platform.studio.publishers._wechat_qr_hash", return_value="ok"))
        self.enterContext(patch("content_platform.studio.draft_media.official_target", return_value="ok"))
        self.enterContext(patch("content_platform.studio.poster.vision_route"))
        self.enterContext(patch("content_platform.studio.ledger.collect_cookie_warnings", return_value={
            "items": [dict(platform=name, days_left=1) for name in ("juejin", "zhihu")]}))
        self.enterContext(patch("content_platform.studio.publishers._resolve_cookie_storage", return_value=(True,)))
        self.enterContext(patch("content_platform.studio.publishers.check_wechat_token_health", return_value={"ok": True}))
        self.enterContext(patch("subprocess.run", return_value=subprocess.CompletedProcess(
            [], 0, stdout=json.dumps({"IsDir": True}))))

    def test_cli_uses_same_approval_boundary_and_internal_preview_cannot_count_as_delivery(self):
        self._mock_dependencies()
        args = build_studio_parser().parse_args([
            "run", "开始今日自媒体", "--topic", self.request["topic"],
            "--topic-version", self.request["topic_version"], "--evidence-url", self.request["evidence_urls"][0]])
        slot = dict(platform="zhihu", topic="calendar", time="", angle="", pillar="enterprise_admin_ai",
                    content_style="", title_pattern="")
        plan = dict(version=1, calendar=dict.fromkeys(operations.DAYS, [slot]))
        with (patch("content_platform.studio.cli.load_studio_config", return_value=self.cfg),
              patch.object(operations, "current_strategy", return_value=plan),
              patch.object(operations, "compose_master_and_adaptations") as compose,
              patch.object(production, "run_batch"), patch.object(operations, "push_platform_draft") as send):
            compose.return_value.ready = True
            compose.return_value.error = None
            compose.return_value.result = {"job_id": "abcd1234abcd", "gate_passed": True}
            send.return_value = {"ok": True, "status": "internal_preview", "archive_status": "verified"}
            final = dispatch_studio_cli(args)
        self.assertEqual(final["status"], "failed")
        self.assertEqual(final["result"]["succeeded"], 0)
        self.assertEqual(final["result"]["items"][0]["status"], "internal_preview")
        self.assertEqual(list(compose.call_args.kwargs["evidence_urls"]), self.request["evidence_urls"])

    def test_mcp_to_approved_revision_and_distinct_pet_channel(self):
        plan = current_strategy(self.cfg, self.ledger)
        pet = next(s for slots in plan["calendar"].values() for s in slots if s["platform"] == "douyin_pet")
        seen = {}
        self._mock_dependencies()

        def prepare(_cfg, **kw):
            account = kw.get("platform") or kw["platforms"][0]
            seen[account] = kw
            def stages():
                yield
                return {"job_id": "abcd1234abcd", "gate_passed": True}
            return production.Production(stages())

        def batch(cfg, works):
            for work in works:
                work.generate(None)

        def send(platform, bundle, config, **kwargs):
            if platform == operations.XHS:
                return dict(ok=True, status="manual_pack_ready", archive_status="verified")
            ids = {"juejin": "juejin:42", "wechat": "wechat:sample", "zhihu": "https://zhuanlan.zhihu.com/p/42/edit"}
            return dict(ok=True, status="draft_saved", archive_status="verified",
                        external_id=ids[platform], readback={"verified": True})

        with (patch.object(operations, "build_video_pack", side_effect=prepare),
              patch.object(operations, "compose_master_and_adaptations", side_effect=prepare),
              patch.object(production, "run_batch", side_effect=batch),
              patch.object(operations, "push_platform_draft", side_effect=lambda *a, **kw:
                           operations.LocalApproval({"input": Path(__file__)}, lambda: send(*a, **kw))),
              patch.object(operations, "_deliver_video", return_value=operations.LocalApproval(
                  {"input": Path(__file__)}, lambda: dict(ok=True, status="manual_pack_ready",
                                                         job_id="abcd1234abcd", archive_status="verified")))):
            job = call_tool("studio_run_workflow", dict(scope="all", use_llm=True, **self.request),
                            config=self.cfg, ledger=self.ledger)
            jobs.drain()
            final = jobs.job_status(self.ledger, job["job_id"])
        self.assertEqual(final["status"], "succeeded")
        self.assertEqual(len(seen), 11)
        self.assertEqual(seen["douyin_pet"]["topic"], pet["topic"])
        self.assertNotIn(self.request["evidence_urls"][0], seen["douyin_pet"]["guidance"])
        for name, kw in seen.items():
            if name != "douyin_pet":
                self.assertEqual(kw["topic"], self.request["topic"])
        self.assertEqual(list(seen["zhihu"]["evidence_urls"]), self.approval["evidence_urls"])
        zhihu = next(i for i in final["result"]["items"] if i["platform"] == "zhihu")
        self.assertEqual(zhihu["topic_version"], self.request["topic_version"])
        self.assertEqual(zhihu["content_id"], "abcd1234abcd")
        self.assertEqual(zhihu["external_id"], "https://zhuanlan.zhihu.com/p/42/edit")
        self.assertTrue(zhihu["readback_verified"])
        self.assertIn("delivery", {e["stage"] for e in final["progress"]["events"]})


class DownloadAudit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = load_studio_config(workspace_dir=temp.name, env={"STUDIO_RCLONE_REMOTE": "test:archive"})
        self.ledger = StudioLedger(self.config.db_path)
        file = Path(temp.name) / "source.md"
        file.write_bytes(b"abc")
        self.remote = {}
        self.enterContext(patch.object(sync.shutil, "which", return_value="rclone"))
        self.run_command = self.enterContext(patch.object(sync.subprocess, "run", side_effect=self.execute))
        output = delivery.archive(self.config, self.ledger, job_id="123456abcdef", platform="xiaohongshu",
                                  files={"cards/one.md": file}, status="manual_pack_ready",
                                  topic="example", title="example", gates=[{"passed": True}])
        self.folder = Path(output["archive_dir"])
        self.rel = "xiaohongshu/" + self.folder.name
        self.assertEqual(output["archive_status"], "verified")
        self.assertEqual(self.run_command.call_count, 2)
        self.run_command.reset_mock()

    def execute(self, cmd, **opts):
        if cmd[1] == "copy":
            folder = Path(cmd[2])
            self.remote = {f.relative_to(folder).as_posix(): f.read_bytes()
                           for f in folder.rglob("*") if f.is_file()}
        elif cmd[1] == "lsjson":
            rows = [{"Path": k, "Size": len(v)} for k, v in self.remote.items()]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(rows))
        elif cmd[1] == "cat":
            filename = cmd[2].split(self.rel + "/")[1]
            opts["stdout"].write(self.remote[filename])
        else:
            self.fail("unexpected remote operation")
        return subprocess.CompletedProcess(cmd, 0)

    def test_check_hashes_including_receipt_and_detect_same_size_damage(self):
        audit = audit_download.verify_download
        self.assertEqual(audit(self.config, self.rel)["verified_count"], 2)
        for name, raw in self.remote.items():
            with self.subTest(name=name):
                self.remote[name] = b"x" * len(raw)
                self.assertEqual(audit(self.config, self.rel)["reason"], "content_mismatch")
                self.remote[name] = raw
        self.assertTrue(all(c.args[0][1] in ("lsjson", "cat") for c in self.run_command.call_args_list))

    def test_local_change_escape_and_links_stop_before_remote_access(self):
        for bad in ("../title", "extra/" + self.rel, "/" + self.rel, "unsafe/item"):
            self.assertFalse(audit_download.verify_download(self.config, bad)["verified"])
        item = self.folder / "cards/one.md"
        item.write_bytes(b"xyz")
        self.assertFalse(audit_download.verify_download(self.config, self.rel)["verified"])
        item.unlink()
        item.symlink_to(self.folder / "receipt.json")
        self.assertFalse(audit_download.verify_download(self.config, self.rel)["verified"])
        self.run_command.assert_not_called()

    def test_reject_duplicate_remote_entries(self):
        with patch.object(sync.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps([{"Path": "x", "Size": 1}] * 2))):
            self.assertFalse(sync._compare_listing([], "remote", {"x": 1})["synced"])
