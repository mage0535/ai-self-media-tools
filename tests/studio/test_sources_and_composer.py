"""Unit tests for read-only KMM scan, resilient trends, 1-master -> 4-platform composer, and WeChat HTML."""

from __future__ import annotations

from pathlib import PurePosixPath
import json
import tempfile
import unittest
from pathlib import Path

from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import load_studio_config
from content_platform.studio.sources import fetch_public_trends, generate_topic_brief, scan_kmm_notes


class SourcesAndComposerTests(unittest.TestCase):
    def test_kmm_scan_is_strictly_readonly_and_generates_topic_brief(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kmm_dir = root / "学习笔记"
            note_file = kmm_dir / "专业技术" / "MCP代理" / "MCP代理.md"
            note_file.parent.mkdir(parents=True)
            original = "# MCP代理架构\n\n来源：https://modelcontextprotocol.io/docs\n\n关键收益：进程隔离与故障恢复。\n"
            note_file.write_text(original, encoding="utf-8")

            notes = scan_kmm_notes(kmm_dir, limit=10)
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0]["category"], "专业技术")
            self.assertTrue(notes[0]["read_only_source"])
            self.assertEqual(note_file.read_text(encoding="utf-8"), original)

            trends = fetch_public_trends(sources=("offline",))
            self.assertGreaterEqual(len(trends["items"]), 3)

            cfg = load_studio_config(workspace_dir=root / "自媒体工坊", kmm_notes_dir=kmm_dir)
            brief = generate_topic_brief(cfg, kmm_notes=notes, trends=trends["items"], top_n=4)
            self.assertGreaterEqual(brief["candidate_count"], 3)
            self.assertTrue(Path(brief["brief_path"]).is_file())
            self.assertNotIn("学习笔记", brief["brief_path"])

    def test_compose_one_master_to_four_platforms_redacts_pii_and_renders_wechat_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws", kmm_notes_dir=root / "kmm")
            service = PurePosixPath("/", "srv", "example-worker")
            bundle = compose_master_and_adaptations(
                cfg,
                offline_only=True,
                topic="企业邮件周报分级与自动汇总",
                pillar="enterprise_admin_ai",
                summary=f"联系邮箱 ops@internal.example 通过 {service}/run 运行每天省 30 分钟。",
                evidence_urls=["https://modelcontextprotocol.io/docs/concepts/architecture"],
                include_admin_template=True,
                use_llm=False,
            )
            self.assertTrue(bundle["gate_passed"], msg=json.dumps(bundle["gates"], ensure_ascii=False))
            bdir = Path(bundle["bundle_dir"])
            for fname in ("master_draft.md", "juejin.md", "zhihu.md", "wechat.md", "wechat.html", "xiaohongshu_spec.json"):
                self.assertTrue((bdir / fname).is_file(), f"missing {fname}")

            wechat_md = (bdir / "wechat.md").read_text(encoding="utf-8")
            self.assertNotIn("ops@internal.example", wechat_md)
            self.assertNotIn(str(service), wechat_md)
            self.assertIn("Prompt 模板", wechat_md)

            wechat_html = (bdir / "wechat.html").read_text(encoding="utf-8")
            self.assertIn("<h1", wechat_html)
            self.assertIn("<blockquote", wechat_html)
            self.assertIn("GB 45438-2025", wechat_html)

            xhs_titles = bundle["gates"] and json.loads((bdir / "xiaohongshu_spec.json").read_text(encoding="utf-8"))["titles"]
            self.assertEqual(len(xhs_titles), 3)
            for t in xhs_titles:
                self.assertLessEqual(len(t), 20)


if __name__ == "__main__":
    unittest.main()
