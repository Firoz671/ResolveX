from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket import Ticket
from app.models.ticket_activity import TicketActivityEventType
from app.models.ticket_internal_note import TicketInternalNote
from app.models.user import User, UserRole
from app.schemas.ticket_internal_note import TicketInternalNoteCreate
from app.services import ticket_activity as ticket_activity_service
from app.services import ticket_notification as ticket_notification_service


class TicketInternalNoteError(Exception):
    """Base class for ticket internal-note domain errors."""


class TicketInternalNoteInactiveUserError(TicketInternalNoteError):
    """Raised when an inactive user attempts to access internal notes."""


class TicketInternalNoteStaffRequiredError(TicketInternalNoteError):
    """Raised when a non-staff user attempts to access internal notes."""


class TicketInternalNoteTicketNotFoundError(TicketInternalNoteError):
    """Raised when a ticket is missing or invisible to the current agent."""


def get_staff_ticket(db: Session, ticket_id: int, user: User) -> Ticket:
    """Resolve a ticket for a staff member without exposing foreign tickets."""
    if not user.is_active:
        raise TicketInternalNoteInactiveUserError(
            "Inactive users cannot access internal notes"
        )
    if user.role not in (UserRole.ADMIN.value, UserRole.AGENT.value):
        raise TicketInternalNoteStaffRequiredError(
            "Only administrators and agents can access internal notes"
        )

    statement = select(Ticket).where(Ticket.id == ticket_id)
    if user.role == UserRole.AGENT.value:
        statement = statement.where(Ticket.assigned_agent_id == user.id)

    ticket = db.scalar(statement)
    if ticket is None:
        raise TicketInternalNoteTicketNotFoundError("Ticket not found")
    return ticket


def _get_staff_ticket(db: Session, ticket_id: int, user: User) -> Ticket:
    """Backward-compatible private alias for staff ticket resolution."""
    return get_staff_ticket(db, ticket_id, user)


def create_internal_note(
    db: Session,
    ticket_id: int,
    payload: TicketInternalNoteCreate,
    author: User,
) -> TicketInternalNote:
    ticket = _get_staff_ticket(db, ticket_id, author)

    note = TicketInternalNote(
        ticket_id=ticket.id,
        author_id=author.id,
        body=payload.body,
    )
    try:
        db.add(note)
        db.flush()
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=author,
            event_type=TicketActivityEventType.INTERNAL_NOTE_CREATED,
            details={"internal_note_id": note.id},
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
    db.refresh(note)
    return note


def list_internal_notes(
    db: Session,
    ticket_id: int,
    user: User,
    skip: int = 0,
    limit: int = 20,
) -> list[TicketInternalNote]:
    _get_staff_ticket(db, ticket_id, user)

    statement = (
        select(TicketInternalNote)
        .where(TicketInternalNote.ticket_id == ticket_id)
        .options(selectinload(TicketInternalNote.author))
        .order_by(TicketInternalNote.created_at.asc(), TicketInternalNote.id.asc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())
