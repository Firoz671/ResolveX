from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket import TicketStatus
from app.models.ticket_activity import TicketActivityEventType
from app.models.ticket_message import TicketMessage
from app.models.user import User
from app.schemas.ticket_message import TicketMessageCreate
from app.services import ticket as ticket_service
from app.services import ticket_activity as ticket_activity_service
from app.services import ticket_notification as ticket_notification_service


class TicketMessageError(Exception):
    """Base class for ticket-message domain errors."""


class TicketClosedForMessagingError(TicketMessageError):
    """Raised when a message is posted to a closed ticket."""


def create_message(
    db: Session,
    ticket_id: int,
    payload: TicketMessageCreate,
    author: User,
) -> TicketMessage:
    ticket = ticket_service.get_ticket(db, ticket_id, author)

    if ticket.status == TicketStatus.CLOSED.value:
        raise TicketClosedForMessagingError(
            "Closed tickets cannot receive new messages"
        )

    now = datetime.now(timezone.utc)
    message = TicketMessage(
        ticket_id=ticket.id,
        author_id=author.id,
        body=payload.body,
    )
    try:
        db.add(message)
        ticket.updated_at = now
        db.flush()
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=author,
            event_type=TicketActivityEventType.PUBLIC_MESSAGE_CREATED,
            details={"message_id": message.id},
            created_at=now,
        )
        ticket_notification_service.create_notifications_for_activity(
            db,
            ticket=ticket,
            activity=activity,
            actor=author,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(message)
    return message


def list_messages(
    db: Session,
    ticket_id: int,
    user: User,
    skip: int = 0,
    limit: int = 20,
) -> list[TicketMessage]:
    ticket_service.get_ticket(db, ticket_id, user)

    statement = (
        select(TicketMessage)
        .where(TicketMessage.ticket_id == ticket_id)
        .options(selectinload(TicketMessage.author))
        .order_by(TicketMessage.created_at.asc(), TicketMessage.id.asc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())
