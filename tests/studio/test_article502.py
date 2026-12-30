"""Offline adversarial fixtures. No remote publisher or inference calls."""
from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from content_platform.studio import draft_media, gpu_worker, poster, publishers
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = load_studio_config(workspace_dir=self.root, env={})
        self.cover = self.root / "cover.png"
        self.source = Image.linear_gradient("L").resize((384, 256)).convert("RGB")
        ImageDraw.Draw(self.source).rectangle((40, 60, 228, 109), fill="navy")
        self.source.save(self.cover)
        self.url = "https://mmbiz.qpic.cn/media"

    def verify(self, picture, *, fmt="PNG", **kwargs):
        data = io.BytesIO()
        picture.save(data, fmt, quality=84)
        with patch.object(draft_media, "http_fetch", return_value=data.getvalue()):
            return draft_media._verify_image("wechat", self.url, self.cover, **kwargs)

    def test_hashes_are_fixed_and_triage_cannot_authorize(self):
        hashes = draft_media._hashes(self.source)
        self.assertEqual(len(hashes), 2)
        self.assertTrue(all(0 <= n < 2**64 for n in hashes))
        for n, name in [(0, "candidate"), (4, "candidate"), (5, "inspect"), (10, "inspect"), (11, "anomaly")]:
            for keys in ((2**n - 1, 0), (0, 2**n - 1)):
                self.assertEqual(draft_media._triage((0, 0), keys)["group"], name)
        with patch.object(draft_media, "_hashes", side_effect=[(0, 0), (2047, 0)]):
            with self.assertRaisesRegex(ValueError, "anomaly"):
                self.verify(self.source)
        wrong = self.source.copy()
        ImageDraw.Draw(wrong).rectangle((100, 90, 114, 104), fill="white")
        with patch.object(draft_media, "_hashes", return_value=(0, 0)):
            with self.assertRaisesRegex(ValueError, "local structure"):
                self.verify(wrong)

    def test_ocr_missing_mismatched_or_undetected_numbers_fail_closed(self):
        with patch.object(draft_media, "_hashes", return_value=(0, 0)):
            with patch("content_platform.cover_quality._run_ocr", return_value={"available": False}):
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    self.verify(self.source)
            def reading(text):
                return dict(available=True, words=[dict(text=text, block=1, line=1)])
            with patch("content_platform.cover_quality._run_ocr", side_effect=[reading("￥18.00"), reading("￥13.00")]):
                with self.assertRaisesRegex(ValueError, "numeric"):
                    self.verify(self.source)
            with patch("content_platform.cover_quality._run_ocr", return_value=reading("合计")):
                with self.assertRaisesRegex(ValueError, "number absent"):
                    self.verify(self.source, copy={"section": "合计", "excerpts": [["表格", "￥18.00"]]})
                with self.assertRaisesRegex(ValueError, "title"):
                    self.verify(self.source, copy={"section": "更换标题"})

    def test_known_cdn_transforms_still_check_text_structure_and_geometry(self):
        import cv2
        import numpy as np
        source = self.source.resize((1600, 900))
        served = Image.fromarray(cv2.resize(np.asarray(source), (1080, 608), interpolation=cv2.INTER_AREA))
        ref, _ = draft_media._wechat_reference(source, served, {"diagram": True}, "PNG")
        self.assertEqual(ref.tobytes(), served.tobytes())
        altered = served.copy()
        altered.putpixel((17, 14), (255, 255, 255))
        ref, _ = draft_media._wechat_reference(source, altered, {"diagram": True}, "PNG")
        self.assertEqual(ref.size, source.size)
        wide = self.source.resize((900, 383))
        data = io.BytesIO()
        wide.crop((0, 0, 900, 382)).save(data, format="JPEG", quality=80, subsampling=2)
        thumb = Image.open(io.BytesIO(data.getvalue())).convert("RGB")
        evidence = {"headline": "账单", "title_box": [121, 87, 508, 226]}
        ref, aligned = draft_media._wechat_reference(wide, thumb, evidence, "JPEG")
        self.assertEqual(ref.size, thumb.size)
        with patch("content_platform.cover_quality.read_poster_title", return_value=True), patch.object(
                draft_media, "_ocr_values", side_effect=[("账单20元", ["20元"]), ("账单30元", ["30元"])]):
            with self.assertRaisesRegex(ValueError, "cover title"):
                draft_media._check_copy(ref, thumb, aligned)
        for dims in [(900, 381), (899, 380), (900, 370)]:
            with self.assertRaisesRegex(ValueError, "geometry"):
                draft_media._wechat_reference(wide, thumb.resize(dims), evidence, "JPEG")
        with self.assertRaisesRegex(ValueError, "geometry"):
            draft_media._wechat_reference(wide, thumb, {}, "JPEG")

    def test_lossy_recompression_and_only_the_known_cover_crop(self):
        audit = []
        with patch.object(draft_media, "_ocr_values", return_value=("标题", [])):
            self.verify(self.source, fmt="JPEG", copy={"section": "标题"}, audit=audit)
        self.assertTrue(audit[0]["structure_verified"])
        self.assertTrue(audit[0]["ocr_verified"])
        with self.assertRaisesRegex(ValueError, "geometry"):
            self.verify(self.source.crop((0, 0, 300, 256)))
        wide = self.source.resize((900, 383))
        cropped = wide.crop((109, 0, 790, 383))
        with self.assertRaises(ValueError):
            draft_media._align_wechat(wide, cropped, {"title_box": [102, 100, 405, 208]})
        ref, copy = draft_media._align_wechat(wide, cropped, {"title_box": [120, 100, 405, 208]})
        self.assertEqual(ref.size, (681, 383))
        self.assertEqual(copy["title_box"][0], 11)

    def test_wechat_rejects_ambiguous_visible_images_in_body_and_qr(self):
        from content_platform.studio.gates import WECHAT_ECOSYSTEM_CTA

        image = f'<img src="{self.url}">'
        for html in (
            f'<img src="{self.url}" srcset="{self.url}-other 2x">',
            f'<img src="{self.url}" SRCSET="{self.url}-other" srcset="">',
            f'<img src="{self.url}" data-srcset="{self.url}-other 2x">',
            f'<picture><source srcset="{self.url}-other">{image}</picture>',
            f'<picture>{image}</picture>',
            f'<source srcset="{self.url}-other">{image}',
            f'<img src="//mmbiz.qpic.cn/other" data-src="{self.url}">',
            f'<img src="  HTTPS://mmbiz.qpic.cn/other " data-src="{self.url}">',
            f'<img src="//invalid.example/media" data-src="{self.url}">',
            f'<img src="data:image/png;base64,AA==" data-src="{self.url}">',
            f'<img src="{self.url}-other" src="{self.url}">',
            '<img src="">',
        ):
            with self.subTest(html=html):
                with self.assertRaises(ValueError):
                    draft_media.html_parts(html, check_visibility=True)
                with self.assertRaises(ValueError):
                    draft_media.wechat_qr_tail(WECHAT_ECOSYSTEM_CTA["wechat"] + html)

    def test_wechat_preserves_single_visible_cdn_source_and_local_layout(self):
        for html in (
            '<img src=" HTTPS://mmbiz.qpic.cn/media ">',
            f'<img data-src=" {self.url} ">',
            f'<img src="{self.url}" srcset="">',
            f'<img src=" //mmbiz.qpic.cn/media " data-src="{self.url}/0?variant=webp">',
        ):
            with self.subTest(html=html):
                self.assertEqual(draft_media.html_parts(html, check_visibility=True)[1], [self.url])
        local = "./wechat/cover.png"
        self.assertEqual(draft_media.html_parts(f'<img src="{local}">')[1], [local])

    def test_qr_destination_mismatch_even_when_pixels_match(self):
        with patch.object(draft_media, "_qr_target", side_effect=["expected", "different"]):
            with self.assertRaisesRegex(ValueError, "destination differs"):
                self.verify(self.source, fine_detail=True)

    def test_qr_real_offline_decode_and_invalid_card(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("requires studio-media")
        source = Image.fromarray(cv2.QRCodeEncoder_create().encode("offline-fixture"))
        source = source.resize((500, 500), Image.Resampling.NEAREST).convert("RGB")
        source.save(self.cover)
        self.assertEqual(draft_media._qr_target(source), "offline-fixture")
        self.assertTrue(self.verify(source, fine_detail=True))
        with self.assertRaisesRegex(ValueError, "unreadable"):
            draft_media._qr_target(self.source)

    def test_zhihu_records_all_vetoes_without_overriding_them(self):
        folder = self.root / "zhihu"
        folder.mkdir()
        output = folder / "cover.png"

        def compose(*args):
            Image.new("RGB", (64, 64), (audit.call_count, 90, 80)).save(output)
            return dict(passed=True, failures=[])

        result = dict(image_observed=True, relevant=True, title_readable=True,
                      dimensions=dict.fromkeys(poster._DIM, 9))
        with (patch.object(poster, "_compose", side_effect=compose),
              patch.object(poster, "_brief", return_value=dict(scene="Example", headline="标题", deck="摘要")),
              patch.object(poster, "background", return_value={"source": "test"}),
              patch.object(poster, "_visual", return_value=dict(result, relevant="true")) as audit):
            def create():
                return poster.create_poster(self.cfg, "zhihu", "标题", "摘要", "示例", output)
            with self.assertRaisesRegex(ValueError, "rejected"):
                create()
            rejected = json.loads((folder / "receipt.json").read_text())
            self.assertFalse(rejected["checks"]["relevant"])
            self.assertFalse(rejected["passed"])
            self.assertEqual(rejected["score"], 9)
            log = json.loads((folder / "cover.review.json").read_text())
            self.assertEqual([a["invalid_fields"] for a in log["attempts"]], [["relevant"]] * 3)
            with self.assertRaises(publishers.PolicyViolationError):
                publishers._cover_checks(output)
            audit.return_value = result
            passed = create()
            checks = publishers._cover_checks(output)["cover_checks"]
            self.assertEqual(checks, passed["checks"])
            self.assertEqual(len(checks), 6)
            for name in checks:
                with self.assertRaisesRegex(ValueError, "veto"):
                    poster.zhihu_cover_checks(dict(passed, checks=dict(checks, **{name: False})))

    def test_visual_transport_retry_keeps_pixels_and_cost_deadline(self):
        route = dict(model=poster._MODEL, provider="openai-responses", base_url="http://localhost/responses")
        session = SimpleNamespace(deadline=time.monotonic() + 120)
        ctx = gpu_worker.CURRENT.set(session)
        self.addCleanup(gpu_worker.CURRENT.reset, ctx)
        with (patch.object(poster, "StudioLLMClient") as llm,
              patch.object(poster, "http_fetch", side_effect=[TimeoutError(), b"fixture"]) as fetch,
              patch.object(poster, "_parse_responses_body", return_value=['{"image_observed":true}']),
              patch.object(poster.time, "sleep")):
            from collections import defaultdict
            llm.return_value.routes = [defaultdict(str, route)]
            self.assertTrue(poster._visual(self.cfg, self.cover, "review", "fixture")["image_observed"])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args_list[0].kwargs["data"], fetch.call_args_list[1].kwargs["data"])
            self.assertLessEqual(fetch.call_args.kwargs["timeout"], 60)
            session.deadline = time.monotonic() + 30
            with self.assertRaisesRegex(ValueError, "vision_deadline"):
                poster._visual(self.cfg, self.cover, "review", "fixture")
            self.assertEqual(fetch.call_count, 2)

    def test_original_handle_persists_before_transport_failure_and_rechecks_without_write(self):
        store = StudioLedger(self.cfg.db_path)
        self.addCleanup(store.close)
        images = [self.root / f"slot{i}.png" for i in range(3)]
        files = {"cover.png": self.cover}
        for i, image in enumerate(images):
            Image.new("RGB", (256, 256), (50 * i, 50, 125)).save(image)
            files[f"juejin/{image.name}"] = image
        md = "先看原始凭证，再核对表格中的金额与日期。" * 110
        md += "".join(f"![图](./juejin/{p.name})" for p in images)
        packet = dict(title="示例", markdown=md, inline_image_paths=images,
                      asset_hashes={k: draft_media.digest(p.read_bytes()) for k, p in files.items()})
        urls = ["https://a.juejin.cn/" + p.name + "?x=strip" for p in files.values()]
        history, saved = [], {}

        def api(url, data, **kwargs):
            action = url.rsplit("/", 1)[1]
            history.append(action)
            if action == "create":
                saved.update(json.loads(data))
                return b'{"err_no":0,"data":{"id":"13"}}'
            self.assertEqual(action, "detail")
            self.assertEqual(json.loads(data), {"draft_id": "13"})
            if len(history) == 2:
                raise TimeoutError()
            return json.dumps({"err_no": 0, "data": {"article_draft": dict(saved, id="13")}}).encode()

        def apply():
            return publishers._push_reviewed(self.cfg, store, platform="juejin", packet=packet,
                    pkt_path=self.root / "packet.json", files=files, bundle=dict(job_id="a", topic="示例"),
                    checks={}, scores=[])

        def image(url, **kwargs):
            return (self.root / url.split("?")[0].rsplit("/", 1)[1]).read_bytes()

        with (patch.object(publishers, "_resolve_cookie_storage", return_value=(True, True)),
              patch.object(publishers, "run_in_browser", return_value=urls) as upload,
              patch.object(publishers, "http_fetch", side_effect=api),
              patch.object(draft_media, "http_fetch", side_effect=image),
              patch.object(publishers.gates, "acceptance", return_value={"passed": True}),
              patch.object(publishers, "archive", return_value={})):
            self.assertEqual(apply()["status"], "unconfirmed")
            with store._tx() as db:
                state = db.execute("SELECT reference FROM studio_draft_pending").fetchone()[0]
                self.assertNotIn("strip", state)
                self.assertEqual(json.loads(state)["id"], "juejin:13")
            previous = packet["asset_hashes"]["cover.png"]
            packet["asset_hashes"]["cover.png"] = "changed"
            self.assertEqual(apply()["status"], "unconfirmed")
            packet["asset_hashes"]["cover.png"] = previous
            with patch.object(publishers, "draft_exclusion_reason", return_value="duplicate_draft") as exclusions:
                restored = apply()
                exclusions.assert_not_called()
            self.assertEqual((restored["mode"], restored["status"]), ("draft-readback", "draft_saved"))
            self.assertEqual(apply()["mode"], "draft-reused")
            self.assertEqual(history, ["create", "detail", "detail"])
            self.assertEqual(upload.call_count, 1)

    def test_zhihu_saved_handle_recovers_without_opening_a_writer(self):
        handle = "https://zhuanlan.zhihu.com/p/123/edit"
        with (patch.object(publishers, "run_in_browser", side_effect=lambda fn, **kw: fn(None)),
              patch.object(publishers, "_zhihu_readback", return_value={"verified": True}) as read):
            result = publishers._push_zhihu_live_draft("示例", "正文", {}, self.cover, [],
                                                       resume={"id": handle, "urls": []})
        self.assertEqual(read.call_args.args[2], handle)
        self.assertEqual(result["external_id"], handle)

    def test_unknown_legacy_handle_without_slots_never_releases_or_resends(self):
        store = StudioLedger(self.cfg.db_path)
        self.addCleanup(store.close)
        packet = dict(title="示例", markdown="相同原稿", asset_hashes={"cover.png": "unused"})
        key, _ = publishers.reserve_draft(store, "wechat", packet, "same")
        store.record_delivery(job_id="same", platform="wechat", mode="old", status="unconfirmed",
                              external_id="wechat:original")
        with (patch.object(publishers, "reserve_draft") as reserve,
              patch.object(publishers, "_push_wechat_live_draft") as writer):
            result = publishers._push_reviewed(self.cfg, store, platform="wechat", packet=packet, pkt_path=None,
                                               files={}, bundle={"job_id": "same"}, checks={}, scores=[])
            self.assertEqual(result["status"], "unconfirmed")
            self.assertEqual(result["external_id"], "wechat:original")
            writer.assert_not_called()
            reserve.assert_not_called()
        with store._tx() as db:
            self.assertIsNone(db.execute("SELECT external_id FROM studio_draft_intents WHERE fingerprint=?",
                                         (key,)).fetchone()[0])

    def test_prior_draft_mismatch_and_cross_job_cannot_bind(self):
        db = StudioLedger(self.cfg.db_path)
        self.addCleanup(db.close)
        packet = dict(title="示例", markdown="相同原稿", asset_hashes={"cover.png": "old"}, inline_image_paths=["first"])
        key, _ = publishers.reserve_draft(db, "zhihu", packet, "a")
        handle = "https://zhuanlan.zhihu.com/p/456/edit"
        state = {"id":handle, "urls":["https://pic1.zhimg.com/first.png"]}
        with self.assertRaises(ValueError):
            publishers._pending_draft(db, key, "zhihu", packet, "b", state)
        publishers._pending_draft(db, key, "zhihu", packet, "a", state)
        self.assertEqual(publishers._pending_draft(db, key, "zhihu", packet, "b")["status"], "unconfirmed")
        db.record_delivery(job_id="a", platform="zhihu", mode="old", status="unconfirmed",
                           external_id="https://zhuanlan.zhihu.com/p/234/edit")
        self.assertEqual(publishers._pending_draft(db, key, "zhihu", packet, "a")["status"], "unconfirmed")

    def test_multifactor_proof_is_ordered_complete_and_typed(self):
        slots = [Path(f"figure{n}.png") for n in range(3)]
        packet = dict(asset_hashes={"cover.png": "cover", **{f"wechat/{p.name}":p.name for p in slots}})
        values = [dict(structure_verified=True, ocr_verified=True, phash=1, dhash=0, group="candidate",
                       numbers=2, source=s, remote=draft_media.digest(s.encode())) for s in packet["asset_hashes"].values()]
        def accepted(proof):
            return publishers._image_evidence({"image_checks": proof}, packet, slots)
        self.assertTrue(accepted(values))
        self.assertFalse(accepted(values[::-1]))
        self.assertFalse(accepted(values[:3]))
        for changes in [dict(ocr_verified=1), dict(structure_verified=False), dict(phash=5),
                        dict(group="inspect", dhash=11), dict(remote="")]:
            self.assertFalse(accepted([dict(values[0], **changes), *values[1:]]))
        for html in ('<img src="https://mmbiz.qpic.cn/a" data-src="https://mmbiz.qpic.cn/b">',
                     '<section hidden><img src="https://mmbiz.qpic.cn/a"></section>'):
            with self.assertRaises(ValueError):
                draft_media.html_parts(html, check_visibility=True)
