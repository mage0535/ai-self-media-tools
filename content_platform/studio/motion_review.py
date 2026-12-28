"""Audit actual decoded Wan clips, binding each decision to its pixels and spoken line."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
from fractions import Fraction
from pathlib import Path

from . import poster
from .gates import EnterprisePIIGate
from .runtime import assert_in_workspace, atomic_write_bytes

_DIMENSIONS = ("anatomy", "action", "continuity")
_CRITERIA = ("natural_anatomy", "matches_action", "consistent_identity")
_INSTRUCTION = (
    "This is a left-to-right contact sheet of the actual FIRST, MIDDLE, LAST frames of one action clip. "
    "Check for extra limbs or fingers, distorted faces, broken joints and unstable shapes. "
    "A visible physical action must fit both the spoken line and the direction. A camera move over "
    "a frozen subject does not qualify. Check identities, clothing, style, environment and continuity. "
    "Reject unreadable evidence, deformations or unsupported claims of action. "
    "Report image_observed, natural_anatomy, matches_action and consistent_identity as booleans. "
    "Give dimensions as an object with anatomy, action, continuity (numbers 0 to 10, 8.5 is production "
    "quality). Include feedback as one specific, short corrective direction in English."
)


def _scene_hash(scene):
    # Retry directions can vary between parts. All must illustrate the same approved line and scene.
    values = [scene.get("scene"), scene["narration"], scene.get("keyframe_prompt", "")]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _frames(path):
    """Decode exact frame indices. A mislabeled, short, frozen or low-resolution file cannot pass."""
    from PIL import Image, ImageChops, ImageStat

    source = ["-protocol_whitelist", "file", "-f", "mov", "-i", str(path)]
    probe = subprocess.run(["ffprobe", "-v", "error", *source, "-of", "json", "-show_entries",
                            "stream=codec_type,width,height,nb_frames,avg_frame_rate,duration"],
                           check=True, capture_output=True, timeout=20)
    stream, = json.loads(probe.stdout)["streams"]
    w, h = stream["width"], stream["height"]
    count, rate = int(stream["nb_frames"]), Fraction(stream["avg_frame_rate"])
    if (stream["codec_type"] != "video" or sorted((w, h)) != [720, 1280] or not 16 <= rate <= 60
            or not 5 <= count / rate <= Fraction(41, 8)
            or abs(float(stream["duration"]) - float(count / rate)) > .01):
        raise ValueError("motion_format")
    # Scale each frame independently, then compare and display in strict chronological order.
    indices = [0, count // 2, count - 1]
    selected = "+".join(f"eq(n,{n})" for n in indices)
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", *source,
         "-vf", f"select='{selected}',scale={w*5//8}:{h*5//8},tile=3x1:nb_frames=3",
         "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
        capture_output=True, check=True, timeout=45)
    with Image.open(io.BytesIO(result.stdout), formats=("PNG",)) as strip:
        width, height = w*5//8, h*5//8
        if strip.size != (width*3, height):
            raise ValueError("motion_decode")
        stills = [strip.crop((i*width, 0, (i+1)*width, height)).convert("L") for i in range(3)]
        if (any(ImageStat.Stat(frame).stddev[0] < 6 for frame in stills)
                or any(ImageStat.Stat(ImageChops.difference(a, b)).mean[0] < 1 for a, b in zip(stills, stills[1:]))):
            raise ValueError("motion_static")
    return result.stdout, dict(indices=indices, width=w, height=h, fps=float(rate), duration_s=float(count / rate))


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
        pixels, info = _frames(path)
        strip = atomic_write_bytes(path.with_suffix(".triptych.png"), pixels)
        context = json.dumps({"spoken_line": line[:500], "direction": direction[:1100]}, ensure_ascii=False)
        reply = poster._visual(config, strip, _INSTRUCTION, context)
        dimensions = {k: reply["dimensions"][k] for k in _DIMENSIONS}
        score = _score(dimensions)
        if _digest(path) != original or strip.read_bytes() != pixels:
            raise ValueError("motion_changed")
        feedback = reply.get("feedback")
        return dict(info, model=poster._MODEL, sha256=original, strip_sha256=hashlib.sha256(pixels).hexdigest(),
                    scene_sha256=_scene_hash(scene), image_observed=reply.get("image_observed") is True,
                    score=score, passed=_qualifies(reply), dimensions=dimensions,
                    feedback=pii.redact(feedback)[:300] if isinstance(feedback, str) else "",
                    **{k: reply.get(k) is True for k in _CRITERIA})
    except Exception:
        # A transport exception can contain credential-bearing URLs; never forward its raw message.
        return dict(passed=False, score=0, feedback="", error="motion_review_unavailable")


def approved_clips(root, scene, wide):
    """Re-open the source, not just an in-memory pass flag, before rendering and before archiving."""
    paths = scene.get("motion_paths") or ([scene["motion_path"]] if scene.get("motion_path") else [])
    reviews = scene.get("motion_reviews") or []
    if not paths or len(paths) != len(reviews):
        raise ValueError("motion_proof_missing")
    clips = []
    for raw, proof in zip(paths, reviews, strict=True):
        src = Path(raw)
        strip = src.with_suffix(".triptych.png")
        if (src.parent != root / "motion" or src.resolve() != src or strip.resolve() != strip
                or src.suffix != ".mp4" or not src.is_file() or not strip.is_file()
                or proof.get("passed") is not True or proof.get("model") != poster._MODEL
                or proof.get("score") != _score(proof["dimensions"]) or not _qualifies(proof)
                or (proof["width"], proof["height"]) != ((1280, 720) if wide else (720, 1280))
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
    if platform in {"douyin_ai", "shipinhao", "bilibili"}:
        expected = {0, 1, n - 2}
    else:
        expected = set(range(n))
    if (actual != expected or n not in ((5, 6) if platform == "bilibili" else (4, 5))
            or any(s.get("i2v") is not (i in expected) for i, s in enumerate(scenes))):
        raise ValueError("motion_plan_incomplete")
    return expected
