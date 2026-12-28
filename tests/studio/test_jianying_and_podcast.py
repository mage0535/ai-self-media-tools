"""Unit tests for Stage 2-3 JianYing native draft, dual-host podcast, PlatformComplianceGate & AntiSlop v2."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from content_platform.studio.cards import _encode_solid_png
from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import load_studio_config
from content_platform.studio.gates import AntiSlopGate, PlatformComplianceGate
from content_platform.studio.jianying import export_jianying_draft, parse_srt_cues
from content_platform.studio.podcast import build_podcast_overview


class JianYingAndPodcastTests(unittest.TestCase):
    def test_jianying_multitrack_draft_and_podcast_overview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws")

            img1 = root / "s1.png"
            img2 = root / "s2.png"
            img1.write_bytes(_encode_solid_png(64, 64, (20, 30, 40), {}))
            img2.write_bytes(_encode_solid_png(64, 64, (30, 50, 70), {}))
            srt = (
                "1\n00:00:00,000 --> 00:00:03,000\n第一段测试字幕\n\n"
                "2\n00:00:03,200 --> 00:00:06,500\n第二段测试字幕\n"
            )
            cues = parse_srt_cues(srt)
            self.assertEqual(len(cues), 2)

            jy = export_jianying_draft(
                root / "jy_out",
                draft_name="团子科普测试",
                visual_paths=[img1, img2],
                durations_s=[3.0, 3.5],
                audio_path=None,
                srt_text=srt,
            )
            self.assertEqual(jy["video_tracks"], 2)
            self.assertEqual(jy["subtitle_cues"], 2)
            content = json.loads(Path(jy["draft_content_path"]).read_text(encoding="utf-8"))
            self.assertEqual(content["canvas_config"]["ratio"], "9:16")
            self.assertEqual({t["type"] for t in content["tracks"]}, {"video", "audio", "text"})

            bundle = compose_master_and_adaptations(
                cfg,
                offline_only=True,
                topic="本地守护进程日志轮转实战",
                pillar="opensource_automation",
                evidence_urls=["https://docs.python.org/3/library/logging.handlers.html"],
                use_llm=False,
            )
            pod = build_podcast_overview(cfg, bundle, use_edge_tts=False, use_llm=False)
            self.assertTrue(pod["ok"])
            self.assertGreaterEqual(pod["turns"], 4)
            self.assertGreater(pod["audio_bytes"], 1000)
            script_text = Path(pod["script_path"]).read_text(encoding="utf-8")
            self.assertIn("主持人A", script_text)
            self.assertIn("GB 45438-2025", script_text)

    def test_platform_compliance_and_anti_slop_v2_detectors(self) -> None:
        pg = PlatformComplianceGate()
        bad_abs = pg.audit("这套方案全网最强，保证 100%有效。")
        self.assertFalse(bad_abs.passed)
        self.assertTrue(any(f["kind"] == "absolute_claim" for f in bad_abs.findings))

        bad_funnel = pg.audit("完整资料请加V：testaccount，点击二维码领取。")
        self.assertFalse(bad_funnel.passed)
        self.assertTrue(any(f["kind"] == "hard_funnel_trigger" for f in bad_funnel.findings))

        slop_gate = AntiSlopGate()
        leaked = slop_gate.audit("title: 笔记\ncategory: 专业技术\n\n这是实测内容 https://example.org 。" * 2)
        self.assertFalse(leaked.passed)
        self.assertTrue(any(f["kind"] == "frontmatter_leak" for f in leaked.findings))

        trunc = slop_gate.audit(
            "实测记录：运行 `pytest -q` 并参考 https://example.org 完成环境验证，共计 2 台主机完成对比。" * 2,
            titles=["从29元ESP3…"],
        )
        self.assertFalse(trunc.passed)
        self.assertTrue(any(f["kind"] == "midword_title_truncation" for f in trunc.findings))

        flat_prose = "这是十四个字的测试固定短句子。\n" * 12 + "参考来源：https://example.org"
        burst = slop_gate.audit(flat_prose)
        self.assertTrue(any(f["kind"] == "low_burstiness" for f in burst.findings))


if __name__ == "__main__":
    unittest.main()
