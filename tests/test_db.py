"""The database schema and its migrations."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.engine import Connection

from jobgate.db import Base, UTCDateTime, alembic_config, create_engine, migrate


@pytest.mark.anyio
async def test_migrations_match_the_models(tmp_path: Path) -> None:
    """A model change without a migration fails here."""
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    await migrate(engine)

    def diff(connection: Connection) -> list[object]:
        context = MigrationContext.configure(connection)
        return list(compare_metadata(context, Base.metadata))

    async with engine.connect() as connection:
        assert await connection.run_sync(diff) == []
    await engine.dispose()


def test_naive_datetimes_are_refused() -> None:
    with pytest.raises(ValueError, match="naive"):
        UTCDateTime().process_bind_param(datetime(2027, 1, 1), dialect=None)  # type: ignore[arg-type]


def test_percent_encoded_urls_survive_alembic() -> None:
    """A password with "@" is "%40" in the URL; configparser reads "%"."""
    url = "postgresql+asyncpg://jobgate:p%40ss@db.example.org/jobgate"
    assert alembic_config(url).get_main_option("sqlalchemy.url") == url
