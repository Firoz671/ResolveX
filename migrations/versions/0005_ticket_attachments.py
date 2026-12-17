from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_ticket_attachments"
down_revision: Union[str, None] = "0004_ticket_internal_notes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _storage_key_check(scope: str) -> str:
    """Build the original storage-key containment check for the target dialect.

    The historical expression used SQLite's instr(). Existing SQLite databases
    have already applied this revision, so hiding the SQLite expression behind
    a dialect check preserves their schema exactly while giving PostgreSQL a
    valid equivalent on a fresh upgrade. Revision 0008 later replaces this
    check with the portable NOT LIKE form on both dialects.
    """
    if op.get_context().dialect.name == "sqlite":
        return f"storage_key LIKE '{scope}/%' AND instr(storage_key, '..') = 0"
    return f"storage_key LIKE '{scope}/%' AND position('..' in storage_key) = 0"


def upgrade() -> None:
    op.create_table(
        "ticket_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "size_bytes > 0",
            name="ck_ticket_attachments_size_bytes_positive",
        ),
        sa.CheckConstraint(
            "length(trim(original_filename)) > 0",
            name="ck_ticket_attachments_original_filename_not_blank",
        ),
        sa.CheckConstraint(
            "length(trim(content_type)) > 0",
            name="ck_ticket_attachments_content_type_not_blank",
        ),
        sa.CheckConstraint(
            "length(checksum_sha256) = 64",
            name="ck_ticket_attachments_checksum_sha256_length",
        ),
        sa.CheckConstraint(
            _storage_key_check("public"),
            name="ck_ticket_attachments_storage_key_public_prefix",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name="fk_ticket_attachments_ticket_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["ticket_messages.id"],
            name="fk_ticket_attachments_message_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"],
            ["users.id"],
            name="fk_ticket_attachments_uploaded_by_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_ticket_attachments_id", "ticket_attachments", ["id"])
    op.create_index(
        "ix_ticket_attachments_ticket_id", "ticket_attachments", ["ticket_id"]
    )
    op.create_index(
        "ix_ticket_attachments_message_id", "ticket_attachments", ["message_id"]
    )
    op.create_index(
        "ix_ticket_attachments_uploaded_by_id",
        "ticket_attachments",
        ["uploaded_by_id"],
    )
    op.create_index(
        "ix_ticket_attachments_created_at", "ticket_attachments", ["created_at"]
    )
    op.create_index(
        "ix_ticket_attachments_storage_key",
        "ticket_attachments",
        ["storage_key"],
        unique=True,
    )
    op.create_index(
        "ix_ticket_attachments_ticket_created_at",
        "ticket_attachments",
        ["ticket_id", "created_at", "id"],
    )

    op.create_table(
        "ticket_internal_note_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("internal_note_id", sa.Integer(), nullable=False),
        sa.Column("uploaded_by_id", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "size_bytes > 0",
            name="ck_ticket_internal_note_attachments_size_bytes_positive",
        ),
        sa.CheckConstraint(
            "length(trim(original_filename)) > 0",
            name="ck_ticket_internal_note_attachments_original_filename_not_blank",
        ),
        sa.CheckConstraint(
            "length(trim(content_type)) > 0",
            name="ck_ticket_internal_note_attachments_content_type_not_blank",
        ),
        sa.CheckConstraint(
            "length(checksum_sha256) = 64",
            name="ck_ticket_internal_note_attachments_checksum_sha256_length",
        ),
        sa.CheckConstraint(
            _storage_key_check("internal"),
            name="ck_ticket_internal_note_attachments_storage_key_internal_prefix",
        ),
        sa.ForeignKeyConstraint(
            ["internal_note_id"],
            ["ticket_internal_notes.id"],
            name="fk_ticket_internal_note_attachments_internal_note_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"],
            ["users.id"],
            name="fk_ticket_internal_note_attachments_uploaded_by_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_id",
        "ticket_internal_note_attachments",
        ["id"],
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_internal_note_id",
        "ticket_internal_note_attachments",
        ["internal_note_id"],
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_uploaded_by_id",
        "ticket_internal_note_attachments",
        ["uploaded_by_id"],
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_created_at",
        "ticket_internal_note_attachments",
        ["created_at"],
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_storage_key",
        "ticket_internal_note_attachments",
        ["storage_key"],
        unique=True,
    )
    op.create_index(
        "ix_ticket_internal_note_attachments_note_created_at",
        "ticket_internal_note_attachments",
        ["internal_note_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ticket_internal_note_attachments_note_created_at",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_index(
        "ix_ticket_internal_note_attachments_storage_key",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_index(
        "ix_ticket_internal_note_attachments_created_at",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_index(
        "ix_ticket_internal_note_attachments_uploaded_by_id",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_index(
        "ix_ticket_internal_note_attachments_internal_note_id",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_index(
        "ix_ticket_internal_note_attachments_id",
        table_name="ticket_internal_note_attachments",
    )
    op.drop_table("ticket_internal_note_attachments")

    op.drop_index(
        "ix_ticket_attachments_ticket_created_at",
        table_name="ticket_attachments",
    )
    op.drop_index(
        "ix_ticket_attachments_storage_key", table_name="ticket_attachments"
    )
    op.drop_index(
        "ix_ticket_attachments_created_at", table_name="ticket_attachments"
    )
    op.drop_index(
        "ix_ticket_attachments_uploaded_by_id", table_name="ticket_attachments"
    )
    op.drop_index(
        "ix_ticket_attachments_message_id", table_name="ticket_attachments"
    )
    op.drop_index("ix_ticket_attachments_ticket_id", table_name="ticket_attachments")
    op.drop_index("ix_ticket_attachments_id", table_name="ticket_attachments")
    op.drop_table("ticket_attachments")
