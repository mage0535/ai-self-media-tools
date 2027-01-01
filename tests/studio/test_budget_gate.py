"""P01-P06: the pilot spending gate, exercised through the real text, vision and image clients."""
import json
import multiprocessing
import sqlite3
import tempfile
import urllib.error
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from content_platform.studio import budget, llm, poster
from content_platform.studio.config import load_studio_config

TEXT = "compat:writer"
VISION = "openai-responses:gpt-6.2-sol"
REPLY = json.dumps({"choices": [{"message": {"content": "{\"ok\": true}"}}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}).encode()


def _contend(config, start, results):
    start.wait()
    try:
        with budget.outbound(config, "image:flat") as hold:
            hold.settle()
        results.put("sent")
    except budget.BudgetBlocked as exc:
        results.put(str(exc))


def _crash(config):
    import os
    gate = budget.outbound(config, "image:flat")
    gate.__enter__()
    os._exit(1)


class BudgetGateTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prices = self.root / "prices.json"
        self.price({TEXT: dict(input_fen_per_mtok=1000, output_fen_per_mtok=4000, max_output_tokens=2000),
                    VISION: dict(input_fen_per_mtok=1000, output_fen_per_mtok=4000, max_output_tokens=2000,
                                 image_tokens=2000),
                    "image:flat": {"per_call_fen": 300}, "image:cloudflare": {"per_call_fen": 300}})
        base = load_studio_config(env={"STUDIO_WORKSPACE": str(self.root / "ws"), "STUDIO_PILOT_ID": "pilot-1",
                                   "STUDIO_PILOT_PRICES_FILE": str(self.prices)})
        base.ensure_workspace()
        self.config = replace(base, pilot_item="item-a")
        llm._CIRCUIT_OPEN_UNTIL.clear()
        self.addCleanup(llm._CIRCUIT_OPEN_UNTIL.clear)

    def price(self, rows):
        self.prices.write_text(json.dumps(rows))

    def rows(self):
        with closing(sqlite3.connect(self.config.db_path)) as db:
            return db.execute("SELECT status,worst_fen,settled_fen FROM studio_budget ORDER BY created_at,rowid").fetchall()

    def client(self, *models, config=None):
        client = llm.StudioLLMClient(config or self.config)
        client.routes = [dict(provider="compat", model=m, base_url="http://127.0.0.1:9/v1", api_key="k",
                              timeout=5) for m in models or ("writer",)]
        return client

    def spend(self, config=None):
        with budget.outbound(config or self.config, "image:flat") as hold:
            hold.settle()

    def test_gate_is_off_without_a_pilot_id(self):
        with budget.outbound(replace(self.config, pilot_id=""), "anything:unpriced") as hold:
            self.assertIsNone(hold)

    def test_p01_concurrent_processes_cannot_oversubscribe_an_item(self):
        ctx = multiprocessing.get_context("fork")
        start, results = ctx.Event(), ctx.Queue()
        workers = [ctx.Process(target=_contend, args=(self.config, start, results)) for _ in range(8)]
        for w in workers:
            w.start()
        start.set()
        got = [results.get(timeout=30) for _ in workers]
        for w in workers:
            w.join()
        self.assertEqual(got.count("sent"), 2)  # 300 + 300 <= 800 < 900
        self.assertEqual(got.count("item_budget_exhausted"), 6)

    def test_p02_crashed_request_becomes_a_permanent_hold(self):
        worker = multiprocessing.get_context("fork").Process(target=_crash, args=(self.config,))
        worker.start()
        worker.join()
        self.assertEqual(self.rows(), [("inflight", 300, None)])
        self.spend()
        self.assertEqual(self.rows(), [("unconfirmed_hold", 300, None), ("settled", 300, 300)])
        with self.assertRaisesRegex(budget.BudgetBlocked, "item_budget_exhausted"):
            self.spend()
        self.assertEqual(budget.report(self.config)["used_fen"], 600)

    def test_p02_timeout_keeps_the_worst_case(self):
        with patch.object(llm, "http_fetch", side_effect=TimeoutError) as send:
            self.assertIsNone(self.client().complete(system_prompt="s", user_prompt="u", expect_json=True))
        self.assertEqual(send.call_count, 1)
        (status, worst, settled), = self.rows()
        self.assertEqual((status, settled), ("unconfirmed_hold", None))
        self.assertGreater(worst, 0)

    def test_p03_a_new_workflow_or_version_cannot_reset_the_item(self):
        from content_platform.studio import control
        one = budget.for_item(replace(self.config, pilot_item=""), "kuaishou", "Title", "topic-7-v1")
        two = budget.for_item(replace(self.config, pilot_item=""), "kuaishou", "Renamed", "topic-7-v2")
        self.assertEqual(one.pilot_item, two.pilot_item)
        for name in ("wf-1", "wf-2"):
            with patch.object(control, "workflow_id", return_value=name):
                self.spend(one)
        with patch.object(control, "workflow_id", return_value="wf-3"), \
                self.assertRaisesRegex(budget.BudgetBlocked, "item_budget_exhausted"):
            self.spend(two)

    def test_p03_pilot_total_is_capped_across_items(self):
        for i in range(10):
            self.spend(replace(self.config, pilot_item=f"item-{i}"))
        with self.assertRaisesRegex(budget.BudgetBlocked, "pilot_budget_exhausted"):
            self.spend(replace(self.config, pilot_item="item-new"))

    def test_p04_unpriced_models_send_nothing(self):
        self.price({"image:flat": {"per_call_fen": 1.5}, VISION: dict(
            input_fen_per_mtok=1000, output_fen_per_mtok=4000, max_output_tokens=2000)})
        picture = self.root / "a.png"
        Image.new("RGB", (8, 8)).save(picture)
        with patch.object(llm, "http_fetch") as text, patch.object(poster, "http_fetch") as vision, \
                patch.object(poster, "vision_route", return_value=dict(
                    provider="openai-responses", model="gpt-6.2-sol", base_url="http://127.0.0.1/responses", api_key="k")):
            for call in (lambda: self.client().complete(system_prompt="s", user_prompt="u"),
                         lambda: poster._visual(self.config, picture, "look", "brief"),  # no image token bound
                         self.spend):  # a fractional price is not a price
                with self.assertRaisesRegex(budget.BudgetBlocked, "unpriced_model_blocked"):
                    call()
            text.assert_not_called()
            vision.assert_not_called()

    def test_p05_no_retry_and_no_paid_failover(self):
        client = self.client("writer", "fallback")
        client._structured_writer = True
        busy = urllib.error.HTTPError("x", 429, "busy", {"Retry-After": "0"}, None)
        with patch.object(llm, "http_fetch", side_effect=busy) as send:
            self.assertIsNone(client.complete(system_prompt="s", user_prompt="u"))
        self.assertEqual(send.call_count, 1)
        picture = self.root / "a.png"
        Image.new("RGB", (8, 8)).save(picture)
        with patch.object(poster, "http_fetch", side_effect=TimeoutError) as send, \
                patch.object(poster, "vision_route", return_value=dict(
                    provider="openai-responses", model="gpt-6.2-sol", base_url="http://127.0.0.1/responses", api_key="k")):
            with self.assertRaises(poster.TransientVisionError):
                poster._visual(self.config, picture, "look", "brief")
        self.assertEqual(send.call_count, 1)
        self.assertEqual(json.loads(send.call_args.kwargs["data"])["max_output_tokens"], 2000)

    def test_p05_image_bridge_with_hidden_retries_is_not_used(self):
        with patch.object(poster.image_provider, "_cloudflare_image", side_effect=RuntimeError("down")) as one, \
                patch.object(poster.image_provider, "_codex_image") as bridge:
            with self.assertRaisesRegex(RuntimeError, "no_qualified_background"):
                poster.background(self.config, "kuaishou", "topic", "a desk", self.config.drafts_dir / "b.png", skip_stock=True)
        self.assertEqual(one.call_count, 1)
        bridge.assert_not_called()
        self.assertEqual(self.rows(), [("unconfirmed_hold", 300, None)])

    def test_p06_single_item_ceiling_stops_the_next_call(self):
        self.spend()
        self.spend()
        with patch.object(poster.image_provider, "_cloudflare_image") as image, \
                self.assertRaisesRegex(budget.BudgetBlocked, "item_budget_exhausted"):
            poster.background(self.config, "kuaishou", "topic", "a desk", self.config.drafts_dir / "b.png", skip_stock=True)
        image.assert_not_called()

    def test_reported_usage_settles_below_the_worst_case(self):
        with patch.object(llm, "http_fetch", return_value=REPLY) as send:
            self.client().complete(system_prompt="s", user_prompt="u", expect_json=True)
        self.assertEqual(json.loads(send.call_args.kwargs["data"])["max_tokens"], 2000)
        (status, worst, settled), = self.rows()
        self.assertEqual((status, settled), ("settled", 3))
        self.assertGreater(worst, settled)
