from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_ticket_notifications"
down_revision: Union[str, None] = "0006_ticket_activities"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ticket_notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("recipient_id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["recipient_id"],
            ["users.id"],
            name="fk_ticket_notifications_recipient_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["activity_id"],
            ["ticket_activities.id"],
            name="fk_ticket_notifications_activity_id",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "recipient_id",
            "activity_id",
            name="uq_ticket_notifications_recipient_activity",
        ),
    )
    op.create_index(
        "ix_ticket_notifications_id", "ticket_notifications", ["id"]
    )
    op.create_index(
        "ix_ticket_notifications_recipient_id",
        "ticket_notifications",
        ["recipient_id"],
    )
    op.create_index(
        "ix_ticket_notifications_activity_id",
        "ticket_notifications",
        ["activity_id"],
    )
    op.create_index(
        "ix_ticket_notifications_recipient_read_at",
        "ticket_notifications",
        ["recipient_id", "read_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ticket_notifications_recipient_read_at",
        table_name="ticket_notifications",
    )
    op.drop_index(
        "ix_ticket_notifications_activity_id",
        table_name="ticket_notifications",
    )
    op.drop_index(
        "ix_ticket_notifications_recipient_id",
        table_name="ticket_notifications",
    )
    op.drop_index(
        "ix_ticket_notifications_id", table_name="ticket_notifications"
    )
    op.drop_table("ticket_notifications")
