from typing import Sequence, Union

from alembic import op

revision: str = "0008_portable_constraints_and_role_check"
down_revision: Union[str, None] = "0007_ticket_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _replace_storage_key_check(table_name: str, constraint_name: str, scope: str) -> None:
    # Batch mode emits plain ALTER TABLE on databases that support it and
    # recreates the table on SQLite, which cannot drop or add CHECK
    # constraints in place.
    with op.batch_alter_table(table_name) as batch_op:
        batch_op.drop_constraint(constraint_name, type_="check")
        batch_op.create_check_constraint(
            constraint_name,
            f"storage_key LIKE '{scope}/%' AND storage_key NOT LIKE '%..%'",
        )


def _legacy_storage_key_check(scope: str) -> str:
    # The 0005 expression uses SQLite's instr(). Keep the exact expression on
    # SQLite and use the standard POSITION syntax elsewhere so the downgrade
    # remains valid on PostgreSQL.
    if op.get_bind().dialect.name == "sqlite":
        return f"storage_key LIKE '{scope}/%' AND instr(storage_key, '..') = 0"
    return f"storage_key LIKE '{scope}/%' AND position('..' in storage_key) = 0"


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.create_check_constraint(
            "ck_users_role",
            "role IN ('customer', 'agent', 'admin')",
        )

    _replace_storage_key_check(
        "ticket_attachments",
        "ck_ticket_attachments_storage_key_public_prefix",
        "public",
    )
    _replace_storage_key_check(
        "ticket_internal_note_attachments",
        "ck_ticket_internal_note_attachments_storage_key_internal_prefix",
        "internal",
    )


def downgrade() -> None:
    # Restore the legacy containment checks so a SQLite downgrade returns to
    # the exact 0007 schema.
    for table_name, constraint_name, scope in (
        (
            "ticket_internal_note_attachments",
            "ck_ticket_internal_note_attachments_storage_key_internal_prefix",
            "internal",
        ),
        (
            "ticket_attachments",
            "ck_ticket_attachments_storage_key_public_prefix",
            "public",
        ),
    ):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(constraint_name, type_="check")
            batch_op.create_check_constraint(
                constraint_name,
                _legacy_storage_key_check(scope),
            )

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("ck_users_role", type_="check")
