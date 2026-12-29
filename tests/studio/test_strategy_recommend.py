"""MCP recommendations do not create strategies, write ledgers or start production."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from content_platform.studio import mcp_server, recommendations, strategy, vertical_feeds
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger


class StrategyRecommendationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"STUDIO_APPROVED_TOPICS_DB": ""}))
        self.config = load_studio_config(workspace_dir=self.root, env={})

    def test_offline_recommend_rpc_is_read_only_even_before_setup(self):
        props = mcp_server.TOOLS["studio_strategy"]["inputSchema"]["properties"]
        self.assertEqual(len(mcp_server.TOOLS), 16)
        self.assertIn("recommend", props["action"]["enum"])
        self.assertEqual(props["offline_only"]["type"], "boolean")
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "studio_strategy", "arguments": {"action": "recommend", "offline_only": True}}}
        with (patch.object(mcp_server, "StudioLedger", side_effect=AssertionError),
              patch.object(vertical_feeds, "collect", side_effect=AssertionError)):
            result = mcp_server.process_rpc_request(request, config=self.config)["result"]["structuredContent"]
        self.assertTrue(result["ok"])
        self.assertTrue(result["pre_analysis_report"]["recommendations"]["offline_only"])
        self.assertEqual(set(result["account_topics"]), set(strategy.PLATFORMS))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_explicit_online_and_invalid_requests(self):
        with (patch.object(mcp_server, "StudioLedger", side_effect=AssertionError),
              patch.object(vertical_feeds, "collect", return_value={"items": [], "sources": []}) as remote):
            for bad in ({"action": "recommend", "offline_only": "false"}, {"action": "recommend", "strategy": {}},
                        {"action": "save", "offline_only": True}):
                with self.assertRaises(ValueError):
                    mcp_server.call_tool("studio_strategy", bad, config=self.config)
            remote.assert_not_called()
            result = mcp_server.call_tool("studio_strategy", {"action": "recommend"}, config=self.config)
            remote.assert_called_once()
        self.assertFalse(result["pre_analysis_report"]["recommendations"]["offline_only"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_review_only_attaches_suggestions_and_manual_edits_reuse_them(self):
        ledger = StudioLedger(self.config.db_path)
        self.addCleanup(ledger.close)
        with patch.object(recommendations, "strategy_report", wraps=recommendations.strategy_report) as report:
            initial = strategy.current_strategy(self.config, ledger)
            report.assert_not_called()
            plan = strategy.review_week(self.config, ledger, offline_only=True)
            edits = plan["experiments"]
            edits[0]["a"] = "小步骤演示"
            manual = strategy.save_strategy(self.config, ledger, {"experiments": edits})
            report.assert_called_once_with(self.config, offline_only=True)
        self.assertEqual(plan["calendar"], initial["calendar"])
        self.assertEqual(plan["calendar"], manual["calendar"])
        for doc in (plan, manual):
            report = doc["pre_analysis_report"]
            for platform, account in report["accounts"].items():
                self.assertEqual(account["recommendation"], report["account_topics"][platform])
        self.assertEqual(json.loads((self.root / "weekly_strategy.json").read_bytes()), manual)

    def test_unreadable_history_gives_no_unchecked_advice(self):
        ledger = StudioLedger(self.config.db_path)
        self.addCleanup(ledger.close)
        with patch.object(recommendations, "_history", side_effect=sqlite3.OperationalError("private diagnostics")):
            result = strategy.review_week(self.config, ledger, offline_only=True)
        report = result["pre_analysis_report"]
        self.assertFalse(report["recommendations"]["ok"])
        self.assertEqual(report["account_topics"], {})
        self.assertNotIn("private diagnostics", json.dumps(result))
