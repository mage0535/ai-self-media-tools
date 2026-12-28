"""Synthetic fixtures only. No private codes, account registrations, or remote writes."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter

from content_platform.studio import cinema_review, draft_media, follow_card, publishers, templates
from content_platform.studio.config import load_studio_config


def _bytes(image, fmt="PNG"):
    out = io.BytesIO()
    image.save(out, format=fmt, quality=82)
    return out.getvalue()


def _pattern():
    # A non-scannable ring of varying dots on an otherwise ordinary card.
    image = Image.new("RGB", (512, 800), "#f8fafe")
    draw = ImageDraw.Draw(image)
    draw.rectangle((34, 66, 370, 102), fill="#37454a")
    for i in range(-16, 17):
        for j in range(-16, 17):
            if 5 < (i*i + j*j) ** .5 < 16:
                x, y = 256 + i*12, 400 + j*12
                radius = 3 + (i + j) % 3
                draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill="#182734")
    return image


class PrivateRegistrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.png"
        self.source = _pattern()
        self.path.write_bytes(_bytes(self.source))
        self.cfg = load_studio_config(workspace_dir=folder.name, env={
            "STUDIO_SHIPINHAO_QR_FILE": str(self.path),
            "STUDIO_SHIPINHAO_QR_SHA256": draft_media.digest(self.path.read_bytes()),
            "STUDIO_SHIPINHAO_QR_VERSION": "fixture-1",
            "STUDIO_SHIPINHAO_QR_ACCOUNT": "fixture",
            "STUDIO_SHIPINHAO_QR_BOX": "56,200,456,600",
        })
        self.url = "https://mmbiz.qpic.cn/test/"
        self.enterContext(patch.object(draft_media, "_qr_target", side_effect=AssertionError("wrong code type")))
        self.enterContext(patch.object(draft_media, "_ocr_values", side_effect=ValueError("OCR unavailable")))

    def verify(self, raw, *, cfg=None, other=None):
        content = templates.wechat_follow_card(qr_url=self.url + "card")
        url = self.url + ("original" if other is not None else "card")
        with patch.object(draft_media, "http_fetch", side_effect=[raw, other]):
            return draft_media.verify_wechat_qr(content, url, self.path, config=cfg or self.cfg)

    def test_registration_required_and_immutable(self):
        self.assertEqual(publishers._wechat_qr_hash(self.cfg), self.cfg.shipinhao_qr_sha256)
        for field in ("sha256", "version", "account", "box", "kind"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                publishers._wechat_qr_hash(replace(self.cfg, **{"shipinhao_qr_" + field: ""}))
        for box in ("1,1,80,80", "3,20,566,583", "55,56,290,560"):
            with self.assertRaises(ValueError):
                publishers._wechat_qr_hash(replace(self.cfg, shipinhao_qr_box=box))
        # A visually identical but re-encoded local file is still a different registration.
        self.path.write_bytes(_bytes(self.source, "JPEG"))
        with self.assertRaisesRegex(ValueError, "unregistered"):
            publishers._wechat_qr_hash(self.cfg)

    def test_lossy_and_rewritten_copy_with_no_ocr_or_manual_confirmation(self):
        proof = self.verify(_bytes(self.source, "JPEG"), other=self.path.read_bytes())
        self.assertEqual(len(proof["solar_checks"]), 2)
        self.assertTrue(proof["trusted_source_verified"])
        self.assertTrue(proof["image_integrity_verified"])
        self.assertIs(proof["qr_destination_verified"], False)
        self.assertIsNone(proof["solar_checks"][0]["ocr_name_seen"])
        self.assertNotIn(self.cfg.shipinhao_qr_sha256, json.dumps(proof))
        current = publishers._card_checks(self.cfg, self.cfg.shipinhao_qr_sha256, {})
        self.assertEqual(current, dict(trusted_source_verified=True, image_integrity_verified=False,
                                       qr_destination_verified=False))
        self.assertFalse(any(publishers._card_checks(self.cfg, "changed", proof).values()))
        card = follow_card.registered_card(self.cfg)
        self.assertTrue(card.valid_proof(proof))
        for change in ({"trusted_source_verified": False}, {"image_integrity_verified": False},
                       {"qr_destination_verified": True}, {"solar_checks": []}):
            self.assertFalse(card.valid_proof({**proof, **change}))

    def test_manual_confirmation_must_bind_exact_identity_and_version(self):
        record = dict(account="fixture", observed_account="fixture", version="fixture-1",
                      sha256=self.cfg.shipinhao_qr_sha256, confirmed_at="2024-01-01T00:00:00Z")
        cfg = replace(self.cfg, shipinhao_qr_confirmation=json.dumps(record))
        proof = self.verify(self.path.read_bytes(), cfg=cfg)
        self.assertTrue(proof["qr_destination_verified"])
        self.assertEqual(proof["qr_verification_method"], "manual")
        self.assertFalse(follow_card.registered_card(self.cfg).valid_proof(proof))
        for field in record:
            with self.subTest(key=field), self.assertRaises(ValueError):
                publishers._wechat_qr_hash(replace(cfg, shipinhao_qr_confirmation=json.dumps({**record, field: "other"})))

    def test_tampering_even_with_hash_collision_and_rewritten_cdn(self):
        missing_dot = self.source.copy()
        ImageDraw.Draw(missing_dot).rectangle((373, 397, 379, 403), fill="white")
        with patch.object(draft_media, "_hashes", return_value=(0, 0)):
            with self.assertRaisesRegex(ValueError, "dots"):
                self.verify(_bytes(missing_dot))
            for wrong in (Image.new("RGB", self.source.size), self.source.crop((0, 0, 460, 780)),
                          self.source.filter(ImageFilter.GaussianBlur(2)), self.source.resize((128, 200))):
                with self.assertRaises(ValueError):
                    self.verify(_bytes(wrong))
            with self.assertRaises(ValueError):
                self.verify(self.path.read_bytes(), other=_bytes(missing_dot))

    def test_fine_details_require_sharp_edges_and_two_hashes(self):
        with patch.object(draft_media, "_triage", return_value=dict(group="anomaly")):
            with self.assertRaisesRegex(ValueError, "anomaly"):
                self.verify(self.path.read_bytes())
        box = self.source.crop((56, 200, 456, 600))
        with self.assertRaises(ValueError):
            follow_card._check_dots(box, box.filter(ImageFilter.GaussianBlur(2)))


class EncodedOutroTests(unittest.TestCase):
    def test_three_real_decodes_of_encoded_frames_and_checked_original_and_resize(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = "offline-qr-fixture"
            qr = Image.fromarray(cv2.QRCodeEncoder_create().encode(target)).convert("RGB")
            qr = qr.resize((400, 400), Image.Resampling.NEAREST)
            path = root / "qr.png"
            qr.save(path)
            cfg = load_studio_config(workspace_dir=root, env={
                "STUDIO_WECHAT_MP_QR_FILE": str(path),
                "STUDIO_WECHAT_MP_TARGET_SHA256": draft_media.digest(target.encode()),
            })
            self.assertEqual(draft_media.official_target(cfg), target)
            for bad in ("", draft_media.digest(b"other")):
                with self.assertRaises(ValueError):
                    draft_media.official_target(replace(cfg, wechat_mp_target_sha256=bad))
            frame = Image.new("RGB", (720, 900), "white")
            frame.paste(qr.resize((640, 640), Image.Resampling.NEAREST), (40, 130))
            movie = root / "fixture.mp4"
            out = cv2.VideoWriter(str(movie), cv2.VideoWriter_fourcc(*"mp4v"), 12, frame.size)
            try:
                self.assertTrue(out.isOpened())
                pixels = np.asarray(frame)
                for _ in range(33):
                    out.write(pixels)
            finally:
                out.release()
            video = dict(path=str(movie), duration_s=2.75, outro=dict(side=640, start=0))
            spec = cinema_review.capture_outro(video)
            inputs = (cfg, dict(spec, video=video),
                      dict(spec, probe={"duration_seconds": 2.75}, files=[spec["outro_evidence"]]), root, 0)
            with patch.object(draft_media, "_qr_target", wraps=draft_media._qr_target) as decode:
                self.assertTrue(cinema_review._verify_outro(*inputs))
                self.assertEqual(decode.call_count, 5)
            for seek_ok in (False, True):
                with self.subTest(seek_ok=seek_ok), patch.object(cv2, "VideoCapture") as player:
                    capture = player.return_value
                    capture.set.return_value = seek_ok
                    capture.read.return_value = (True, pixels)
                    capture.get.side_effect = lambda prop: 12 if prop == cv2.CAP_PROP_FPS else 1
                    self.assertFalse(cinema_review._verify_outro(*inputs))
                    self.assertEqual(capture.read.call_count, int(seek_ok))
                    capture.release.assert_called_once()
            for moment in range(3):
                values = [target]*5
                values[moment+2] = "unexpected"
                with patch.object(draft_media, "_qr_target", side_effect=values):
                    self.assertFalse(cinema_review._verify_outro(*inputs))
