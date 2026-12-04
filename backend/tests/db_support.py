"""Running migrations from tests."""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import Connection

BACKEND_DIR = Path(__file__).resolve().parents[1]


def alembic_config(connection: Connection) -> Config:
    """An Alembic config that migrates over the given connection (see alembic/env.py)."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["connection"] = connection
    config.attributes["configure_logger"] = False  # leave pytest's log capture alone
    return config
