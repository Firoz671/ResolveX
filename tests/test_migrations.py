import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = PROJECT_ROOT / "alembic.ini"
MIGRATIONS_DIR = PROJECT_ROOT / "migrations"
PREVIOUS_REVISION = "0007_ticket_notifications"
CONSTRAINT_REVISION = "0008_portable_constraints_and_role_check"
SEED_TIMESTAMP = "2026-01-01 00:00:00"


def _script_directory() -> ScriptDirectory:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("path_separator", "os")
    return ScriptDirectory.from_config(config)


def _migration_config() -> Config:
    # Omitting alembic.ini skips logging reconfiguration in migrations/env.py;
    # script_location is supplied explicitly so the real revision chain runs.
    config = Config(stdout=sys.stdout)
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("path_separator", "os")
    return config


def _database_tables(database_path: Path) -> set[str]:
    with closing(sqlite3.connect(database_path)) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}


def _stamped_revision(database_path: Path) -> str | None:
    with closing(sqlite3.connect(database_path)) as connection:
        version_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alembic_version'"
        ).fetchone()
        if version_table is None:
            return None
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
    return None if row is None else row[0]


def _fetch_all(database_path: Path, query: str, parameters: tuple = ()) -> list[tuple]:
    with closing(sqlite3.connect(database_path)) as connection:
        return connection.execute(query, parameters).fetchall()


def _table_sql(database_path: Path, table_name: str) -> str:
    rows = _fetch_all(
        database_path,
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    )
    assert len(rows) == 1, rows
    return rows[0][0]


def _seed_revision_0007_rows(database_path: Path) -> None:
    with closing(sqlite3.connect(database_path)) as connection:
        connection.executemany(
            "INSERT INTO users ("
            "full_name, email, hashed_password, role, is_active, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "Seed Customer",
                    "seed-customer@example.com",
                    "unused",
                    "customer",
                    1,
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
                (
                    "Seed Agent",
                    "seed-agent@example.com",
                    "unused",
                    "agent",
                    1,
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
                (
                    "Seed Admin",
                    "seed-admin@example.com",
                    "unused",
                    "admin",
                    1,
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
            ],
        )
        connection.execute(
            "INSERT INTO ticket_categories (name, description, is_active, created_at) "
            "VALUES (?, ?, ?, ?)",
            ("Seed Category", "Seed category", 1, SEED_TIMESTAMP),
        )
        connection.execute(
            "INSERT INTO tickets ("
            "ticket_number, title, description, status, priority, category_id, "
            "customer_id, assigned_agent_id, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "TKT-SEED-1",
                "Seed ticket",
                "Seed description",
                "open",
                "medium",
                1,
                1,
                2,
                SEED_TIMESTAMP,
                SEED_TIMESTAMP,
            ),
        )
        connection.execute(
            "INSERT INTO ticket_messages (ticket_id, author_id, body, created_at) "
            "VALUES (?, ?, ?, ?)",
            (1, 1, "Seed message", SEED_TIMESTAMP),
        )
        connection.execute(
            "INSERT INTO ticket_internal_notes (ticket_id, author_id, body, created_at) "
            "VALUES (?, ?, ?, ?)",
            (1, 2, "Seed internal note", SEED_TIMESTAMP),
        )
        connection.execute(
            "INSERT INTO ticket_attachments ("
            "ticket_id, message_id, uploaded_by_id, original_filename, storage_key, "
            "content_type, size_bytes, checksum_sha256, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                1,
                1,
                "seed.pdf",
                "public/aa/bb/" + "a" * 32,
                "application/pdf",
                12,
                "a" * 64,
                SEED_TIMESTAMP,
            ),
        )
        connection.execute(
            "INSERT INTO ticket_internal_note_attachments ("
            "internal_note_id, uploaded_by_id, original_filename, storage_key, "
            "content_type, size_bytes, checksum_sha256, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1,
                2,
                "seed-internal.pdf",
                "internal/cc/dd/" + "b" * 32,
                "application/pdf",
                34,
                "b" * 64,
                SEED_TIMESTAMP,
            ),
        )
        connection.commit()


def _assert_user_role_insert_rejected(database_path: Path, role: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO users ("
                "full_name, email, hashed_password, role, is_active, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "Invalid Role",
                    "invalid-role@example.com",
                    "unused",
                    role,
                    1,
                    SEED_TIMESTAMP,
                    SEED_TIMESTAMP,
                ),
            )
        connection.rollback()


def _assert_user_role_insert_allowed(database_path: Path, role: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection:
        connection.execute(
            "INSERT INTO users ("
            "full_name, email, hashed_password, role, is_active, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Legacy Role",
                "legacy-role@example.com",
                "unused",
                role,
                1,
                SEED_TIMESTAMP,
                SEED_TIMESTAMP,
            ),
        )
        connection.rollback()


def _assert_storage_key_insert_rejected(
    database_path: Path, table_name: str, storage_key: str
) -> None:
    if table_name == "ticket_attachments":
        statement = (
            "INSERT INTO ticket_attachments ("
            "ticket_id, message_id, uploaded_by_id, original_filename, storage_key, "
            "content_type, size_bytes, checksum_sha256, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        parameters = (
            1,
            1,
            1,
            "invalid.pdf",
            storage_key,
            "application/pdf",
            10,
            "c" * 64,
            SEED_TIMESTAMP,
        )
    else:
        statement = (
            "INSERT INTO ticket_internal_note_attachments ("
            "internal_note_id, uploaded_by_id, original_filename, storage_key, "
            "content_type, size_bytes, checksum_sha256, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        )
        parameters = (
            1,
            2,
            "invalid.pdf",
            storage_key,
            "application/pdf",
            10,
            "d" * 64,
            SEED_TIMESTAMP,
        )

    with closing(sqlite3.connect(database_path)) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(statement, parameters)
        connection.rollback()


@pytest.fixture()
def migration_database(tmp_path, monkeypatch) -> Path:
    """Point Alembic at a throwaway SQLite file for the duration of a test."""
    database_path = tmp_path / "migration-round-trip.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{database_path.as_posix()}")
    return database_path


def test_exactly_one_migration_head_exists() -> None:
    heads = _script_directory().get_heads()

    assert len(heads) == 1, heads


def test_constraint_migration_follows_ticket_notifications() -> None:
    revision = _script_directory().get_revision(CONSTRAINT_REVISION)

    assert revision is not None
    assert revision.down_revision == PREVIOUS_REVISION


def test_portable_constraints_migration_preserves_data_and_enforces_checks(
    migration_database,
) -> None:
    config = _migration_config()
    expected_users = [
        (1, "Seed Customer", "seed-customer@example.com", "customer", 1),
        (2, "Seed Agent", "seed-agent@example.com", "agent", 1),
        (3, "Seed Admin", "seed-admin@example.com", "admin", 1),
    ]
    expected_attachments = [
        (
            1,
            1,
            1,
            1,
            "seed.pdf",
            "public/aa/bb/" + "a" * 32,
        )
    ]
    expected_internal_attachments = [
        (
            1,
            1,
            2,
            "seed-internal.pdf",
            "internal/cc/dd/" + "b" * 32,
        )
    ]

    command.upgrade(config, PREVIOUS_REVISION)
    _seed_revision_0007_rows(migration_database)

    command.upgrade(config, "head")
    command.check(config)

    assert _stamped_revision(migration_database) == _script_directory().get_current_head()
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, full_name, email, role, is_active FROM users ORDER BY id",
        )
        == expected_users
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, ticket_id, message_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_attachments ORDER BY id",
        )
        == expected_attachments
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, internal_note_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_internal_note_attachments ORDER BY id",
        )
        == expected_internal_attachments
    )

    users_sql = _table_sql(migration_database, "users")
    public_attachments_sql = _table_sql(migration_database, "ticket_attachments")
    internal_attachments_sql = _table_sql(migration_database, "ticket_internal_note_attachments")

    assert "ck_users_role" in users_sql
    assert "role IN ('customer', 'agent', 'admin')" in users_sql
    assert "NOT LIKE '%..%'" in public_attachments_sql
    assert "NOT LIKE '%..%'" in internal_attachments_sql
    assert "instr(" not in public_attachments_sql
    assert "instr(" not in internal_attachments_sql
    for constraint_name in (
        "ck_ticket_attachments_size_bytes_positive",
        "ck_ticket_attachments_original_filename_not_blank",
        "ck_ticket_attachments_content_type_not_blank",
        "ck_ticket_attachments_checksum_sha256_length",
        "ck_ticket_attachments_storage_key_public_prefix",
    ):
        assert constraint_name in public_attachments_sql
    for constraint_name in (
        "ck_ticket_internal_note_attachments_size_bytes_positive",
        "ck_ticket_internal_note_attachments_original_filename_not_blank",
        "ck_ticket_internal_note_attachments_content_type_not_blank",
        "ck_ticket_internal_note_attachments_checksum_sha256_length",
        "ck_ticket_internal_note_attachments_storage_key_internal_prefix",
    ):
        assert constraint_name in internal_attachments_sql

    _assert_user_role_insert_allowed(migration_database, "admin")
    _assert_user_role_insert_rejected(migration_database, "owner")
    _assert_user_role_insert_rejected(migration_database, "ADMIN")
    _assert_storage_key_insert_rejected(
        migration_database,
        "ticket_attachments",
        "public/aa/../bb/" + "c" * 32,
    )
    _assert_storage_key_insert_rejected(
        migration_database,
        "ticket_attachments",
        "internal/aa/bb/" + "c" * 32,
    )
    _assert_storage_key_insert_rejected(
        migration_database,
        "ticket_internal_note_attachments",
        "internal/aa/../bb/" + "d" * 32,
    )
    _assert_storage_key_insert_rejected(
        migration_database,
        "ticket_internal_note_attachments",
        "public/aa/bb/" + "d" * 32,
    )

    command.downgrade(config, PREVIOUS_REVISION)

    assert (
        _fetch_all(
            migration_database,
            "SELECT id, full_name, email, role, is_active FROM users ORDER BY id",
        )
        == expected_users
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, ticket_id, message_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_attachments ORDER BY id",
        )
        == expected_attachments
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, internal_note_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_internal_note_attachments ORDER BY id",
        )
        == expected_internal_attachments
    )
    assert "ck_users_role" not in _table_sql(migration_database, "users")
    assert "instr(storage_key, '..') = 0" in _table_sql(migration_database, "ticket_attachments")
    assert "instr(storage_key, '..') = 0" in _table_sql(
        migration_database, "ticket_internal_note_attachments"
    )
    _assert_user_role_insert_allowed(migration_database, "owner")

    command.upgrade(config, "head")

    assert (
        _fetch_all(
            migration_database,
            "SELECT id, full_name, email, role, is_active FROM users ORDER BY id",
        )
        == expected_users
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, ticket_id, message_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_attachments ORDER BY id",
        )
        == expected_attachments
    )
    assert (
        _fetch_all(
            migration_database,
            "SELECT id, internal_note_id, uploaded_by_id, original_filename, storage_key "
            "FROM ticket_internal_note_attachments ORDER BY id",
        )
        == expected_internal_attachments
    )
    _assert_user_role_insert_allowed(migration_database, "agent")
    _assert_user_role_insert_rejected(migration_database, "owner")


def test_upgrade_check_downgrade_and_reupgrade_use_temporary_database(
    migration_database, capsys
) -> None:
    config = _migration_config()
    head = _script_directory().get_current_head()

    assert head is not None
    assert not migration_database.exists()

    command.upgrade(config, "head")
    assert migration_database.exists()
    assert _stamped_revision(migration_database) == head

    command.check(config)
    assert "No new upgrade operations detected" in capsys.readouterr().out

    command.downgrade(config, "base")
    assert _stamped_revision(migration_database) is None
    assert "users" not in _database_tables(migration_database)

    command.upgrade(config, "head")
    assert _stamped_revision(migration_database) == head
    assert "users" in _database_tables(migration_database)
