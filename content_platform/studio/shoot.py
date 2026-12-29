"""Schedule two physical actions per film. No duration-driven continuation."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from . import control, gpu_worker, progress
from .gates import EnterprisePIIGate, PlatformComplianceGate
from .motion_review import _digest, review_motion


_REJECTIONS = {"keyframe_pose_rejected", "keyframe_relevance_low", "duplicate_keyframe"}


class FrameRejected(ValueError):
    """Only checked, negative evidence may request another frame."""

    def __init__(self, code, checks=None):
        if code not in _REJECTIONS:
            raise ValueError("invalid_pose_evidence")
        super().__init__(code)
        self.checks = checks or {}


_COMFY_FAILURES = {
    "gpu_budget_exhausted", "comfy_history_transport", "comfy_history_timeout", "comfy_history_mismatch",
    "comfy_view_transport", "comfy_view_timeout", "comfy_cancel_unconfirmed", "comfy_lease_interrupted",
    "comfy_request_rejected", "invalid_comfy_response", "oversize_comfy_response", "comfy_timeout",
    "comfy_output_mismatch", "unexpected_comfy_output_count", "comfy_upload_mismatch",
    "invalid_comfy_video", "invalid_comfy_image", "invalid_comfy_reference", "gpu_deadline",
}


_FRAME_FAILURES = {
    "keyframe_brief_oversize", "invalid_pose_source", "invalid_pose_evidence", "unverified_keyframe", "empty_keyframe",
    "keyframe_location", "vision_deadline", "vision_result_missing", "vision_transport_rejected",
    "oversized_vision_reply", "local_codex_vision_unavailable", "score_out_of_range_or_nonfinite",
    "actual_pixels_not_observed", "pixel_observation_fields_missing", "pixel_observation_subject_items_invalid",
} | {f"keyframe_{phase}_{cause}" for phase in ("relevance", "pose")
     for cause in ("timeout", "connection", "incomplete", "http_408", "http_429", "http_500",
                   "http_502", "http_503", "http_504")}


@dataclass
class Film:
    pack: dict
    draw: object
    frames: dict = field(default_factory=dict)
    accepted: dict = field(default_factory=dict)
    seconds: float = 0
    images: int = 0
    error: str = ""
    complete: bool = False

    def __post_init__(self):
        self.actions = [i for i, scene in enumerate(self.pack["scenes"]) if scene["i2v"]]
        if len(self.actions) != 2:
            raise ValueError("motion_quota")
        self.root = Path(self.pack["pack_dir"]) / "motion"
        self.root.mkdir()

    def result(self):
        if self.error or len(self.accepted) != 2:
            raise ValueError(self.error or "motion_rejected")
        for i, (path, proof) in self.accepted.items():
            self.pack["scenes"][i].update(motion_paths=[str(path)], motion_reviews=[proof])
        return 2, min(p["score"] for _, p in self.accepted.values())


def _attempt(gpu, film, index, number, feedback, *, event=None):
    scene = film.pack["scenes"][index]
    source = film.frames[index]
    path = film.root / f"shot_{index+1:02d}_take_{number:02d}.mp4"
    direction = scene["motion_prompt"]
    if feedback:
        direction += " Correct this same action only: " + feedback
    def verify_source():
        if (scene.get("start_pose_verified") is not True or source.resolve() != source
                or _digest(source) != scene.get("start_frame_sha256")):
            raise ValueError("unverified_keyframe")

    verify_source()
    gpu.motion(direction, source, path, wide=film.pack["aspect"] == "16:9",
               seed=(index+1)*10000 + number, negative_prompt=scene["negative_prompt"])
    verify_source()
    if event is not None:
        progress.emit("motion", state="rendered", **event)
    # Never append generation feedback to the frozen review brief. Reuse the
    # exact artifact for a transport retry. An actual veto cannot be resampled.
    control.check()
    proof = review_motion(gpu.config, path, scene)
    control.check()
    if proof.get("error") == "motion_review_unavailable":
        if event is not None:
            progress.emit("motion", state="review_retry", **event)
        proof = review_motion(gpu.config, path, scene)
        control.check()
    if proof.get("error"):
        raise ValueError("motion_review_failed")
    if event is not None:
        # Preserve rejected scores, never the original brief or free-form feedback.
        dimensions = proof.get("dimensions")
        if isinstance(dimensions, dict):
            event.update({k: dimensions.get(k) for k in ("anatomy", "action", "continuity")})
        event["score"] = proof.get("score")
    if proof["passed"] is True and 8.5 <= proof["score"] <= 10:
        proof["retries"] = number
        proof.pop("feedback", None)
        film.accepted[index] = path, proof
        return ""
    tip = proof.get("feedback")
    if (not isinstance(tip, str) or not tip.strip()
            or not EnterprisePIIGate(gpu.config.pii_blocklist_file).audit(tip).passed
            or not PlatformComplianceGate().audit(tip).passed):
        raise ValueError("motion_rejected")
    return tip[:240]


def run_rounds(gpu, films):
    """Reserve the first pass for every account before spending global retries."""
    actions = [(film, film.actions[slot]) for slot in range(2) for film in films]
    missing = {(id(f), i) for f, i in actions}
    pending = missing.copy()
    retries = 4
    budget = gpu_worker.RenderBudget(gpu)

    def execute(kind, film, index, number, feedback):
        nonlocal retries
        control.check()
        key = (id(film), index)
        if kind == "motion" and number and not retries:
            film.error = "motion_rejected"
            return
        live = {id(f) for f in films if not f.error}
        def needed(items):
            return sum(owner in live for owner, _ in items)

        if not budget.admit(needed(missing), needed(pending), kind, extra=bool(number)):
            # Do not let an optional redraw consume another account's first pass.
            if number and budget.admit(needed(missing), needed(pending), kind, extra=False):
                film.error = "gpu_budget_exhausted"
                return
            raise gpu_worker.Unavailable("gpu_budget_exhausted")
        # Protect the other first passes before the current shot can wait
        # on the reviewer. A repeat is already absent from the pending set.
        (missing if kind == "image" else pending).discard(key)
        timing = gpu_worker.ShotTiming(budget.reserve(needed(missing), needed(pending)))
        stage = "keyframe" if kind == "image" else "motion"
        if number and kind == "motion":
            retries -= 1
        event = dict(platform=film.pack.get("platform"), shot=film.actions.index(index) + 1, scene=index + 1,
                     attempt=number + 1, redraws_used=4 - retries, total=len(actions))
        if kind == "image":
            event["keyframe_redraws_used"] = number
        progress.emit(stage, state="started", **event)
        count = gpu.images
        start = time.monotonic()
        token = gpu_worker.SHOT.set(timing)
        try:
            if kind == "image":
                options = {"feedback": feedback} if isinstance(feedback, dict) else {}
                frame = film.draw(gpu, index, number, film.frames, **options)
                control.check()
                if frame is None:
                    return "pose"
                relevance = film.pack["scenes"][index].get("relevance")
                if type(relevance) in (float, int) and .85 <= relevance <= 1:
                    event.update(relevance=relevance, relevance_verified=True)
                film.frames[index] = frame
            else:
                return _attempt(gpu, film, index, number, feedback, event=event)
        except FrameRejected as exc:
            event.update(exc.checks, error=str(exc))
            return {"reason": str(exc), **exc.checks}
        except control.Cancelled:
            event["error"] = "cancel_requested"
            raise
        except gpu_worker.Unavailable as exc:
            event["error"] = str(exc)
            raise
        except Exception as exc:
            code = str(exc) if isinstance(exc, (ValueError, RuntimeError, TimeoutError)) else ""
            if code.startswith("comfy_transport_"):
                code = "comfy_transport_failed"
            known = code in _COMFY_FAILURES or code in {
                "motion_review_failed", "motion_rejected", "keyframe_pose_rejected",
                "unverified_keyframe", "comfy_transport_failed",
            }
            if kind == "image":
                film.error = code if known or code in _FRAME_FAILURES else "keyframe_failed"
            else:
                film.error = code if known else "motion_unavailable"
        finally:
            gpu_worker.SHOT.reset(token)
            elapsed = time.monotonic() - start
            for field in gpu_worker.PHASES:
                film.pack[field] = round(film.pack.get(field, 0) + getattr(timing, field), 3)
            budget.record(kind, elapsed, timing)
            film.seconds += elapsed
            film.images += gpu.images - count
            accepted = film.frames if kind == "image" else film.accepted
            event["completed"] = sum(len(f.frames if kind == "image" else f.accepted) for f in films)
            event.update({k: round(getattr(timing, k), 3) for k in gpu_worker.PHASES})
            if film.error:
                event["error"] = film.error
            failed = "error" in event and event["error"] not in _REJECTIONS
            state = "passed" if index in accepted else "failed" if failed else "rejected"
            progress.emit(stage, state="cancelled" if event.get("error") == "cancel_requested" else state, **event)

    try:
        if not gpu.client:
            raise gpu_worker.Unavailable(gpu.reason or "motion_unavailable")
        for kind in ("image", "motion"):
            queue = deque((film, index, 0, "") for film, index in actions)
            while queue:
                film, index, number, feedback = queue.popleft()
                if film.error:
                    continue
                note = execute(kind, film, index, number, feedback)
                if not note:
                    continue
                # The two per-shot redraws start fresh when moving from stills to motion.
                if number < 2:
                    queue.append((film, index, number+1, note))
                elif isinstance(note, dict):
                    film.error = note["reason"]
                else:
                    film.error = "keyframe_pose_rejected" if kind == "image" else "motion_rejected"
    except gpu_worker.Unavailable as exc:
        control.check()
        if gpu.client:
            progress.emit("gpu", state="blocked", error=gpu.reason or str(exc))
        for film in films:
            if not film.error and len(film.accepted) != 2:
                film.error = gpu.reason or str(exc)
    finally:
        for film in films:
            film.complete = True
