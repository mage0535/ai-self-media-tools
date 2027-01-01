"""Audit actual decoded Wan clips, binding each decision to its pixels and spoken line."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
from pathlib import Path

from .accounts import VIDEO
from . import poster
from .comfy_client import WAN_FPS, WAN_FRAMES, WAN_SIZE, wan_stream
from .gates import EnterprisePIIGate
from .runtime import assert_in_workspace, atomic_write_bytes

_DIMENSIONS = ("anatomy", "action", "continuity")
_CRITERIA = ("natural_anatomy", "matches_action", "consistent_identity")
_SAMPLE_STEP = (WAN_FRAMES - 1) // 8
_UNIFORM = range(0, WAN_FRAMES, _SAMPLE_STEP)
_PRIMARY = _UNIFORM[::4]
_INSTRUCTION = (
    "This is a left-to-right contact sheet of the actual FIRST, MIDDLE, LAST frames of one action clip. "
    "These are always frames 0, 24 and 48 at 16 fps (0, 1.5, 3 seconds). "
    "Use only the frozen main action as the motion target. "
    "Check for extra limbs or fingers, distorted faces, broken joints and unstable shapes. "
    "Score action on physical execution. Frame 0 must show the exact starting pose. "
    "{midpoint} "
    "Frame 48 must show the specified stable final pose. Reject visible reversal, return, "
    "drift, flicker, deformation, a static slide or a camera move over a frozen subject. Do not infer unseen motion. "
    "Remotion adds charts, text and software interfaces later. "
    "Do not score their absence in the live-action plate against the action. "
    "Check identities, clothing, style, environment and continuity. "
    "Reject unreadable evidence, deformations or unsupported claims of action. "
    "Report image_observed, natural_anatomy, matches_action and consistent_identity as booleans. "
    "Give dimensions as an object with anatomy, action, continuity (numbers 0 to 10, 8.5 is production "
    "quality). Include feedback as one specific, short corrective direction in English."
)


def _instruction(scene):
    motion = scene.get("motion") or {}
    subject = motion.get("prop_id")
    if subject not in ("person", "pet"):
        return _INSTRUCTION.format(
            midpoint="Frame 24 must show a distinct intermediate pose progressing toward the target.") + (
            " Verify the exact initial prop placement, intermediate displacement relative to the set, "
            "and agreement with the spoken gesture and object. Surface moves require visible contact "
            "and a supported stop.")
    if subject == "pet":
        cue = ("Track the animal's head angle and muzzle relative to its neck and body. Check species, "
               "markings, ears and eyes for continuity. Reject forced movement or distress.")
    elif motion.get("action") == "lean_forward":
        cue = "Track forward inclination of the torso and shoulders against the fixed scene. Reject zoom alone."
    elif motion.get("action") == "open_palm":
        cue = ("Verify one natural open-palm gesture with a coherent arm, wrist and hand. "
               "Reject repeated waving, doubled hands and malformed fingers.")
    else:
        cue = "Track head orientation using the nose, jaw and gaze relative to the shoulders. A blink is insufficient."
    midpoint = (
        "Frame 24 must show clear progress toward the target or a substantially completed movement. "
        "Allow natural ease-out. A turn can reach the target by 1.5 seconds and settle into steady "
        "eye contact by the end. Coherent shoulder or body follow-through that settles with the "
        "same movement is natural. Neither early arrival nor that adjustment alone reduces action "
        "or continuity. Require visible subject motion and a stable finish. Reject a substitute "
        "gesture, overshoot and return, jerks, flicker, distorted hands or faces, and identity drift."
    )
    return _INSTRUCTION.format(midpoint=midpoint) + (
        " Judge the single natural subject movement. The spoken line gives context. Reject contradictions "
        "without requiring literal narration of the gesture. Object movement is not part of this shot. "
        "Reject added handling, unrelated gestures, pseudo-text, ghosting or abrupt pose changes. Limit feedback to this movement. " + cue)


def _scene_hash(scene):
    # Corrections are generation-only. Bind the decision to the original direction.
    values = [scene.get("scene"), scene["narration"], scene.get("keyframe_prompt", ""),
              scene["motion_prompt"], scene.get("anchor"), scene.get("action"),
              scene.get("start_pose_verified"), scene.get("start_frame_sha256")]
    if "motion_mode" in scene:
        values.append(scene["motion_mode"])
    if (scene.get("motion") or {}).get("prop_id") in ("person", "pet"):
        values.append(sorted(scene["motion"].items()))
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _frames(path):
    """Decode exact frame indices. A mislabeled, short, frozen or low-resolution file cannot pass."""
    from PIL import Image, ImageChops, ImageStat

    source = ["-protocol_whitelist", "file", "-f", "mov", "-i", str(path)]
    probe = subprocess.run(["ffprobe", "-v", "error", *source, "-count_frames", "-of", "json", "-show_streams"],
                           check=True, capture_output=True, timeout=20)
    stream, = json.loads(probe.stdout)["streams"]
    w, h = stream["width"], stream["height"]
    if probe.stderr or not wan_stream(stream, (w, h)):
        raise ValueError("motion_format")
    indices, uniform = list(_PRIMARY), list(_UNIFORM)
    # Use all nine evenly spaced samples for diagnostic checks. Never substitute them for a failed primary frame.
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", *source,
         "-vf", f"select='not(mod(n,{_SAMPLE_STEP}))'", "-fps_mode", "passthrough", "-frames:v", str(len(uniform)),
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True, timeout=45)
    stride = w * h * 3
    if result.stderr or len(result.stdout) != stride * len(uniform):
        raise ValueError("motion_decode")
    strip = Image.new("RGB", (w*3, h))
    samples = []
    for pos, frame_no in enumerate(uniform):
        rgb = Image.frombytes("RGB", (w, h), result.stdout[pos*stride:(pos+1)*stride])
        if frame_no in indices:
            strip.paste(rgb, (indices.index(frame_no)*w, 0))
        samples.append(rgb.convert("L"))

    def delta(a, b):
        return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]

    if (any(ImageStat.Stat(sample).stddev[0] < 6 for sample in samples)
            or min(delta(samples[0], samples[4]), delta(samples[4], samples[8])) < 1):
        raise ValueError("motion_static")
    deltas = [round(delta(a, b), 3) for a, b in zip(samples, samples[1:])]
    buffer = io.BytesIO()
    strip.save(buffer, "PNG")
    return buffer.getvalue(), dict(indices=indices, width=w, height=h, fps=WAN_FPS, frames=WAN_FRAMES,
                                   duration_s=WAN_FRAMES / WAN_FPS, uniform_indices=uniform, uniform_delta=deltas)


def _score(dimensions):
    values = [dimensions[k] for k in _DIMENSIONS]
    if any(type(v) not in (float, int) or not 0 <= v <= 10 for v in values):
        raise ValueError("invalid_motion_scores")
    return round(sum(values)/len(values), 2)


def _qualifies(data):
    return (data.get("image_observed") is True and all(data.get(k) is True for k in _CRITERIA)
            and min(data["dimensions"][k] for k in _DIMENSIONS) >= 8.5)


def review_context(scene):
    direction, motion = scene["motion_prompt"].strip(), scene.get("motion") or {}
    if motion.get("prop_id") in ("person", "pet"):
        # The full generation prompt remains bound by _scene_hash. Its
        # timing cues are not extra pose requirements for the reviewer.
        direction = {k: motion[k] for k in ("prop_id", "action", "start_state", "end_state")}
        if not all(isinstance(v, str) and v.strip() for v in direction.values()):
            raise ValueError("motion_brief")
    return poster.check_context(json.dumps({"spoken_line": scene["narration"].strip(), "direction": direction},
                                           ensure_ascii=False), "motion_brief")


def review_motion(config, path, scene):
    """Return a closed rejection on transport, decoding or scoring errors. The caller owns retries."""
    try:
        path = Path(path)
        if (assert_in_workspace(path, config) != path or path.suffix.lower() != ".mp4"
                or not path.is_file() or not 0 < path.stat().st_size < 256 * 1024**2):
            raise ValueError("motion_path")
        pii = EnterprisePIIGate(config.pii_blocklist_file)
        line, direction = scene["narration"].strip(), scene["motion_prompt"].strip()
        if not line or not direction or not pii.audit(line + "\n" + direction).passed:
            raise ValueError("motion_brief")
        original = _digest(path)
        brief = _scene_hash(scene)
        pixels, info = _frames(path)
        strip = atomic_write_bytes(path.with_suffix(".triptych.png"), pixels)
        context = review_context(scene)
        if not pii.audit(context).passed:
            raise ValueError("motion_brief")
        try:
            reply = poster._visual(config, strip, _instruction(scene), context)
        except (TimeoutError, ConnectionError, poster.TransientVisionError):
            # The transport layer normally retries internally. Only an unhandled
            # network interruption can ask the caller to re-read these same pixels.
            if _digest(path) == original and _scene_hash(scene) == brief and strip.read_bytes() == pixels:
                return dict(passed=False, score=0, feedback="", error="motion_review_unavailable",
                            sha256=original, scene_sha256=brief, strip_sha256=hashlib.sha256(pixels).hexdigest())
            raise ValueError("motion_changed") from None
        dimensions = {k: reply["dimensions"][k] for k in _DIMENSIONS}
        score = _score(dimensions)
        if _digest(path) != original or strip.read_bytes() != pixels or _scene_hash(scene) != brief:
            raise ValueError("motion_changed")
        feedback = reply.get("feedback")
        return dict(info, model=poster._MODEL, sha256=original, strip_sha256=hashlib.sha256(pixels).hexdigest(),
                    scene_sha256=brief, image_observed=reply.get("image_observed") is True,
                    start_frame_sha256=scene.get("start_frame_sha256"),
                    start_pose_verified=scene.get("start_pose_verified") is True,
                    score=score, passed=_qualifies(reply), dimensions=dimensions,
                    feedback=pii.redact(feedback)[:300] if isinstance(feedback, str) else "",
                    **{k: reply.get(k) is True for k in _CRITERIA})
    except Exception:
        # Invalid evidence or exhausted internal retries are terminal.
        return dict(passed=False, score=0, feedback="", error="motion_review_failed")


def verified_motion(proof):
    """An average alone never substitutes for the three actual observations."""
    return (proof.get("passed") is True and proof.get("model") == poster._MODEL
            and proof.get("score") == _score(proof["dimensions"]) and _qualifies(proof)
            and proof.get("indices") == list(_PRIMARY) and proof.get("fps") == WAN_FPS
            and proof.get("frames") == WAN_FRAMES and proof.get("duration_s") == WAN_FRAMES / WAN_FPS
            and proof.get("uniform_indices") == list(_UNIFORM)
            and len(proof.get("uniform_delta", [])) == 8
            and all(re.fullmatch("[a-f0-9]{64}", proof.get(k, "")) for k in (
                "sha256", "strip_sha256", "scene_sha256")))


def approved_clips(root, scene, wide):
    """Re-open the source, not just an in-memory pass flag, before rendering and before archiving."""
    paths = scene.get("motion_paths") or ([scene["motion_path"]] if scene.get("motion_path") else [])
    reviews = scene.get("motion_reviews") or []
    if len(paths) != 1 or len(reviews) != 1 or (scene.get("motion_path") and scene.get("motion_paths")):
        raise ValueError("motion_proof_missing")
    clips = []
    for raw, proof in zip(paths, reviews, strict=True):
        src = Path(raw)
        strip = src.with_suffix(".triptych.png")
        if (src.parent != root / "motion" or src.resolve() != src or strip.resolve() != strip
                or src.suffix != ".mp4" or not src.is_file() or not strip.is_file()
                or not verified_motion(proof)
                or (proof["width"], proof["height"]) != (WAN_SIZE[::-1] if wide else WAN_SIZE)
                or proof.get("start_frame_sha256") != scene.get("start_frame_sha256")
                or proof.get("start_pose_verified") is not (scene.get("start_pose_verified") is True)
                or _scene_hash(scene) != proof.get("scene_sha256")
                or _digest(src) != proof.get("sha256") or _digest(strip) != proof.get("strip_sha256")):
            raise ValueError("motion_proof_invalid")
        clips.append(src)
    return clips


def required_shots(platform, mode="acceptance"):
    """Unmarked, pre-policy material remains subject to the two-shot contract."""
    if mode not in ("daily", "acceptance"):
        raise ValueError("motion_mode_invalid")
    return 2 if platform == "bilibili" or mode == "acceptance" else 1


def planned_indices(platform, scenes, mode=None):
    """The plan determines the count, independently of which files survived."""
    if mode is None:
        mode = scenes[0].get("motion_mode", "acceptance")
    if any(s.get("motion_mode", "acceptance") != mode for s in scenes):
        raise ValueError("motion_mode_mismatch")
    if mode == "daily" and platform != "bilibili" and len(scenes) != 5:
        raise ValueError("motion_plan_incomplete")
    return {0, len(scenes) - 2} if required_shots(platform, mode) == 2 else {0}


def motion_indices(platform, scenes, *, mode=None):
    """A fallback contains no Wan clips. A partially rendered Wan plan must never pass as complete."""
    actual = {i for i, scene in enumerate(scenes)
              if any(scene.get(k) for k in ("motion_paths", "motion_path", "motion_reviews", "motion_edit"))}
    from .visual_sync import DEMO
    if any(s.get("board", {}).get("route") == DEMO for s in scenes):
        if (platform not in VIDEO or actual
                or any(s.get("i2v") is not False or s.get("board", {}).get("route") != DEMO for s in scenes)):
            raise ValueError("motion_plan_incomplete")
        return set()
    if not actual:
        if any("motion_mode" in scene for scene in scenes):
            raise ValueError("motion_plan_incomplete")
        return set()
    n = len(scenes)
    expected = planned_indices(platform, scenes, mode)
    if (actual != expected or n not in ((5, 6) if platform == "bilibili" else (4, 5))
            or any(s.get("i2v") is not (i in expected) for i, s in enumerate(scenes))
            or any("motion_mode" in scenes[i] and len(scenes[i].get("motion_paths", [])) != 1 for i in expected)
            or any(len(scenes[i].get("motion_reviews", [])) != 1
                   or len(scenes[i].get("motion_paths", [])) > 1 for i in expected)):
        raise ValueError("motion_plan_incomplete")
    return expected


def valid_manifest(platform, evidence):
    """Bind the delivered minimum score and shot count to portable evidence."""
    from .visual_sync import DEMO, verified, demo_metrics
    if evidence.get("render_backend") == DEMO:
        return demo_metrics(platform, evidence) and verified(platform, evidence)
    if "visual_sync" in evidence and not verified(platform, evidence):
        return False
    mode = evidence["motion_mode"]
    count = required_shots(platform, mode)
    rows = evidence["scene_manifest"]["scenes"]
    if len(rows) not in ((5, 6) if platform == "bilibili" else (5,) if count == 1 else (4, 5)):
        return False
    expected = {0, len(rows)-2} if count == 2 else {0}
    scores = {}
    for i, row in enumerate(rows):
        clips = row["motion"].get("clips", [])
        if len(clips) != int(i in expected):
            return False
        for proof in clips:
            name = f"evidence/shot_{i+1:02d}_01.triptych.png"
            if (not verified_motion(proof) or proof.get("start_pose_verified") is not True
                    or (proof["width"], proof["height"]) != (WAN_SIZE[::-1] if VIDEO[platform].landscape else WAN_SIZE)
                    or not re.fullmatch("[a-f0-9]{64}", proof["start_frame_sha256"])
                    or proof.get("strip") != name or evidence["files"].get(name) != proof["strip_sha256"]):
                return False
            scores[proof["sha256"]] = proof["score"]
    return (len(scores) == count == evidence["i2v_shots_count"]
            and min(scores.values()) == evidence["vlm_motion_score"])
