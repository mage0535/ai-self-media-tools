"""The offline demonstration must not write into notes or a production ledger."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import cli
from content_platform.studio.config import PolicyViolationError


class DemoIsolationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.notes = self.base / "notes"
        self.notes.mkdir()
        self.demo = self.base / "demo"
        self.live_db = self.base / "production.db"
        self.live_db.write_bytes(b"unchanged")
        self.enterContext(patch.dict(os.environ, {
            "STUDIO_KMM_NOTES_DIR": str(self.notes), "STUDIO_DB_PATH": str(self.live_db),
            "STUDIO_WORKSPACE": str(self.base / "production"),
            "STUDIO_VOICE_GUIDE": str(self.notes / "guide.md"),
            "STUDIO_LLM_ENABLED": "true",
        }, clear=True))

    def test_explicit_and_configured_notes_both_protected_before_first_write(self):
        override = self.base / "other-notes"
        for target in (self.notes, self.notes / "inside", override / "inside", self.base / "production"):
            with self.subTest(target=target), self.assertRaises(PolicyViolationError):
                args = cli.build_studio_parser().parse_args(
                    ["--kmm-dir", str(override), "demo", "--output", str(target)])
                cli.dispatch_studio_cli(args)
        self.assertEqual(list(self.notes.iterdir()), [])
        self.assertFalse(override.exists())
        self.assertFalse((self.base / "production").exists())

    def test_output_and_descendant_links_are_refused_before_opening_ledger(self):
        for fragment in ("", "_sample_readonly_kmm", "_sample_readonly_kmm/专业技术", "workspace",
                         "workspace/unrelated", "workspace/studio_ledger.db"):
            with self.subTest(path=fragment):
                destination = self.base / ("linked-" + fragment.replace("/", "-"))
                link = destination / fragment
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(self.notes, target_is_directory=True)
                with self.assertRaises(PolicyViolationError):
                    cli.run_demo(destination)
        self.assertFalse(any(self.notes.iterdir()))

    def test_dangling_note_link_and_hard_linked_database(self):
        note = self.demo / "_sample_readonly_kmm" / "专业技术" / "周报核对" / "周报核对.md"
        note.parent.mkdir(parents=True)
        note.symlink_to(self.notes / "must-stay-missing.md")
        with self.assertRaises(PolicyViolationError):
            cli.run_demo(self.demo)
        note.unlink()
        ledger = self.demo / "workspace" / "studio_ledger.db"
        ledger.parent.mkdir()
        ledger.hardlink_to(self.live_db)
        with self.assertRaises(PolicyViolationError):
            cli.run_demo(self.demo)
        self.assertFalse(any(self.notes.iterdir()))
        self.assertEqual(self.live_db.read_bytes(), b"unchanged")

    def test_demo_uses_local_settings_and_can_run_twice(self):
        class StopAfterConfig(Exception):
            pass
        with patch.object(cli, "StudioLedger", side_effect=StopAfterConfig) as ledger:
            for _ in range(2):
                with self.assertRaises(StopAfterConfig):
                    cli.run_demo(self.demo, render_video=False)
                self.assertEqual(ledger.call_args.args[0], self.demo / "workspace" / "studio_ledger.db")
        self.assertEqual(self.live_db.read_bytes(), b"unchanged")
        self.assertFalse(any(self.notes.iterdir()))
