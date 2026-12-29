"""Offline fault injection. No GPU controller, remote rendering, or publishing."""
import json
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform.studio import cinema_script, comfy_client, director, gpu_worker, poster, shoot, video
from content_platform.studio.config import load_studio_config
from content_platform.studio.llm import LLMResponse
from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook


class ScopedReadTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={
            "STUDIO_GPU_MODE": "auto", "STUDIO_COMFY_URL": "http://localhost:12345"})
        self.client = comfy_client.ComfyClient(self.cfg, deadline=time.monotonic() + 300)
        self.client._checked = True
        self.enterContext(patch.object(comfy_client, "_png", return_value=b"image"))
        self.sleep = self.enterContext(patch("time.sleep"))
        self.requests = []
        self.failures = {}
        self.enterContext(patch.object(self.client, "_request", side_effect=self.transport))

    def transport(self, route, payload=None, **kwargs):
        self.requests.append((route, kwargs))
        kind = route.split("?")[0].split("/")[1]
        if route == "/prompt":
            self.job = payload["prompt_id"]
            self.prefix = payload["prompt"]["10"]["inputs"]["filename_prefix"]
            return {"prompt_id": self.job}
        if self.failures.get(kind):
            raise self.failures[kind].pop(0)
        if route == "/history":
            self.assertEqual(payload, {"delete": [self.job]})
            return
        if route.startswith("/api/jobs/"):
            if route.endswith("/cancel"):
                self.assertEqual(route, f"/api/jobs/{self.job}/cancel")
                return {"cancelled": True}
            self.assertEqual(route, f"/api/jobs/{self.job}")
            return dict(id=self.job, status="cancelled")
        self.assertIsNone(payload)
        name = self.prefix + "_00001_.png"
        if kind == "history":
            self.assertEqual(route, "/history/" + self.job)
            record = dict(filename=name, subfolder="", type="output")
            return {self.job: {"status": dict(status_str="success", completed=True),
                               "outputs": {"10": {"images": [record]}}}}
        self.assertEqual(route, "/view?type=output&filename=" + name)
        return b"image"

    def test_jitter_rereads_same_id_and_file_then_neighbors_proceed(self):
        self.failures = dict(history=[TimeoutError(), RuntimeError("comfy_transport_RemoteDisconnected")],
                             view=[RuntimeError("comfy_transport_http_503")])
        for i in range(6):
            path = self.root / f"{i}.png"
            self.client.keyframe("sample", path)
            self.assertTrue(path.is_file())
        paths = [url for url, _ in self.requests]
        self.assertEqual(paths.count("/prompt"), 6)
        self.assertEqual(len(set(paths[1:4])), 1)
        self.assertEqual(paths[4], paths[5])
        self.assertFalse(any("/cancel" in url for url in paths))
        self.assertIsNone(self.client.unconfirmed_job)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [.25, .5, .25])

    def test_exhaustion_closes_only_confirmed_prompt_and_cancel_ack_not_required(self):
        self.failures = dict(history=[ConnectionResetError()] * 3, api=[TimeoutError()])
        with self.assertRaisesRegex(RuntimeError, "comfy_history_transport"):
            self.client.keyframe("sample", self.root / "still.png")
        counts = Counter(url for url, _ in self.requests)
        self.assertEqual(counts["/prompt"], 1)
        self.assertEqual(counts["/history/" + self.job], 3)
        self.assertEqual(counts[f"/api/jobs/{self.job}/cancel"], 1)
        self.assertEqual(counts[f"/api/jobs/{self.job}"], 1)
        self.assertTrue(all(options["cleanup_until"] - time.monotonic() <= .6
                            for url, options in self.requests if url.startswith("/api/jobs/")))
        self.assertIsNone(self.client.unconfirmed_job)

    def test_uncertain_prompt_remains_sealed(self):
        self.failures = dict(history=[TimeoutError()] * 3, api=[TimeoutError()] * 8)
        with self.assertRaisesRegex(RuntimeError, "comfy_history_timeout"):
            self.client.keyframe("sample", self.root / "still.png")
        self.assertEqual(self.client.unconfirmed_job, self.job)
        with self.assertRaisesRegex(RuntimeError, "comfy_cancel_unconfirmed"):
            self.client.keyframe("second", self.root / "still.png")
        self.assertEqual(sum(url == "/prompt" for url, _ in self.requests), 1)

    def test_empty_history_does_not_reset_network_budget(self):
        def transport(url, *args, **kw):
            if url.startswith("/history/") and len(self.requests) in (2, 4):
                self.requests.append((url, kw))
                return {}
            return self.transport(url, *args, **kw)

        self.client._request.side_effect = transport
        self.failures = dict(history=[TimeoutError()] * 3)
        with self.assertRaisesRegex(RuntimeError, "comfy_history_timeout"):
            self.client.keyframe("sample", self.root / "shot.png")
        counts = Counter(u for u, _ in self.requests)
        self.assertEqual(counts["/prompt"], 1)
        self.assertEqual(counts["/history/" + self.job], 5)
        self.assertEqual(counts[f"/api/jobs/{self.job}/cancel"], 1)

    def test_slow_history_reserves_following_shots_and_allows_cleanup(self):
        timing = gpu_worker.ShotTiming(20)
        self.addCleanup(gpu_worker.SHOT.reset, gpu_worker.SHOT.set(timing))

        def transport(url, *args, **kw):
            if url.startswith("/history/"):
                self.client.deadline = time.monotonic() + 19
                return {}
            return self.transport(url, *args, **kw)

        self.client._request.side_effect = transport
        with self.assertRaisesRegex(RuntimeError, "gpu_budget_exhausted"):
            self.client.keyframe("sample", self.root / "shot.png")
        self.assertIsNone(self.client.unconfirmed_job)
        self.assertIn(f"/api/jobs/{self.job}/cancel", [u for u, _ in self.requests])

    def test_reserved_time_or_permanent_failure_never_retried(self):
        self.addCleanup(gpu_worker.SHOT.reset, gpu_worker.SHOT.set(gpu_worker.ShotTiming(298)))
        for exc, code in ((TimeoutError(), "comfy_history_timeout"),
                          (RuntimeError("comfy_request_rejected"), "comfy_request_rejected")):
            self.failures = dict(history=[exc])
            with self.assertRaisesRegex(RuntimeError, code):
                self.client.keyframe("sample", self.root / "still.png")
            self.assertEqual(sum(u == "/history/" + self.job for u, _ in self.requests), 1)
        self.sleep.assert_not_called()

    def test_lease_lost_after_transient_error_never_reissues_request(self):
        self.failures = dict(history=[TimeoutError()])
        self.sleep.side_effect = lambda delay: setattr(self.client, "_cancelled", lambda: True)
        with self.assertRaisesRegex(RuntimeError, "comfy_lease_interrupted"):
            self.client.keyframe("sample", self.root / "still.png")
        self.assertEqual(sum(url == "/history/" + self.job for url, _ in self.requests), 1)
        self.assertIsNone(self.client.unconfirmed_job)


class FrameContextTests(TestCase):
    def test_physical_prop_first_grounded_review_and_local_evidence(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        cfg = load_studio_config(workspace_dir=root, env={})
        def render(prompt, path, **kw):
            frame = Image.new("RGB", (720, 720), "navy")
            frame.paste("white", (120, 200, 600, 600))
            frame.save(path)
        gpu = SimpleNamespace(keyframe=Mock(side_effect=render))
        for obj, platform, cue, place in [
                ("notice", "bilibili", "header color band", "the blue workshop table"),
                ("phone", "shipinhao", "rounded corners", "the desk surface"),
                ("checklist", "douyin_ai", "empty square boxes", "the desk surface")]:
            with self.subTest(obj=obj):
                folder = root / platform
                folder.mkdir()
                scene = dict(i2v=True, keyframe_prompt=f"Initial placement, the {obj} at {place}.",
                             action=f"The presenter lifts the {obj} from {place} to shoulder height.",
                             motion=dict(prop_id=obj, start_state=place), narration="A specific spoken example")
                report = dict(image_observed=True, observed_subject=obj, score=.84, topic_relation="example",
                              reason="private model text")
                with (patch.object(poster, "_visual", return_value=report) as inspect,
                      patch.object(director, "check_start_pose") as pose,
                      self.assertRaisesRegex(shoot.FrameRejected, "keyframe_relevance_low") as blocked):
                    video._action_frame(cfg, folder, platform, "Editorial topic", [scene], gpu, 0, 0, {}, 12)
                pose.assert_not_called()
                self.assertFalse(blocked.exception.checks["relevance_verified"])
                args = inspect.call_args.args
                brief = json.loads(args[-1])
                self.assertEqual(brief["composition"], gpu.keyframe.call_args.args[0])
                self.assertIn(cue, brief["composition"])
                self.assertEqual(brief["prop_id"], obj)
                self.assertEqual(brief["start_state"], place)
                self.assertEqual(brief["next_action"], scene["action"])
                self.assertIn("still pending", args[-2])
                self.assertIn("blank sheet", args[-2])
                raw = (folder / "keyframes/scene_01_take_00.review.json").read_text()
                self.assertNotIn("private model text", raw)
                self.assertNotIn("Editorial topic", raw)
                proof = json.loads(raw)
                self.assertEqual(proof["relevance"], .84)
                self.assertEqual(proof["image_sha256"], video.digest(gpu.keyframe.call_args.args[1]))

    def test_bar_cards_preserve_approved_shot_without_blank_surface_or_false_labels(self):
        cases = [
            ("chart", "the desk surface", "柱子顺序乱了", "irregular order"),
            ("comparison_sheet", "the left edge of the desk", "对比两组柱子", "two groups"),
            ("bar_chart_card", "the left side of the desk", "Check the order", "horizontal baseline"),
            ("sorted_bar_chart_card", "waist height", "核对数量", "descending"),
        ]
        for prop, place, text, cue in cases:
            with self.subTest(prop=prop):
                action = "lift" if "waist" in place else "slide"
                scene = dict(keyframe_prompt="Close-up. Soft light. Blank surfaces, no typography.",
                             narration=text, motion=dict(prop_id=prop, start_state=place, action=action),
                             action="An approved motion.")
                before = json.dumps(scene)
                brief = director.frame_brief(scene)
                composition = brief["composition"]
                for expected in (place, cue, "No lettering", "Soft light", "visible"):
                    self.assertIn(expected, composition)
                for excluded in ("Blank surfaces", "No marks", scene["action"]):
                    self.assertNotIn(excluded, composition)
                self.assertEqual(brief["next_action"], scene["action"])
                self.assertEqual(json.dumps(scene), before)
        for other in ("line_chart", "pie_chart", "graph_paper", "chocolate_bar", "phone"):
            self.assertFalse(director.uses_bar_card(dict(motion=dict(prop_id=other), narration="Other example")))
        self.assertNotIn("plain unmarked", director.instructions("douyin_ai", bar_cards=True))
        self.assertIn("plain unmarked", director.instructions("douyin_pet"))

    def test_full_example_echo_is_rejected_but_shared_prop_is_fine(self):
        for _, sample in cinema_script._ZH_CADENCE.values():
            self.assertTrue(cinema_script._copied_example(" ".join(sample) + "再检查一次。"))
        self.assertTrue(cinema_script._copied_example("lost A cable? Lift the pouch and match each cord to a device!"))
        self.assertFalse(cinema_script._copied_example("拿起收纳袋，把左边口袋的卡片取出来。"))
        self.assertFalse(cinema_script._copied_example("柱子乱了？先看柱子高低，再核对排序结果。"))

    def test_actual_chart_order_and_motion_conflicts_before_render(self):
        motion = dict(prop_id="bar_chart_card", action="slide", start_state="the left side of the desk")
        scene = dict(motion=motion, keyframe_prompt="Close-up. Overhead view. Blank surfaces, no typography.",
                     narration="图表顺序乱了？先按从高到低排好。", action="Slide the card.", act="hook")
        before = json.dumps(scene)
        first = director.frame_brief(scene)["composition"]
        self.assertIn("left third", first)
        self.assertIn("irregular order", first)
        self.assertNotIn("Close-up.", first)
        self.assertEqual(json.dumps(scene), before)
        second = dict(scene, act="payoff", narration="排好后柱子从高到低。", action="Lift the card.",
                      motion=dict(motion, action="lift", start_state="waist height"))
        self.assertIn("descending", director.frame_brief(second)["composition"])
        self.assertIn("ascending", director.frame_brief(dict(second, narration="从低到高"))["composition"])
        conflict = cinema_script._chart_conflict
        self.assertEqual(conflict("拿起柱状图卡片，对照每根柱子的数量标签。", motion), "slide_card_without_lifting")
        self.assertEqual(conflict("对照每根柱子的数量标签。", motion), "compare_visible_heights")
        self.assertEqual(conflict("不要拿起卡片，向前推就行。", motion), "")
        self.assertEqual(conflict("拿起手机，核对表格。", motion), "")
        self.assertEqual(conflict("拿起图，把两张图并排放在桌上。", second["motion"]), "one_card_one_motion")
        self.assertEqual(conflict("把卡片推远一点，看看柱子高低。", motion), "")
        self.assertEqual(conflict("举起图卡，看看最高的柱子在哪边。", second["motion"]), "")

    def test_pet_question_and_conflicting_placement_repair_only_unlocked_fields(self):
        platform = "douyin_pet"
        spec = get_playbook(platform)
        story = cinema_script.plan(None, platform, ACCOUNT_SEEDS[platform][0], spec, False, {})
        for row in story["scenes"]:
            row["narration"] = list(row["narration"].partition(row.pop("anchor")))
        first, third = story["scenes"][0], story["scenes"][2]
        good = list(first["narration"])
        first["narration"][0] = "小猫今天到底能不能玩这个"
        third.update(prompt="A paper bag on the floor, soft daylight",
                     motion=dict(prop_id="paper_bag", action="slide", start_state="the table", end_state="the floor"))
        correction = dict(scenes=[dict(narration=good), None, dict(
            prompt="Over-the-shoulder view, hands at rest in soft daylight.",
            motion=dict(prop_id="other")), None, None])
        cfg = SimpleNamespace(require_wan_motion=True)
        with patch.object(cinema_script, "StudioLLMClient") as client:
            llm = client.return_value.complete
            llm.side_effect = [LLMResponse(json.dumps(d), "fixture", "local") for d in (story, correction)]
            result = cinema_script.plan(cfg, platform, "猫咪", spec, True, {})
        self.assertEqual(llm.call_count, 2)
        data = json.loads(llm.call_args.kwargs["user_prompt"])
        notes = data["repair_notes"]
        self.assertIn("at most 10", notes["scenes[0].narration"])
        self.assertIn("Omit ALL objects", notes["scenes[2].prompt"])
        self.assertEqual(data["reply_shape"]["scenes"][2], dict(prompt=""))
        self.assertEqual(result["scenes"][2]["motion"], third["motion"])
        self.assertIn("执业兽医", result["scenes"][-1]["narration"])
