from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from guidopress.db import Base
from tests.conftest import migrate


def test_migrations_match_models(tmp_path):  # type: ignore[no-untyped-def]
    url = f"sqlite:///{tmp_path / 'm.db'}"
    migrate(url)
    engine = create_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    engine.dispose()
    assert diff == []


def test_downgrade(tmp_path):  # type: ignore[no-untyped-def]
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    url = f"sqlite:///{tmp_path / 'd.db'}"
    migrate(url)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes.update(database_url=url, skip_logging=True)
    command.downgrade(cfg, "base")
