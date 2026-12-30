"""One GPU producer and bounded, read-only reviewers sharing one lease."""
from __future__ import annotations

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import control, gpu_worker, progress
from .director import pose_reason
from .gates import EnterprisePIIGate, PlatformComplianceGate
from .motion_review import _digest, _scene_hash, planned_indices, required_shots, review_motion, verified_motion


_REJECTIONS = {"keyframe_pose_rejected", "keyframe_relevance_low", "duplicate_keyframe"}


class FrameRejected(ValueError):
    """Only checked, negative evidence may request another frame."""

    def __init__(self, code, checks=None):
        if code not in _REJECTIONS:
            raise ValueError("invalid_pose_evidence")
        super().__init__(code)
        flags = ("relevance_verified", "subject_matches", "prop_visible", "no_pseudo_text", "anatomy_ok",
                 "pose_matches", "prop_matches", "room_to_move", "target_pending")
        details = checks or {}
        self.checks = {k: details[k] for k in flags if type(details.get(k)) is bool}
        if self.checks.get("pose_matches") is False:
            self.checks["pose_reason"] = pose_reason(details.get("pose_reason"))
        if type(details.get("relevance")) in (int, float) and 0 <= details["relevance"] <= 1:
            self.checks["relevance"] = details["relevance"]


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


@dataclass(frozen=True)
class PendingFrame:
    """A rendered artifact whose remaining work never calls a GPU endpoint."""
    review: object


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
        platform = self.pack.get("platform")
        mode = self.pack.get("motion_mode", "acceptance")
        if (len(self.actions) != required_shots(platform, mode)
                or ("motion_mode" in self.pack and
                    set(self.actions) != planned_indices(platform, self.pack["scenes"], mode))):
            raise ValueError("motion_quota")
        self.root = Path(self.pack["pack_dir"]) / "motion"
        self.root.mkdir()

    def result(self):
        if self.error or set(self.accepted) != set(self.actions):
            raise ValueError(self.error or "motion_rejected")
        for i, (path, proof) in self.accepted.items():
            self.pack["scenes"][i].update(motion_paths=[str(path)], motion_reviews=[proof])
        return len(self.actions), min(p["score"] for _, p in self.accepted.values())


def _attempt(gpu, film, index, number, feedback, *, event=None, defer=False):
    scene = film.pack["scenes"][index]
    source = film.frames[index]
    path = film.root / f"shot_{index+1:02d}_take_{number:02d}.mp4"
    direction = scene["motion_prompt"]
    if feedback:
        motion = scene.get("motion") or {}
        if motion.get("prop_id") == "person" and motion.get("action") == "turn_head":
            # Redraw cues affect generation only. Review the frozen scene.
            if number == 1:
                cue = "Finish the turn looking straight into the lens with both eyes. "
            elif number == 2:
                cue = "End fully front-facing. Both eyes settle on the center of the camera lens. "
            else:
                cue = "Final hold: face the viewer head-on, both eyes fixed on the lens until the last frame. "
            direction = cue + direction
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
    def review():
        control.check()
        proof = review_motion(gpu.config, path, scene)
        control.check()
        if proof.get("error") == "motion_review_unavailable":
            if event is not None:
                progress.emit("motion", state="review_retry", **event)
            # Recheck the original artifact and brief between attempts too.
            verify_source()
            if "sha256" in proof and (_digest(path) != proof["sha256"]
                    or _scene_hash(scene) != proof["scene_sha256"]
                    or _digest(path.with_suffix(".triptych.png")) != proof["strip_sha256"]):
                raise ValueError("motion_review_failed")
            if isinstance(gpu, gpu_worker.Session):
                gpu._live()
            retry = review_motion(gpu.config, path, scene)
            control.check()
            if "sha256" in proof and any(retry.get(k) != proof[k] for k in (
                    "sha256", "scene_sha256", "strip_sha256")):
                raise ValueError("motion_review_failed")
            proof = retry
        verify_source()
        return path, proof

    if defer:
        return PendingFrame(review)
    return _decide(gpu, film, index, number, event, *review())


def _decide(gpu, film, index, number, event, path, proof):
    if proof.get("error"):
        raise ValueError("motion_review_failed")
    if event is not None:
        # Preserve rejected scores, never the original brief or free-form feedback.
        dimensions = proof.get("dimensions")
        if isinstance(dimensions, dict):
            event.update({k: dimensions.get(k) for k in ("anatomy", "action", "continuity")})
        event["score"] = proof.get("score")
    if proof["passed"] is True and 8.5 <= proof["score"] <= 10:
        if "motion_mode" in film.pack:
            scene = film.pack["scenes"][index]
            if (not verified_motion(proof) or proof["sha256"] != _digest(path)
                    or proof["strip_sha256"] != _digest(path.with_suffix(".triptych.png"))
                    or proof["scene_sha256"] != _scene_hash(scene)
                    or proof.get("start_pose_verified") is not True
                    or proof.get("start_frame_sha256") != scene["start_frame_sha256"]):
                raise ValueError("motion_review_failed")
        proof["retries"] = number
        proof.pop("feedback", None)
        from .wave_receipts import save
        film.accepted[index] = path, proof
        try:
            save(film, index)
        except Exception:
            film.accepted.pop(index)
            control.require_reconcile("motion_receipt_unconfirmed")
            raise
        return ""
    tip = proof.get("feedback")
    if (not isinstance(tip, str) or not tip.strip()
            or not EnterprisePIIGate(gpu.config.pii_blocklist_file).audit(tip).passed
            or not PlatformComplianceGate().audit(tip).passed):
        raise ValueError("motion_rejected")
    return tip[:240]


def run_rounds(gpu, films, *, pipeline=True):
    """Reserve the first pass for every account before spending global retries."""
    actions = [(film, film.actions[slot]) for slot in range(2) for film in films
               if slot < len(film.actions) and film.actions[slot] not in film.accepted]
    # Keep one resident model per phase. Seven two-shot titles have two
    # bounded waves, with a drain and a new budget check between them.
    waves = [actions[:7], actions[7:]] if len(actions) > 8 else [actions]
    total = sum(len(film.actions) for film in films)  # completed includes restored shots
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
                     attempt=number + 1, redraws_used=4 - retries, total=total)
        if kind == "image":
            event["keyframe_redraws_used"] = number
        progress.emit(stage, state="started", **event)
        count = gpu.images
        start = time.monotonic()
        elapsed = 0
        inline_review = 0
        try:
            token = gpu_worker.SHOT.set(timing)
            try:
                if kind == "image":
                    options = {"feedback": feedback} if isinstance(feedback, dict) else {}
                    output = film.draw(gpu, index, number, film.frames, **options)
                else:
                    output = _attempt(gpu, film, index, number, feedback, event=event, defer=True)
                control.check()
                if isinstance(output, PendingFrame):
                    @progress.wrap
                    def review(callback=output.review):
                        control.check()
                        if isinstance(gpu, gpu_worker.Session):
                            gpu._live()
                        return callback()
            finally:
                gpu_worker.SHOT.reset(token)
                elapsed = time.monotonic() - start
                inline_review = timing.vlm_review_s
                film.seconds += elapsed
                film.images += gpu.images - count
            if isinstance(output, PendingFrame):
                output = yield review
            control.check()
            if kind == "motion":
                return _decide(gpu, film, index, number, event, *output)
            if output is None:
                return "pose"
            relevance = film.pack["scenes"][index].get("relevance")
            if type(relevance) in (float, int) and .72 <= relevance <= 1:
                event.update(relevance=relevance, relevance_verified=True)
            film.frames[index] = output
        except FrameRejected as exc:
            event.update(exc.checks, error=str(exc))
            return {"reason": str(exc), **exc.checks}
        except GeneratorExit:
            event["error"] = "review_aborted"
            raise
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
            for field in gpu_worker.PHASES:
                film.pack[field] = round(film.pack.get(field, 0) + getattr(timing, field), 3)
            # The review interval can overlap another GPU submission. Count
            # wall time only once, but retain its full latency for forecasting.
            budget.record(kind, elapsed + timing.vlm_review_s - inline_review, timing)
            accepted = film.frames if kind == "image" else film.accepted
            event["completed"] = sum(len(f.frames if kind == "image" else f.accepted) for f in films)
            event.update({k: round(getattr(timing, k), 3) for k in gpu_worker.PHASES})
            if film.error:
                event["error"] = film.error
            failed = "error" in event and event["error"] not in _REJECTIONS
            state = "passed" if index in accepted else "failed" if failed else "rejected"
            progress.emit(stage, state="cancelled" if event.get("error") == "cancel_requested" else state, **event)

    def process(pool, kind, queue, redraw):
        pending_reviews = deque()

        def done(item, note):
            if not note:
                return
            film, index, number, _ = item
            # Only a standalone daily portrait can use a third correction.
            motion = film.pack["scenes"][index].get("motion") or {}
            portrait = (kind == "motion" and len(actions) == 1 and film.pack.get("motion_mode") == "daily"
                        and motion.get("prop_id") == "person" and motion.get("action") == "turn_head")
            if number < (3 if portrait else 2):
                redraw.append((film, index, number+1, note))
            elif isinstance(note, dict):
                film.error = note["reason"]
            else:
                film.error = "keyframe_pose_rejected" if kind == "image" else "motion_rejected"

        def reap(started=None):
            item, generator, future = pending_reviews.popleft()
            if started is None:
                started = time.monotonic()
            try:
                try:
                    result = future.result()
                except BaseException as exc:
                    generator.throw(exc)
                else:
                    generator.send(result)
                raise RuntimeError("unexpected_review_stage")
            except StopIteration as end:
                done(item, end.value)
            finally:
                item[0].seconds += time.monotonic() - started

        try:
            while queue:
                control.check()
                item = queue.popleft()
                film = item[0]
                # Later stills rely on an approved cast reference. Never race
                # two writers of one title or queue work behind a rejected shot.
                while pending_reviews and (len(pending_reviews) >= 2 or pending_reviews[0][2].done()
                        or any(prev[0] is film for prev, _, _ in pending_reviews)):
                    reap()
                if film.error:
                    continue
                generator = execute(kind, *item)
                try:
                    review = next(generator)
                except StopIteration as end:
                    done(item, end.value)
                    continue
                started = time.monotonic()
                pending_reviews.append((item, generator, pool.submit(review)))
                if not pipeline:
                    reap(started)
            while pending_reviews:
                reap()
        except gpu_worker.Unavailable as exc:
            # A new submission can be denied while an already paid review
            # completes. Settle it without issuing a new GPU command.
            if str(exc) == "gpu_budget_exhausted":
                while pending_reviews:
                    reap()
            raise
        finally:
            # Never close an artifact, release admission or enter the next
            # wave while a worker can still be inspecting its pixels.
            for item, generator, future in pending_reviews:
                if not future.cancel():
                    future.exception()
                generator.close()

    try:
        if not gpu.client:
            raise gpu_worker.Unavailable(gpu.reason or "motion_unavailable")
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="studio-review") as pool:
            for kind in ("image", "motion"):
                redraw = deque()
                for size, wave in enumerate(waves, 1):
                    control.check()
                    if len(waves) > 1:
                        progress.emit("gpu_wave", state="keyframe_prompt" if kind == "image" else "motion",
                                      attempt=size, total=len(waves))
                    process(pool, kind, deque((film, index, 0, "") for film, index in wave), redraw)
                while redraw:
                    current, redraw = redraw, deque()
                    process(pool, kind, current, redraw)
    except gpu_worker.Unavailable as exc:
        control.check()
        if gpu.client:
            progress.emit("gpu", state="blocked", error=gpu.reason or str(exc))
        for film in films:
            if not film.error and set(film.accepted) != set(film.actions):
                film.error = gpu.reason or str(exc)
    finally:
        for film in films:
            film.complete = True
