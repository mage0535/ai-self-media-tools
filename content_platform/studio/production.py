"""Drive the text, shared compute and independent finishing stages in order."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from . import control, progress
from .gpu_worker import Session, batch_session
from .shoot import Film, run_rounds


class Production:
    """A staged generator owns temporary audio and its approved input snapshot."""

    def __init__(self, stages):
        self.stages = stages
        self.result = None
        self.error = None
        self.gpu_reason = ""
        self.request = None
        self.ready = self._advance(None)

    def _advance(self, value):
        try:
            self.request = self.stages.send(value)
            return True
        except StopIteration as end:
            self.result = end.value
            return False

    def generate(self, session):
        if isinstance(self.request, Film) and not self.request.complete:
            run_rounds(session, [self.request])
        if isinstance(session, Session) and session.stop.is_set():
            # Further titles skip GPU submission and use their normal blocked/fallback stage.
            session.client = None
        try:
            self.ready = self._advance(session)
        finally:
            reason = getattr(session, "reason", "")
            if reason in ("gpu_batch_timeout_capped", "disk_low", "admission_lost"):
                self.gpu_reason = reason

    def finish(self):
        if self.ready:
            self.ready = self._advance(None)
            if self.ready:
                raise RuntimeError("unexpected_production_stage")
        if self.gpu_reason and isinstance(self.result, dict) and not self.result.get("i2v_shots_count"):
            self.result["gpu_fallback_reason"] = self.gpu_reason
        return self.result

    def close(self):
        self.stages.close()


def _run_stage(task, method, *args):
    if task.error is not None:
        return None
    try:
        control.check()
        return method(task, *args)
    except Exception as exc:
        # Keep errors local to this title. Admission and release failures stay batch-wide.
        task.error = task.gpu_reason or type(exc).__name__
        return None


def run_batch(config, tasks):
    try:
        waiting = [task for task in tasks if task.ready]
        films = [task.request for task in waiting if isinstance(task.request, Film)]
        control.check()
        if waiting:
            # Article and carousel illustration use the existing non-card routes.
            # They are outside the lease, including when the card is unavailable.
            others = [task for task in waiting if not isinstance(task.request, Film)]
            for task in others:
                _run_stage(task, Production.generate, Session(config))
            waiting = [task for task in waiting if isinstance(task.request, Film)]
        reused = [f for f in films if getattr(f, "wave_owner", None) and f.accepted and
                  set(f.accepted) == set(f.actions)]
        if reused:
            cached = {id(f) for f in reused}
            # generate() advances the generator and replaces task.request.
            # Partition first so cached titles finish only after lease release.
            ready = [task for task in waiting if id(task.request) in cached]
            waiting = [task for task in waiting if id(task.request) not in cached]
            films = [film for film in films if id(film) not in cached]
            for task in ready:
                _run_stage(task, Production.generate, Session(config))
        progress.emit("wave_ready", state="sealed", total=len(tasks), completed=len(films))
        if films:
            # The scheduler owns both waves. Never grant a second session or
            # reset the shared retry pool when acceptance asks for fourteen clips.
            if len(films) > 7 or len({f.pack.get("motion_mode", "acceptance") for f in films}) != 1:
                raise ValueError("invalid_motion_batch")
            control.check()
            with batch_session(config) as gpu:
                run_rounds(gpu, films)
                for task in waiting:
                    _run_stage(task, Production.generate, gpu)
        # Compositing, music, scoring and local exports never hold the lease.
        with ThreadPoolExecutor(max_workers=min(2, max(1, config.max_concurrent))) as pool:
            return list(pool.map(progress.wrap(lambda task: _run_stage(task, Production.finish)), tasks))
    finally:
        for task in tasks:
            task.close()


def produce(config, stages, defer):
    task = Production(stages)
    if defer:
        return task
    with closing(task):
        if task.ready:
            control.check()
            if isinstance(task.request, Film):
                with batch_session(config) as gpu:
                    task.generate(gpu)
            else:
                task.generate(Session(config))
        return task.finish()
