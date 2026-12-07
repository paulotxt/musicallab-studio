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


def test_0004_keeps_existing_tracks_with_neutral_mix(tmp_path: Path) -> None:
    from alembic import command

    from musicallab_engine.db.migrate import alembic_config

    eng = create_db_engine(tmp_path / "old.sqlite3")
    config = alembic_config()
    with eng.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0003_separations")
        connection.execute(text("INSERT INTO projects (id, name, created_at, updated_at) VALUES ('p', 'P', '2026-01-01', '2026-01-01')"))
        connection.execute(text("INSERT INTO tracks (id, project_id, kind, relative_path, created_at) VALUES ('t', 'p', 'original', 'a.wav', '2026-01-01')"))
        # A separation references the original track and its stems reference the separation: a table
        # rebuild of `tracks` with foreign keys on would cascade-delete all of them.
        connection.execute(text(
            "INSERT INTO separations (id, project_id, source_track_id, model_id, model_version, model_sha256, params_json,"
            " cache_key, relative_dir, device, processing_s, output_gain, created_at)"
            " VALUES ('s', 'p', 't', 'htdemucs', '4', 'x', '{}', 'k', 'projects/p/stems/s', 'cuda', 1.0, 1.0, '2026-01-01')"
        ))
        for stem in ("drums", "bass", "other", "vocals"):
            connection.execute(text(
                "INSERT INTO tracks (id, project_id, kind, stem_name, relative_path, separation_id, created_at)"
                f" VALUES ('{stem}', 'p', 'stem', '{stem}', '{stem}.flac', 's', '2026-01-01')"
            ))
    upgrade_to_head(eng)
    with eng.connect() as conn:
        row = conn.execute(text("SELECT gain_db, pan, muted, soloed, relative_path FROM tracks WHERE id = 't'")).one()
        assert conn.execute(text("SELECT COUNT(*) FROM tracks")).scalar() == 5
        assert conn.execute(text("SELECT COUNT(*) FROM separations")).scalar() == 1
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    assert tuple(row) == (0.0, 0.0, 0, 0, "a.wav")
    eng.dispose()


def test_runner_keeps_rows_when_a_migration_rebuilds_a_table(
    engine, monkeypatch: pytest.MonkeyPatch  # type: ignore[no-untyped-def]
) -> None:
    from alembic.operations import Operations

    from musicallab_engine.db import migrate
    from musicallab_engine.db.models import Separation

    factory = create_session_factory(engine)
    with factory.begin() as session:
        project = Project(name="P")
        session.add(project)
        session.flush()
        original = Track(project_id=project.id, kind="original", relative_path="a.wav")
        session.add(original)
        session.flush()
        separation = Separation(
            project_id=project.id, source_track_id=original.id, model_id="m", model_version="1",
            model_sha256="x", params_json="{}", cache_key="k", relative_dir="d", device="cpu",
            processing_s=1.0, output_gain=1.0,
        )
        session.add(separation)
        session.flush()
        session.add(Track(project_id=project.id, kind="stem", stem_name="vocals", relative_path="v.flac", separation_id=separation.id))

    def rebuild_tracks(config, _revision):  # type: ignore[no-untyped-def]
        context = MigrationContext.configure(config.attributes["connection"])
        with Operations(context).batch_alter_table("tracks", recreate="always"):
            pass

    # Pretend the last migration is pending, so the runner runs (a database at head is left alone).
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '0003_separations'"))
    monkeypatch.setattr(migrate.command, "upgrade", rebuild_tracks)
    upgrade_to_head(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM tracks")).scalar() == 2
        assert conn.execute(text("SELECT COUNT(*) FROM separations")).scalar() == 1


@pytest.mark.parametrize(("column", "value"), [("gain_db", 6.5), ("gain_db", -61.0), ("pan", 1.5), ("pan", -1.01)])
def test_mix_ranges_enforced(engine, column: str, value: float) -> None:  # type: ignore[no-untyped-def]
    factory = create_session_factory(engine)
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            project = Project(name="P")
            session.add(project)
            session.flush()
            session.add(Track(project_id=project.id, kind="stem", relative_path="a.flac", **{column: value}))


def test_invalid_job_status_rejected(engine) -> None:  # type: ignore[no-untyped-def]
    factory = create_session_factory(engine)
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.add(ProcessingJob(job_type="x", status="running"))
