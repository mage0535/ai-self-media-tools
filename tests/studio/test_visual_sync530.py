"""Content-first routing and delivery proof stay fail-closed."""
import copy
import unittest
from unittest.mock import patch

from content_platform.studio import gates, motion_review, visual_sync as sync


def evidence():
    choice = {"archetype": "walkthrough", "hook": "missing"}
    value = dict(platform="douyin_ai", render_backend=sync.DEMO, i2v_shots_count=0, gpu_images_count=0,
                 gpu_cost_cny=0, gpu_elapsed_s=0, vlm_motion_score=None, motion_mode="daily",
                 qc={"visual_verbal_sync": True}, retention=choice, scenes=[], scene_manifest={"scenes": []},
                 files={"short_9x16.mp4": "master"}, visual_sync={"master": "master", "max_gap_s": 2, "rows": []})
    for i in range(5):
        line = f"Check source {i+1}."
        s = dict(narration=line, scene=i+1, anchor="source", headline="Verify", i2v=False,
                 beats=[dict(at=i*2, end=i*2+2, text=line)])
        s["board"] = sync.binding(s, "douyin_ai", choice)
        value["scenes"].append(s)
        value["scene_manifest"]["scenes"].append(dict(narration=line, motion={}, audio=dict(start_seconds=i*2, end_seconds=i*2+2), asset={"provider": sync.DEMO}))
        value["files"][f"evidence/shot_{i+1:02d}.png"] = str(i)
        value["files"][f"evidence/shot_{i+1:02d}.sync.png"] = str(i)
        value["visual_sync"]["rows"].append(dict(board=s["board"], beats=s["beats"], frame=str(i), pair=str(i),
                                                score=.89, **dict.fromkeys(sync.REQUIRED, True)))
    return value


class ContentProof(unittest.TestCase):
    def test_lanes(self):
        for archetype in sync.ARCHETYPES:
            choice = dict(archetype=archetype, hook="pain")
            for account in sync.KNOWLEDGE:
                self.assertEqual(sync.route(account, choice), sync.DEMO)
            self.assertEqual(sync.route("douyin_pet", choice), "story")
            self.assertEqual(sync.route("kuaishou", choice) == "story", archetype in ("postmortem", "reversal"))
        with self.assertRaises(ValueError):
            sync.route("douyin_ai", dict(archetype="unknown", hook="pain"))

    def test_encoded_evidence(self):
        proof = evidence()
        self.assertTrue(motion_review.valid_manifest("douyin_ai", proof))
        self.assertTrue(gates._motion_telemetry(proof))
        self.assertFalse(motion_review.valid_manifest("douyin_pet", proof))
        for field in (*sync.REQUIRED, "score"):
            tampered = copy.deepcopy(proof)
            tampered["visual_sync"]["rows"][2][field] = .719 if field == "score" else 1
            self.assertFalse(motion_review.valid_manifest("douyin_ai", tampered), field)
        for change in (dict(render_backend="v42_fallback"), dict(gpu_fallback_reason="disk_low"),
                       dict(i2v_shots_count=False), dict(gpu_images_count=1), dict(vlm_motion_score=9),
                       dict(visual_sync={}), dict(retention={}), dict(files={}), dict(qc={})):
            self.assertFalse(gates._motion_telemetry(dict(proof, **change)))
        for change in (dict(motion_paths=["unreviewed"]), dict(i2v=True), dict(narration="swapped")):
            tampered = copy.deepcopy(proof)
            tampered["scenes"][0].update(change)
            self.assertFalse(gates._motion_telemetry(tampered))

    def test_no_gap_or_late_hook(self):
        scene = dict(scene=1, speech_start=.5, speech_end=4, narration="Missing source? Verify.")
        cue = dict(start=.5, end=4, text=scene["narration"],
                   tokens=[dict(start=.5, word="Missing"), dict(start=1, word="source")])
        sync.bind_cues([scene], [cue])
        with self.assertRaisesRegex(ValueError, "visual_beat_gap"):
            sync.bind_cues([dict(scene, speech_end=4.1)], [cue])
        cue["tokens"][-1]["start"] = 3.1
        with self.assertRaisesRegex(ValueError, "opening_exceeds"):
            sync.bind_cues([scene], [cue])

    def test_generic_story_cannot_reach_compute(self):
        scene = dict(i2v=True, board={"route": "story"}, motion=dict(prop_id="pet"), narration="Why is my cat hiding?")
        story = dict(topic="Cats", scenes=[scene], bible=dict(setting="near the sofa"))
        with patch("content_platform.studio.llm.StudioLLMClient") as client:
            client.return_value.complete.return_value.text = '{"illustrates_line":false,"action":"turn_head"}'
            with self.assertRaisesRegex(ValueError, "ungrounded"):
                sync.ground_action(None, "douyin_pet", story)

    def test_pet_scene_needs_a_causal_setting_and_independent_confirmation(self):
        from types import SimpleNamespace
        import json
        from content_platform.studio import director, cinema_script
        from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
        account = "douyin_pet"
        story = cinema_script.plan(None, account, ACCOUNT_SEEDS[account][0], get_playbook(account), False, {})
        candidate = dict(action="raise_head", emotion="alert ears and curious posture",
                         cause="an empty handleless bag on the floor", illustrates_line=True)
        for good in (False, True):
            shot = director.for_render(story, account, "daily")
            checks = [dict(illustrates_line=good, meaningful_action=True, safe=True)]
            with patch("content_platform.studio.llm.StudioLLMClient") as model:
                model.return_value.complete.side_effect = [
                    SimpleNamespace(text=json.dumps(item)) for item in (candidate, {"checks": checks})] * 2
                if good:
                    sync.ground_action(None, account, shot)
                    self.assertIn(candidate["cause"], shot["scenes"][0]["keyframe_prompt"])
                    self.assertTrue(shot["scenes"][0]["i2v"])
                else:
                    with self.assertRaisesRegex(ValueError, "ungrounded_action"):
                        sync.ground_action(None, account, shot)

    def test_never_stage_exposure_as_a_pet_safety_demonstration(self):
        from types import SimpleNamespace
        import json
        from content_platform.studio import director, cinema_script
        from content_platform.studio.playbooks import ACCOUNT_SEEDS, get_playbook
        account = "douyin_pet"
        story = cinema_script.plan(None, account, ACCOUNT_SEEDS[account][0], get_playbook(account), False, {})
        shot = director.for_render(story, account, "daily")
        unsafe = dict(action="look_down", emotion="soft relaxed ears",
                      cause="white deicing salt grains on the indoor mat", illustrates_line=True)
        with patch("content_platform.studio.llm.StudioLLMClient") as model:
            model.return_value.complete.return_value = SimpleNamespace(text=json.dumps(unsafe))
            with self.assertRaisesRegex(ValueError, "unsafe_exposure"):
                sync.ground_action(None, account, shot)
            self.assertEqual(model.return_value.complete.call_count, 2)

    def test_display_list_must_use_the_same_signed_inventory(self):
        p = evidence()
        p["visual_inventory"] = p.pop("files")
        p["files"] = []
        self.assertTrue(sync.verified("douyin_ai", p, initial=True))
        p["files"] = ["short_9x16.mp4", "evidence/"]
        self.assertTrue(gates._motion_telemetry(p))
        del p["visual_inventory"]["evidence/shot_02.sync.png"]
        self.assertFalse(gates._motion_telemetry(p))

    def test_inventory_replacement(self):
        for key in ("short_9x16.mp4", "evidence/shot_01.png"):
            p = evidence()
            p["files"][key] = "swapped"
            self.assertFalse(motion_review.valid_manifest("douyin_ai", p))
        p = evidence()
        p["visual_sync"]["max_gap_s"] = 3.51
        self.assertFalse(motion_review.valid_manifest("douyin_ai", p))
