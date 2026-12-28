"""Local, network-free regression tests for the action clip gate and editable timeline."""

import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from content_platform.studio import cinema_render as render
from content_platform.studio import cinema_review, gates, motion_review, poster, shoot
from content_platform.studio.config import load_studio_config
from content_platform.studio.jianying import export_jianying_draft
from content_platform.studio.playbooks import get_playbook
from content_platform.studio.recipes import resolve_recipe


def scene(index):
    return dict(scene=index + 1, narration="The cat sniffs the box.", motion_prompt="Cat sniffs the box.",
                i2v=index in {0, 1, 3}, start_s=index, duration_s=1, end_s=index + 1, movement="push_in")


def accepted(**values):
    return {**dict(image_observed=True, natural_anatomy=True, matches_action=True, consistent_identity=True,
                   dimensions=dict(anatomy=9, action=8.5, continuity=9.5), feedback="Check the paws."), **values}


class MotionContractTests(unittest.TestCase):
    def test_platform_coverage_and_receipt_cannot_lie_about_fallback(self):
        for account in ("douyin_ai", "shipinhao", "bilibili", "tiktok", "youtube_shorts", "douyin_pet", "kuaishou"):
            with self.subTest(account=account):
                n = 6 if account == "bilibili" else 5
                expected = {0, 1, n - 2} if account in ("douyin_ai", "shipinhao", "bilibili") else set(range(n))
                shots = [dict(scene(i), i2v=i in expected) for i in range(n)]
                fallback = dict(platform=account, scenes=shots, render_backend="v42_fallback")
                self.assertTrue(gates._motion_telemetry(fallback))
                live = dict(fallback, i2v_shots_count=len(expected), render_backend="digital_24g_wan22",
                            vlm_motion_score=8.5)
                self.assertFalse(gates._motion_telemetry(live))
                for i in expected:
                    shots[i].update(motion_reviews=[dict(passed=True, score=9), dict(passed=True, score=8.5)])
                self.assertEqual(motion_review.motion_indices(account, shots), expected)
                self.assertTrue(gates._motion_telemetry(live))
                self.assertFalse(gates._motion_telemetry(fallback))
                self.assertFalse(gates._motion_telemetry(dict(live, vlm_motion_score=9)))
                shots[0].pop("motion_reviews")
                with self.assertRaisesRegex(ValueError, "motion_plan_incomplete"):
                    motion_review.motion_indices(account, shots)

    def test_overlap_and_qr_hold_have_separate_budgets(self):
        shots = [dict(duration_s=5), dict(duration_s=7.75, outro_duration_s=2.75)]
        for pace, overlap in (("fast", .25), ("steady", .5), ("gentle", .75)):
            self.assertEqual(render.motion_seconds(shots, {"pacing": pace}, 0), 5 + overlap)
            self.assertEqual(render.motion_seconds(shots, {"pacing": pace}, 1), 5)
        with self.assertRaisesRegex(ValueError, "motion_coverage"):
            render._join_motion([Path("short.mp4")], 5.5, 720, 1280, None)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class MotionSignalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "motion").mkdir()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})

    def clip(self, index=0, *, source="testsrc2", wide=False):
        target = self.root / "motion" / f"shot_{index+1:02d}_01.mp4"
        size = "1280x720" if wide else "720x1280"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"{source}=size={size}:rate=16", "-frames:v", "81", "-vf", f"hue=h={index*30}",
                        "-preset", "ultrafast", "-threads", "2", str(target)], capture_output=True, check=True)
        return target

    def test_16fps_continuation_uses_exact_last_frame(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                path = self.clip(int(wide), wide=wide)
                last = shoot._next_frame(path)
                expected = subprocess.run(
                    ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", "select=eq(n\\,80)",
                     "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                    capture_output=True, check=True, timeout=15).stdout
                with Image.open(last) as image:
                    self.assertEqual(image.size, (1280, 720) if wide else (720, 1280))
                    self.assertEqual(image.convert("RGB").tobytes(), expected)

    def test_real_decoding_proof_and_tamper_detection(self):
        path, shot = self.clip(wide=True), scene(0)
        with patch.object(poster, "_visual", return_value=accepted()) as visual:
            result = motion_review.review_motion(self.cfg, path, shot)
        self.assertTrue(result["passed"])
        self.assertEqual(result["model"], "gpt-6.2-sol")
        self.assertEqual((result["score"], result["indices"]), (9, [0, 40, 80]))
        self.assertIn(shot["narration"], visual.call_args.args[-1])
        self.assertIn(shot["motion_prompt"], visual.call_args.args[-1])
        strip = visual.call_args.args[1]
        with Image.open(strip) as img:
            self.assertEqual(img.size, (2400, 450))
        shot.update(motion_path=str(path), motion_reviews=[result])
        self.assertEqual(motion_review.approved_clips(self.root, shot, True), [path])
        for modified in (dict(shot, narration="Other action"), dict(shot, motion_reviews=[dict(result, score=10)]),
                         dict(shot, motion_reviews=[])):
            with self.assertRaises(ValueError):
                motion_review.approved_clips(self.root, modified, True)
        with self.assertRaises(ValueError):
            motion_review.approved_clips(self.root, shot, False)
        strip.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            motion_review.approved_clips(self.root, shot, True)

    def test_anatomy_action_identity_and_model_fail_closed(self):
        path = self.clip()
        frames = motion_review._frames(path)
        bad = [accepted(image_observed=False), accepted(consistent_identity=False), accepted(natural_anatomy=False),
               accepted(matches_action=False), accepted(dimensions=dict(anatomy=8.4, action=10, continuity=10)),
               accepted(dimensions=dict(anatomy=True, action=10, continuity=10)),
               accepted(dimensions=dict(anatomy=10, action=float("nan"), continuity=10)), {}, TimeoutError("private")]
        with patch.object(motion_review, "_frames", return_value=frames), patch.object(poster, "_visual", side_effect=bad):
            for _ in bad:
                verdict = motion_review.review_motion(self.cfg, path, scene(0))
                self.assertFalse(verdict["passed"])
                self.assertNotIn("private", str(verdict))
        with patch.object(poster, "_visual") as visual:
            self.assertFalse(motion_review.review_motion(self.cfg, self.clip(1, source="color"), scene(0))["passed"])
            visual.assert_not_called()

    def test_mixed_timeline_and_jianying_keep_approved_actions(self):
        shots = [scene(i) for i in range(5)]
        account = "douyin_ai"
        spec = dict(get_playbook(account), width=180, height=320)
        recipe = resolve_recipe(None, account)
        art = self.root / "frame.png"
        Image.new("RGB", (180, 320), "navy").save(art)
        with patch.object(poster, "_visual", return_value=accepted()):
            for i in (0, 1, 3):
                path = self.clip(i)
                proof = motion_review.review_motion(self.cfg, path, shots[i])
                shots[i].update(motion_paths=[str(path)], motion_reviews=[proof])
        render._prepare_motion(self.root, shots, spec, recipe)
        source = [Path(s["motion_edit"]) if s.get("motion_edit") else art for s in shots]
        audio = self.root / "mix.wav"
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((2, 2, 44100, 0, "NONE", ""))
            wav.writeframes(bytes(44100 * 4 * len(shots)))
        captions = [dict(text="编辑样片", start=i, end=i+1) for i in range(5)]
        data = dict(width=180, height=320, recipe=recipe, account=account, english=False,
                    cues=captions, scenes=shots)
        render.write_subtitles(self.root, data, True)
        movie = self.root / "short.mp4"
        self.assertTrue(render._picture([art]*5, shots, recipe["transitions"][:4], data, None,
                                        self.root, self.root, movie))
        result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=nb_frames", "-of", "csv=p=0", str(movie)],
                                capture_output=True, check=True)
        self.assertEqual(int(result.stdout), 5 * 24)
        dest = self.root / "jianying_draft"
        draft = export_jianying_draft(dest, draft_name="核验", audio_path=audio, durations_s=[1]*5,
                                      visual_paths=source, width=180, height=320,
                                      srt_text=(self.root/"captions.srt").read_text())
        doc = json.loads(Path(draft["draft_content_path"]).read_bytes())
        self.assertEqual([t["type"] for t in doc["tracks"]], ["video", "audio", "text"])
        self.assertEqual([t["type"] for t in doc["materials"]["videos"]], ["video", "video", "photo", "video", "photo"])
        self.assertEqual(doc["duration"], 5_000_000)
        files = {str(f.relative_to(self.root)): cinema_review.digest(f)
                 for d in (dest, self.root/"evidence") for f in d.rglob("*") if f.is_file()}
        rows = [dict(narration=s["narration"], asset=dict(sha256=cinema_review.digest(source[i])),
                     motion=dict(clips=cinema_review._action_evidence(s, i)) if s["i2v"] else {})
                for i, s in enumerate(shots)]
        record = dict(files=files, scene_manifest={"scenes": rows}, visual_recipe=recipe)
        pack = dict(platform=account, scenes=shots)
        self.assertTrue(cinema_review._verify_action_clips(self.root, pack, record, doc))
        doc["tracks"][0]["segments"][1]["material_id"] = "unrelated"
        self.assertFalse(cinema_review._verify_action_clips(self.root, pack, record, doc))

    def test_continuation_preserves_frame_rate_and_duration(self):
        path = self.root / "edit.mp4"
        render._join_motion([self.clip(0), self.clip(1)], 6.5, 180, 320, path)
        with self.assertRaisesRegex(ValueError, "incompatible draft"):
            export_jianying_draft(self.root / "draft", draft_name="素材过短", visual_paths=[path],
                                  durations_s=[7], audio_path=None, srt_text="", width=180, height=320)
