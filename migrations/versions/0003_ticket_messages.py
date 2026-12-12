from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_ticket_messages"
down_revision: Union[str, None] = "0002_ticket_categories_and_tickets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ticket_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(trim(body)) > 0",
            name="ck_ticket_messages_body_not_blank",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name="fk_ticket_messages_ticket_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name="fk_ticket_messages_author_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_ticket_messages_id", "ticket_messages", ["id"])
    op.create_index(
        "ix_ticket_messages_ticket_id", "ticket_messages", ["ticket_id"]
    )
    op.create_index(
        "ix_ticket_messages_author_id", "ticket_messages", ["author_id"]
    )
    op.create_index(
        "ix_ticket_messages_created_at", "ticket_messages", ["created_at"]
    )
    op.create_index(
        "ix_ticket_messages_ticket_created_at",
        "ticket_messages",
        ["ticket_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ticket_messages_ticket_created_at", table_name="ticket_messages"
    )
    op.drop_index("ix_ticket_messages_created_at", table_name="ticket_messages")
    op.drop_index("ix_ticket_messages_author_id", table_name="ticket_messages")
    op.drop_index("ix_ticket_messages_ticket_id", table_name="ticket_messages")
    op.drop_index("ix_ticket_messages_id", table_name="ticket_messages")
    op.drop_table("ticket_messages")
