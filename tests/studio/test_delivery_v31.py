"""Offline handoff tests with real gates, a temporary ledger and simulated remote transports."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import composer, delivery, operations, publishers, sync
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.recipes import resolve_recipe
from content_platform.studio.video import VIDEO_PLATFORMS


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        terms = root / "terms"
        terms.write_text("模拟禁用词", encoding="utf-8")
        empty = root / "empty"
        empty.touch()
        self.config = load_studio_config(
            workspace_dir=root / "workspace", kmm_notes_dir=root / "notes",
            env={"STUDIO_RCLONE_REMOTE": "test:Obsidian/自媒体工坊", "STUDIO_PII_BLOCKLIST_FILE": str(terms),
                 "STUDIO_WECHAT_ENV_FILE": str(empty)},
        )
        self.config.ensure_workspace()
        self.ledger = StudioLedger(self.config.db_path)
        self.addCleanup(self.ledger.close)
        with patch.object(composer, "render_excalidraw_diagram", return_value={"png_path": "", "svg_path": ""}):
            self.bundle = composer.compose_master_and_adaptations(
                self.config, topic="开源网关的本地验证", pillar="opensource_automation", ledger=self.ledger,
                use_llm=False, offline_only=True, evidence_urls=["https://docs.python.org/3/"],
            )
        self.assertTrue(self.bundle["gate_passed"])
        self.source = Path(self.bundle["bundle_dir"])
        self.spec = json.loads((self.source / "xiaohongshu_spec.json").read_text(encoding="utf-8"))
        self.gates = delivery.gate_summary(self.bundle["gates"]["xiaohongshu"])

    def _push(self, platform, **options):
        return publishers.push_platform_draft(platform, self.bundle, self.config, ledger=self.ledger,
                                              offline_only=True, **options)

    def test_xhs_failed_body_prior_gate_and_wrong_card_count_never_render_or_upload(self):
        with (patch.object(publishers, "render_xhs_carousel") as render,
              patch.object(delivery, "sync_to_onedrive") as upload):
            for case in ("body", "bundle", "cards", "prior"):
                with self.subTest(case=case):
                    self.bundle.update(xiaohongshu=dict(self.spec), gate_passed=case != "bundle")
                    if case == "body":
                        self.bundle["xiaohongshu"]["body"] += "模拟禁用词"
                    elif case == "cards":
                        self.bundle["xiaohongshu"]["cards"] = self.spec["cards"][:-1]
                    elif case == "prior":
                        self.bundle["gates"]["xiaohongshu"]["passed"] = False
                    result = self._push("xiaohongshu")
                    self.assertEqual(result["status"], "blocked")
                    self.assertFalse(result["ok"])
                    self.assertNotIn("模拟禁用词", json.dumps(result, ensure_ascii=False))
            render.assert_not_called()
            upload.assert_not_called()

    def test_xhs_visible_text_is_subject_to_the_same_blocklist(self):
        with (patch.object(publishers, "render_xhs_carousel", side_effect=AssertionError("rendered unsafe copy")),
              patch.object(delivery, "sync_to_onedrive") as upload):
            for field in ("titles", "tags", "cards"):
                with self.subTest(field=field):
                    spec = json.loads(json.dumps(self.spec))
                    if field == "cards":
                        spec["cards"][2]["headline"] = "模拟禁用词"
                    else:
                        spec[field][0] = "模拟禁用词"
                    self.bundle["xiaohongshu"] = spec
                    self.assertEqual(self._push("xiaohongshu")["status"], "blocked")
            upload.assert_not_called()

    def test_xhs_blank_fallback_and_live_publish_are_blocked(self):
        with (patch.object(publishers, "render_xhs_carousel", return_value={"renderer": "stdlib_png_fallback"}),
              patch.object(delivery, "sync_to_onedrive") as upload):
            self.assertEqual(publishers.push_platform_draft("xiaohongshu", self.bundle, self.config,
                                                            ledger=self.ledger)["status"], "blocked")
            for platform in (*delivery.DRAFTS, delivery.XHS):
                with self.assertRaises(PolicyViolationError):
                    self._push(platform, auto_publish=True)
            upload.assert_not_called()

    def _archive(self, platform, files):
        remote_id = {"juejin": "juejin:123", "zhihu": "https://zhuanlan.zhihu.com/p/123/edit",
                     "wechat": "wechat:sample"}.get(platform, "")
        evidence = {}
        gates = list(self.gates)
        if platform in VIDEO_PLATFORMS:
            from tests.studio.test_video504 import archive_proof
            evidence = archive_proof(platform, self.source, files, resolve_recipe(None, platform))
            gates.append(dict(name="cinema_final", passed=True))
        return delivery.archive(
            self.config, self.ledger, platform=platform, files=files, job_id=self.bundle["job_id"],
            topic=self.bundle["topic"], date=self.bundle["date"], title=self.bundle["topic"], gates=gates,
            status="draft_saved" if remote_id else "manual_pack_ready", external_id=remote_id, **evidence,
        )

    def test_eleven_destinations_are_copy_only_and_verified_recursively(self):
        platforms = (*delivery.DRAFTS, delivery.XHS, *VIDEO_PLATFORMS)
        self.assertEqual(set(platforms), {"juejin", "zhihu", "wechat", "xiaohongshu", "douyin_ai", "douyin_pet",
                                          "shipinhao", "kuaishou", "bilibili", "youtube_shorts", "tiktok"})
        (self.source / "private_draft_packet.json").write_text("{}")
        source = self.source / "master_draft.md"
        for platform in platforms:
            with self.subTest(platform=platform):
                folder = f"{self.bundle['date']}-{self.bundle['slug']}"
                remote = f"test:自媒体工坊/{platform}/{folder}"
                if platform in VIDEO_PLATFORMS:
                    movie = "feature_16x9.mp4" if platform == "bilibili" else "short_9x16.mp4"
                    names = ["cover.png", "cover.review.json", movie, "captions.srt", "发布粘贴卡.md",
                             "script.md", "cinema_evidence.json", "jianying_draft/draft_content.json",
                             "jianying_draft/assets/cover.png", "evidence/shot_01_01.triptych.png",
                             "evidence/shot_04_01.triptych.png"]
                    if platform == "shipinhao":
                        names.append("evidence/shot_outro.png")
                elif platform == delivery.XHS:
                    names = ["发布粘贴卡.md", "01_封面.png", *(f"0{i}_内容卡.png" for i in range(2, 6))]
                else:
                    names = [f"{platform}.md", "diagram.png", "cover.png"]
                expected = set(names) | {"receipt.json"}
                local = self.config.workspace_dir / "deliveries" / platform / folder

                def rclone(cmd, *, local=local, remote=remote, expected=expected, **kwargs):
                    self.assertIn(cmd[1], ("copy", "lsjson"))
                    if cmd[1] == "copy":
                        self.assertEqual(cmd[2:4], [str(local), remote])
                        self.assertIn("--immutable", cmd)
                        self.assertNotIn("--update", cmd)
                        return subprocess.CompletedProcess(cmd, 0)
                    self.assertEqual(cmd[2], remote)
                    self.assertIn("--recursive", cmd)
                    self.assertIn("--files-only", cmd)
                    rows = [{"Path": p.relative_to(local).as_posix(), "Size": p.stat().st_size}
                            for p in local.rglob("*") if p.is_file()]
                    self.assertEqual({r["Path"] for r in rows}, expected)
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(rows))

                with (patch.object(sync.shutil, "which", return_value="rclone"),
                      patch.object(sync.subprocess, "run", side_effect=rclone) as run):
                    result = self._archive(platform, {name: source for name in names})
                self.assertEqual([c.args[0][1] for c in run.call_args_list], ["copy", "lsjson"])
                self.assertEqual(result["archive_status"], "verified")
                self.assertEqual(result["onedrive_sync"]["missing_files"], [])
                self.assertEqual(result["onedrive_sync"]["size_mismatch"], [])
                self.assertEqual(result["onedrive_sync"]["verified_count"], len(expected))
        rows = operations.delivery_queue(self.config, self.ledger)["items"]
        self.assertEqual({i["platform"] for i in rows}, set(platforms))
        self.assertTrue(all(i["archive_status"] == "verified" for i in rows))
        self.assertEqual({i["platform"] for i in rows if i["jianying_ready"]}, set(VIDEO_PLATFORMS))
        self.assertEqual({i["platform"] for i in rows if i["draft_url"]}, set(delivery.DRAFTS))
        self.assertEqual(next(i["draft_url"] for i in rows if i["platform"] == "wechat"), "https://mp.weixin.qq.com/")

    def test_extra_or_modified_local_files_never_leave_an_existing_handoff(self):
        files = {"juejin.md": self.source / "juejin.md"}
        with patch.object(delivery, "sync_to_onedrive", return_value={"synced": False}) as upload:
            local = Path(self._archive("juejin", files)["archive_dir"])
            unexpected = local / "other_draft_packet.json"
            unexpected.write_text("{}")
            with self.assertRaises(PolicyViolationError):
                self._archive("juejin", files)
            unexpected.unlink()
            article = local / "juejin.md"
            article.write_bytes(b"x" * article.stat().st_size)
            with self.assertRaises(PolicyViolationError):
                self._archive("juejin", files)
            article.unlink()
            with self.assertRaises(PolicyViolationError):
                self._archive("juejin", files)
            self.assertEqual(upload.call_count, 1)

    def test_readback_checks_full_relative_paths_sizes_and_count(self):
        source = self.config.workspace_dir / "portable"
        nested = source / "assets" / "frame.png"
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b"png")
        item = {"Path": "assets/frame.png", "Size": 3}
        for rows in ([], [{"Path": "frame.png", "Size": 3}], [{**item, "Size": 2}], [item, {"Path": "extra", "Size": 1}]):
            with (self.subTest(rows=rows), patch.object(sync.shutil, "which", return_value="rclone"),
                  patch.object(sync.subprocess, "run", side_effect=[
                      subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0, stdout=json.dumps(rows))
                  ])):
                self.assertFalse(sync.sync_to_onedrive(source, "douyin_ai/example", self.config)["synced"])
        with (patch.object(sync.shutil, "which", return_value="rclone"),
              patch.object(sync.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stderr="ignored")) as run):
            result = sync.sync_to_onedrive(source, "douyin_ai/example", self.config)
            self.assertFalse(result["synced"])
            self.assertNotIn("ignored", json.dumps(result))
            self.assertEqual(len(run.call_args_list), 2)
            self.assertIn("copy", run.call_args_list[0].args[0])
            self.assertIn("lsjson", run.call_args_list[1].args[0])
            self.assertTrue(result["reconcile_required"])

    def test_only_one_concurrent_writer_and_dedupe_survives_restart(self):
        packet = {"title": "标题", "markdown": "正文"}
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(lambda i: delivery.reserve_draft(self.ledger, "juejin", packet, str(i)), range(8)))
        keys = [key for key, _ in attempts if key]
        self.assertEqual(len(keys), 1)
        self.assertEqual(attempts.count(("", "")), 7)
        delivery.confirm_draft(self.ledger, keys[0], "juejin:123")
        reopened = StudioLedger(self.config.db_path)
        self.addCleanup(reopened.close)
        self.assertEqual(delivery.reserve_draft(reopened, "juejin", packet, "again"), ("", "juejin:123"))
        self.assertTrue(delivery.reserve_draft(reopened, "zhihu", packet, "other")[0])
        self.assertTrue(delivery.reserve_draft(reopened, "juejin", {**packet, "markdown": "修订版"}, "new")[0])

    def _dispatch_test_packet(self):
        source = self.source / "wechat.md"
        files = {"wechat.md": source, "cover.png": source, **{f"wechat/{i}.png": source for i in range(3)}}
        packet = {"title": self.bundle["wechat_title"], "markdown": source.read_text(encoding="utf-8"),
                  "html": "", "inline_image_paths": [source] * 3,
                  "asset_hashes": {name: publishers.digest(path.read_bytes()) for name, path in files.items()}}
        return publishers._push_reviewed(
            self.config, self.ledger, platform="wechat", packet=packet, pkt_path=self.source / "packet.json",
            files=files, bundle=self.bundle, checks={}, scores=self.gates)

    def test_unsent_can_retry_and_confirmed_draft_is_reused_after_archive_failure(self):
        replies = [{"ok": False, "status": "failed", "error": "wechat token failed", "unsent": True},
                   {"ok": True, "status": "draft_saved", "external_id": "wechat:sample",
                    "readback": {"verified": True, "body_chars": 1900, "cover_verified": True, "remote_images": 3}}]
        with (patch.object(publishers, "_push_wechat_live_draft", side_effect=replies) as push,
              patch.object(delivery, "sync_to_onedrive", side_effect=[{"synced": False}, {"synced": True}]) as upload):
            self.assertEqual(self._push("wechat", dry_run=True)["status"], "draft_packet_ready")
            push.assert_not_called()
            self.assertEqual(self._dispatch_test_packet()["status"], "failed")
            upload.assert_not_called()
            self.assertEqual(self._dispatch_test_packet()["archive_status"], "pending")
            result = self._dispatch_test_packet()
            self.assertEqual(result["archive_status"], "verified")
            self.assertEqual(result["external_id"], "wechat:sample")
            self.assertEqual(push.call_count, 2)
            self.assertEqual(upload.call_count, 2)

    def test_ambiguous_remote_receipt_is_not_replayed_or_archived(self):
        unknown = {"ok": False, "status": "unconfirmed", "error": "readback timeout"}
        with (patch.object(publishers, "_push_wechat_live_draft", return_value=unknown) as push,
              patch.object(delivery, "sync_to_onedrive") as upload):
            for _ in range(2):
                self.assertEqual(self._dispatch_test_packet()["status"], "unconfirmed")
            push.assert_called_once()
            upload.assert_not_called()

    def test_previous_blank_preview_is_never_uploaded_when_rendering_recovers(self):
        handoff = self.config.xhs_handoff_dir / "preview"
        handoff.mkdir(parents=True)
        cards = [handoff / ("01_封面.png" if i == 1 else f"0{i}_内容卡.png") for i in range(1, 6)]
        paste = handoff / "发布粘贴卡.md"
        paste.write_text("预览", encoding="utf-8")
        pack = {"cards": [str(p) for p in cards], "paste_card_path": str(paste), "pack_dir": str(handoff)}
        with (patch.object(publishers, "render_xhs_carousel", side_effect=[
            dict(pack, renderer="stdlib_png_fallback"), dict(pack, renderer="playwright")
        ]), patch.object(delivery, "sync_to_onedrive", return_value={"synced": True}) as upload):
            for card in cards:
                card.write_bytes(b"empty")
            self._push("xiaohongshu", dry_run=True)
            upload.assert_not_called()
            for card in cards:
                card.write_bytes(b"ready")
            result = self._push("xiaohongshu")
            self.assertEqual(result["mode"], "manual-handoff")
            upload.assert_not_called()
            archive = self._archive("xiaohongshu", {p.name: p for p in [*cards, paste]})
            self.assertEqual(archive["archive_status"], "verified")
            upload.assert_called_once()
            archived = Path(upload.call_args.args[0])
            for card in cards:
                self.assertEqual((archived / card.name).read_bytes(), b"ready")
