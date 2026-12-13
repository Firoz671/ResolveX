from datetime import datetime, timezone
from typing import TYPE_CHECKING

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
    from app.models.ticket_internal_note import TicketInternalNote
    from app.models.user import User


class TicketInternalNoteAttachment(Base):
    __tablename__ = "ticket_internal_note_attachments"
    __table_args__ = (
        CheckConstraint(
            "size_bytes > 0",
            name="ck_ticket_internal_note_attachments_size_bytes_positive",
        ),
        CheckConstraint(
            "length(trim(original_filename)) > 0",
            name="ck_ticket_internal_note_attachments_original_filename_not_blank",
        ),
        CheckConstraint(
            "length(trim(content_type)) > 0",
            name="ck_ticket_internal_note_attachments_content_type_not_blank",
        ),
        CheckConstraint(
            "length(checksum_sha256) = 64",
            name="ck_ticket_internal_note_attachments_checksum_sha256_length",
        ),
        CheckConstraint(
            "storage_key LIKE 'internal/%' AND instr(storage_key, '..') = 0",
            name="ck_ticket_internal_note_attachments_storage_key_internal_prefix",
        ),
        Index(
            "ix_ticket_internal_note_attachments_note_created_at",
            "internal_note_id",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    internal_note_id: Mapped[int] = mapped_column(
        ForeignKey("ticket_internal_notes.id", ondelete="CASCADE"),
        nullable=False,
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

    internal_note: Mapped["TicketInternalNote"] = relationship(
        back_populates="attachments"
    )
    uploaded_by: Mapped["User"] = relationship(
        back_populates="uploaded_internal_note_attachments",
        foreign_keys=[uploaded_by_id],
    )
