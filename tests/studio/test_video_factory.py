"""Unit tests for Phase 3 pet-knowledge & explainer video factory and CPU QC pre-screen fail-open behavior."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_platform.studio.config import load_studio_config
from content_platform.studio.video import build_video_pack
from content_platform.video_qc_prescreen import detect_image_text_signal, prescreen_video


class VideoFactoryTests(unittest.TestCase):
    def test_pet_video_pack_storyboard_safety_gates_and_optional_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws")
            has_ffmpeg = bool(shutil.which("ffmpeg"))
            res = build_video_pack(
                cfg,
                topic="橘猫春季换毛梳毛与饮食水分管理",
                pet_profile_id="tuanzi_orange_cat",
                render_video=has_ffmpeg,
                use_edge_tts=False,
                use_llm=False,
                run_qc=False,
            )
            self.assertEqual(res["aspect"], "9:16")
            self.assertEqual(res["asset_policy"], "royalty_free_stock_and_ai_ip_anchor_no_selfie")
            self.assertTrue(res["gates"]["passed"])
            self.assertEqual(len(res["frame_paths"]), 3)
            self.assertTrue(Path(res["captions_path"]).is_file())
            self.assertTrue(Path(res["tts"]["path"]).is_file())
            if has_ffmpeg:
                self.assertTrue(res["video"]["rendered"])
                self.assertTrue(res["metadata_preserved"]["ok"])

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
