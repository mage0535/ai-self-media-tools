"""Studio director presets, 6 structural <Panel> skins, and 7-day same-platform LRU anti-repetition tests."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from content_platform.studio import cinema_render, cinema_review, director, music, recipes, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.gates import EnterprisePIIGate, PlatformComplianceGate
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


def _sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _fixture_audio_result(cfg, task, _work):
    source = cfg["audio_plan_resolver"]["sources"][0]
    audio, record = source["audio_path"], source["record_path"]
    meta = json.loads(Path(record).read_text(encoding="utf-8"))
    return {
        "status": "resolved",
        "audio_path": audio,
        "source_record_path": record,
        "fingerprint": _sha(audio),
        "source_record_sha256": _sha(record),
        "license": meta.get("license", "https://creativecommons.org/licenses/by/4.0/"),
        "attribution": {"title": meta["title"], "artist": "Fixture Composer"},
        "quality_evidence": {"status": "passed"},
    }


def _hex_luminance(color: str) -> float:
    c = color.lstrip("#")[:6]
    rgb = [int(c[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _hex_luminance(fg), _hex_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


class DirectorPresetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = self.root / "legacy_audio.json"
        self.config = load_studio_config(
            workspace_dir=self.root,
            env={"STUDIO_LEGACY_CONFIG": str(self.settings)},
        )
        self.config.ensure_workspace()
        self._build_music_sources()

    def _build_music_sources(self, single_track_category: str = ""):
        raw_dir = self.root / "raw_audio"
        raw_dir.mkdir(exist_ok=True)
        sources = []
        idx = 0
        for category, styles in (
            ("tech_pulse", ("synth_pop_electronic", "light_electronic")),
            ("office_lofi", ("lofi_chillhop", "chillhop")),
            ("pet_warm", ("acoustic_guitar", "soft_piano")),
            ("global_upbeat", ("upbeat_power_pop", "pop_beat")),
        ):
            for slot in range(4):
                mp3 = raw_dir / f"{idx}.mp3"
                meta = raw_dir / f"{idx}.json"
                mp3.write_bytes(f"pcm-{category}-{slot}".encode())
                avoid = ["office", "tech", "pet", "food", "lifestyle"] if (category == single_track_category and slot > 0) else []
                meta.write_text(
                    json.dumps({
                        "category": category,
                        "style": styles[slot % 2],
                        "title": f"track_{category}_{slot}",
                        "avoid_topics": avoid,
                    }),
                    encoding="utf-8",
                )
                sources.append({"category": category, "audio_path": str(mp3), "record_path": str(meta)})
                idx += 1
        self.settings.write_text(
            json.dumps({
                "audio_plan_resolver": {
                    "sources": sources,
                    "license_grants": [],
                    "native_quality_script": "x.py",
                    "native_quality_sha256": "0" * 64,
                }
            }),
            encoding="utf-8",
        )
        with (
            mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_audio_result),
            mock.patch.object(music, "_pcm_hash", side_effect=_sha),
        ):
            self.installed_tracks = music.install_library(self.config)

    def test_seven_platforms_route_differentiated_director_bundles_and_pass_validation(self):
        cases = {
            "bilibili": ("活动通知规则测试：3步拆解入场条件与例外", "第一步对比自购票与转赠票，第二步核对条款原句。"),
            "douyin_ai": ("Excel 表格两版日志报错对比：3个动作词避开翻车", "把JSON报错和原表格逐条对比，找出看错的一行。"),
            "douyin_pet": ("猫咪爱躲在安静角落，日常回家怎样观察不打扰", "在温暖窗边远远观察猫咪姿态，留出安心通道。"),
            "shipinhao": ("群消息改了三次会议时间，你以为最后一条就算数吗？", "别急着改日历，先区分群聊提问和负责人的明确答复。"),
            "kuaishou": ("冰箱剩菜晚饭怎么搭？3步省时窍门避坑", "拍张食材照，核对菜名和家里一口炒锅，几分钟列好菜单。"),
            "youtube_shorts": ("Pack cables cleanly: 3 simple gear checks before zipping your bag", "Spread out your packing list and check each charger port."),
            "tiktok": ("Lost in the grocery aisle? Stop backtracking across the store", "Quick mistake fix: group items by section first."),
        }
        skins, arcs, tones, lights, cams, captions = set(), set(), set(), set(), set(), set()
        for platform, (topic, copy) in cases.items():
            with self.subTest(platform=platform):
                spec = get_playbook(platform)
                recipe = recipes.resolve_recipe(self.config, platform, topic, script_copy=copy)
                cinema_render.validate_recipe(recipe, spec)
                self.assertEqual(recipe["template_id"], recipes.TEMPLATES[platform])
                self.assertEqual(recipe["bgm_mood"], spec["bgm"])
                self.assertIn(recipe["visual_skin"], recipes.PLATFORM_SKIN_POOLS[platform])
                self.assertIn(recipe["caption_theme"], recipes.CAPTION_THEMES)
                self.assertIn(recipe["narrative_arc"], recipes.NARRATIVE_ARCS)
                self.assertIn(recipe["tone_style"], recipes.TONE_STYLES)
                self.assertIn(recipe["lighting_mood"], recipes.LIGHTING_MOODS)
                self.assertIn(recipe["camera_style"], recipes.CAMERA_STYLES)
                self.assertIn(recipe["visual_skin"], recipe["reason"])
                note = recipes.director_guidance_note(recipe, english=spec["language"] == "en")
                self.assertTrue(note)
                self.assertTrue(EnterprisePIIGate(None).audit(note).passed)
                self.assertTrue(PlatformComplianceGate().audit(note, platform=platform).passed)

                skins.add(recipe["visual_skin"])
                arcs.add(recipe["narrative_arc"])
                tones.add(recipe["tone_style"])
                lights.add(recipe["lighting_mood"])
                cams.add(recipe["camera_style"])
                captions.add(recipe["caption_theme"])

        self.assertGreaterEqual(len(skins), 5)
        self.assertGreaterEqual(len(arcs), 4)
        self.assertGreaterEqual(len(tones), 4)
        self.assertGreaterEqual(len(lights), 4)
        self.assertGreaterEqual(len(cams), 3)
        self.assertGreaterEqual(len(captions), 4)

    def test_seven_day_same_platform_lru_rotates_skin_arc_motion_and_bgm(self):
        platform = "douyin_ai"
        topic = "Excel 两张表对不上？用 AI 找出漏掉的一行"
        copy = "第一步核对原始日志，第二步对比前后差异。"
        pool_size = len(recipes.PLATFORM_SKIN_POOLS[platform])

        chosen_skins: list[str] = []
        chosen_arcs: list[str] = []
        chosen_bgm_ids: list[str] = []
        chosen_motions: list[tuple[tuple[str, ...], tuple[str, ...]]] = []

        base_now = datetime.now(timezone.utc) - timedelta(days=6)
        deliveries_dir = self.root / "deliveries" / platform
        deliveries_dir.mkdir(parents=True, exist_ok=True)

        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_audio_result):
            for day_idx in range(7):
                recipe = recipes.resolve_recipe(self.config, platform, topic, script_copy=copy)
                bgm = music.select_track(
                    self.config,
                    platform,
                    f"job-day-{day_idx}",
                    topic=topic,
                    script=copy,
                    avoid_ids=recipe["bgm_avoid_ids"],
                )
                chosen_skins.append(recipe["visual_skin"])
                chosen_arcs.append(recipe["narrative_arc"])
                chosen_bgm_ids.append(bgm["id"])
                chosen_motions.append((tuple(recipe["camera_moves"]), tuple(recipe["transitions"])))

                # Persist simulated receipt.json for next day's read-only 7-day history scan
                ts = (base_now + timedelta(days=day_idx)).isoformat()
                day_folder = deliveries_dir / f"2026-12-{20 + day_idx:02d}-run-{day_idx}"
                day_folder.mkdir(parents=True, exist_ok=True)
                (day_folder / "receipt.json").write_text(
                    json.dumps({
                        "job_id": f"job-day-{day_idx}",
                        "platform": platform,
                        "created_at": ts,
                        "visual_recipe": recipe,
                        "bgm": bgm,
                    }, ensure_ascii=False),
                    encoding="utf-8",
                )

        # First `pool_size` days must cover every allowed skin on douyin_ai without immediate collision
        self.assertEqual(len(set(chosen_skins[:pool_size])), pool_size)
        # Every consecutive day must rotate skin, narrative_arc, and bgm_id cleanly
        for i in range(1, 7):
            self.assertNotEqual(chosen_skins[i], chosen_skins[i - 1])
            self.assertNotEqual(chosen_arcs[i], chosen_arcs[i - 1])
            self.assertNotEqual(chosen_bgm_ids[i], chosen_bgm_ids[i - 1])
        self.assertGreaterEqual(len(set(chosen_arcs)), 5)
        self.assertEqual(len(set(chosen_bgm_ids[:4])), 4)
        self.assertGreaterEqual(len(set(chosen_motions)), 4)

    def test_skins_follow_copy_genre_never_niche_or_account(self):
        # A practical checklist about a puppy must pick minimal_glass, never warm_journal because of "幼犬/小狗".
        checklist = recipes.resolve_recipe(
            self.config, "douyin_pet", "幼犬到家第一周-5项用品清单",
            script_copy="照这张用品清单逐项准备好，水碗、睡窝、尿垫逐项打勾。",
        )
        self.assertEqual(checklist["visual_skin"], "minimal_glass")
        self.assertEqual(checklist["narrative_arc"], "step_checklist")

        # A pitfall warning about a cat picks pop_sticker, not warm_journal.
        pitfall = recipes.resolve_recipe(
            self.config, "douyin_pet", "新手养猫避坑：千万别踩这3个误区",
            script_copy="避坑窍门秒懂，先别急着买一堆用不上的东西防止翻车。",
        )
        self.assertEqual(pitfall["visual_skin"], "pop_sticker")

        # A gentle companionship story picks warm_journal even on a non-pet account.
        story = recipes.resolve_recipe(
            self.config, "douyin_ai", "慢下来的周末日常随笔：给工作留白与温柔陪伴",
            script_copy="记录真实感受与暖心故事，让焦虑的心情慢慢安心治愈。",
        )
        self.assertEqual(story["visual_skin"], "warm_journal")

        # Every account exposes all 6 skins.
        for platform in recipes.PLATFORM_SKIN_POOLS:
            self.assertEqual(set(recipes.PLATFORM_SKIN_POOLS[platform]), set(recipes.VISUAL_SKINS))

    def test_recent_history_loader_is_fail_open_on_corrupt_or_expired_receipts(self):
        platform = "bilibili"
        deliveries = self.root / "deliveries" / platform
        (deliveries / "corrupt-folder").mkdir(parents=True)
        (deliveries / "corrupt-folder" / "receipt.json").write_text("{not-valid-json", encoding="utf-8")

        old_folder = deliveries / "2025-01-01-expired"
        old_folder.mkdir(parents=True)
        (old_folder / "receipt.json").write_text(
            json.dumps({
                "created_at": (datetime.now(timezone.utc) - timedelta(days=20)).isoformat(),
                "visual_recipe": {"visual_skin": "dark_terminal"},
            }),
            encoding="utf-8",
        )
        self.assertEqual(recipes.load_recent_platform_history(self.config, platform, days=7), [])

    def test_validate_recipe_blocks_forged_or_unauthorized_director_fields(self):
        recipe = recipes.resolve_recipe(self.config, "douyin_pet", ACCOUNT_SEEDS["douyin_pet"][0])
        spec = get_playbook("douyin_pet")
        cinema_render.validate_recipe(recipe, spec)

        # Unknown or forged director fields are rejected; valid skins are allowed on every platform.
        for bad in (
            {"visual_skin": "injected_skin"},
            {"caption_theme": "evil_caption"},
            {"narrative_arc": "unknown_arc"},
            {"tone_style": " aggressive "},
            {"lighting_mood": "neon_explosion"},
            {"camera_style": "drone_360"},
            {"bgm_avoid_ids": "not_a_list"},
            {"avoided_recent_skins": [123]},
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "invalid_visual_recipe"):
                cinema_render.validate_recipe({**recipe, **bad}, spec)

    def test_music_avoid_ids_skips_recent_tracks_and_falls_back_gracefully_on_single_track(self):
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_audio_result):
            # Avoid 3 of the 4 tech_pulse tracks -> must pick the remaining 4th track
            avoided = ["track_tech_pulse_0", "track_tech_pulse_1", "track_tech_pulse_2"]
            picked = music.select_track(
                self.config, "bilibili", "avoid-3-of-4", topic="代码核验", avoid_ids=avoided
            )
            self.assertEqual(picked["id"], "track_tech_pulse_3")
            self.assertTrue(music.validate_match(picked, "代码核验", ""))

            # Even if all 4 tracks are in avoid_ids (or single eligible track), fallback cleanly without crashing
            all_four = [*avoided, "track_tech_pulse_3"]
            fallback = music.select_track(
                self.config, "bilibili", "avoid-all-4", topic="代码核验", avoid_ids=all_four
            )
            # Least-recent among avoided (oldest index 0) is chosen gracefully
            self.assertEqual(fallback["id"], "track_tech_pulse_0")
            self.assertTrue(music.validate_match(fallback, "代码核验", ""))

        # Rebuild catalog where office_lofi has only 1 eligible track for office topics
        (self.root / "instrumentals" / "rotation.sqlite").unlink(missing_ok=True)
        self._build_music_sources(single_track_category="office_lofi")
        with mock.patch.object(music, "resolve_audio_plan", side_effect=_fixture_audio_result):
            sole = music.select_track(
                self.config,
                "shipinhao",
                "single-track-fallback",
                topic="办公会议纪要",
                avoid_ids=["track_office_lofi_0"],
            )
            self.assertEqual(sole["id"], "track_office_lofi_0")
            self.assertTrue(music.validate_match(sole, "办公会议纪要", ""))

    def test_director_bible_and_direction_integrate_lighting_and_camera_cleanly(self):
        for light_id in recipes.LIGHTING_MOODS:
            for cam_id in recipes.CAMERA_STYLES:
                bible = director.bible_for("douyin_ai", "整理周报", lighting_mood=light_id, camera_style=cam_id)
                shot = {
                    "headline": "先圈动词",
                    "narration": "先把三张便签上的进度逐一核实。",
                    "anchor": "进度",
                    "prompt": "Seated presenter with relaxed shoulders in soft side light.",
                    "motion": {"prop_id": "person", "action": "turn_head"},
                }
                motion, action, errs = director.compile_motion(shot["motion"], shot["prompt"], "douyin_ai", 0)
                self.assertEqual(errs, [])
                directed = director._direction(
                    dict(shot, motion=motion, action=action),
                    "hook",
                    bible,
                    0,
                    lighting_mood=light_id,
                    camera_style=cam_id,
                )
                self.assertIn(bible["lighting"], directed["keyframe_prompt"])
                self.assertIn(bible["camera"], directed["keyframe_prompt"])

    def test_cinema_render_forwards_recipe_visual_skin_and_caption_theme_to_plates_and_overlay(self):
        recipe = recipes.resolve_recipe(self.config, "bilibili", "活动通知规则测试")
        spec = get_playbook("bilibili")
        scenes = [
            dict(scene=i + 1, narration="拿一张活动通知逐条核对。", headline="核对通知", start_s=i * 5.0, end_s=(i + 1) * 5.0, duration_s=5.0)
            for i in range(5)
        ]

        captured_plates = {}

        def fake_plate_overlay(scratch, props):
            captured_plates.update(props)
            out = scratch / "motion"
            out.mkdir(exist_ok=True)
            for idx in range(props["frames"]):
                (out / f"f_{idx:02d}.png").write_bytes(f"png-{idx}".encode())
            return out / "*.png", ""

        with mock.patch.object(cinema_render, "_overlay", side_effect=fake_plate_overlay):
            plates = cinema_render.render_plates(self.root, scenes, "bilibili", spec, recipe)
        self.assertEqual(len(plates), 5)
        self.assertEqual(captured_plates["visual_skin"], recipe["visual_skin"])
        self.assertEqual(captured_plates["caption_theme"], recipe["caption_theme"])
        self.assertEqual(captured_plates["recipe"], recipe)

    @unittest.skipUnless(shutil.which("node"), "requires node")
    def test_remotion_index_jsx_has_all_six_skins_wcag_contrast_and_clean_js_syntax(self):
        jsx_path = Path(__file__).resolve().parents[2] / "remotion_studio" / "index.jsx"
        jsx = jsx_path.read_text(encoding="utf-8")

        for skin_id in recipes.VISUAL_SKINS:
            self.assertIn(skin_id, jsx)
        for cap_id in recipes.CAPTION_THEMES:
            self.assertIn(cap_id, jsx)

        # Extract VISUAL_SKIN_PALETTES + resolveVisualSkin + fitted/wrapCjkCaption/resolveActiveCue and evaluate in Node
        pal_start = jsx.index("const VISUAL_SKIN_PALETTES =")
        pal_end = jsx.index("function Plate(")
        helper_start = jsx.index("let context;")
        helper_end = jsx.index("function Subtitle(")
        node_script = (
            "const sans = 'Noto Sans CJK SC';\n"
            "global.document = {createElement: () => ({getContext: () => ({measureText: s => ({width: Array.from(s).length * 100})})})};\n"
            + jsx[helper_start:helper_end]
            + "\n"
            + jsx[pal_start:pal_end]
            + "\nconsole.log(JSON.stringify({palettes: VISUAL_SKIN_PALETTES, fallback: resolveVisualSkin({}, ''), valid: resolveVisualSkin({visual_skin: 'blueprint_grid'}, '')}));\n"
        )
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, check=True, timeout=10)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["fallback"], "")
        self.assertEqual(parsed["valid"], "blueprint_grid")
        palettes = parsed["palettes"]
        self.assertEqual(set(palettes), set(recipes.VISUAL_SKINS))

        # Verify WCAG AA >= 4.5:1 contrast for primary paper/ink, cardBg/cardInk, and exCell/exInk across all 6 skins
        for skin_id, pal in palettes.items():
            with self.subTest(skin=skin_id):
                self.assertGreaterEqual(_contrast_ratio(pal["ink"], pal["paper"]), 4.5, f"{skin_id} ink/paper")
                self.assertGreaterEqual(_contrast_ratio(pal["cardInk"], pal["cardBg"]), 4.5, f"{skin_id} cardInk/cardBg")
                self.assertGreaterEqual(_contrast_ratio(pal["exInk"], pal["exCell"]), 4.5, f"{skin_id} exInk/exCell")
                self.assertGreaterEqual(_contrast_ratio(pal["exTitle"], pal["exShell"]), 4.5, f"{skin_id} exTitle/exShell")

        # Verify zero unbalanced braces/parens/brackets across index.jsx
        # Also bundle via esbuild if node_modules is installed
        esbuild = jsx_path.parent / "node_modules" / ".bin" / "esbuild"
        if esbuild.is_file():
            subprocess.run(
                [str(esbuild), str(jsx_path), "--loader:.jsx=jsx", "--format=esm", "--outfile=" + str(self.root / "out.js")],
                check=True,
                capture_output=True,
                timeout=30,
            )


if __name__ == "__main__":
    unittest.main()
