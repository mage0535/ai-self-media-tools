"""Offline power accounting using only a simulated local window."""
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase

from content_platform.studio import progress


class PowerEvent(TestCase):
    def test_open_old_or_unrelated_window_cannot_confirm_shutdown(self):
        with tempfile.TemporaryDirectory() as work:
            path, log = Path(work) / "jobs.db", Path(work) / "meter"
            events = [{"seq": 1, "at": "2020-01-01T00:00:00+00:00",
                       "stage": "gpu_power", "state": "awaiting_watchdog"}]
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE studio_workflow_jobs(job_id TEXT,progress TEXT)")
                db.execute("INSERT INTO studio_workflow_jobs VALUES (?,?)", ("a", json.dumps({"events": events})))
            for start, end in [(10, 40), (1577836810, 1577836880), (1577836700, None), (1577836700, 1577837100)]:
                log.write_text(json.dumps({"started_at": start, "stopped_at": end}) + "\n")
                self.assertEqual(progress.record_stops(path, log), int(end == 1577837100))
            self.assertEqual(progress.record_stops(path, log), 0)
            with closing(sqlite3.connect(path)) as db:
                state = json.loads(db.execute("SELECT progress FROM studio_workflow_jobs").fetchone()[0])
                self.assertEqual([e["state"] for e in state["events"]], ["awaiting_watchdog", "stopped"])
