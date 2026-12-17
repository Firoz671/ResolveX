from logging.config import fileConfig

from alembic import context
from sqlalchemy import Column, MetaData, PrimaryKeyConstraint, String, Table, inspect, pool, text
from sqlalchemy.engine import Connection

from app.core.config import settings
from app.db.base import Base
from app.db.session import create_db_engine
from app.models import (  # noqa: F401
    Ticket,
    TicketActivity,
    TicketAttachment,
    TicketCategory,
    TicketInternalNote,
    TicketInternalNoteAttachment,
    TicketMessage,
    TicketNotification,
    User,
)

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
target_metadata = Base.metadata

ALEMBIC_VERSION_TABLE = "alembic_version"
ALEMBIC_VERSION_LENGTH = 128


def ensure_version_table(connection: Connection) -> None:
    """Create or widen Alembic's version table for long revision identifiers.

    Alembic creates ``version_num`` as ``VARCHAR(32)`` by default, but two
    existing revision identifiers are longer. SQLite ignores the length while
    PostgreSQL enforces it, so the table is created here first. A version table
    left by an earlier PostgreSQL deployment is widened in place.
    """
    Table(
        ALEMBIC_VERSION_TABLE,
        MetaData(),
        Column("version_num", String(ALEMBIC_VERSION_LENGTH), nullable=False),
        PrimaryKeyConstraint("version_num", name=f"{ALEMBIC_VERSION_TABLE}_pkc"),
    ).create(bind=connection, checkfirst=True)
    widen_version_table(connection)


def widen_version_table(connection: Connection) -> None:
    """Widen a legacy PostgreSQL version column created with Alembic's default.

    SQLite does not enforce the declared length, so only PostgreSQL needs an
    explicit ``ALTER COLUMN``. A database stopped at revision 0001 was created
    before this project supplied its own version table and cannot be upgraded
    past ``0002_ticket_categories_and_tickets`` otherwise.
    """
    if connection.dialect.name != "postgresql":
        return
    columns = inspect(connection).get_columns(ALEMBIC_VERSION_TABLE)
    version_num = next(column for column in columns if column["name"] == "version_num")
    length = getattr(version_num["type"], "length", None)
    if length is not None and length < ALEMBIC_VERSION_LENGTH:
        connection.execute(
            text(
                f"ALTER TABLE {ALEMBIC_VERSION_TABLE} "
                f"ALTER COLUMN version_num TYPE VARCHAR({ALEMBIC_VERSION_LENGTH})"
            )
        )


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # SQLite batch migrations rebuild tables with DROP TABLE, which fails when
    # foreign-key enforcement is active on the migration connection.
    connectable = create_db_engine(
        settings.database_url,
        poolclass=pool.NullPool,
        enforce_sqlite_foreign_keys=False,
    )
    with connectable.connect() as connection:
        ensure_version_table(connection)
        # Commit the version-table bootstrap so Alembic starts and owns the
        # migration transaction; an open transaction here is treated as an
        # externally managed one and never committed.
        connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
