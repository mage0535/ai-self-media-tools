"""Check the real relevance contract between visual review and motion generation."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform.studio import poster, shoot, video


def render_fixture(prompt, destination, **options):
    frame = Image.new("RGB", (720, 1280), "navy")
    frame.paste("white", (120, 200, 600, 1080))
    frame.save(destination)


class KeyframeRelevanceTests(TestCase):
    def exercise(self, score, observed=True):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            scene = dict(scene=1, narration="She lifts the cup.", keyframe_prompt="A hand beside a cup.",
                         motion_prompt="She lifts the cup.", negative_prompt="No flicker.", i2v=True, duration_s=4)
            pack = dict(pack_dir=str(root), scenes=[scene], aspect="9:16", visual_recipe={"pacing": "steady"})
            gpu = Mock()
            gpu.keyframe.side_effect = render_fixture
            verdict = dict(score=score, image_observed=observed, observed_subject="cup",
                           topic_relation="A cup on the desk.", reason="The subject is clearly visible.")
            # Stub only the vision transport. Use the actual 0..1 validator and relevance gate.
            with patch.object(poster, "_visual", return_value=verdict):
                frames = video._keyframes(gpu.config, root, "tiktok", "Cup", [scene], gpu)
            self.assertEqual(scene["relevance"], score)
            with patch.object(shoot, "review_motion", return_value={"passed": True, "score": 9}):
                self.assertEqual(shoot.directed_clips(gpu, pack, frames), (1, 9))
            gpu.motion.assert_called_once()
            self.assertEqual(gpu.motion.call_args.args[1], frames[0])

    def test_qualified_frames_reach_i2v(self):
        for score in (.85, 1.0):
            with self.subTest(score=score):
                self.exercise(score)

    def test_lower_scores_invalid_scale_and_unobserved_frames_are_rejected(self):
        for score, error in ((.84, "unverified_keyframe"), (8.5, "score_out_of_range_or_nonfinite")):
            with self.subTest(score=score), self.assertRaisesRegex(ValueError, error):
                self.exercise(score)
        with self.assertRaisesRegex(ValueError, "actual_pixels_not_observed"):
            self.exercise(1.0, observed=False)
