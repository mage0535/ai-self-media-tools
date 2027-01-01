"""Two GPU films per batch and per Beijing night, whatever route or id they arrive with."""
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import accounts, control, nightly, topic_selection
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger

FILM = "雨天骑车回家怎样不摔"


class FilmCap(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = load_studio_config(workspace_dir=Path(tmp.name), env={})
        StudioLedger(self.config.db_path).close()

    def claim(self, hour, workflow, topic="t", batch="", day=10, **kw):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 3, day, hour, 30, tzinfo=tz)
        with patch.object(nightly, "datetime", Clock), patch.object(control, "workflow_id", return_value=workflow):
            return nightly.claim_film(replace(self.config, confirmed_plan=batch), "kuaishou", topic, **kw)

    def test_software_topics_never_become_films(self):
        for topic in ("雨天跑 Python 脚本", "下雪天蹲着跑自动化脚本", "雨夜跑个数据分析", "紧张时跑代码不慌",
                      "Running a Python script on a rainy day", "Jump between servers while nervous", "跑", "雨天"):
            for name in accounts.VIDEO:
                if not accounts.is_pet(name):
                    with self.subTest(topic=topic, account=name):
                        self.assertEqual(accounts.decide(name, topic).compute, "cpu")
        self.assertEqual(accounts.decide("kuaishou", FILM).compute, "gpu")

    def test_calendar_shared_and_approved_topics_share_one_limit(self):
        names = [n for n in accounts.VIDEO if not accounts.is_pet(n)]
        slots = [dict(platform=n, topic=FILM, compute="gpu") for n in accounts.VIDEO]
        gpu = SimpleNamespace(gpu_mode="auto")
        for overrides, topic in (({}, ""), ({n: (FILM, (), "v") for n in names}, ""), ({}, FILM),
                                 ({names[0]: (FILM, (), "v")}, FILM)):
            routes = topic_selection.routes(gpu, slots, overrides, topic)
            self.assertEqual(sum(v == "gpu" for v in routes.values()), 2)

    def test_batch_limit_ignores_new_ids_and_only_exact_replay_is_free(self):
        self.assertTrue(self.claim(12, "a", "one", "plan"))
        self.assertTrue(self.claim(12, "a", "one", "plan"))
        self.assertTrue(self.claim(12, "b", "one", "plan"))      # a retry under a new id counts
        self.assertFalse(self.claim(12, "c", "two", "plan"))
        self.assertFalse(self.claim(12, "a", "reserve", "plan"))
        self.assertTrue(self.claim(12, "a", "one", "plan"))

    def test_night_limit_crosses_batches_and_midnight_but_not_daytime(self):
        self.assertTrue(self.claim(18, "a", batch="p1"))
        self.assertTrue(self.claim(5, "b", batch="p2", day=11))
        self.assertFalse(self.claim(1, "c", batch="p3", day=11))
        self.assertTrue(self.claim(6, "d", batch="p4", day=11))
        self.assertTrue(self.claim(18, "e", batch="p5", day=11))

    def test_looking_does_not_consume_and_concurrent_claims_cannot_exceed(self):
        for _ in range(3):
            self.assertTrue(self.claim(12, "a", batch="plan", commit=False))
        config = replace(self.config, confirmed_plan="plan")
        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(lambda i: nightly.claim_film(config, "kuaishou", str(i)), range(8)))
        self.assertEqual(sum(got), 2)
