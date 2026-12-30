"""Bounded speech preparation before GPU admission, using local fixtures only."""
import json
from contextlib import closing, contextmanager
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from content_platform.studio import exposition, cinema_script, director, operations, production, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.ledger import StudioLedger
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


def response(story):
    return LLMResponse(json.dumps(story), "fixture", "test", 1, 2, 3)


def review():
    return response({"checks": [dict(index=i, verdict="ok") for i in range(5)]})


def example(platform):
    draft = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], get_playbook(platform), False, {})
    for row in draft["scenes"]:
        row["component"] = dict(kind="steps", items=[row["headline"], row["anchor"]],
                                basis="demo", check="Repeat the steps and compare the resulting list.")
    return draft


@contextmanager
def reviewed_examples(platform):
    """Reach real downstream gates without treating a legacy preview as production."""
    from tests.studio.test_semantic531 import draft
    script = draft(platform) if platform == "douyin_pet" else example(platform)
    headers = ["Source", "Item", "Value"] if platform == "youtube_shorts" else ["来源", "核验项", "值"]
    panels = [exposition._worksheet(dict(kind="grid", columns=headers, focus=0, rows=[
        dict(field="Box", values=["Code", str(i+1)]), dict(field="Bag", values=["Code", "A"])]))
        for i in range(5)]
    with (patch.object(cinema_script, "StudioLLMClient") as model,
          patch("content_platform.studio.exposition.examples", return_value=panels),
          patch("content_platform.studio.visual_sync.ground_action")):
        model.return_value.complete.side_effect = [response(script), review()]
        yield model


def speech(seconds):
    return (dict(engine="edge-tts-concurrent", segments=["sample"] * 5),
            [{"duration_s": seconds / 5} for _ in range(5)])


class NarrationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = load_studio_config(workspace_dir=temp.name, env={
            "STUDIO_REQUIRE_WAN_MOTION": "true", "STUDIO_GPU_MODE": "auto"})

    def test_bind_exact_voice_before_review(self):
        row = {"headline": "Break", "prompt": "A cup",
               "narration": [" Need a break? ", "Drink coffee", " now. "]}
        _, voice, _, cue, _ = cinema_script._shot(row, True)
        self.assertEqual(voice, "Need a break? Drink coffee now.")
        self.assertIn(cue, voice)

    def test_shipinhao_corrected_physical_cue_is_spoken_verbatim(self):
        original = example("shipinhao")
        line = original["scenes"][1]
        line["anchor"] = "another time"
        bad = response(original)
        line["anchor"] = "三点半"
        expected = [s["narration"] for s in original["scenes"]]
        for scene in original["scenes"]:
            scene["narration"] = list(scene["narration"].partition(scene.pop("anchor")))
        args = self.cfg, "shipinhao", "怎样找出最后一次改期？", get_playbook("shipinhao"), True
        with patch.object(cinema_script, "StudioLLMClient") as client:
            complete = client.return_value.complete
            complete.side_effect = [bad, response(original), review()]
            plan = cinema_script.plan(*args, {})
            self.assertEqual(complete.call_count, 3)
            self.assertIn("missing_narration_anchor", complete.call_args_list[1].kwargs["system_prompt"])
            self.assertEqual([s["narration"] for s in plan["scenes"]], expected)
            self.assertEqual(plan["scenes"][1]["anchor"], "三点半")
            director.validate(plan, "shipinhao")
            for invalid, reason in ((["早上", "三", "点半"], "missing_narration_anchor"),
                                    (["早上", "", "三点半"], "invalid_storyboard_text")):
                line["narration"] = invalid
                complete.side_effect = [bad, response(original), review()]
                with self.assertRaisesRegex(ValueError, reason):
                    cinema_script.plan(*args, {})

    def test_short_scripts_rewritten_once_with_counts_and_full_review(self):
        lines = {
            "kuaishou": ["晚饭怎么搭？先拍食材。", "看黄瓜。", "告诉 AI 只有一口炒锅。",
                         "试试番茄炒蛋。", "你家冰箱还有啥？"],
            "youtube_shorts": ["Forgotten the cable?", "Lift the towel.", "Ask AI about each device.",
                               "Open it and check.", "Match each cable. What did you forget?"],
        }
        for platform, short in lines.items():
            with self.subTest(platform=platform), patch.object(cinema_script, "StudioLLMClient") as client:
                complete = client.return_value.complete
                valid = example(platform)
                fixed = response(valid)
                for scene, text in zip(valid["scenes"], short):
                    scene["narration"] = text
                complete.side_effect = [response(valid), fixed, review()]
                costs = {}
                plan = cinema_script.plan(self.cfg, platform, "A different example", get_playbook(platform), True, costs)
                self.assertEqual(complete.call_count, 3)
                self.assertIn("Last draft had", complete.call_args_list[1].kwargs["system_prompt"])
                self.assertNotIn(short[-1], complete.call_args_list[1].kwargs["system_prompt"])
                self.assertEqual(costs["latency_ms"], 9)
                director.validate(plan, platform)
                self.assertNotEqual([s["narration"] for s in plan["scenes"]], short)

    def test_retake_uses_new_audio_timings_and_only_then_reaches_gpu_boundary(self):
        for platform, first, second, pace in (("kuaishou", 21, 24, "-12%"),
                                                ("youtube_shorts", 65, 58, "+12%")):
            with self.subTest(platform=platform), reviewed_examples(platform), patch.object(video, "synthesize_tts_segments",
                    side_effect=[speech(first), speech(second)]) as synth, patch.object(
                        video, "_music", return_value=(None, {"category": get_playbook(platform)["bgm"],
                                                             "bgm_match_reason": "fixture"})):
                work = video.build_video_pack(self.cfg, platform=platform, topic=ACCOUNT_SEEDS[platform][0], _defer=True)
                self.addCleanup(work.close)
                self.assertTrue(work.ready)
                self.assertEqual([call.kwargs["rate"] for call in synth.call_args_list], ["+0%", pace])
                self.assertEqual(synth.call_args_list[0].args[0], synth.call_args_list[1].args[0])
                self.assertNotEqual(synth.call_args_list[0].args[1], synth.call_args_list[1].args[1])

    def test_failed_retake_blocks_before_gpu_and_reports_measured_audio_only(self):
        with closing(StudioLedger(self.cfg.db_path)) as ledger, patch.object(operations, "current_strategy") as strategy, \
                patch.object(operations, "_preflight", return_value=""), \
                patch.object(cinema_script, "StudioLLMClient") as model, \
                patch("content_platform.studio.exposition.examples", return_value=[
                    exposition._worksheet(dict(kind="grid", columns=["来源", "核验项", "值"], rows=[
                        dict(field="番茄", values=["库存", f"{i+1}个"]), dict(field="黄瓜", values=["剩余", "半根"])], focus=0)) for i in range(5)]), \
                patch.object(video, "synthesize_tts_segments", side_effect=[speech(14), speech(16)]) as synth, \
                patch.object(production, "batch_session") as wake:
            model.return_value.complete.side_effect = [response(example("kuaishou")), review()]
            slot = dict(platform="kuaishou", topic=ACCOUNT_SEEDS["kuaishou"][0], time="",
                        pillar="fixture", content_style="test", title_pattern="test")
            strategy.return_value = dict(calendar={day: [slot] for day in operations.DAYS}, version=1)
            item, = operations.run_workflow(self.cfg, ledger)["items"]
            self.assertFalse(item["ok"])
            self.assertEqual(item["error"], "narration:speech_duration_out_of_range")
            self.assertEqual((item["narration_seconds"], item["narration_rate"]), (16, "-12%"))
            self.assertEqual(synth.call_count, 2)
            self.assertEqual(model.return_value.complete.call_count, 2)
            wake.assert_not_called()
