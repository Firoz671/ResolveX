from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
)

from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.ticket_message import TicketMessage
    from app.models.user import User


class TicketAttachment(Base):
    __tablename__ = "ticket_attachments"
    __table_args__ = (
        CheckConstraint(
            "size_bytes > 0",
            name="ck_ticket_attachments_size_bytes_positive",
        ),
        CheckConstraint(
            "length(trim(original_filename)) > 0",
            name="ck_ticket_attachments_original_filename_not_blank",
        ),
        CheckConstraint(
            "length(trim(content_type)) > 0",
            name="ck_ticket_attachments_content_type_not_blank",
        ),
        CheckConstraint(
            "length(checksum_sha256) = 64",
            name="ck_ticket_attachments_checksum_sha256_length",
        ),
        CheckConstraint(
            "storage_key LIKE 'public/%' AND instr(storage_key, '..') = 0",
            name="ck_ticket_attachments_storage_key_public_prefix",
        ),
        Index(
            "ix_ticket_attachments_ticket_created_at",
            "ticket_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("ticket_messages.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    uploaded_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    ticket: Mapped["Ticket"] = relationship(back_populates="attachments")
    message: Mapped[Optional["TicketMessage"]] = relationship(
        back_populates="attachments"
    )
    uploaded_by: Mapped["User"] = relationship(
        back_populates="uploaded_ticket_attachments",
        foreign_keys=[uploaded_by_id],
    )
