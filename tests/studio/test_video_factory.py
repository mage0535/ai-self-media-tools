"""Unit tests for Phase 3 pet-knowledge & explainer video factory and CPU QC pre-screen fail-open behavior."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_platform.studio.config import load_studio_config
from content_platform.studio.playbooks import ACCOUNT_SEEDS
from content_platform.studio.video import build_video_pack
from content_platform.video_qc_prescreen import detect_image_text_signal, prescreen_video


class VideoFactoryTests(unittest.TestCase):
    def test_pet_video_pack_storyboard_safety_gate_and_offline_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_studio_config(workspace_dir=Path(tmp) / "ws", env={})
            result = build_video_pack(cfg, topic=ACCOUNT_SEEDS["douyin_pet"][0], offline_only=True)
            self.assertTrue(result["gates"]["passed"])
            self.assertIn("执业兽医", result["script"])
            self.assertTrue(Path(result["script_path"]).is_file())
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "preview_only")
            self.assertEqual(result["files"], [])
            blocked = build_video_pack(cfg, topic="AI 会议纪要", offline_only=True)
            self.assertFalse(blocked["ok"])
            self.assertNotIn("pack_dir", blocked)

    def test_video_qc_prescreen_fails_open_when_cv_deps_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_video = Path(tmp) / "missing.mp4"
            self.assertFalse(prescreen_video(missing_video)["available"])
            dummy_video = Path(tmp) / "dummy.mp4"
            dummy_video.write_bytes(b"not-a-video")
            with mock.patch.dict(sys.modules, {"cv2": None, "rapidocr": None, "rapidocr_onnxruntime": None}):
                res = prescreen_video(dummy_video)
                self.assertFalse(res["available"])
                self.assertIn("cv2_unavailable", res["reason"])
                img_path = Path(tmp) / "img.png"
                img_path.write_bytes(b"not-an-image")
                ocr_res = detect_image_text_signal(img_path)
                self.assertFalse(ocr_res["available"])


if __name__ == "__main__":
    unittest.main()
