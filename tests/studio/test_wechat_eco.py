"""Only synthetic, non-scannable image fixtures and isolated draft endpoints are used."""
import json
import secrets
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from content_platform.studio import delivery, draft_media, gates, publishers, templates
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class WechatFollowTests(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        root = Path(space.name)
        # These tests isolate upload and pixel integrity. Decoding is exercised separately.
        self.enterContext(patch.object(draft_media, "_qr_target", return_value="fixture-destination"))
        self.card = root / "portrait.jpg"
        poster = Image.new("RGB", (380, 560), "white")
        ImageDraw.Draw(poster).ellipse((70, 180, 300, 410), fill="navy")
        poster.save(self.card)
        empty = root / "empty"
        empty.touch()
        self.cfg = load_studio_config(workspace_dir=root / "workspace", env={
            "STUDIO_WECHAT_ENV_FILE": str(empty), "STUDIO_SHIPINHAO_QR_FILE": str(self.card),
            "STUDIO_SHIPINHAO_QR_SHA256": draft_media.digest(self.card.read_bytes()),
            "STUDIO_SHIPINHAO_QR_KIND": "standard", "STUDIO_SHIPINHAO_QR_VERSION": "fixture",
            "STUDIO_SHIPINHAO_QR_ACCOUNT": "fixture"})
        self.assertEqual(self.cfg.shipinhao_qr_file, self.card)
        self.ws = self.cfg.workspace_dir
        self.ws.mkdir()
        self.cover = self.ws / "cover.png"
        self.images = [self.ws / f"figure-{i}.png" for i in range(3)]
        for i, path in enumerate([self.cover, *self.images]):
            Image.new("RGB", (320, 180), (i * 63, 100, 115)).save(path)
        self.text = "对照表格，怎样找出遗漏的信息？原始数据需要备份，重复操作需要逐行复核。" * 65
        self.html = templates.render_wechat_html(
            self.text + "\n" + "\n".join(f"![步骤](./wechat/{p.name})" for p in self.images),
            shipinhao_qr_file=self.card)
        self.news = {}
        self.calls = []
        self.uploads = []
        self.edit = lambda html: html
        self.base = "https://mmbiz.qpic.cn/"
        self.enterContext(patch.object(publishers, "load_env_key_values", return_value=MagicMock()))
        self.enterContext(patch.object(publishers, "_wechat_upload", side_effect=self.upload))
        self.enterContext(patch.object(publishers, "http_fetch", side_effect=self.api))
        self.enterContext(patch.object(draft_media, "http_fetch", side_effect=self.download))

    def upload(self, url, path, proxy):
        if path not in (self.cover, *self.images):
            self.assertEqual(path.read_bytes(), self.card.read_bytes())
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            path = self.card
        self.uploads.append((url.partition("?")[0].split("cgi-bin/")[1], path))
        return {"media_id": "image", "url": self.base + path.name}

    def api(self, url, **kwargs):
        method = url.partition("?")[0].split("cgi-bin/")[1]
        self.calls.append(method)
        if method == "token":
            return json.dumps({"access_token": secrets.token_urlsafe()}).encode()
        if method == "draft/add":
            self.news = json.loads(kwargs["data"])["articles"][0]
            return b'{"media_id":"sample"}'
        self.assertEqual(method, "draft/get")
        article = {**self.news, "content": self.edit(self.news["content"])}
        return json.dumps({"news_item": [article]}).encode()

    def download(self, url, **kwargs):
        return {p.name: p.read_bytes() for p in (self.cover, *self.images, self.card)}[url.split("/")[-1]]

    def send(self):
        return publishers._push_wechat_live_draft(self.cfg, "操作核查", self.html, self.text, self.cover, self.images)

    def test_only_the_exact_owned_and_platform_specific_block_is_allowed(self):
        gate = gates.PlatformComplianceGate()
        for copy in (gates.WECHAT_ECOSYSTEM_CTA, gates.WECHAT_ECOSYSTEM_TEXT):
            for platform, message in copy.items():
                for target in ("wechat", "shipinhao", "zhihu", "juejin", "xiaohongshu", "bilibili"):
                    self.assertEqual(gate.audit(message, platform=target, ecosystem_cta=True).passed, platform == target)
                self.assertFalse(gate.audit(message, platform=platform).passed)
                self.assertFalse(gate.audit(message + "加微信", platform=platform, ecosystem_cta=True).passed)
                self.assertFalse(gate.audit(message.replace("马吉克AI", "别的账号"), platform=platform,
                                            ecosystem_cta=True).passed)
        for term in ("添加微信", "加我微信", "加个微信", "加我的V", "微信号：示例", "关注小红书", "关注知乎", "关注掘金", "扫下方二维码",
                     "长按识别下方二维码", "微\u200b信号", "微信扫码关注公众号"):
            self.assertFalse(gate.audit(term, platform="wechat").passed)
            self.assertFalse(gate.audit(term, platform="wechat", ecosystem_cta=True).passed)

    def test_reverse_funnels_are_rejected_in_normal_body(self):
        gate = gates.PlatformComplianceGate()
        for term in ("去知乎关注我", "来小红书搜我领模板", "到掘金关注我领取完整版", "微信加我领模板",
                     "加一下我微信", "加 个 我的 微信", "公众号私信我", "视频号领取资料"):
            for platform in ("wechat", "shipinhao", "zhihu", "juejin", "xiaohongshu"):
                with self.subTest(term=term, platform=platform):
                    self.assertFalse(gate.audit(term, platform=platform).passed)
        for text in ("在知乎阅读回答", "用微信给同事发会议通知", "掘金有一篇技术文章"):
            self.assertTrue(gate.audit(text, platform="wechat").passed)

    def test_readback_requires_visible_card_image_and_prompt(self):
        url = self.base + self.card.name
        card = templates.wechat_follow_card(qr_url=url)
        visible = '<div hidden><div>略</div></div><div style="opacity:0.95">' + card + '</div>'
        self.assertEqual(draft_media.wechat_qr_tail(visible), url)
        for bad in (card.replace("<img ", "<img hidden "), card.replace("display:block", "display:none"),
                    card.replace("<img ", '<img height="0" '), '<div hidden><div></div>' + card + '</div>',
                    '<div style="VISIBILITY: Hidden !important;">' + card + '</div>',
                    card.replace("<section ", '<section aria-hidden="true" '),
                    card.replace("<p ", "<p hidden "), card.replace("font-size:16px", "opacity:0"),
                    card.replace("font-size:16px", "font-size:0px")):
            with self.subTest(case=bad):
                with self.assertRaises(ValueError):
                    draft_media.wechat_qr_tail(bad)
                self.edit = lambda s: s.replace(card, bad)
                self.assertEqual(self.send()["status"], "unconfirmed")

    def test_real_slot_is_the_last_image_and_get_is_independent(self):
        self.edit = lambda s: s.replace(templates.WECHAT_CTA_MARKER, "").replace(
            self.base + self.card.name, self.base + "rewritten/" + self.card.name)
        result = self.send()
        self.assertEqual(self.calls, ["token", "draft/add", "draft/get"])
        self.assertEqual(self.uploads[-1], ("media/uploadimg", self.card))
        proof = result["readback"]
        self.assertTrue(proof["cross_promo_qr_embedded"])
        self.assertTrue(proof["cross_promo_qr_at_end"])
        self.assertEqual(proof["remote_images"], 3)
        self.assertEqual(self.news["content"].count(templates.WECHAT_CTA_MARKER), 1)
        self.assertNotIn(str(self.card), self.news["content"])
        independent = publishers.read_wechat_draft(self.cfg, result["external_id"])
        self.assertEqual(draft_media.wechat_qr_tail(independent["content"]), self.base + "rewritten/" + self.card.name)
        self.assertEqual(self.calls[-2:], ["token", "draft/get"])

    @patch.object(publishers.time, "sleep")
    def test_transient_media_error_rechecks_same_draft_only(self, wait):
        original = publishers.verify_remote
        with patch.object(publishers, "verify_remote") as verify:
            def check(*args, **kwargs):
                if verify.call_count == 1:
                    raise TimeoutError()
                return original(*args, **kwargs)

            verify.side_effect = check
            result = self.send()
        self.assertEqual(result["status"], "draft_saved")
        self.assertTrue(result["readback"]["cross_promo_qr_at_end"])
        self.assertEqual(self.calls, ["token", "draft/add", "draft/get", "draft/get"])
        self.assertEqual(len(self.uploads), 5)
        wait.assert_called_once()

    @patch.object(publishers.time, "sleep")
    def test_changed_cdn_pixels_must_still_pass_full_comparison(self, wait):
        with patch.object(publishers, "verify_remote", side_effect=ValueError("rewritten image pixels differ")):
            result = self.send()
        self.assertIn("article_media_rewrite", result["error"])
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(self.calls, ["token", "draft/add", "draft/get", "draft/get"])
        wait.assert_called_once()

    @patch.object(publishers.time, "sleep")
    def test_media_failure_retains_identity_without_resending(self, wait):
        with patch.object(publishers, "verify_remote", side_effect=ConnectionError()):
            result = self.send()
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result["external_id"], "wechat:sample")
        self.assertEqual(self.calls, ["token", "draft/add", "draft/get", "draft/get"])
        wait.assert_called_once()

    @patch.object(publishers.time, "sleep")
    def test_saved_handle_recovers_by_readback_without_a_second_write(self, wait):
        saved = {}

        def checkpoint(identifier, urls, **fields):
            saved.update(id=identifier, urls=urls, **fields)

        args = self.cfg, "操作核查", self.html, self.text, self.cover, self.images
        with patch.object(publishers, "verify_remote", side_effect=ConnectionError()):
            first = publishers._push_wechat_live_draft(*args, checkpoint=checkpoint)
        self.assertFalse(first["ok"])
        self.assertEqual(saved["id"], "wechat:sample")
        restored = publishers._push_wechat_live_draft(*args, resume=saved)
        self.assertEqual(restored["status"], "draft_saved")
        self.assertEqual(self.calls.count("draft/add"), 1)
        self.assertEqual(self.calls.count("draft/get"), 3)
        self.assertEqual(len(self.uploads), 5)

    def test_wide_card_upload_uses_a_private_display_copy_and_preserves_exact_comparison(self):
        fixture = Image.new("RGB", (1088, 1694), "white")
        ImageDraw.Draw(fixture).ellipse((160, 220, 980, 1400), fill="navy")
        fixture.save(self.card)
        original = self.card.read_bytes()
        self.cfg = replace(self.cfg, shipinhao_qr_sha256=draft_media.digest(original))
        copies = []

        def upload(url, path, proxy):
            if path in [self.cover, *self.images]:
                return self.upload(url, path, proxy)
            with Image.open(path) as image:
                self.assertEqual((image.format, image.size), ("PNG", (1080, 1682)))
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            copies.append((path, path.read_bytes()))
            return {"url": self.base + "card.png"}

        def download(url, **kwargs):
            if url.endswith("/card.png"):
                return copies[-1][1]
            return self.download(url, **kwargs)

        self.edit = lambda s: s.replace(self.base + "card.png", self.base + "new/card.png")
        with patch.object(publishers, "_wechat_upload", side_effect=upload), patch.object(
                draft_media, "http_fetch", side_effect=download):
            self.assertTrue(self.send()["readback"]["cross_promo_qr_embedded"])
            self.assertEqual(self.card.read_bytes(), original)
            self.assertFalse(copies[0][0].exists())
            with patch.object(draft_media, "http_fetch", side_effect=lambda u, **kw:
                              original if "/new/" in u else download(u, **kw)):
                failed = self.send()
                self.assertEqual(failed["status"], "unconfirmed")
                self.assertIn("follow_card", failed["error"])

    def test_missing_file_gets_text_without_scan_claim_or_extra_image(self):
        self.cfg = replace(self.cfg, shipinhao_qr_file=self.ws / "missing.jpg")
        self.assertTrue(self.send()["unsent"])
        self.assertFalse(self.uploads)
        self.cfg = replace(self.cfg, shipinhao_qr_file=None, shipinhao_qr_sha256="")
        proof = self.send()["readback"]
        self.assertEqual(len(self.uploads), 4)
        self.assertIn(gates.WECHAT_ECOSYSTEM_TEXT["wechat"], self.news["content"])
        self.assertNotIn("二维码", self.news["content"])
        self.assertFalse(proof["cross_promo_qr_embedded"])

    def test_bad_upload_never_reaches_draft_add(self):
        for bad in ({}, {"url": "https://untrusted.invalid/image"}, {"url": self.base + "figure-1.png"},
                    {"errcode": 1, "url": self.base + "portrait.jpg"}):
            def upload(url, path, proxy):
                return bad if path not in (self.cover, *self.images) else self.upload(url, path, proxy)

            with patch.object(publishers, "_wechat_upload", side_effect=upload):
                response = self.send()
                self.assertTrue(response["unsent"])
                self.assertNotIn("readback", response)
                self.assertNotIn("draft/add", self.calls)

    def test_invalid_or_changed_source_stops_before_upload(self):
        before = publishers._wechat_qr_hash(self.cfg)
        Image.new("RGB", (380, 560), "pink").save(self.card)
        result = publishers._push_wechat_live_draft(
            self.cfg, "复核", self.html, self.text, self.cover, self.images, expected_qr_hash=before)
        self.assertTrue(result["unsent"])
        self.card.write_text("damaged")
        self.assertTrue(self.send()["unsent"])
        self.card.unlink()
        self.card.symlink_to(self.cover)
        self.assertTrue(self.send()["unsent"])
        self.assertFalse(self.calls)
        self.assertFalse(self.uploads)

    def test_unauthorized_marker_and_invalid_origin_are_blocked_before_submission(self):
        self.html += "关注其他视频号"
        self.assertTrue(self.send()["unsent"])
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            templates.wechat_follow_card(qr_url="https://untrusted.invalid/art")
        with self.assertRaises(ValueError):
            templates.wechat_article_only(self.html.replace("其他视频号", "掘金"))

    def test_readback_rejects_changed_pixels_missing_and_misplaced_cards(self):
        copied = self.card.read_bytes()
        for transform in (lambda s: s.replace(self.base + self.card.name, self.base + "figure-1.png"),
                          lambda s: s.replace("<img src=\"" + self.base + self.card.name, "<p data-test=\""),
                          lambda s: s.replace(gates.WECHAT_ECOSYSTEM_CTA["wechat"], "") + gates.WECHAT_ECOSYSTEM_CTA["wechat"]):
            self.edit = transform
            self.assertEqual(self.send()["status"], "unconfirmed")
        self.edit = lambda s: s
        with patch.object(draft_media, "http_fetch", return_value=copied):
            self.assertEqual(self.send()["status"], "unconfirmed")
        wrong = self.ws / "wrong.jpg"
        Image.new("RGB", (380, 560), "white").save(wrong)
        with patch.object(draft_media, "http_fetch", return_value=wrong.read_bytes()):
            with self.assertRaises(ValueError):
                draft_media.verify_wechat_qr(self.news["content"], self.base + self.card.name, self.card, config=self.cfg)

    def test_archive_reuses_only_verified_assets_and_does_not_copy_the_private_file(self):
        self._verify_archive(True)

    def test_solar_archive_does_not_claim_an_unverified_scan(self):
        fixture = Image.new("RGB", (380, 560), "white")
        draw = ImageDraw.Draw(fixture)
        for x in range(54, 322, 14):
            for y in range(146, 414, 14):
                if (x - 190)**2 + (y - 280)**2 < 130**2:
                    draw.ellipse((x-4, y-4, x+4, y+4), fill="navy")
        fixture.save(self.card)
        self.cfg = replace(self.cfg, shipinhao_qr_kind="solar", shipinhao_qr_box="50,140,330,420",
                           shipinhao_qr_sha256=draft_media.digest(self.card.read_bytes()))
        with patch.object(draft_media, "_qr_target", side_effect=AssertionError("not a square QR")):
            self._verify_archive(False)

    def test_card_proof_is_independent_of_failed_cover_check(self):
        self._verify_archive(True, reject_cover=True)

    def test_retry_does_not_reuse_card_proof_from_a_previous_get(self):
        original = publishers.verify_wechat_qr
        def once(*args, **kwargs):
            if self.calls.count("draft/get") > 1:
                raise ValueError("follow card changed")
            return original(*args, **kwargs)

        with (patch.object(publishers, "verify_wechat_qr", side_effect=once),
              patch.object(publishers, "verify_remote", side_effect=ValueError("draft cover title differs")),
              patch.object(publishers.time, "sleep")):
            failure = self.send()
        self.assertEqual(failure["status"], "unconfirmed")
        self.assertNotIn("readback", failure)
        self.assertEqual(self.calls.count("draft/get"), 2)
        self.assertEqual(self.calls.count("draft/add"), 1)

    def _verify_archive(self, expected_destination, reject_cover=False):
        store = StudioLedger(self.cfg.db_path)
        self.addCleanup(store.close)
        files = {"cover.png": self.cover, **{f"wechat/{p.name}": p for p in self.images}}
        files["wechat.md"] = self.ws / "wechat.md"
        files["wechat.md"].write_text(self.text)
        files["wechat.html"] = self.ws / "wechat.html"
        files["wechat.html"].write_text(self.html)
        hashes = {k: draft_media.digest(v.read_bytes()) for k, v in files.items()}
        hashes["cross_promo_qr"] = publishers._wechat_qr_hash(self.cfg)
        packet = dict(title="操作核查", markdown=self.text, html=self.html, asset_hashes=hashes,
                      inline_image_paths=[str(p) for p in self.images])

        def push():
            return publishers._push_reviewed(
                self.cfg, store, platform="wechat", packet=packet, files=files, pkt_path=self.ws / "packet.json",
                bundle={"job_id": "sample", "topic": "操作核查"}, checks={}, scores=[{"name": "art", "passed": True}])

        with patch.object(delivery, "sync_to_onedrive", return_value={"synced": True}) as archive_sync:
            if reject_cover:
                with (patch.object(publishers, "verify_remote", side_effect=ValueError("draft cover title differs")),
                      patch.object(publishers.time, "sleep")):
                    failure = push()
                self.assertEqual(failure["status"], "unconfirmed")
                self.assertFalse(failure["ok"])
                self.assertNotIn("verified", failure["readback"])
                archive_sync.assert_not_called()
                with store._tx() as db:
                    values = db.execute("""SELECT trusted_source_verified, image_integrity_verified, qr_destination_verified
                        FROM studio_deliveries WHERE job_id='sample' AND status='unconfirmed'""").fetchone()
                    self.assertEqual(tuple(values), (1, 1, 1))
                    self.assertIsNone(db.execute("SELECT external_id FROM studio_draft_intents").fetchone()[0])
            result = push()
            if reject_cover:
                self.assertEqual(result["mode"], "draft-readback")
                self.assertEqual(result["archive_status"], "readback_only")
                self.assertTrue(result["readback"]["verified"])
                self.assertEqual(self.calls.count("draft/add"), 1)
                archive_sync.assert_not_called()
                # Authorize a separate archive against verified assets in this isolated fixture.
                result = push()
                self.assertEqual(result["mode"], "draft-reused")
                self.assertEqual(self.calls.count("draft/add"), 1)
            self.assertTrue(result["ok"])
            folder = Path(result["archive_dir"])
            receipt = json.loads((folder / "receipt.json").read_bytes())
            self.assertTrue(receipt["cross_promo_qr_embedded"])
            fields = ("trusted_source_verified", "image_integrity_verified", "qr_destination_verified")
            expected = (True, True, expected_destination)
            for field, state in zip(fields, expected, strict=True):
                self.assertIs(receipt[field], state)
                self.assertIs(receipt["qc"]["readback"][field], state)
            with store._tx() as db:
                values = db.execute("""SELECT trusted_source_verified, image_integrity_verified, qr_destination_verified
                    FROM studio_deliveries WHERE job_id='sample' AND status='draft_saved'""").fetchone()
            self.assertEqual(tuple(values), expected)
            self.assertFalse((folder / self.card.name).exists())
            self.assertNotIn(str(self.card), json.dumps(receipt))
            self.assertEqual(push()["mode"], "draft-reused")
            hashes["cross_promo_qr"] = "changed"
            self.assertEqual(push()["status"], "unconfirmed")
            self.assertEqual(self.calls.count("draft/add"), 1)
