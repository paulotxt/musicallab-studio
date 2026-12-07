import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from musicallab_engine.db import create_db_engine, create_session_factory, upgrade_to_head
from musicallab_engine.db.models import JobStatus, ProcessingJob
from musicallab_engine.jobs import JobContext, JobManager, UnknownJobType


@pytest.fixture()
def factory(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_db_engine(tmp_path / "jobs.sqlite3")
    upgrade_to_head(engine)
    return create_session_factory(engine)


def _job(factory: sessionmaker[Session], job_id: str) -> ProcessingJob:
    with factory() as session:
        job = session.get(ProcessingJob, job_id)
        assert job is not None
        return job


def test_recover_marks_running_jobs_interrupted(factory: sessionmaker[Session]) -> None:
    with factory.begin() as session:
        running = ProcessingJob(job_type="separation", status=JobStatus.PROCESSING)
        pending = ProcessingJob(job_type="separation", status=JobStatus.PENDING)
        session.add_all([running, pending])
        session.flush()
        running_id, pending_id = running.id, pending.id

    assert JobManager(factory).recover_interrupted() == 1
    assert _job(factory, running_id).status == JobStatus.FAILED
    assert _job(factory, running_id).error_message == "interrupted"
    assert _job(factory, pending_id).status == JobStatus.PENDING


def test_successful_job_records_progress_and_result(factory: sessionmaker[Session]) -> None:
    manager = JobManager(factory)
    seen: list[float | None] = []

    def handler(ctx: JobContext) -> str:
        ctx.report(0.5, "segment 1/2")
        seen.append(_job(factory, ctx.job_id).progress)
        return "projects/p/stems"

    manager.register("unit", handler)
    job_id = manager.submit("unit", {"a": 1})
    manager.wait(job_id, timeout=5)
    job = _job(factory, job_id)
    assert seen == [0.5]
    assert job.status == JobStatus.COMPLETED
    assert job.progress == 1.0
    assert job.result_path == "projects/p/stems"
    assert job.started_at is not None and job.finished_at is not None


def test_failing_job_records_error(factory: sessionmaker[Session]) -> None:
    manager = JobManager(factory)

    def handler(_ctx: JobContext) -> None:
        raise RuntimeError("model file missing")

    manager.register("unit", handler)
    job_id = manager.submit("unit", {})
    manager.wait(job_id, timeout=5)
    job = _job(factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.error_message == "model file missing"


def test_cooperative_cancellation(factory: sessionmaker[Session]) -> None:
    manager = JobManager(factory)
    started = threading.Event()
    release = threading.Event()

    def handler(ctx: JobContext) -> None:
        started.set()
        release.wait(5)
        ctx.report(0.9, "never recorded")

    manager.register("unit", handler)
    job_id = manager.submit("unit", {})
    assert started.wait(5)
    manager.request_cancel(job_id)
    release.set()
    manager.wait(job_id, timeout=5)
    assert _job(factory, job_id).status == JobStatus.CANCELLED


def test_unknown_job_type(factory: sessionmaker[Session]) -> None:
    with pytest.raises(UnknownJobType):
        JobManager(factory).submit("nope", {})


def test_cancel_api_conflict_and_not_found(client: TestClient) -> None:
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    with factory.begin() as session:
        done = ProcessingJob(job_type="x", status=JobStatus.COMPLETED)
        pending = ProcessingJob(job_type="x", status=JobStatus.PENDING)
        session.add_all([done, pending])
        session.flush()
        done_id, pending_id = done.id, pending.id

    assert client.post(f"/api/v1/jobs/{done_id}/cancel").status_code == 409
    assert client.post("/api/v1/jobs/missing/cancel").status_code == 404
    cancelled = client.post(f"/api/v1/jobs/{pending_id}/cancel").json()
    assert cancelled["status"] == "cancelled"
    listed = client.get("/api/v1/jobs", params={"status": "cancelled"}).json()
    assert [j["id"] for j in listed] == [pending_id]
