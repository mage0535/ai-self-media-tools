"""Audit actual decoded Wan clips, binding each decision to its pixels and spoken line."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
from pathlib import Path

from . import poster
from .comfy_client import WAN_FPS, WAN_FRAMES, WAN_SIZE, wan_stream
from .gates import EnterprisePIIGate
from .runtime import assert_in_workspace, atomic_write_bytes

_DIMENSIONS = ("anatomy", "action", "continuity")
_CRITERIA = ("natural_anatomy", "matches_action", "consistent_identity")
_INSTRUCTION = (
    "This is a left-to-right contact sheet of the actual FIRST, MIDDLE, LAST frames of one action clip. "
    "These are always frames 0, 32 and 64 at 16 fps (0, 2, 4 seconds). Inspect the visible pose, "
    "prop and displacement at each instant. Use only the frozen main action as the motion target. "
    "Check for extra limbs or fingers, distorted faces, broken joints and unstable shapes. "
    "A visible physical action must fit both the spoken line and the direction. A camera move over "
    "a frozen subject does not qualify. Check identities, clothing, style, environment and continuity. "
    "Reject unreadable evidence, deformations or unsupported claims of action. "
    "Report image_observed, natural_anatomy, matches_action and consistent_identity as booleans. "
    "Give dimensions as an object with anatomy, action, continuity (numbers 0 to 10, 8.5 is production "
    "quality). Include feedback as one specific, short corrective direction in English."
)


def _scene_hash(scene):
    # Corrections are generation-only. Bind the decision to the original direction.
    values = [scene.get("scene"), scene["narration"], scene.get("keyframe_prompt", ""),
              scene["motion_prompt"], scene.get("anchor"), scene.get("action"),
              scene.get("start_pose_verified"), scene.get("start_frame_sha256")]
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
    indices, uniform = [0, 32, 64], list(range(0, WAN_FRAMES, 8))
    # Use every eighth frame for diagnostic checks. Never substitute them for a failed primary frame.
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", *source,
         "-vf", "select='not(mod(n,8))'", "-fps_mode", "passthrough", "-frames:v", str(len(uniform)),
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
        context = json.dumps({"spoken_line": line, "direction": direction}, ensure_ascii=False)
        if len(context) > 1800:
            raise ValueError("motion_brief")
        try:
            reply = poster._visual(config, strip, _INSTRUCTION, context)
        except (TimeoutError, ConnectionError):
            # The transport layer normally retries internally. Only an unhandled
            # network interruption can ask the caller to re-read these same pixels.
            if _digest(path) == original and _scene_hash(scene) == brief and strip.read_bytes() == pixels:
                return dict(passed=False, score=0, feedback="", error="motion_review_unavailable")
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
                or proof.get("passed") is not True or proof.get("model") != poster._MODEL
                or proof.get("score") != _score(proof["dimensions"]) or not _qualifies(proof)
                or (proof["width"], proof["height"]) != (WAN_SIZE[::-1] if wide else WAN_SIZE)
                or proof.get("indices") != [0, 32, 64] or proof.get("fps") != WAN_FPS
                or proof.get("frames") != WAN_FRAMES or proof.get("duration_s") != WAN_FRAMES / WAN_FPS
                or proof.get("uniform_indices") != list(range(0, WAN_FRAMES, 8))
                or len(proof.get("uniform_delta", [])) != 8
                or proof.get("start_frame_sha256") != scene.get("start_frame_sha256")
                or proof.get("start_pose_verified") is not (scene.get("start_pose_verified") is True)
                or _scene_hash(scene) != proof.get("scene_sha256")
                or _digest(src) != proof.get("sha256") or _digest(strip) != proof.get("strip_sha256")):
            raise ValueError("motion_proof_invalid")
        clips.append(src)
    return clips


def motion_indices(platform, scenes):
    """A fallback contains no Wan clips. A partially rendered Wan plan must never pass as complete."""
    actual = {i for i, scene in enumerate(scenes)
              if any(scene.get(k) for k in ("motion_paths", "motion_path", "motion_reviews", "motion_edit"))}
    if not actual:
        return set()
    n = len(scenes)
    expected = {0, n - 2}
    if (actual != expected or n not in ((5, 6) if platform == "bilibili" else (4, 5))
            or any(s.get("i2v") is not (i in expected) for i, s in enumerate(scenes))
            or any(len(scenes[i].get("motion_reviews", [])) != 1
                   or len(scenes[i].get("motion_paths", [])) > 1 for i in expected)):
        raise ValueError("motion_plan_incomplete")
    return expected
