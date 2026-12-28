"""Unit tests for 1080x1440 XHS visual cards, strict manual-handoff lock, and draft-only publishers."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

from content_platform.studio.cards import render_diagram_svg, render_xhs_carousel
from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.gates import AIComplianceGate
from content_platform.studio.publishers import push_platform_draft
from content_platform.studio.sync import sync_to_onedrive


def _png_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("not a PNG")
    return struct.unpack(">II", data[16:24])


class CardsAndPublishersTests(unittest.TestCase):
    def test_xhs_carousel_dimensions_metadata_and_manual_handoff_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_studio_config(workspace_dir=root / "ws", kmm_notes_dir=root / "学习笔记")
            bundle = compose_master_and_adaptations(
                cfg,
                topic="开源MCP网关排查",
                pillar="opensource_automation",
                evidence_urls=["https://github.com/modelcontextprotocol/servers"],
                use_llm=False, offline_only=True,
            )

            # Auto-publish MUST always be rejected across XHS and all HITL platforms.
            with self.assertRaises(PolicyViolationError):
                push_platform_draft("xiaohongshu", bundle, cfg, auto_publish=True)

            # Render XHS pack without Playwright to test Pillow/stdlib deterministic PNG output cleanly.
            pack = render_xhs_carousel(cfg, bundle, prefer_playwright=False, offline_only=True)
            self.assertEqual(pack["dimensions"], "1080x1440")
            self.assertGreaterEqual(pack["card_count"], 5)
            for card_str in pack["cards"]:
                p = Path(card_str)
                self.assertEqual(_png_dimensions(p), (1080, 1440))
                meta_res = AIComplianceGate.verify_media_metadata_preserved(p)
                self.assertTrue(meta_res["ok"])

            paste_card = Path(pack["paste_card_path"]).read_text(encoding="utf-8")
            self.assertIn("AI 辅助创作", paste_card)

            # XHS push records manual-handoff pack only.
            xhs_res = push_platform_draft("xiaohongshu", bundle, cfg, offline_only=True, dry_run=True, sync_xhs=False)
            self.assertEqual(xhs_res["mode"], "manual-handoff")
            self.assertEqual(xhs_res["status"], "manual_pack_ready")

            # Juejin, Zhihu, WeChat produce draft packets safely in dry_run mode.
            for plat in ("juejin", "zhihu", "wechat"):
                res = push_platform_draft(plat, bundle, cfg, offline_only=True, dry_run=True)
                self.assertTrue(res["ok"])
                pkt = json.loads(Path(res["packet_path"]).read_text(encoding="utf-8"))
                self.assertTrue(pkt["draft_only"])

            svg_path = render_diagram_svg("Studio Architecture", ["Scan KMM", "Compose", "Gates", "Draft Box"], root / "arch.svg")
            self.assertIn("<svg", Path(svg_path).read_text(encoding="utf-8"))

            # Remote OneDrive sync must block targeting read-only KMM notes folder.
            with self.assertRaises(PolicyViolationError):
                sync_to_onedrive(pack["pack_dir"], "学习笔记/禁止覆盖", cfg, dry_run=True)


if __name__ == "__main__":
    unittest.main()
