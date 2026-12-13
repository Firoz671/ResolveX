import enum
import secrets
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    event,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db.base import Base
from app.models.ticket_category import TicketCategory
from app.models.user import User, UserRole

if TYPE_CHECKING:
    from app.models.ticket_activity import TicketActivity
    from app.models.ticket_attachment import TicketAttachment
    from app.models.ticket_internal_note import TicketInternalNote
    from app.models.ticket_message import TicketMessage


class TicketStatus(str, enum.Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    PENDING = "pending"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TicketPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


# Short aliases for callers that refer to the domain enums simply as Status/Priority.
Status = TicketStatus
Priority = TicketPriority


class InvalidTicketReferenceError(ValueError):
    """Raised when a ticket references a missing or incompatible record."""


def generate_ticket_number() -> str:
    """Return a human-readable, collision-resistant ticket reference."""
    now = datetime.now(timezone.utc)
    suffix = secrets.token_hex(4).upper()
    return f"TKT-{now:%Y%m%d}-{suffix}"


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'in_progress', 'pending', 'resolved', 'closed')",
            name="ck_tickets_status",
        ),
        CheckConstraint(
            "priority IN ('low', 'medium', 'high', 'urgent')",
            name="ck_tickets_priority",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_number: Mapped[str] = mapped_column(
        String(24), unique=True, index=True, nullable=False, default=generate_ticket_number
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=TicketStatus.OPEN.value, nullable=False, index=True
    )
    priority: Mapped[str] = mapped_column(
        String(20), default=TicketPriority.MEDIUM.value, nullable=False, index=True
    )
    category_id: Mapped[int] = mapped_column(
        ForeignKey("ticket_categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assigned_agent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    category: Mapped["TicketCategory"] = relationship(back_populates="tickets")
    customer: Mapped["User"] = relationship(
        back_populates="created_tickets", foreign_keys=[customer_id]
    )
    assigned_agent: Mapped[Optional["User"]] = relationship(
        back_populates="assigned_tickets", foreign_keys=[assigned_agent_id]
    )
    messages: Mapped[list["TicketMessage"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TicketMessage.created_at, TicketMessage.id",
    )
    internal_notes: Mapped[list["TicketInternalNote"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TicketInternalNote.created_at, TicketInternalNote.id",
    )
    attachments: Mapped[list["TicketAttachment"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TicketAttachment.created_at, TicketAttachment.id",
    )
    activities: Mapped[list["TicketActivity"]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="TicketActivity.created_at, TicketActivity.id",
    )


def _find_user(session: Session, user_id: int) -> User | None:
    for candidate in session.new:
        if isinstance(candidate, User) and candidate.id == user_id:
            return candidate
    with session.no_autoflush:
        return session.get(User, user_id)


def _validate_ticket(ticket: Ticket, session: Session) -> None:
    customer = ticket.__dict__.get("customer")
    if customer is None:
        if ticket.customer_id is None:
            raise InvalidTicketReferenceError("Ticket must reference a customer")
        customer = _find_user(session, ticket.customer_id)
        if customer is None:
            raise InvalidTicketReferenceError("Referenced customer does not exist")
    if customer.role != UserRole.CUSTOMER.value:
        raise InvalidTicketReferenceError("Ticket customer must have the customer role")

    category = ticket.__dict__.get("category")
    if category is None:
        if ticket.category_id is None:
            raise InvalidTicketReferenceError("Ticket must reference a category")
        with session.no_autoflush:
            category = session.get(TicketCategory, ticket.category_id)
        if category is None:
            raise InvalidTicketReferenceError("Referenced category does not exist")

    agent = ticket.__dict__.get("assigned_agent")
    if agent is None:
        if ticket.assigned_agent_id is None:
            return
        agent = _find_user(session, ticket.assigned_agent_id)
        if agent is None:
            raise InvalidTicketReferenceError("Referenced assigned agent does not exist")
    if agent.role != UserRole.AGENT.value:
        raise InvalidTicketReferenceError("Assigned agent must have the agent role")


@event.listens_for(Session, "before_flush")
def validate_ticket_references(
    session: Session, flush_context: object, instances: object
) -> None:
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, Ticket):
            _validate_ticket(obj, session)
