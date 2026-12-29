"""Offline first-frame and three-frame checks for subject-only shots."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform.studio import director, motion_review, poster, shoot, video
from content_platform.studio.config import load_studio_config
from tests.studio.test_motion50 import accepted


def shot(subject, action):
    return dict(motion=dict(prop_id=subject, action=action, start_state="side profile", end_state="facing forward"),
                prompt="Relaxed starting posture", motion_prompt="A single natural movement.",
                keyframe_prompt="Side profile against a plain wall.", i2v=True,
                narration="Check the source year.", action="Turn toward the lens.")


class SubjectReviewTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})

    def test_repair_never_requests_object_interaction_and_keeps_review_frozen(self):
        for subject, action, area in (("pet", "raise_head", "head and neck"),
                                      ("person", "turn_head", "head and neck"),
                                      ("person", "lean_forward", "shoulders and torso"),
                                      ("person", "open_palm", "arm and relaxed hand")):
            scene = shot(subject, action)
            brief = dict(composition=scene["keyframe_prompt"], prop_id=subject)
            gpu = Mock()
            with self.subTest(action=action), patch.object(director, "frame_brief", return_value=brief):
                for reason in director.POSE_REASONS:
                    gpu.reset_mock()
                    checks = dict(pose_matches=False, prop_matches=False, pose_reason=reason, prop_visible=False,
                                  anatomy_ok=False, room_to_move=False, target_pending=False, text="unsafe sample")
                    for retry in (1, 2):
                        video._action_frame(self.cfg, self.root, "douyin_pet" if subject == "pet" else "douyin_ai",
                                            "Title", [scene], gpu, 0, retry, {}, 42, feedback=checks, defer_review=True)
                    prompts = [call.args[0] for call in gpu.keyframe.call_args_list]
                    self.assertNotEqual(*prompts)
                    for prompt in prompts:
                        self.assertIn(area, prompt)
                        self.assertIn("appearance", prompt)
                        self.assertTrue(prompt.endswith(scene["keyframe_prompt"]))
                        self.assertNotRegex(prompt, r"\b(prop|object|grip)\b|unsafe sample")

    def test_turn_head_has_no_hand_placement_target_but_open_palm_still_does(self):
        path = self.root / "start.png"
        path.write_bytes(b"fixture")
        result = dict(image_observed=True, pose_matches=True, prop_matches=True,
                      room_to_move=True, target_pending=True)
        for platform, subject, verb, cue in (
                ("douyin_ai", "person", "turn_head", "Idle hands"),
                ("douyin_ai", "person", "open_palm", "visible empty hand"),
                ("douyin_pet", "pet", "turn_head", "animal's starting head pose")):
            pose = "Relaxed subject in soft daylight near a window"
            motion, action, errors = director.compile_motion(
                dict(prop_id=subject, action=verb), pose, platform, 0)
            self.assertFalse(errors)
            scene = director._direction(dict(prompt=pose, motion=motion, action=action,
                                             narration="Check the source year.", anchor="source year"),
                                        "hook", director.bible_for(platform, "Source year"), 0)
            with self.subTest(verb=verb, subject=subject), patch.object(poster, "_visual", return_value=result) as vlm:
                self.assertTrue(director.check_start_pose(self.cfg, scene, path))
                instruction, brief = vlm.call_args.args[-2:]
                self.assertNotIn("Hands outside the frame", brief)
                self.assertNotIn("explicit hand constraint", instruction)
                self.assertIn(cue, instruction)
                self.assertEqual(json.loads(brief)["frame_0"], director.frame_brief(scene)["composition"].removeprefix(
                    "Eye-level camera. "))
                if verb == "turn_head" and subject == "person":
                    self.assertIn("anatomical defects", instruction)
                    self.assertIn("object handling", instruction)
                vlm.return_value = dict(result, pose_matches=False, pose_reason="hand_position_mismatch")
                self.assertFalse(director.check_start_pose(self.cfg, scene, path))

    def test_turn_targets_the_lens_and_redraw_keeps_the_frozen_brief(self):
        pose = "Relaxed presenter in soft daylight near a window"
        motion, action, errors = director.compile_motion(
            dict(prop_id="person", action="turn_head"), pose, "douyin_ai", 0)
        self.assertFalse(errors)
        scene = director._direction(dict(prompt=pose, motion=motion, action=action,
                                         narration="Check the source year.", anchor="source year"),
                                    "hook", director.bible_for("douyin_ai", "Source year"), 0)
        direction = scene["motion_prompt"]
        initial, rest = direction.split("Frame 24:")
        middle, end = rest.split("Frame 48:")
        self.assertIn(motion["start_state"], initial)
        self.assertNotIn("eye contact", initial + middle)
        self.assertIn("eyes lead the turn toward the center of the lens", middle)
        self.assertNotRegex(middle, "still looking left|diagonally left|only halfway")
        self.assertIn(motion["end_state"], end)
        self.assertIn("Both eyes look directly into the camera lens", end)
        self.assertIn("last half second without looking away or reversing", end)
        src = self.root / "start.png"
        src.write_bytes(b"fixture")
        scene.update(start_frame_sha256=shoot._digest(src), start_pose_verified=True)
        film = Mock(root=self.root, frames={0: src}, pack={"scenes": [scene], "aspect": "9:16"})
        gpu = Mock()
        original = motion_review._scene_hash(scene)
        feedback = "Finish the head turn by looking directly into the lens and holding that gaze."
        for n in range(4):
            shoot._attempt(gpu, film, 0, n, feedback if n else "", defer=True)
        prompts = [c.args[0] for c in gpu.motion.call_args_list]
        self.assertEqual(prompts[0], direction)
        self.assertEqual(len(set(prompts)), 4)
        for prompt in prompts[1:]:
            cue, rest = prompt.split(direction)
            self.assertIn("lens", cue)
            self.assertIn("both eyes", cue.lower())
            self.assertNotRegex(cue, "midpoint|mid-shot|angled left")
            self.assertIn(feedback, rest)
        self.assertEqual(motion_review._scene_hash(scene), original)

    def test_lens_correction_only_applies_to_human_head_turns(self):
        src = self.root / "start.png"
        src.write_bytes(b"fixture")
        for subject, action in (("pet", "turn_head"), ("person", "look_down")):
            with self.subTest(subject=subject, action=action):
                scene = shot(subject, action)
                scene.update(start_frame_sha256=shoot._digest(src), start_pose_verified=True, negative_prompt="")
                film = Mock(root=self.root, frames={0: src}, pack={"scenes": [scene], "aspect": "9:16"})
                gpu = Mock()
                shoot._attempt(gpu, film, 0, 1, "Turn smoothly.", defer=True)
                self.assertEqual(gpu.motion.call_args.args[0], scene["motion_prompt"] +
                                 " Correct this same action only: Turn smoothly.")

    def test_same_still_retry_and_subject_pose_rejection(self):
        scene = shot("person", "turn_head")
        gpu = Mock()

        def pixels(prompt, path, **options):
            image = Image.new("RGB", (720, 720), "navy")
            image.paste("white", (120, 120, 480, 480))
            image.save(path)

        gpu.keyframe.side_effect = pixels
        fit = dict(image_observed=True, score=.72, observed_subject="side profile", topic_relation="brief",
                   reason="face visible", subject_matches=True, prop_visible=True, no_pseudo_text=True, anatomy_ok=True)
        pose = dict(image_observed=True, pose_matches=True, prop_matches=True, room_to_move=True, target_pending=True)
        for field in ("pose_matches", "prop_matches", "room_to_move", "target_pending"):
            with self.subTest(field=field), patch.object(
                    poster, "_visual", side_effect=[TimeoutError(), fit, {**pose, field: False}]) as vision:
                gpu.reset_mock()
                with self.assertRaisesRegex(shoot.FrameRejected, "keyframe_pose_rejected"):
                    video._action_frame(self.cfg, self.root, "douyin_ai", "Title", [scene], gpu, 0, 0, {}, 10)
                gpu.keyframe.assert_called_once()
                self.assertEqual(vision.call_args_list[0], vision.call_args_list[1])

    def test_issued_review_tracks_the_selected_subject_and_preserves_every_gate(self):
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"video fixture")
        with patch.object(motion_review, "_frames", return_value=(b"pixels", {"indices": [0, 24, 48]})), \
                patch.object(poster, "_visual", return_value=accepted()) as vision:
            for subject, action, token in (("pet", "turn_head", "muzzle"), ("pet", "raise_head", "muzzle"),
                                           ("pet", "turn_away", "muzzle"), ("pet", "tilt_head", "muzzle"),
                                           ("person", "turn_head", "jaw"), ("person", "look_down", "jaw"),
                                           ("person", "tilt_head", "jaw"), ("person", "lean_forward", "torso"),
                                           ("person", "open_palm", "wrist")):
                scene = shot(subject, action)
                proof = motion_review.review_motion(self.cfg, clip, scene)
                self.assertTrue(proof["passed"])
                instruction, brief = vision.call_args.args[-2:]
                self.assertEqual(json.loads(brief)["direction"], scene["motion"])
                self.assertIn("natural ease-out", instruction)
                self.assertIn("substantially completed", instruction)
                self.assertNotIn("distinct intermediate pose", instruction)
                for risk in ("reversal", "flicker", "jerks", "identity drift", "distorted hands",
                             "static slide", "camera move", "stable finish"):
                    self.assertIn(risk, instruction)
                for word in ("Frame 0", "Frame 24", "Frame 48", token, "reversal", "contradictions"):
                    self.assertIn(word, instruction)
                self.assertNotIn("prop placement", instruction)
                reloaded = json.loads(json.dumps(scene, sort_keys=True))
                self.assertEqual(motion_review._scene_hash(reloaded), proof["scene_sha256"])
                scene["motion"]["action"] = "other"
                self.assertNotEqual(motion_review._scene_hash(scene), proof["scene_sha256"])
            scene = shot("person", "turn_head")
            for key in ("image_observed", "natural_anatomy", "matches_action", "consistent_identity"):
                vision.return_value = accepted(**{key: False})
                self.assertFalse(motion_review.review_motion(self.cfg, clip, scene)["passed"])
            for key in ("anatomy", "action", "continuity"):
                vision.return_value = accepted()
                vision.return_value["dimensions"][key] = 8.49
                self.assertFalse(motion_review.review_motion(self.cfg, clip, scene)["passed"])

    def test_frozen_endpoints_without_generator_pacing_or_blank_targets(self):
        clip = self.root / "turn.mp4"
        clip.write_bytes(b"fixture")
        scene = shot("person", "turn_head")
        scene["motion_prompt"] = "Frame 24: only halfway. Shoulders stay still. Turn after 2.5 seconds."
        with patch.object(motion_review, "_frames", return_value=(b"image", {})), \
                patch.object(poster, "_visual", return_value=accepted()) as vision:
            proof = motion_review.review_motion(self.cfg, clip, scene)
            self.assertTrue(proof["passed"])
            instruction, brief = vision.call_args.args[-2:]
            self.assertIn("shoulder", instruction)
            self.assertNotIn("only halfway", brief)
            self.assertEqual(json.loads(brief)["direction"], scene["motion"])
            self.assertNotEqual(motion_review._scene_hash(dict(scene, motion_prompt="Changed")),
                                proof["scene_sha256"])
            for field in ("action", "start_state", "end_state"):
                invalid = dict(scene, motion={**scene["motion"], field: ""})
                self.assertFalse(motion_review.review_motion(self.cfg, clip, invalid)["passed"])
            vision.assert_called_once()
            prop = dict(scene, motion=dict(prop_id="closed_plain_folder"))
            self.assertIn("distinct intermediate pose", motion_review._instruction(prop))
            self.assertNotIn("ease-out", motion_review._instruction(prop))
