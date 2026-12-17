import enum
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.ticket_activity import TicketActivity
    from app.models.ticket_attachment import TicketAttachment
    from app.models.ticket_internal_note import TicketInternalNote
    from app.models.ticket_internal_note_attachment import (
        TicketInternalNoteAttachment,
    )
    from app.models.ticket_message import TicketMessage
    from app.models.ticket_notification import TicketNotification


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    AGENT = "agent"
    CUSTOMER = "customer"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint(
            "role IN ('customer', 'agent', 'admin')",
            name="ck_users_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default=UserRole.CUSTOMER.value, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    created_tickets: Mapped[list["Ticket"]] = relationship(
        back_populates="customer", foreign_keys="Ticket.customer_id", passive_deletes=True
    )
    assigned_tickets: Mapped[list["Ticket"]] = relationship(
        back_populates="assigned_agent",
        foreign_keys="Ticket.assigned_agent_id",
        passive_deletes=True,
    )
    authored_messages: Mapped[list["TicketMessage"]] = relationship(
        back_populates="author",
        foreign_keys="TicketMessage.author_id",
        passive_deletes=True,
    )
    authored_internal_notes: Mapped[list["TicketInternalNote"]] = relationship(
        back_populates="author",
        foreign_keys="TicketInternalNote.author_id",
        passive_deletes=True,
    )
    uploaded_ticket_attachments: Mapped[list["TicketAttachment"]] = relationship(
        back_populates="uploaded_by",
        foreign_keys="TicketAttachment.uploaded_by_id",
        passive_deletes=True,
    )
    uploaded_internal_note_attachments: Mapped[list["TicketInternalNoteAttachment"]] = relationship(
        back_populates="uploaded_by",
        foreign_keys="TicketInternalNoteAttachment.uploaded_by_id",
        passive_deletes=True,
    )
    authored_activities: Mapped[list["TicketActivity"]] = relationship(
        back_populates="actor",
        foreign_keys="TicketActivity.actor_id",
        passive_deletes=True,
    )
    received_notifications: Mapped[list["TicketNotification"]] = relationship(
        back_populates="recipient",
        foreign_keys="TicketNotification.recipient_id",
        passive_deletes=True,
    )
