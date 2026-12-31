"""Prove template choice, overlay handoff and the chain from measured cues to the receipt."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from content_platform.studio import cinema_render, cinema_review, delivery, operations, retention, video
from content_platform.studio.config import PolicyViolationError, load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
from content_platform.studio.recipes import make_recipe, resolve_recipe


class TemplateTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.config = load_studio_config(workspace_dir=self.root, env={})
        self.config.ensure_workspace()

    def test_all_seven_layouts_reach_renderer_with_distinct_transitions(self):
        samples = video.VIDEO_PLATFORMS
        templates = set()
        for platform in samples:
            with self.subTest(platform=platform):
                recipe = resolve_recipe(self.config, platform, "三个办法")
                templates.add(recipe["template_id"])
                spec = get_playbook(platform)
                english = spec["language"] == "en"
                text = "Save time and make a packing list." if english else "行李忘了什么？出发前先核对一下。"
                shots = [dict(narration=text, scene=i+1, headline=text[:8]) for i in range(5)]
                speech = [dict(duration_s=spec["min_seconds"]/5) for _ in shots]
                cues = cinema_render.timeline(spec, shots, speech, platform, recipe=recipe)
                self.assertEqual([s["movement"] for s in shots], recipe["camera_moves"][:5])
                self.assertTrue(all(row["tokens"] for row in cues))

                def mix(*args):
                    (args[-1] / "mix.wav").write_bytes(b"test")
                    return {}

                with (patch.object(cinema_render, "_mix", side_effect=mix),
                      patch.object(cinema_render, "_overlay", return_value=(Path("frames"), "")) as overlay,
                      patch.object(cinema_render, "_seal_outro"),
                      patch.object(cinema_render, "_picture", return_value=True) as picture):
                    movie = cinema_render.render(self.root, spec, platform, shots, [], [], None, cues, recipe=recipe)
                self.assertEqual(movie["visual_recipe"], recipe)
                self.assertEqual(overlay.call_args.args[1]["recipe"], recipe)
                self.assertEqual(picture.call_args.args[2], recipe["transitions"][:4])
                self.assertEqual(movie["renderer"], "remotion+ffmpeg")
                ass = (self.root / "overlay.ass").read_text(encoding="utf-8")
                self.assertEqual(ass.count("Dialogue:"), 1)
                self.assertIn("GB 45438-2025", ass)
                self.assertIn(cues[0]["text"], (self.root / "captions.srt").read_text(encoding="utf-8"))
        self.assertEqual(templates, {"bili_explainer", "warm_journal", "ai_chat_demo", "yt_clean_tech",
                                    "street_bold_sticker", "light_magazine_split", "tiktok_kinetic_pop"})

    def test_selection_responds_to_current_performance(self):
        prior = resolve_recipe(self.config, "tiktok", "Packing")
        account = {"performance": {"posts": 4, "completion_rate": 20, "views": 200}}
        data = {"pre_analysis_report": {"accounts": {"tiktok": account}}}
        (self.root / "weekly_strategy.json").write_text(json.dumps(data), encoding="utf-8")
        actual = resolve_recipe(self.config, "tiktok", "Packing")
        self.assertEqual(prior["template_id"], actual["template_id"])
        self.assertNotEqual(prior["transitions"], actual["transitions"])
        self.assertNotEqual(prior["camera_moves"], actual["camera_moves"])
        self.assertEqual(actual, make_recipe("tiktok", "Packing", {"tiktok": account}))

    def test_word_boundaries_and_punctuation_survive(self):
        sentence = "Don't forget\nyour bag!"
        tokens = cinema_render._karaoke(sentence, .5, 3, {4:.6, 10:1.1, 14:1.7}, 0, .5, True)
        self.assertEqual("".join(t["leading"]+t["word"]+t["tail"] for t in tokens), sentence)
        self.assertEqual([t["start"] for t in tokens], [.5, 1.1, 1.6, 2.2])
        phrase = "只需要 3 步，\n你也可以。"
        pieces = cinema_render._karaoke(phrase, 2, 5, {}, 0, 2, False)
        self.assertEqual("".join(t["leading"]+t["word"]+t["tail"] for t in pieces), phrase)
        self.assertTrue(all(2 <= t["start"] < 5 for t in pieces))

    def test_only_platform_safe_presets_can_cross_the_renderer_boundary(self):
        recipe = resolve_recipe(None, "bilibili")
        spec = get_playbook("bilibili")
        for bad in (dict(template_id="global_shorts"), dict(transitions=["fade", "dissolve", "unsupported"]),
                    dict(camera_moves=["push_in"]*6), dict(transitions=["fade"]*4), dict(pacing="unknown"),
                    dict(highlight="untrusted"), dict(bgm_mood="pet_warm"), dict(reason=""), dict(accent="url()")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                cinema_render.validate_recipe({**recipe, **bad}, spec)

    def test_recipe_persisted_in_immutable_handoff(self):
        recipe = resolve_recipe(self.config, "bilibili")
        ledger = StudioLedger(self.config.db_path)
        self.addCleanup(ledger.close)
        source = self.root / "script.md"
        source.write_text("如何快速整理会议记录", encoding="utf-8")
        options = dict(job_id="sample", platform="bilibili", title="会议记录", topic="开会", sync=False,
                       files={"script.md": source}, gates=[{"passed": True}], status="manual_pack_ready")
        track = dict(category=recipe["bgm_mood"], style="light_electronic", id="test-track")
        options["checks"] = dict(bgm=track, renderer="remotion+ffmpeg", fallback_reason="",
                                 strategy_version=8, transitions=recipe["transitions"])
        for bad in (dict(renderer="ffmpeg_enhanced"), dict(fallback_reason="remotion_incomplete"),
                    dict(transitions=["fade"] * 4), dict(bgm={**track, "category": "pet_warm"})):
            with self.subTest(change=bad), patch.object(delivery, "sync_to_onedrive") as upload:
                invalid = {**options, "sync": True, "checks": {**options["checks"], **bad}}
                with self.assertRaises(PolicyViolationError):
                    delivery.archive(self.config, ledger, visual_recipe=recipe, **invalid)
                upload.assert_not_called()
        result = delivery.archive(self.config, ledger, visual_recipe=recipe, **options)
        archive = json.loads((Path(result["archive_dir"]) / "receipt.json").read_bytes())
        self.assertEqual(archive["visual_recipe"], recipe)
        self.assertEqual(archive["strategy_version"], 8)
        self.assertEqual(archive["bgm"], track)
        self.assertEqual(archive["qc"]["bgm"], track)
        with self.assertRaisesRegex(PolicyViolationError, "archive identity"):
            delivery.archive(self.config, ledger, visual_recipe={**recipe, "reason": "changed"}, **options)

    def test_fallback_is_preview_only_at_export_and_final_review(self):
        for renderer, reason in (("ffmpeg_enhanced", "remotion_unavailable"),
                                 ("remotion+ffmpeg", "overlay_composition_failed"),
                                 ("ffmpeg_enhanced", "")):
            with self.subTest(renderer=renderer, reason=reason):
                movie = dict(renderer=renderer, fallback_reason=reason)
                pack = dict(video=movie, platform="bilibili", ok=True, gate_passed=True)
                verdict = cinema_review.final_video_check(self.config, pack)
                self.assertFalse(verdict["passed"])
                self.assertIn("remotion_preview_only", verdict["failures"])
                with patch.object(video, "export_jianying_draft") as export:
                    result = video._finish_pack(pack, 0)
                    export.assert_not_called()
                self.assertFalse(result["ok"])
                self.assertFalse(result["gate_passed"])
                self.assertEqual(result["files"], [])
                self.assertEqual(result["error"], "remotion_preview_only")

    def test_batch_keeps_one_strategy_when_current_file_changes_between_videos(self):
        # The analysis signal is authoritative. Never consume a supplied layout or filter as code.
        accounts = {"kuaishou": {"performance": {"completion_rate": 20},
                                 "visual_recipe": {"template_id": "unknown"}}}
        platforms = ("douyin_ai", "kuaishou")
        slots = [dict(platform=p, topic=ACCOUNT_SEEDS[p][0], time="10:00") for p in platforms]
        initial = dict(version=6, pre_analysis_report={"accounts": accounts},
                       calendar={d: slots for d in operations.DAYS})
        path = self.root / "weekly_strategy.json"
        path.write_text(json.dumps(initial), encoding="utf-8")

        def preview(config, ledger, **kwargs):
            result = video.build_video_pack(config, offline_only=True, **kwargs)
            self.assertEqual(result["strategy_version"], 6)
            self.assertEqual(result["error"], "preview_only")
            path.write_text(json.dumps({"version": 7, "pre_analysis_report": {"accounts": {}}}), encoding="utf-8")
            return {**result, "job_id": "preview", "archive_status": "blocked"}

        with (patch.object(operations, "current_strategy", return_value=initial),
              patch.object(operations, "video_delivery", side_effect=preview),
              patch.object(operations, "_annotate", return_value=[])):
            job = operations.run_workflow(self.config, None)
        recipes = [item["visual_recipe"] for item in job["items"]]
        self.assertEqual([r["template_id"] for r in recipes], ["ai_chat_demo", "street_bold_sticker"])
        story = retention.choose(self.config, "kuaishou", slots[1]["topic"], "cpu")
        self.assertEqual(recipes[1], make_recipe("kuaishou", slots[1]["topic"], accounts,
                                                 archetype=story["archetype"]))
        self.assertNotEqual(resolve_recipe(self.config, "kuaishou")["camera_moves"], recipes[1]["camera_moves"])
