"""Frame-accurate 49-frame motion inside real incoming and outgoing fades."""

import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image

from content_platform.studio import cinema_render as render, cinema_review as review


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class MotionWindowTests(unittest.TestCase):
    def test_last_source_frame_survives_both_transitions_at_minimum_scene_length(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source, edit, movie = (root / name for name in ("source.mp4", "edit.mp4", "master.mp4"))
        # Only native frame 48 has a pattern. Replaying frame 47 must fail the pixel check.
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=480x832:rate=16", "-frames:v", "49", "-vf",
                        "drawbox=color=black:t=fill:enable='lt(n,48)'", "-threads", "2",
                        "-preset", "ultrafast", str(source)], check=True, capture_output=True, timeout=30)
        recipe = {"pacing": "gentle"}
        lead = 18  # 0.75 s at 24 fps
        shot = dict(start_s=1, duration_s=(lead + 74)/24, motion_edit=str(edit))
        end = shot["start_s"] + shot["duration_s"]
        scenes = [dict(start_s=0, duration_s=1, movement="push_in"), shot,
                  dict(start_s=end, duration_s=1, end_s=end + 1, movement="pan_left")]
        window = shot["motion_window"] = render.motion_window(shot, recipe, 1)
        self.assertEqual(window, dict(start_frame=lead, frames=74, fps=24, tail_frame=lead + 72))
        render._join_motion([source], render.motion_seconds(scenes, recipe, 1), 180, 320, edit, offset=lead)
        art = root / "still.png"
        Image.new("RGB", (180, 320), "navy").save(art)
        with wave.open(str(root / "mix.wav"), "wb") as wav:
            wav.setparams((2, 2, 44100, 0, "NONE", ""))
            wav.writeframes(bytes(round((end + 1)*44100)*4))
        data = dict(width=180, height=320, recipe=recipe, account="douyin_ai", english=False,
                    cues=[], scenes=scenes)
        render.write_subtitles(root, data, True)
        self.assertTrue(render._picture([art, edit, art], scenes, ["fade", "wipeleft"], data,
                                        None, root, root, movie))
        proof = review._visible_tail(movie, source, shot, "douyin_ai")
        self.assertEqual((proof["source_frame"], proof["master_frame"], proof["visible"]), (48, 114, True))
        with self.assertRaisesRegex(ValueError, "master_tail_timing"):
            review._visible_tail(movie, source, dict(shot, motion_window=dict(window, tail_frame=89)), "douyin_ai")
        with self.assertRaisesRegex(ValueError, "master_tail_timing"):
            review._visible_tail(movie, source, dict(shot, duration_s=(lead+73)/24), "douyin_ai")
