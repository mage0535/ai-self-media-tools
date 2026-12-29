"""Local, network-free regression tests for the action clip gate and editable timeline."""

import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageOps, ImageStat

from content_platform.studio import cinema_render as render
from content_platform.studio import cinema_review, gates, motion_review, poster
from content_platform.studio.config import load_studio_config
from content_platform.studio.jianying import export_jianying_draft
from content_platform.studio.playbooks import get_playbook
from content_platform.studio.recipes import TEMPLATES, resolve_recipe


def scene(index):
    return dict(scene=index + 1, narration="The cat sniffs the box.", motion_prompt="Cat sniffs the box.",
                i2v=index in {0, 3}, start_s=index*5, duration_s=5, end_s=(index + 1)*5, movement="push_in")


def accepted(**values):
    return {**dict(image_observed=True, natural_anatomy=True, matches_action=True, consistent_identity=True,
                   dimensions=dict(anatomy=9, action=8.5, continuity=9.5), feedback="Check the paws."), **values}


class MotionContractTests(unittest.TestCase):
    def test_platform_coverage_and_receipt_cannot_lie_about_fallback(self):
        for account in ("douyin_ai", "shipinhao", "bilibili", "tiktok", "youtube_shorts", "douyin_pet", "kuaishou"):
            with self.subTest(account=account):
                n = 6 if account == "bilibili" else 5
                expected = {0, n - 2}
                shots = [dict(scene(i), i2v=i in expected) for i in range(n)]
                fallback = dict(platform=account, scenes=shots, render_backend="v42_fallback")
                self.assertTrue(gates._motion_telemetry(fallback))
                live = dict(fallback, i2v_shots_count=len(expected), render_backend="digital_24g_wan22",
                            vlm_motion_score=8.5)
                self.assertFalse(gates._motion_telemetry(live))
                for i in expected:
                    shots[i].update(start_frame_sha256="f"*64, start_pose_verified=True)
                    proof = dict(accepted(dimensions=dict(anatomy=8.5, action=8.5, continuity=8.5)),
                                 passed=True, score=8.5, model=poster._MODEL, sha256=str(i)*64,
                                 scene_sha256=motion_review._scene_hash(shots[i]), strip_sha256="d"*64,
                                 start_frame_sha256="f"*64, start_pose_verified=True,
                                 indices=[0, 24, 48], fps=16, frames=49, duration_s=49/16,
                                 uniform_indices=list(range(0, 49, 6)), uniform_delta=[2]*8)
                    shots[i].update(motion_reviews=[proof])
                self.assertEqual(motion_review.motion_indices(account, shots), expected)
                self.assertTrue(gates._motion_telemetry(live))
                self.assertFalse(gates._motion_telemetry(fallback))
                self.assertFalse(gates._motion_telemetry(dict(live, vlm_motion_score=9)))
                shots[0]["motion_reviews"].append(dict(passed=True, score=9))
                self.assertFalse(gates._motion_telemetry(live))
                shots[0].pop("motion_reviews")
                with self.assertRaisesRegex(ValueError, "motion_plan_incomplete"):
                    motion_review.motion_indices(account, shots)

    def test_seven_accounts_reserve_fourteen_actions_independent_of_speech_length(self):
        total = 0
        for account in TEMPLATES:
            spec, recipe = get_playbook(account), resolve_recipe(None, account)
            n = 6 if account == "bilibili" else 5
            for short in (False, True):
                with self.subTest(platform=account, short=short):
                    slots = {0, n-2}
                    shots = [dict(scene(i), i2v=i in slots, anchor="box") for i in range(n)]
                    total_seconds = (spec["max_seconds"] + spec["min_seconds"])/2
                    short_fill = (total_seconds - 5) / (n-2)
                    cues = [dict(duration_s=(2.5 if i in slots else short_fill) if short else total_seconds/n)
                            for i in range(n)]
                    render.timeline(spec, shots, cues, account, recipe=recipe)
                    self.assertLessEqual(shots[-1]["end_s"], spec["max_seconds"])
                    self.assertEqual({i for i, s in enumerate(shots) if "motion_window" in s}, slots)
                    for i in slots:
                        window = shots[i]["motion_window"]
                        self.assertEqual(window["frames"], 74)
                        self.assertGreaterEqual(window["start_frame"], 24*render._PACE[recipe["pacing"]][0] if i else 0)
                        self.assertEqual(window["tail_frame"], window["start_frame"] + 72)
                        self.assertLess(window["tail_frame"]+1, round(shots[i]["duration_s"]*24))
                    if not short:
                        total += len(slots)
        self.assertEqual(total, 14)

    def test_overlap_and_qr_hold_have_separate_budgets(self):
        shots = [dict(duration_s=5), dict(duration_s=7.75, outro_duration_s=2.75)]
        for pace, overlap in (("fast", .25), ("steady", .5), ("gentle", .75)):
            self.assertEqual(render.motion_seconds(shots, {"pacing": pace}, 0), 5 + overlap)
            self.assertEqual(render.motion_seconds(shots, {"pacing": pace}, 1), 5)
        with self.assertRaisesRegex(ValueError, "motion_coverage"):
            render._join_motion([Path("short.mp4")], 3, 480, 832, None)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class MotionSignalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "motion").mkdir()
        self.cfg = load_studio_config(workspace_dir=self.root, env={})

    def clip(self, index=0, *, source="testsrc2", wide=False, frames=49):
        target = self.root / "motion" / f"shot_{index+1:02d}_01.mp4"
        size = "832x480" if wide else "480x832"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"{source}=size={size}:rate=16", "-frames:v", str(frames), "-vf", f"hue=h={index*30}",
                        "-preset", "ultrafast", "-threads", "2", str(target)], capture_output=True, check=True)
        return target

    def test_exact_triptych_pixels_in_both_orientations(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                path = self.clip(int(wide), wide=wide)
                pixels, report = motion_review._frames(path)
                self.assertEqual(report["uniform_indices"], list(range(0, 49, 6)))
                self.assertEqual(len(report["uniform_delta"]), 8)
                from io import BytesIO
                with Image.open(BytesIO(pixels)) as image:
                    w, h = (832, 480) if wide else (480, 832)
                    self.assertEqual(image.size, (w*3, h))
                    for pos, frame in enumerate((0, 24, 48)):
                        expected = subprocess.run(
                            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", f"trim=start_frame={frame}",
                             "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                            capture_output=True, check=True, timeout=15).stdout
                        self.assertEqual(image.crop((w*pos, 0, w*(pos+1), h)).tobytes(), expected)

    def test_legacy_65_frame_source_rejected_before_vision(self):
        with patch.object(poster, "_visual") as visual:
            result = motion_review.review_motion(self.cfg, self.clip(frames=65), scene(0))
        visual.assert_not_called()
        self.assertFalse(result["passed"])

    def test_real_decoding_proof_and_tamper_detection(self):
        path, shot = self.clip(wide=True), scene(0)
        with patch.object(poster, "_visual", return_value=accepted()) as visual:
            result = motion_review.review_motion(self.cfg, path, shot)
        self.assertTrue(result["passed"])
        self.assertEqual(result["model"], "gpt-6.2-sol")
        self.assertEqual((result["score"], result["indices"]), (9, [0, 24, 48]))
        self.assertEqual((result["frames"], result["fps"], result["duration_s"]), (49, 16, 3.0625))
        self.assertIn("0, 24 and 48", visual.call_args.args[-2])
        for legacy in (dict(frames=65), dict(duration_s=65/16), dict(indices=[0, 32, 64]),
                       dict(uniform_indices=list(range(0, 65, 8)))):
            with self.subTest(legacy=legacy):
                self.assertFalse(motion_review.verified_motion(dict(result, **legacy)))
        self.assertIn(shot["narration"], visual.call_args.args[-1])
        self.assertIn(shot["motion_prompt"], visual.call_args.args[-1])
        strip = visual.call_args.args[1]
        with Image.open(strip) as img:
            self.assertEqual(img.size, (2496, 480))
        shot.update(motion_path=str(path), motion_reviews=[result])
        self.assertEqual(motion_review.approved_clips(self.root, shot, True), [path])
        for modified in (dict(shot, narration="Other action"), dict(shot, motion_reviews=[dict(result, score=10)]),
                         dict(shot, motion_prompt="The cat moves away."), dict(shot, motion_reviews=[]),
                         dict(shot, motion_reviews=[dict(result, indices=[0, 23, 48])])):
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

    def test_frozen_brief_and_transport_only_retry(self):
        path, shot = self.clip(), scene(0)
        with patch.object(poster, "_visual", side_effect=[TimeoutError(), ValueError("vision_result_missing")]):
            self.assertEqual(motion_review.review_motion(self.cfg, path, shot)["error"], "motion_review_unavailable")
            self.assertEqual(motion_review.review_motion(self.cfg, path, shot)["error"], "motion_review_failed")

        def change_criteria(*args):
            shot["motion_prompt"] = "A different task"
            return accepted()

        with patch.object(poster, "_visual", side_effect=change_criteria):
            self.assertFalse(motion_review.review_motion(self.cfg, path, shot)["passed"])

    def test_uniform_auxiliary_samples_detect_non_primary_blank_frame(self):
        source = self.clip()
        changed = source.with_name("blank.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-vf",
                        "drawbox=color=black:t=fill:enable='eq(n,18)'", "-threads", "2", str(changed)],
                       capture_output=True, check=True)
        with self.assertRaisesRegex(ValueError, "motion_static"):
            motion_review._frames(changed)

    def test_mixed_timeline_and_jianying_keep_approved_actions(self):
        self.check_edit("acceptance", (0, 3))

    def test_daily_one_action_and_four_stills_survive_edit_and_recheck(self):
        self.check_edit("daily", (0,))

    def check_edit(self, mode, actions):
        shots = [dict(scene(i), motion_mode=mode, i2v=i in actions) for i in range(5)]
        account = "douyin_ai"
        spec = dict(get_playbook(account), width=180, height=320)
        recipe = resolve_recipe(None, account)
        art = self.root / "frame.png"
        Image.new("RGB", (180, 320), "navy").save(art)
        keyframes = [art] * len(shots)
        (self.root / "keyframes").mkdir()
        with patch.object(poster, "_visual", return_value=accepted()):
            for i in actions:
                keyframes[i] = self.root / "keyframes" / f"initial-{i}.png"
                Image.new("RGB", (720, 1280), (i+8, 88, 98)).save(keyframes[i])
                shots[i].update(start_frame_sha256=cinema_review.digest(keyframes[i]), start_pose_verified=True)
                path = self.clip(i)
                proof = motion_review.review_motion(self.cfg, path, shots[i])
                shots[i].update(motion_paths=[str(path)], motion_reviews=[proof])
        render._prepare_motion(self.root, shots, spec, recipe)
        source = [Path(s["motion_edit"]) if s.get("motion_edit") else art for s in shots]
        audio = self.root / "mix.wav"
        with wave.open(str(audio), "wb") as wav:
            wav.setparams((2, 2, 44100, 0, "NONE", ""))
            wav.writeframes(bytes(44100 * 4 * 5 * len(shots)))
        captions = [dict(text="编辑样片", start=i*5, end=(i+1)*5) for i in range(5)]
        data = dict(width=180, height=320, recipe=recipe, account=account, english=False,
                    cues=captions, scenes=shots)
        render.write_subtitles(self.root, data, True)
        movie = self.root / "short.mp4"
        self.assertTrue(render._picture([art]*5, shots, recipe["transitions"][:4], data, None,
                                        self.root, self.root, movie))
        result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=nb_frames", "-of", "csv=p=0", str(movie)],
                                capture_output=True, check=True)
        self.assertEqual(int(result.stdout), 25 * 24)
        dest = self.root / "jianying_draft"
        draft = export_jianying_draft(dest, draft_name="核验", audio_path=audio, durations_s=[5]*5,
                                      visual_paths=source, width=180, height=320,
                                      srt_text=(self.root/"captions.srt").read_text())
        doc = json.loads(Path(draft["draft_content_path"]).read_bytes())
        self.assertEqual([t["type"] for t in doc["tracks"]], ["video", "audio", "text"])
        self.assertEqual([t["type"] for t in doc["materials"]["videos"]],
                         ["video" if i in actions else "photo" for i in range(5)])
        self.assertEqual(doc["duration"], 25_000_000)
        files = {str(f.relative_to(self.root)): cinema_review.digest(f)
                 for d in (dest, self.root/"evidence") for f in d.rglob("*") if f.is_file()}
        rows = [dict(narration=s["narration"], asset=dict(sha256=cinema_review.digest(source[i])),
                     motion=dict(clips=cinema_review._action_evidence(s, i), window=s["motion_window"],
                                 tail=cinema_review._visible_tail(movie, s["motion_paths"][0], s, account))
                     if s["i2v"] else {})
                for i, s in enumerate(shots)]
        for i in actions:
            tail = rows[i]["motion"]["tail"]
            self.assertTrue(tail["visible"])
            self.assertEqual(tail["source_frame"], 48)
            self.assertEqual(tail["master_frame"], i * 5 * 24 + shots[i]["motion_window"]["start_frame"] + 72)
        stats = dict(render_backend="digital_24g_wan22", motion_mode=mode,
                     i2v_shots_count=len(actions), vlm_motion_score=9)
        record = dict(files=files, scene_manifest={"scenes": rows}, visual_recipe=recipe, **stats)
        pack = dict(platform=account, scenes=shots, video=dict(path=str(movie)), frame_paths=keyframes, **stats)
        self.assertTrue(cinema_review._verify_action_clips(self.root, pack, record, doc))
        self.assertTrue(motion_review.valid_manifest(account, record))
        self.assertTrue(gates._motion_telemetry(pack))
        if mode == "acceptance":
            with self.assertRaisesRegex(ValueError, "master_tail_not_visible"):
                cinema_review._visible_tail(movie, shots[3]["motion_paths"][0], shots[0], account)
        else:
            self.assertFalse(cinema_review._verify_action_clips(
                self.root, pack, dict(record, motion_mode="acceptance"), doc))
        swapped = dict(pack, frame_paths=[keyframes[3], *keyframes[1:]])
        self.assertFalse(cinema_review._verify_action_clips(self.root, swapped, record, doc))
        doc["tracks"][0]["segments"][actions[-1]]["material_id"] = "unrelated"
        self.assertFalse(cinema_review._verify_action_clips(self.root, pack, record, doc))

    def test_full_hd_source_tail_matches_center_crop_in_both_orientations(self):
        from io import BytesIO

        def frame(path, index):
            pixels = subprocess.run(
                ["ffmpeg", "-v", "error", "-threads", "1", "-i", str(path), "-vf", f"trim=start_frame={index}",
                 "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
                capture_output=True, check=True, timeout=30).stdout
            return Image.open(BytesIO(pixels)).convert("RGB")

        for wide in (False, True):
            with self.subTest(wide=wide):
                src = self.clip(int(wide), wide=wide)
                edit = self.root / "edit.mp4"
                size = (1920, 1080) if wide else (1080, 1920)
                render._join_motion([src], 74/24, *size, edit)
                original, actual = frame(src, 48), frame(edit, 72)
                fit = ImageOps.fit(original, size, method=Image.Resampling.LANCZOS)
                stretched = original.resize(size, Image.Resampling.LANCZOS)
                self.assertEqual(actual.size, size)
                fitted_error = sum(ImageStat.Stat(ImageChops.difference(actual, fit)).mean)
                stretched_error = sum(ImageStat.Stat(ImageChops.difference(actual, stretched)).mean)
                self.assertLess(fitted_error, stretched_error)
                self.assertLess(fitted_error, 15)

    def test_reject_continuation_and_verify_edited_duration(self):
        path = self.root / "edit.mp4"
        clips = [self.clip(0), self.clip(1)]
        with self.assertRaisesRegex(ValueError, "motion_coverage"):
            render._join_motion(clips, 6.5, 180, 320, path)
        render._join_motion(clips[:1], 6.5, 180, 320, path)
        with self.assertRaisesRegex(ValueError, "incompatible draft"):
            export_jianying_draft(self.root / "draft", draft_name="素材过短", visual_paths=[path],
                                  durations_s=[7], audio_path=None, srt_text="", width=180, height=320)
