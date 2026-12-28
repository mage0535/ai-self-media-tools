"""Generate a complete motion set before attaching any clip to the edit."""
import math
import subprocess
from pathlib import Path

from .cinema_render import motion_seconds
from .director import motion_for_part
from .gates import EnterprisePIIGate, PlatformComplianceGate
from .motion_review import review_motion
from .runtime import atomic_write_bytes


def _next_frame(clip):
    # At 16 fps the last frame starts 62.5 ms before EOF. Reverse only the
    # decoded tail so the continuation gets the exact last frame at native size.
    result = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror", "-sseof", "-0.5",
                             "-i", str(clip), "-vf", "reverse", "-frames:v", "1",
                             "-c:v", "png", "-f", "image2pipe", "-"],
                            timeout=15, check=True, capture_output=True)
    if not result.stdout.startswith(b"\x89PNG"):
        raise ValueError("missing_end_frame")
    return atomic_write_bytes(clip.with_suffix(".end.png"), result.stdout)


def directed_clips(gpu, pack, frames):
    scenes, recipe = pack["scenes"], pack["visual_recipe"]
    folder = Path(pack["pack_dir"]) / "motion"
    folder.mkdir()
    pending = []
    for i, (scene, keyframe) in enumerate(zip(scenes, frames, strict=True)):
        if not scene["i2v"]:
            continue
        count = math.ceil(motion_seconds(scenes, recipe, i) / 5)
        source = keyframe
        clips, reviews = [], []
        for part in range(count):
            path = folder / f"shot_{i + 1:02d}_{part + 1:02d}.mp4"
            initial = motion_for_part(scene, part, count)
            direction = initial
            for attempt in range(3):
                gpu.motion(direction, source, path, wide=pack["aspect"] == "16:9",
                           seed=(i + 1) * 10000 + part * 10 + attempt,
                           negative_prompt=scene["negative_prompt"])
                proof = review_motion(gpu.config, path, {**scene, "motion_prompt": direction})
                if proof["passed"] and 8.5 <= proof["score"] <= 10:
                    proof["retries"] = attempt
                    proof.pop("feedback", None)
                    reviews.append(proof)
                    clips.append(str(path))
                    break
                feedback = proof.get("feedback", "")
                if (not feedback or not EnterprisePIIGate(gpu.config.pii_blocklist_file).audit(feedback).passed
                        or not PlatformComplianceGate().audit(feedback).passed):
                    raise ValueError("motion_rejected")
                direction = initial + " Correct the physical action only: " + feedback[:240]
            else:
                raise ValueError("motion_rejected")
            if part + 1 < count:
                source = _next_frame(path)
        pending.append((scene, clips, reviews))
    score = min(r["score"] for _, _, results in pending for r in results)
    for scene, paths, reviews in pending:
        scene.update(motion_paths=paths, motion_reviews=reviews)
    return len(pending), score
