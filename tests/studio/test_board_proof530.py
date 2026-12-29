"""Board proof must describe the actual visible action and ordered editable track."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from content_platform.studio import cinema_render as render, cinema_review as review
from content_platform.studio.jianying import export_jianying_draft


class BoardProofTests(TestCase):
    def test_late_action_uses_true_midpoint_and_fails_closed_on_bad_seek(self):
        shot = dict(anchor="靠近盘子", duration_s=8, start_s=4, speech_start=4, speech_end=11.8,
                    narration="如果猫咪总在厨房门外等你，请注意它正在靠近盘子")
        window = shot["motion_window"] = render.motion_window(shot, dict(pacing="steady"), 3)
        self.assertGreater(window["start_frame"], 8*24/4)
        midpoint = 4*24 + window["start_frame"] + 36
        fake = SimpleNamespace(CAP_PROP_FPS=1, CAP_PROP_POS_FRAMES=2)
        cap = Mock()
        cap.get.side_effect = [24, midpoint+1]
        cap.read.return_value = (True, "native_frame_24")
        with patch.dict(sys.modules, cv2=fake):
            self.assertEqual("native_frame_24", review._action_sample(cap, shot, 8))
            cap.set.assert_called_once_with(fake.CAP_PROP_POS_FRAMES, midpoint)
            cap.get.side_effect = [24, midpoint+2]
            with self.assertRaisesRegex(ValueError, "motion_sample_seek"):
                review._action_sample(cap, shot, 8)
            with self.assertRaisesRegex(ValueError, "motion_sample_window"):
                review._action_sample(cap, shot, 5)

    def test_editable_images_and_outro_bind_to_approved_position_and_digest(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        frames = [root / f"picture{i}.png" for i in range(6)]
        for i, path in enumerate(frames):
            Image.new("RGB", (160, 240), (i*30, 20, 50)).save(path)
        lengths = [181/24, 137/24, 168/24, 151/24, 164/24, render.OUTRO_SECONDS]
        scenes = [dict(start_s=sum(lengths[:i]), end_s=sum(lengths[:i+1])) for i in range(5)]
        scenes[-1]["end_s"] += lengths[-1]
        shots = [dict(asset=dict(sha256=review.digest(path))) for path in frames[:5]]
        folder = root / "jianying_draft"
        result = export_jianying_draft(folder, draft_name="校验", visual_paths=frames, durations_s=lengths,
                                        audio_path=None, srt_text="")
        doc = json.loads(Path(result["draft_content_path"]).read_text())
        files = {str(f.relative_to(root)): review.digest(f) for f in (folder/"assets").glob("*.png")}
        files["evidence/shot_outro.png"] = review.digest(frames[-1])

        def valid(draft):
            return review._verified_board_track(scenes, shots, set(), draft, files, True)

        self.assertTrue(valid(doc))
        for key, value in (("fps", 1), ("duration", 0)):
            self.assertFalse(valid(dict(doc, **{key: value})))
        for key, value in (("material_id", "other"), ("speed", 2), ("visible", False), ("reverse", True),
                           ("target_timerange", dict(start=20, duration=100)), ("clip", dict(alpha=0))):
            altered = deepcopy(doc)
            altered["tracks"][0]["segments"][1][key] = value
            self.assertFalse(valid(altered))
        changed = deepcopy(doc)
        changed["materials"]["videos"][0]["path"] = "./assets/scene_03.png"
        self.assertFalse(valid(changed))
        files["evidence/shot_outro.png"] = review.digest(frames[0])
        self.assertFalse(valid(doc))
