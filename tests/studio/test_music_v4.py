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

    def _sources(self, *extra):
        sources = json.loads(self.settings.read_text())["audio_plan_resolver"]["sources"]
        for i, (category, tags) in enumerate(extra):
            index = f"new{i}"
            record, audio = self.settings.parent/f"metadata{index}", self.settings.parent/f"resource{index}"
            record.write_text(json.dumps(dict(title=index, category=category, style="ukulele") | tags))
            audio.write_text(f"offline-only fixture {index}")
            sources.append(dict(category=category, audio_path=str(audio), record_path=str(record)))
        return sources

    def _offline_catalog(self, sources):
        def resolve(config, job, directory):
            plan = _fixture_result(config, job, directory)
            plan["license"] = music._CC0
            plan["attribution"]["title"] = json.loads(plan["attribution"]["title"])["title"]
            return plan

        self.enterContext(mock.patch.object(music, "resolve_audio_plan", side_effect=resolve))
        self.enterContext(mock.patch.object(music, "_pcm_hash", side_effect=_sha))
        return music.install_library(self.config, sources=sources)

    def test_match_scene_before_platform_then_rotate_across_accounts(self):
        tracks = self._offline_catalog(self._sources(
            ("lifestyle_bright", {"style": "lofi_chillhop"}), ("lifestyle_bright", {"style": "light_electronic"}),
            ("pet_playful", {"style": "playful_instrumental"}), ("pet_playful", {"style": "lofi_chillhop"}),
        ))
        self.assertEqual(len(tracks), 20)
        self.assertTrue(all(t["mood_tags"] and t["energy"] and "avoid_topics" in t for t in tracks))
        first = music.select_track(self.config, "kuaishou", "a", topic="让 AI 帮你做晚饭")
        second = music.select_track(self.config, "tiktok", "b", topic="Quick steps", script="Check the fridge for dinner.")
        self.assertEqual((first["category"], second["category"]), ("tech_pulse", "global_upbeat"))
        self.assertEqual({first["semantic_pool"], second["semantic_pool"]}, {"lifestyle_bright"})
        self.assertEqual({first["id"], second["id"]}, {"new0", "new1"})
        self.assertIn("做饭", first["bgm_match_reason"])
        self.assertTrue(music.validate_match(second, "Quick steps", "Check the fridge for dinner."))
        self.assertFalse(music.validate_match(second, "Review your email", "Office notes"))
        self.assertFalse(music.validate_match(dict(first, bgm_match_reason="错误"), "让 AI 帮你做晚饭", ""))
        self.assertEqual(music.select_track(self.config, "kuaishou", "a", topic="让 AI 帮你做晚饭"), first)
        with self.assertRaisesRegex(ValueError, "music_context_changed"):
            music.select_track(self.config, "kuaishou", "a", topic="猫咪追逐纸球")
        pet = music.select_track(self.config, "douyin_pet", "c", topic="陪幼猫玩纸球")
        self.assertEqual(pet["semantic_pool"], "pet_playful")
        calm = music.select_track(self.config, "douyin_pet", "d", topic="小狗午睡")
        self.assertEqual(calm["semantic_pool"], "pet_warm")

    def test_declared_and_intrinsic_exclusions_cannot_be_overridden(self):
        sources = self._sources(
            ("lifestyle_bright", {"mood_tags": ["bright", "dark_electronic"]}),
            ("lifestyle_bright", {"avoid_topics": ["food"]}),
            ("lifestyle_bright", {"energy": "low"}),
            ("lifestyle_bright", {}),
            ("pet_playful", {"mood_tags": ["warm", "suspense"]}),
            ("pet_playful", {"avoid_topics": ["pet"]}),
        )
        self._offline_catalog(sources)
        for i in range(3):
            pick = music.select_track(self.config, "douyin_ai", str(i), topic="AI 快速演示", script="用剩菜做晚饭")
            self.assertEqual(pick["id"], "new3")
            self.assertFalse(music.validate_match(dict(pick, avoid_topics=["food"]), "美食", ""))
            self.assertFalse(music.validate_match(dict(pick, mood_tags=["bright", "dark_electronic"]), "美食", ""))
        pet = music.select_track(self.config, "douyin_pet", "kitten", topic="猫咪踢小球")
        self.assertEqual(pet["semantic_pool"], "pet_warm")

    def test_no_music_is_selected_if_every_matching_recording_is_excluded(self):
        sources = self._sources(("lifestyle_bright", {"avoid_topics": ["cooking"]}))
        for source in sources:
            if source["category"] == "global_upbeat":
                record = Path(source["record_path"])
                record.write_text(json.dumps(dict(json.loads(record.read_text()), avoid_topics=["food"])))
        self._offline_catalog(sources)
        with self.assertRaisesRegex(ValueError, "no_matching_music"):
            music.select_track(self.config, "kuaishou", "dinner", topic="晚饭怎么准备")
        self.assertFalse((self.library / "rotation.sqlite").exists())

    def test_old_inventory_is_readable_but_retired_tracks_do_not_rotate(self):
        sources = self._sources()
        for i, name in ((0, "Strange Signal"), (8, "Nocturne Op. 15 no. 1 In F major")):
            path = Path(sources[i]["record_path"])
            path.write_text(json.dumps(dict(json.loads(path.read_text()), title=name)))
        tracks = self._offline_catalog(sources)
        for t in tracks:
            for key in ("energy", "mood_tags", "avoid_topics"):
                del t[key]
        (self.library/"library.json").write_text(json.dumps(tracks))
        for platform in ("bilibili", "douyin_pet"):
            picks = [music.select_track(self.config, platform, str(i)) for i in range(4)]
            self.assertTrue(all(t["id"].startswith("sample") for t in picks))
            self.assertEqual(len({t["sha256"] for t in picks}), 3)

    def test_new_pools_require_cc0_and_verified_profiles(self):
        sources = self._sources(("lifestyle_bright", {}))
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_result), \
                mock.patch.object(music, "_pcm_hash", side_effect=_sha):
            with self.assertRaisesRegex(ValueError, "cc0_required"):
                music.install_library(self.config, sources=sources)
        self.assertFalse((self.library/"library.json").exists())
        tracks = self._offline_catalog(sources)
        tracks[-1]["avoid_topics"] = ["office"]
        (self.library/"library.json").write_text(json.dumps(tracks))
        with self.assertRaisesRegex(ValueError, "music_profile_changed"):
            music.select_track(self.config, "kuaishou", "job", topic="做饭")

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
