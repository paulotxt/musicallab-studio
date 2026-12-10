"""Local job queue (ADR-006): SQLite-backed state, bounded thread workers, cooperative cancellation,
recovery of jobs interrupted by a crash.

Job handlers are registered per job_type by the feature that owns them (separation in Phase 03,
analysis in Phases 05/06). Progress is only reported by handlers from real measurements.

Two queues: "default" (I/O-bound work such as imports and downloads, a few workers) and "gpu"
(model inference, exactly one worker so two separations never compete for VRAM). A job waiting
for the GPU stays `pending` until the worker picks it up.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.db.models import (
    ACTIVE_JOB_STATUSES,
    TERMINAL_JOB_STATUSES,
    JobStatus,
    ProcessingJob,
    utcnow,
)

logger = logging.getLogger(__name__)

INTERRUPTED_MESSAGE = "interrupted"


class JobCancelled(Exception):
    """Raised inside a handler when the user cancelled the job."""


class JobNotFound(Exception):
    pass


class JobAlreadyFinished(Exception):
    pass


class UnknownJobType(Exception):
    pass


class JobContext:
    """Handed to a handler; the only way a handler talks back to the queue."""

    def __init__(self, manager: JobManager, job_id: str, params: dict[str, Any]) -> None:
        self._manager = manager
        self.job_id = job_id
        self.params = params

    def report(self, progress: float | None, label: str | None = None) -> None:
        if progress is not None and not 0.0 <= progress <= 1.0:
            raise ValueError("progress must be within [0, 1]")
        self.check_cancelled()
        with self._manager.session_factory.begin() as session:
            session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.id == self.job_id)
                .values(status=JobStatus.PROCESSING, progress=progress, progress_label=label)
            )

    def check_cancelled(self) -> None:
        with self._manager.session_factory() as session:
            requested = session.scalar(
                select(ProcessingJob.cancel_requested).where(ProcessingJob.id == self.job_id)
            )
        if requested:
            raise JobCancelled()


JobHandler = Callable[[JobContext], str | None]
"""A handler returns the relative result path (or None) and raises on failure."""

Queue = Literal["default", "gpu", "export"]


class JobManager:
    def __init__(self, session_factory: sessionmaker[Session], max_workers: int = 2) -> None:
        self.session_factory = session_factory
        self._handlers: dict[str, JobHandler] = {}
        self._queues: dict[str, Queue] = {}
        self._executors: dict[Queue, ThreadPoolExecutor] = {
            "default": ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="mlab-job"),
            "gpu": ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlab-gpu"),
            # Exports (ADR-022): CPU-bound, one at a time, never waiting behind a separation.
            "export": ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlab-export"),
        }
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.Lock()

    # -- registration -------------------------------------------------------------------
    def register(self, job_type: str, handler: JobHandler, queue: Queue = "default") -> None:
        if job_type in self._handlers:
            raise ValueError(f"handler already registered for {job_type}")
        self._handlers[job_type] = handler
        self._queues[job_type] = queue

    @property
    def job_types(self) -> list[str]:
        return sorted(self._handlers)

    # -- lifecycle ----------------------------------------------------------------------
    def recover_interrupted(self) -> int:
        """Marks jobs left running by a crash as failed/interrupted. Pending jobs are kept."""
        with self.session_factory.begin() as session:
            result = session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.status.in_([JobStatus.PREPARING, JobStatus.PROCESSING]))
                .values(
                    status=JobStatus.FAILED,
                    error_message=INTERRUPTED_MESSAGE,
                    finished_at=utcnow(),
                )
            )
            count = result.rowcount or 0
        if count:
            logger.warning("Recovered %d interrupted job(s)", count)
        return count

    def resume_pending(self) -> int:
        """Re-dispatches pending jobs whose type has a registered handler."""
        with self.session_factory() as session:
            pending = session.execute(
                select(ProcessingJob.id, ProcessingJob.job_type)
                .where(ProcessingJob.status == JobStatus.PENDING)
                .order_by(ProcessingJob.created_at)
            ).all()
        for job_id, job_type in pending:
            self._dispatch(job_id, job_type)
        return len(pending)

    def shutdown(self, wait: bool = False) -> None:
        for executor in self._executors.values():
            executor.shutdown(wait=wait, cancel_futures=True)

    # -- operations ---------------------------------------------------------------------
    def submit(self, job_type: str, params: dict[str, Any], project_id: str | None = None) -> str:
        if job_type not in self._handlers:
            raise UnknownJobType(job_type)
        with self.session_factory.begin() as session:
            job = ProcessingJob(
                job_type=job_type,
                project_id=project_id,
                status=JobStatus.PENDING,
                params_json=json.dumps(params),
            )
            session.add(job)
            session.flush()
            job_id = job.id
        self._dispatch(job_id, job_type)
        return job_id

    def request_cancel(self, job_id: str) -> None:
        with self.session_factory.begin() as session:
            job = session.get(ProcessingJob, job_id)
            if job is None:
                raise JobNotFound(job_id)
            if job.status in TERMINAL_JOB_STATUSES:
                raise JobAlreadyFinished(job_id)
            job.cancel_requested = True
            if job.status == JobStatus.PENDING:
                job.status = JobStatus.CANCELLED
                job.finished_at = utcnow()

    def wait(self, job_id: str, timeout: float | None = None) -> None:
        with self._lock:
            future = self._futures.get(job_id)
        if future is not None:
            future.result(timeout=timeout)

    # -- internals ----------------------------------------------------------------------
    def _dispatch(self, job_id: str, job_type: str) -> None:
        executor = self._executors[self._queues.get(job_type, "default")]
        future = executor.submit(self._run, job_id)
        with self._lock:
            self._futures[job_id] = future
        future.add_done_callback(lambda _f, jid=job_id: self._forget(jid))

    def _forget(self, job_id: str) -> None:
        with self._lock:
            self._futures.pop(job_id, None)

    def _run(self, job_id: str) -> None:
        with self.session_factory.begin() as session:
            job = session.get(ProcessingJob, job_id)
            if job is None or job.status not in ACTIVE_JOB_STATUSES or job.cancel_requested:
                return
            handler = self._handlers.get(job.job_type)
            if handler is None:
                job.status = JobStatus.FAILED
                job.error_message = f"no handler for job type {job.job_type}"
                job.finished_at = utcnow()
                return
            job.status = JobStatus.PREPARING
            job.started_at = utcnow()
            params = json.loads(job.params_json)

        context = JobContext(self, job_id, params)
        try:
            result_path = handler(context)
        except JobCancelled:
            self._finish(job_id, JobStatus.CANCELLED)
            logger.info("Job %s cancelled", job_id)
        except Exception as exc:  # noqa: BLE001 — any handler failure must be recorded
            logger.exception("Job %s failed", job_id)
            self._finish(job_id, JobStatus.FAILED, error=str(exc) or exc.__class__.__name__)
        else:
            self._finish(job_id, JobStatus.COMPLETED, result_path=result_path)

    def _finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        error: str | None = None,
        result_path: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status, "finished_at": utcnow()}
        if error is not None:
            values["error_message"] = error
        if result_path is not None:
            values["result_path"] = result_path
        if status == JobStatus.COMPLETED:
            values["progress"] = 1.0
        with self.session_factory.begin() as session:
            session.execute(update(ProcessingJob).where(ProcessingJob.id == job_id).values(**values))
