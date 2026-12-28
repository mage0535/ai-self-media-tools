"""Drive the text, shared compute and independent finishing stages in order."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from .gpu_worker import Session, batch_session


class Production:
    """A staged generator owns temporary audio and its approved input snapshot."""

    def __init__(self, stages):
        self.stages = stages
        self.result = None
        self.error = None
        self.gpu_reason = ""
        self.ready = self._advance(None)

    def _advance(self, value):
        try:
            self.stages.send(value)
            return True
        except StopIteration as end:
            self.result = end.value
            return False

    def generate(self, session):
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
        if self.gpu_reason and isinstance(self.result, dict):
            self.result["gpu_fallback_reason"] = self.gpu_reason
        return self.result

    def close(self):
        self.stages.close()


def _run_stage(task, method, *args):
    if task.error is not None:
        return None
    try:
        return method(task, *args)
    except Exception as exc:
        # Keep errors local to this title. Admission and release failures stay batch-wide.
        task.error = task.gpu_reason or type(exc).__name__
        return None


def run_batch(config, tasks):
    try:
        waiting = [task for task in tasks if task.ready]
        if waiting:
            with batch_session(config) as gpu:
                for task in waiting:
                    _run_stage(task, Production.generate, gpu)
        # Compositing, music, scoring and local exports never hold the lease.
        with ThreadPoolExecutor(max_workers=min(4, max(1, config.max_concurrent))) as pool:
            return list(pool.map(lambda task: _run_stage(task, Production.finish), tasks))
    finally:
        for task in tasks:
            task.close()


def produce(config, stages, defer):
    task = Production(stages)
    if defer:
        return task
    with closing(task):
        if task.ready:
            with batch_session(config) as gpu:
                task.generate(gpu)
        return task.finish()
