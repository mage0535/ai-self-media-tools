"""Unit tests for dynamic Remotion stages, 7D combinatorial routing, mixed-media, persistence, and glyph guards."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from content_platform.studio import accounts, cinema_render, recipes

ROOT = Path(__file__).resolve().parents[2]
JSX = ROOT / "remotion_studio/index.jsx"
NEW_STAGES = ("telemetry_ab", "spotlight_hud", "workbench_flow", "swiss_grid")


class DynamicStagePoolTests(unittest.TestCase):
    def test_new_stages_are_decoupled_across_all_video_accounts(self):
        for stage in NEW_STAGES:
            self.assertIn(stage, accounts.ALL_LAYOUTS)
            self.assertIn(stage, recipes.SPATIAL_LAYOUTS)
        for name, acct in accounts.VIDEO.items():
            with self.subTest(account=name):
                for stage in NEW_STAGES:
                    self.assertIn(stage, acct.layouts)

    def test_jsx_registers_all_spatial_layouts_and_components(self):
        src = JSX.read_text(encoding="utf-8")
        drawn = json.loads(re.search(r"const SPATIAL_LAYOUTS=(\[.*?\]);", src)[1])
        self.assertEqual(set(drawn), set(recipes.SPATIAL_LAYOUTS))
        for comp in ("TelemetryAB", "SpotlightHUD", "WorkbenchFlow", "SwissGrid"):
            with self.subTest(component=comp):
                body = src.split(f"function {comp}(", 1)[1].split("\nfunction ", 1)[0]
                self.assertIn("<EvidenceTitle", body)
                self.assertIn("number(", body)

    def test_four_axis_copy_intent_selects_distinct_stages_and_motions(self):
        r_bench = recipes.make_recipe("douyin_ai", "实测参数倍率与延迟基准对比", {})
        r_tool = recipes.make_recipe("douyin_ai", "开源工具界面录屏演示与安装按钮", {})
        r_order = recipes.make_recipe("douyin_ai", "奶茶订单单价算式推导工作流节点", {})
        r_tips = recipes.make_recipe("douyin_ai", "5个实用技巧清单总结盘点", {})
        self.assertEqual(r_bench["spatial_layout"], "telemetry_ab")
        self.assertEqual(r_tool["spatial_layout"], "spotlight_hud")
        self.assertEqual(r_order["spatial_layout"], "workbench_flow")
        self.assertEqual(r_tips["spatial_layout"], "swiss_grid")
        for r in (r_bench, r_tool, r_order, r_tips):
            self.assertIn(r["motion_style"], recipes.MOTION_STYLES)
            self.assertIn(r["primary_medium"], recipes.VISUAL_MEDIUMS)
            spec = dict(platform="douyin_ai", bgm=accounts.VIDEO["douyin_ai"].bgm)
            cinema_render.validate_recipe(r, spec)

    def test_seven_dimension_diversity_guard_avoids_consecutive_similarity_even_on_same_topic(self):
        history = []
        combos = []
        for _ in range(5):
            r = recipes.make_recipe("douyin_ai", "开源工具界面实测参数对比", {}, recent_history=history)
            combos.append((r["visual_skin"], r["spatial_layout"], r["motion_style"], r["primary_medium"], r["narrative_arc"]))
            if history:
                prev = history[-1]
                diff_count = sum([
                    r["visual_skin"] != prev["visual_skin"],
                    r["spatial_layout"] != prev["spatial_layout"],
                    r["motion_style"] != prev["motion_style"],
                    r["primary_medium"] != prev["primary_medium"],
                    r["narrative_arc"] != prev["narrative_arc"],
                ])
                self.assertGreaterEqual(diff_count, 3)
            history.append({
                "visual_skin": r["visual_skin"],
                "spatial_layout": r["spatial_layout"],
                "motion_style": r["motion_style"],
                "primary_medium": r["primary_medium"],
                "narrative_arc": r["narrative_arc"],
            })
        self.assertEqual(len({c[0] for c in combos}), 5)
        self.assertEqual(len({c[1] for c in combos}), 5)

    def test_per_scene_visual_medium_router_mixes_media_within_one_film(self):
        scenes = [
            {"headline": "打开软件界面", "narration": "先看真实网页录屏里的安装按钮"},
            {"headline": "模特穿搭站姿", "narration": "换装姿态对照看正侧视角构图"},
            {"headline": "算式单价推导", "narration": "两张订单相减验证参数条件"},
        ]
        mediums = recipes.choose_scene_mediums(scenes, topic="工具实操", platform="douyin_ai")
        self.assertEqual(mediums, ["screen_capture", "pose_reference", "remotion_diagram"])

    def test_history_loader_persists_motion_style_and_primary_medium(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "deliveries" / "douyin_ai" / "2027-01-01_sample"
            folder.mkdir(parents=True)
            receipt = {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "visual_recipe": {
                    "visual_skin": "dark_terminal",
                    "spatial_layout": "telemetry_ab",
                    "motion_style": "eased_punch",
                    "primary_medium": "screen_capture",
                    "narrative_arc": "contrast_fix",
                },
            }
            (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            cfg = SimpleNamespace(workspace_dir=root.resolve(), kmm_notes_dir=root.resolve() / "_kmm")
            rows = recipes.load_recent_platform_history(cfg, "douyin_ai", days=7)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["motion_style"], "eased_punch")
            self.assertEqual(rows[0]["primary_medium"], "screen_capture")

    def test_glyph_sanitizer_and_explore_exploit_weights(self):
        self.assertEqual(cinema_render.sanitize_glyphs("2×4−1→7 ✓"), "2×4-1->7 √")
        weights = recipes.score_combo_weights([{"combo_key": "a", "score": 90}, {"combo_key": "b", "score": 40}])
        self.assertGreater(weights["a"], weights["b"])

    def test_validate_recipe_rejects_unknown_motion_or_medium(self):
        r = recipes.make_recipe("douyin_ai", "测试选题", {})
        bad_m = dict(r, motion_style="invalid_motion")
        bad_med = dict(r, primary_medium="invalid_medium")
        spec = dict(platform="douyin_ai", bgm=accounts.VIDEO["douyin_ai"].bgm)
        with self.assertRaises(ValueError):
            cinema_render.validate_recipe(bad_m, spec)
        with self.assertRaises(ValueError):
            cinema_render.validate_recipe(bad_med, spec)

    def test_new_stages_lock_reading_containers_with_zero_floating_drift(self):
        """Regression for 20260917-industrial-video-retrospective: reading containers must never float/bob."""
        src = JSX.read_text(encoding="utf-8")
        self.assertIn("const LIGHTING_ATMOSPHERE=", src)
        self.assertIn("data-lighting-mood=", src)
        for comp in ("TelemetryAB", "SpotlightHUD", "WorkbenchFlow", "SwissGrid"):
            with self.subTest(component=comp):
                body = src.split(f"function {comp}(", 1)[1].split("\nfunction ", 1)[0]
                self.assertIn("resolveAtmosphere(lightingMood)", body)
                self.assertNotIn("Math.sin(", body)
                self.assertNotIn("mo.breath", body)
                self.assertNotIn("translateY(", body)
                self.assertNotIn("scale(", body)

    def test_lighting_and_camera_respond_to_topic_copy_and_lru_without_1to1_lock(self):
        """Lighting and camera must adapt to platform+topic+copy+LRU instead of locking 1-to-1 to skin/arc."""
        r_tech = recipes.make_recipe("douyin_ai", "终端代码延迟帧率基准实测", {}, script_copy="实测对比参数细节")
        r_warm = recipes.make_recipe("douyin_ai", "居家宠物日常陪伴温暖故事", {}, script_copy="日常观察居家感受")
        r_outfit = recipes.make_recipe("douyin_ai", "门店探店穿搭换装好物避坑", {}, script_copy="现场探店场景全局")
        self.assertNotEqual(r_tech["lighting_mood"], r_warm["lighting_mood"])
        self.assertNotEqual(r_tech["camera_style"], r_warm["camera_style"])
        self.assertIn(r_outfit["lighting_mood"], recipes.LIGHTING_MOODS)
        self.assertIn(r_outfit["camera_style"], recipes.CAMERA_STYLES)
        # Same topic twice in a row rotates lighting & camera via LRU
        hist = [{
            "visual_skin": r_tech["visual_skin"],
            "spatial_layout": r_tech["spatial_layout"],
            "narrative_arc": r_tech["narrative_arc"],
            "motion_style": r_tech["motion_style"],
            "primary_medium": r_tech["primary_medium"],
            "lighting_mood": r_tech["lighting_mood"],
            "camera_style": r_tech["camera_style"],
        }]
        r_next = recipes.make_recipe("douyin_ai", "终端代码延迟帧率基准实测", {}, script_copy="实测对比参数细节", recent_history=hist)
        self.assertNotEqual(r_next["lighting_mood"], r_tech["lighting_mood"])
        self.assertNotEqual(r_next["camera_style"], r_tech["camera_style"])

    def test_backdrop_mode_routes_dynamically_and_supports_scrim_in_jsx(self):
        src = JSX.read_text(encoding="utf-8")
        self.assertIn("data-backdrop-mode=", src)
        self.assertIn("isScrimBackdrop(backdropMode)", src)
        r_data = recipes.make_recipe("douyin_ai", "公式参数表格口径实测", {})
        r_office = recipes.make_recipe("douyin_ai", "职场办公工位效率复盘避坑", {})
        self.assertIn(r_data["backdrop_mode"], recipes.BACKDROP_MODES)
        self.assertIn(r_office["backdrop_mode"], recipes.BACKDROP_MODES)
        self.assertNotEqual(r_data["backdrop_mode"], r_office["backdrop_mode"])
        spec = dict(platform="douyin_ai", bgm=accounts.VIDEO["douyin_ai"].bgm)
        cinema_render.validate_recipe(r_office, spec)
        with self.assertRaises(ValueError):
            cinema_render.validate_recipe(dict(r_office, backdrop_mode="invalid_bg"), spec)

    def test_cover_archetype_and_illustration_style_rotate_without_locking(self):
        hist = []
        covers, illuses = [], []
        for _ in range(4):
            r = recipes.make_recipe("douyin_ai", "职场办公实测参数对比清单", {}, recent_history=hist)
            self.assertIn(r["cover_archetype"], recipes.COVER_ARCHETYPES)
            self.assertIn(r["illustration_style"], recipes.ILLUSTRATION_STYLES)
            covers.append(r["cover_archetype"])
            illuses.append(r["illustration_style"])
            hist.append({
                "visual_skin": r["visual_skin"],
                "spatial_layout": r["spatial_layout"],
                "narrative_arc": r["narrative_arc"],
                "motion_style": r["motion_style"],
                "primary_medium": r["primary_medium"],
                "backdrop_mode": r["backdrop_mode"],
                "cover_archetype": r["cover_archetype"],
                "illustration_style": r["illustration_style"],
                "lighting_mood": r["lighting_mood"],
                "camera_style": r["camera_style"],
            })
        self.assertEqual(len(set(covers)), 4)
        self.assertEqual(len(set(illuses)), 4)

    def test_poster_cinematic_cover_art_direction_and_html_adapt_to_recipe(self):
        from content_platform.studio import poster
        with tempfile.TemporaryDirectory() as tmp:
            bg = Path(tmp) / "hero.png"
            bg.write_bytes(b"\x89PNG\r\n\x1a\n")
            seen_html = set()
            for archetype in recipes.COVER_ARCHETYPES:
                r = {"cover_archetype": archetype, "lighting_mood": "cyan_rim_studio", "camera_style": "crisp_50mm_focus"}
                art_dir = poster.cover_art_direction(r)
                self.assertIn("photography", art_dir)
                doc = poster._html("douyin_ai", bg, "四点一秒对比", "同口径实测拆解", 0,
                                   cover_archetype=archetype, lighting_mood="cyan_rim_studio")
                self.assertIn("background:", doc)
                self.assertIn("rgba(6,10,18,0.84)", doc)
                self.assertNotIn("FEATURE EDITION", doc)
                seen_html.add(doc)
            self.assertEqual(len(seen_html), len(recipes.COVER_ARCHETYPES))

    def test_claude_redteam_s2_s3_s4_s6_regressions_in_jsx(self):
        src = JSX.read_text(encoding="utf-8")
        self.assertIn('generated_video:["AI 生成画面","AI generated video"]', src)
        self.assertIn("lightAccent:", src)
        for comp in ("TelemetryAB", "SpotlightHUD", "WorkbenchFlow", "SwissGrid"):
            body = src.split(f"function {comp}(", 1)[1].split("\nfunction ", 1)[0]
            self.assertNotIn("CHANNEL A · BASE", body)
            self.assertNotIn("SWISS GUIDE", body)
            self.assertNotIn("d.items.slice(0,2)", body)
            self.assertNotIn(".slice(0,wide?6:4)", body)
            self.assertNotIn("meterW=", body)


def test_s5_sanitize_glyphs_in_write_subtitles(tmp_path):
    from content_platform.studio.cinema_render import write_subtitles

    data = {
        "width": 1080,
        "height": 1920,
        "english": False,
        "accent": "#22D3EE",
        "brand": "测试台",
        "scenes": [{"scene": 1, "start_s": 0.0, "end_s": 4.0, "headline": "A→B ✓", "detail": "差值 −5"}],
        "cues": [{"start": 0.0, "end": 4.0, "text": "旧版→新版 ✔"}],
    }
    write_subtitles(tmp_path, data, enhanced=False)
    srt = (tmp_path / "captions.srt").read_text(encoding="utf-8")
    ass = (tmp_path / "overlay.ass").read_text(encoding="utf-8")
    assert "->" in srt and "√" in srt and "→" not in srt and "✔" not in srt
    assert "->" in ass and "-5" in ass and "✓" not in ass and "−" not in ass


def test_open_creative_assets_loaded_and_clean():
    import json
    from pathlib import Path

    p = Path(__file__).resolve().parents[2] / "content_platform/studio/data/open_creative_assets.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert len(data["douyin_ai_scripts"]) == 3
    assert len(data["opening_hooks"]) == 8
    for sc in data["douyin_ai_scripts"]:
        assert len(sc["draft"]["scenes"]) == 5
        for scene in sc["draft"]["scenes"]:
            assert "visual_options" not in scene


def test_round3_studio_weak_signal_backdrop_and_generated_video():
    from content_platform.studio import recipes, scene_media

    assert scene_media.WAN in scene_media.SUPPLIED
    assert "generated_video" in scene_media.ASSETS[scene_media.WAN]
    assert ".mp4" in scene_media._SUFFIX[scene_media.WAN]

    # Neutral topics must stay on solid_atmosphere (never drift to gpu_wan22_hero)
    recent = []
    for idx in range(12):
        r = recipes.resolve_recipe(None, "kuaishou", f"普通生活话题{idx}", recent_history=recent)
        assert r["backdrop_mode"] == "solid_atmosphere", f"Neutral topic drifted: {r['backdrop_mode']}"
        recent.append(r)
