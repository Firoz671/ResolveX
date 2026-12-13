from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.ticket_internal_note_attachment import (
        TicketInternalNoteAttachment,
    )
    from app.models.user import User


class TicketInternalNote(Base):
    __tablename__ = "ticket_internal_notes"
    __table_args__ = (
        CheckConstraint(
            "length(trim(body)) > 0",
            name="ck_ticket_internal_notes_body_not_blank",
        ),
        Index(
            "ix_ticket_internal_notes_ticket_created_at",
            "ticket_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    ticket: Mapped["Ticket"] = relationship(back_populates="internal_notes")
    author: Mapped["User"] = relationship(
        back_populates="authored_internal_notes", foreign_keys=[author_id]
    )
    attachments: Mapped[list["TicketInternalNoteAttachment"]] = relationship(
        back_populates="internal_note",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=(
            "TicketInternalNoteAttachment.created_at, "
            "TicketInternalNoteAttachment.id"
        ),
    )
