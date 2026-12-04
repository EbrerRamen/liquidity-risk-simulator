"""M2.2 exit criterion: the migrations round-trip, and the models match them exactly."""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, Engine, create_engine, inspect, make_url, text
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401  (registers every table)
from app.db.base import Base
from app.db.engine import make_engine
from tests.db_support import alembic_config

pytestmark = pytest.mark.integration


@pytest.fixture
def scratch_db_url(test_database_url: str) -> Iterator[str]:
    """A fresh, empty database, so downgrading can't disturb the other tests."""
    name = f"lrs_migrations_{uuid.uuid4().hex[:8]}"
    admin = create_engine(test_database_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield make_url(test_database_url).set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _tables(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


def test_upgrade_downgrade_upgrade_round_trips(scratch_db_url: str) -> None:
    engine = make_engine(scratch_db_url)
    try:
        # One transaction per command, as `alembic` itself runs them.
        with engine.begin() as conn:
            command.upgrade(alembic_config(conn), "head")
            assert _tables(conn) == {*Base.metadata.tables, "alembic_version"}

        with engine.begin() as conn:
            command.downgrade(alembic_config(conn), "base")
            assert _tables(conn) == {"alembic_version"}
            assert conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm'")) == 0
            assert conn.scalar(text("SELECT count(*) FROM pg_proc WHERE proname = 'audit_logs_append_only'")) == 0

        with engine.begin() as conn:
            command.upgrade(alembic_config(conn), "head")
            assert conn.scalar(text("SELECT count(*) FROM currencies")) == 7
            assert conn.scalar(text("SELECT count(*) FROM app_settings")) == 1
    finally:
        engine.dispose()


def test_models_match_the_migrations(db_engine: Engine) -> None:
    """A model change without a migration (or the reverse) shows up here, not in production."""
    with db_engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []
