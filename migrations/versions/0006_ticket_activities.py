from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_ticket_activities"
down_revision: Union[str, None] = "0005_ticket_attachments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ticket_activities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("visibility", sa.String(length=20), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column(
            "is_backfilled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ("
            "'ticket_created', "
            "'status_changed', "
            "'priority_changed', "
            "'assignment_changed', "
            "'public_message_created', "
            "'internal_note_created', "
            "'public_attachment_uploaded', "
            "'public_attachment_deleted', "
            "'internal_attachment_uploaded', "
            "'internal_attachment_deleted'"
            ")",
            name="ck_ticket_activities_event_type",
        ),
        sa.CheckConstraint(
            "visibility IN ('public', 'internal')",
            name="ck_ticket_activities_visibility",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
            name="fk_ticket_activities_ticket_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name="fk_ticket_activities_actor_id",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_ticket_activities_id", "ticket_activities", ["id"])
    op.create_index(
        "ix_ticket_activities_ticket_id", "ticket_activities", ["ticket_id"]
    )
    op.create_index(
        "ix_ticket_activities_actor_id", "ticket_activities", ["actor_id"]
    )
    op.create_index(
        "ix_ticket_activities_event_type", "ticket_activities", ["event_type"]
    )
    op.create_index(
        "ix_ticket_activities_created_at", "ticket_activities", ["created_at"]
    )
    op.create_index(
        "ix_ticket_activities_ticket_created_at",
        "ticket_activities",
        ["ticket_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ticket_activities_ticket_created_at", table_name="ticket_activities"
    )
    op.drop_index(
        "ix_ticket_activities_created_at", table_name="ticket_activities"
    )
    op.drop_index(
        "ix_ticket_activities_event_type", table_name="ticket_activities"
    )
    op.drop_index("ix_ticket_activities_actor_id", table_name="ticket_activities")
    op.drop_index("ix_ticket_activities_ticket_id", table_name="ticket_activities")
    op.drop_index("ix_ticket_activities_id", table_name="ticket_activities")
    op.drop_table("ticket_activities")
