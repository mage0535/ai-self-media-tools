"""Offline catalog tests. Inert fixture bytes exercise storage and selection, never become playable media."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from content_platform.studio import music
from content_platform.studio.config import load_studio_config


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _fixture_result(config, job, directory):
    source, = config["audio_plan_resolver"]["sources"]
    audio, record = Path(source["audio_path"]), Path(source["record_path"])
    return {
        "status": "resolved", "quality_evidence": {"status": "passed"}, "license": "test-fixture-only",
        "fingerprint": _sha(audio), "audio_path": str(audio), "source_record_path": str(record),
        "source_record_sha256": _sha(record), "attribution": {"artist": "fixture", "title": record.read_text()},
    }


class MusicRotationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.settings = root/"fixture.json"
        self.config = load_studio_config(workspace_dir=root/"workspace", env={"STUDIO_LEGACY_CONFIG": str(self.settings)})
        self.config.ensure_workspace()
        self.library = self.config.workspace_dir/"instrumentals"
        sources = []
        for i in range(16):
            record, resource = root/f"metadata{i}", root/f"resource{i}"
            mood = tuple(music._STYLES)[i // 4]
            record.write_text(json.dumps(dict(title=f"sample {i}", category=mood,
                                              style=sorted(music._STYLES[mood])[0])))
            resource.write_bytes(f"offline-only fixture {i}".encode())
            sources.append(dict(category=mood, audio_path=str(resource), record_path=str(record)))
        self.settings.write_text(json.dumps({"audio_plan_resolver": dict(
            sources=sources, license_grants={}, native_quality_script="", native_quality_sha256="",
        )}), encoding="utf-8")

    def test_install_four_per_category_and_rotate(self):
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_result) as resolver, \
                mock.patch.object(music, "_pcm_hash", side_effect=_sha):
            tracks = music.install_library(self.config)
            categories = ("tech_pulse", "office_lofi", "pet_warm", "global_upbeat")
            self.assertEqual(Counter(t["category"] for t in tracks), dict.fromkeys(categories, 4))
            self.assertEqual(len({t["sha256"] for t in tracks}), 16)
            selected = [music.select_track(self.config, "youtube_shorts", str(i)) for i in range(5)]
            self.assertEqual(resolver.call_args.args[1]["platform"], "youtube")
            self.assertEqual(len({t["sha256"] for t in selected[:4]}), 4)
            self.assertEqual(selected[4]["sha256"], selected[0]["sha256"])
            self.assertEqual(music.select_track(self.config, "youtube_shorts", "2"), selected[2])
            self.assertTrue(all(t["category"] == "global_upbeat" and t["fit_reason"] for t in selected))
            with ThreadPoolExecutor(max_workers=4) as pool:
                picks = list(pool.map(lambda i: music.select_track(self.config, "douyin_pet", str(i)), range(4)))
            self.assertEqual(len({t["sha256"] for t in picks}), 4)
            self.assertEqual({t["category"] for t in picks}, {"pet_warm"})

    def test_missing_grants_and_spectrum_rejection(self):
        # Actual resolver rejects the incomplete fixture. No online fallback is configured.
        with self.assertRaisesRegex(ValueError, "rights_or_quality_rejected"):
            music.install_library(self.config)
        with mock.patch.object(music, "resolve_audio_plan", return_value={
            "status": "resolved", "quality_evidence": {"status": "failed"},
        }):
            with self.assertRaisesRegex(ValueError, "rights_or_quality_rejected"):
                music.install_library(self.config)
        self.assertFalse((self.library/"library.json").exists())

    def test_duplicate_audio_and_record_tampering_block_selection(self):
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_result):
            with mock.patch.object(music, "_pcm_hash", return_value="repeated"):
                with self.assertRaisesRegex(ValueError, "duplicate_instrumental"):
                    music.install_library(self.config)
            with mock.patch.object(music, "_pcm_hash", side_effect=_sha):
                tracks = music.install_library(self.config)
            first = tracks[0]
            record = self.library/first["category"]/first["sha256"]/"bgm_source.json"
            record.write_text("altered", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "track_changed"):
                music.select_track(self.config, "bilibili", "same-job")
            tracks[-1]["pcm"] = first["pcm"]
            (self.library/"library.json").write_text(json.dumps(tracks), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid_track_inventory"):
                music.select_track(self.config, "tiktok", "next-job")

    def test_genre_mismatch_or_missing_catalog_category_is_rejected(self):
        source = json.loads(self.settings.read_text())["audio_plan_resolver"]["sources"][0]
        f = Path(source["record_path"])
        f.write_text(json.dumps({"category": "tech_pulse", "style": "soft_piano"}))
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_result):
            with self.assertRaisesRegex(ValueError, "invalid_music_style"):
                music.install_library(self.config)
        with self.assertRaisesRegex(ValueError, "invalid_track_inventory"):
            music._validate_inventory([])
        self.assertFalse((self.library/"library.json").exists())
