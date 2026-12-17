from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import Pool

from app.core.config import settings

SQLITE_BUSY_TIMEOUT_MS = 5_000
POSTGRES_POOL_SIZE = 5
POSTGRES_MAX_OVERFLOW = 10
POSTGRES_POOL_TIMEOUT_SECONDS = 30
POSTGRES_POOL_RECYCLE_SECONDS = 1_800
POSTGRES_CONNECT_TIMEOUT_SECONDS = 10
POSTGRES_APPLICATION_NAME = "resolvex"


def configure_sqlite_engine(
    target_engine: Engine,
    *,
    enforce_foreign_keys: bool = True,
) -> None:
    """Apply SQLite pragmas to every new connection.

    Foreign-key enforcement can be disabled for migration connections because
    SQLite batch table rebuilds drop and recreate tables.
    """
    if target_engine.dialect.name != "sqlite":
        return

    @event.listens_for(target_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            if enforce_foreign_keys:
                cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()


def create_db_engine(
    database_url: str,
    *,
    poolclass: type[Pool] | None = None,
    enforce_sqlite_foreign_keys: bool = True,
) -> Engine:
    """Create an engine with backend-appropriate pooling and session settings."""
    backend = make_url(database_url).get_backend_name()

    if backend == "sqlite":
        engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
            poolclass=poolclass,
        )
        configure_sqlite_engine(
            engine,
            enforce_foreign_keys=enforce_sqlite_foreign_keys,
        )
        return engine

    if backend == "postgresql":
        connect_args = {
            "connect_timeout": POSTGRES_CONNECT_TIMEOUT_SECONDS,
            "application_name": POSTGRES_APPLICATION_NAME,
            # Force every pooled PostgreSQL session to UTC so timezone-aware
            # columns and dashboard trend buckets are deterministic.
            "options": "-c timezone=UTC",
        }
        pool_args = (
            {}
            if poolclass is not None
            else {
                "pool_size": POSTGRES_POOL_SIZE,
                "max_overflow": POSTGRES_MAX_OVERFLOW,
                "pool_timeout": POSTGRES_POOL_TIMEOUT_SECONDS,
                "pool_recycle": POSTGRES_POOL_RECYCLE_SECONDS,
            }
        )
        return create_engine(
            database_url,
            connect_args=connect_args,
            pool_pre_ping=True,
            poolclass=poolclass,
            **pool_args,
        )

    raise ValueError(f"Unsupported database backend: {backend}")


engine = create_db_engine(settings.database_url)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)
