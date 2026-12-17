import pytest
from sqlalchemy import text
from sqlalchemy.pool import NullPool

from app.db.session import create_db_engine


def test_postgresql_engine_uses_pool_and_pre_ping_settings():
    engine = create_db_engine("postgresql+psycopg://user:password@localhost:5432/resolvex")
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.pool.size() == 5
        assert engine.pool._max_overflow == 10
        assert engine.pool._timeout == 30
        assert engine.pool._recycle == 1800
        assert engine.pool._pre_ping is True
    finally:
        engine.dispose()


def test_postgresql_migration_engine_accepts_null_pool():
    engine = create_db_engine(
        "postgresql+psycopg://user:password@localhost:5432/resolvex",
        poolclass=NullPool,
    )
    try:
        assert isinstance(engine.pool, NullPool)
    finally:
        engine.dispose()


def test_sqlite_engine_enables_wal_busy_timeout_and_foreign_keys(tmp_path):
    database_path = tmp_path / "engine.db"
    engine = create_db_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
            assert connection.execute(text("PRAGMA busy_timeout")).scalar() == 5_000
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        engine.dispose()


def test_sqlite_migration_engine_can_disable_foreign_keys(tmp_path):
    database_path = tmp_path / "migration-engine.db"
    engine = create_db_engine(
        f"sqlite:///{database_path.as_posix()}",
        enforce_sqlite_foreign_keys=False,
    )
    try:
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 0
    finally:
        engine.dispose()


def test_unsupported_database_backend_is_rejected():
    with pytest.raises(ValueError, match="Unsupported database backend"):
        create_db_engine("mysql+pymysql://user:password@localhost/resolvex")
