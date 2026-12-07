from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from musicallab_engine.db import create_db_engine, create_session_factory, upgrade_to_head
from musicallab_engine.db.models import Base, ProcessingJob, Project, Track

EXPECTED_TABLES = {
    "projects",
    "tracks",
    "processing_jobs",
    "analyses",
    "chords",
    "settings",
    "installed_models",
    "export_history",
}


@pytest.fixture()
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    eng = create_db_engine(tmp_path / "test.sqlite3")
    upgrade_to_head(eng)
    yield eng
    eng.dispose()


def test_migration_creates_all_tables(engine) -> None:  # type: ignore[no-untyped-def]
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_migration_matches_models(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_upgrade_is_idempotent(engine) -> None:  # type: ignore[no-untyped-def]
    upgrade_to_head(engine)


def test_pragmas(engine) -> None:  # type: ignore[no-untyped-def]
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_cascade_delete(engine) -> None:  # type: ignore[no-untyped-def]
    factory = create_session_factory(engine)
    with factory.begin() as session:
        project = Project(name="P")
        session.add(project)
        session.flush()
        session.add(Track(project_id=project.id, kind="original", relative_path="projects/x/a.wav"))
        session.add(ProcessingJob(project_id=project.id, job_type="separation"))
        project_id = project.id
    with factory.begin() as session:
        session.delete(session.get(Project, project_id))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM tracks")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM processing_jobs")).scalar() == 0


def test_foreign_key_enforced(engine) -> None:  # type: ignore[no-untyped-def]
    factory = create_session_factory(engine)
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.add(Track(project_id="missing", kind="original", relative_path="a.wav"))


def test_invalid_job_status_rejected(engine) -> None:  # type: ignore[no-untyped-def]
    factory = create_session_factory(engine)
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.add(ProcessingJob(job_type="x", status="running"))
