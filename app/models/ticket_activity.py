import enum
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.ticket_notification import TicketNotification
    from app.models.user import User


class TicketActivityEventType(str, enum.Enum):
    TICKET_CREATED = "ticket_created"
    STATUS_CHANGED = "status_changed"
    PRIORITY_CHANGED = "priority_changed"
    ASSIGNMENT_CHANGED = "assignment_changed"
    PUBLIC_MESSAGE_CREATED = "public_message_created"
    INTERNAL_NOTE_CREATED = "internal_note_created"
    PUBLIC_ATTACHMENT_UPLOADED = "public_attachment_uploaded"
    PUBLIC_ATTACHMENT_DELETED = "public_attachment_deleted"
    INTERNAL_ATTACHMENT_UPLOADED = "internal_attachment_uploaded"
    INTERNAL_ATTACHMENT_DELETED = "internal_attachment_deleted"


class TicketActivityVisibility(str, enum.Enum):
    PUBLIC = "public"
    INTERNAL = "internal"


_EVENT_TYPE_VALUES = ", ".join(
    f"'{event_type.value}'" for event_type in TicketActivityEventType
)


class TicketActivity(Base):
    __tablename__ = "ticket_activities"
    __table_args__ = (
        CheckConstraint(
            f"event_type IN ({_EVENT_TYPE_VALUES})",
            name="ck_ticket_activities_event_type",
        ),
        CheckConstraint(
            "visibility IN ('public', 'internal')",
            name="ck_ticket_activities_visibility",
        ),
        Index(
            "ix_ticket_activities_ticket_created_at",
            "ticket_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    visibility: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    is_backfilled: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    ticket: Mapped["Ticket"] = relationship(back_populates="activities")
    actor: Mapped["User"] = relationship(
        back_populates="authored_activities", foreign_keys=[actor_id]
    )
    notifications: Mapped[list["TicketNotification"]] = relationship(
        back_populates="activity",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
