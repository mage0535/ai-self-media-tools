"""Unit tests for Excalidraw diagrams, multi-layout cards, WeChat GFM alerts, GEO Garden, and metrics weights."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

from content_platform.studio.cards import _card_html, render_xhs_carousel
from content_platform.studio.composer import compose_master_and_adaptations
from content_platform.studio.config import load_studio_config
from content_platform.studio.diagrams import render_excalidraw_diagram
from content_platform.studio.garden import export_garden_article
from content_platform.studio.gates import AIComplianceGate
from content_platform.studio.ledger import StudioLedger, sync_external_metrics
from content_platform.studio.mcp_server import process_rpc_request
from content_platform.studio.templates import render_wechat_html


def _png_size(path: Path) -> tuple[int, int]:
    return struct.unpack(">II", path.read_bytes()[16:24])


class DiagramsAndGardenTests(unittest.TestCase):
    def test_excalidraw_diagram_multi_layout_cards_and_wechat_gfm_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svg_path = root / "diag.svg"
            png_path = root / "diag.png"
            diag = render_excalidraw_diagram(
                "A[KMM只读知识库] --> B[规则与PII脱敏] --> C[LLM结构化改写] --> D[草稿箱与数字花园]",
                "Studio 工作流架构",
                svg_path,
                offline_only=True,
                png_path=png_path,
                prefer_playwright=False,
            )
            self.assertTrue(Path(diag["svg_path"]).is_file())
            self.assertIn("dotgrid", Path(diag["svg_path"]).read_text(encoding="utf-8"))
            self.assertTrue(Path(diag["png_path"]).is_file())
            self.assertTrue(AIComplianceGate.verify_media_metadata_preserved(diag["png_path"])["ok"])

            html_out = render_wechat_html(
                "# 标题\n\n> [!WARNING] 注意脱敏占位符替换\n\n![架构图](./diagram.png)\n",
                title="标题",
            )
            self.assertIn("注意脱敏", html_out)
            self.assertIn("<figure", html_out)

            cfg = load_studio_config(workspace_dir=root / "ws")
            bundle = compose_master_and_adaptations(
                cfg,
                offline_only=True,
                topic="企业周报自动分级与脱敏归档实践",
                pillar="enterprise_admin_ai",
                evidence_urls=["https://modelcontextprotocol.io/docs/concepts/architecture"],
                use_llm=False,
            )
            for theme in ("tech_blueprint", "morandi_sage"):
                pack = render_xhs_carousel(cfg, bundle, offline_only=True, prefer_playwright=False, theme_name=theme)
                self.assertEqual(pack["theme"], theme)
                self.assertGreaterEqual(pack["card_count"], 5)
                for c in pack["cards"]:
                    self.assertEqual(_png_size(Path(c)), (1080, 1440))

            # Verify Playwright HTML card template formats inline **bold** and `code` cleanly
            sample_card_html = _card_html(
                {
                    "index": 1,
                    "kind": "cover",
                    "kicker": "测试",
                    "headline": "标题",
                    "highlights": ["核心 **加粗** 与 `ESP32` 要点"],
                },
                5,
                theme_name="tech_blueprint",
            )
            self.assertIn("<strong>加粗</strong>", sample_card_html)
            self.assertIn("<code", sample_card_html)

    def test_garden_geo_export_metrics_weights_and_mcp_original_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = root / "perf.json"
            snap.write_text(
                json.dumps(
                    {
                        "results": {
                            "juejin": [
                                {"title": "开源MCP网关调优实践", "views": 2200, "likes": 95, "saves": 140, "comments": 18},
                                {"title": "企业周报AI脱敏实践", "views": 600, "likes": 15, "saves": 20, "comments": 3},
                            ]
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cfg = load_studio_config(
                workspace_dir=root / "ws",
                env={
                    "STUDIO_WORKSPACE": str(root / "ws"),
                    "STUDIO_PERF_SNAPSHOT_PATH": str(snap),
                },
            )
            ledger = StudioLedger(cfg.db_path)

            first = sync_external_metrics(cfg, ledger=ledger)
            self.assertTrue(first["ok"])
            self.assertEqual(first["inserted"], 2)
            self.assertEqual(first["skipped"], 0)
            self.assertIn("opensource_automation", first["pillar_weights"])

            second = sync_external_metrics(cfg, ledger=ledger)
            self.assertEqual(second["inserted"], 0)
            self.assertEqual(second["skipped"], 2)

            tools_resp = process_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, config=cfg)
            tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
            self.assertGreaterEqual(len(tool_names), 10)
            self.assertTrue({"studio_build_podcast", "studio_export_garden", "studio_sync_metrics"}.issubset(tool_names))

            bundle = compose_master_and_adaptations(
                cfg,
                offline_only=True,
                topic="开源MCP网关健康自检方法",
                pillar="opensource_automation",
                evidence_urls=["https://modelcontextprotocol.io/docs/concepts/architecture"],
                use_llm=False,
                ledger=ledger,
            )
            garden = export_garden_article(cfg, bundle, include_english=True, sync_onedrive=False)
            self.assertTrue(garden["ok"])
            idx_text = Path(garden["index_path"]).read_text(encoding="utf-8")
            self.assertIn("application/ld+json", idx_text)
            self.assertIn("TechArticle", idx_text)
            self.assertIn("GB 45438-2025", idx_text)
            self.assertTrue(Path(garden["kit_path"]).is_file())
            self.assertTrue(Path(garden["english_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
