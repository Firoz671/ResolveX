from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Index, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.ticket_activity import TicketActivity
    from app.models.user import User


class TicketNotification(Base):
    __tablename__ = "ticket_notifications"
    __table_args__ = (
        UniqueConstraint(
            "recipient_id",
            "activity_id",
            name="uq_ticket_notifications_recipient_activity",
        ),
        Index(
            "ix_ticket_notifications_recipient_read_at",
            "recipient_id",
            "read_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    recipient_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    activity_id: Mapped[int] = mapped_column(
        ForeignKey("ticket_activities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    read_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    recipient: Mapped["User"] = relationship(
        back_populates="received_notifications",
        foreign_keys=[recipient_id],
    )
    activity: Mapped["TicketActivity"] = relationship(
        back_populates="notifications"
    )
