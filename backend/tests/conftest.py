from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

import pytest
from alembic import command
from fastapi.testclient import TestClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.engine import make_engine
from app.main import create_app
from tests.db_support import alembic_config


class _TestEnv(BaseSettings):
    """Where the integration tests' database lives. Read from the environment or `.env`, like the app."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")
    test_database_url: str = "postgresql+psycopg://lrs:lrs@127.0.0.1:5432/lrs_test"


@pytest.fixture(scope="session")
def test_database_url() -> str:
    return _TestEnv().test_database_url


@pytest.fixture
def app_client() -> Callable[..., AbstractContextManager[TestClient]]:
    """Build a client for an app with the given settings overrides."""

    @contextmanager
    def build(**overrides: object) -> Iterator[TestClient]:
        settings = Settings.model_validate({"app_env": "test", **overrides})
        with TestClient(create_app(settings)) as client:
            yield client

    return build


@pytest.fixture
def client(app_client: Callable[..., AbstractContextManager[TestClient]], test_database_url: str) -> Iterator[TestClient]:
    """A client for an app connected to the test database."""
    with app_client(database_url=test_database_url) as c:
        yield c


@pytest.fixture(scope="session")
def db_engine(test_database_url: str) -> Iterator[Engine]:
    """The test database, migrated to the latest schema once per test session."""
    engine = make_engine(test_database_url)
    with engine.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db(db_engine: Engine) -> Iterator[Session]:
    """A session on the test database. Everything it does is rolled back after the test (§7.1)."""
    with db_engine.connect() as conn:
        outer = conn.begin()
        # Commits inside the test only release a savepoint; the outer transaction still rolls back.
        session = Session(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            outer.rollback()
