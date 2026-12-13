from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.ticket import Ticket
from app.models.ticket_activity import TicketActivity, TicketActivityVisibility
from app.models.ticket_notification import TicketNotification
from app.models.user import User, UserRole
from app.schemas.ticket_notification import (
    NotificationEventType,
    NotificationListQuery,
)


class TicketNotificationError(Exception):
    """Base class for ticket-notification domain errors."""


class TicketNotificationNotFoundError(TicketNotificationError):
    """Raised when a notification is missing or not visible to the caller."""


def _notification_event_type(
    activity: TicketActivity,
) -> NotificationEventType | None:
    try:
        return NotificationEventType(activity.event_type)
    except ValueError:
        return None


def _active_user_ids(db: Session, user_ids: set[int | None]) -> set[int]:
    candidates = {user_id for user_id in user_ids if user_id is not None}
    if not candidates:
        return set()

    statement = select(User.id).where(
        User.id.in_(candidates),
        User.is_active.is_(True),
    )
    return set(db.scalars(statement).all())


def _active_admin_ids(
    db: Session, *, exclude_id: int | None = None
) -> set[int]:
    statement = select(User.id).where(
        User.role == UserRole.ADMIN.value,
        User.is_active.is_(True),
    )
    if exclude_id is not None:
        statement = statement.where(User.id != exclude_id)
    return set(db.scalars(statement).all())


def _public_counterpart_ids(
    db: Session, ticket: Ticket, actor: User
) -> set[int]:
    """Resolve the non-author recipients of a public message or attachment."""
    if actor.role == UserRole.CUSTOMER.value:
        if ticket.assigned_agent_id is not None:
            agent_ids = _active_user_ids(db, {ticket.assigned_agent_id})
            if agent_ids:
                return agent_ids
        return _active_admin_ids(db, exclude_id=actor.id)

    candidates: set[int | None] = {ticket.customer_id}
    if (
        actor.role == UserRole.ADMIN.value
        and ticket.assigned_agent_id is not None
    ):
        candidates.add(ticket.assigned_agent_id)
    return _active_user_ids(db, candidates) - {actor.id}


def _resolve_recipient_ids(
    db: Session,
    ticket: Ticket,
    activity: TicketActivity,
    actor: User,
) -> set[int]:
    event_type = _notification_event_type(activity)
    if event_type is None:
        return set()

    details = activity.details or {}

    if event_type is NotificationEventType.TICKET_CREATED:
        recipients = _active_admin_ids(db, exclude_id=actor.id)
    elif event_type is NotificationEventType.ASSIGNMENT_CHANGED:
        recipients = _active_user_ids(db, {details.get("to_agent_id")})
    elif event_type is NotificationEventType.PUBLIC_MESSAGE_CREATED:
        recipients = _public_counterpart_ids(db, ticket, actor)
    elif event_type is NotificationEventType.STATUS_CHANGED:
        candidates: set[int | None] = {ticket.customer_id}
        if (
            actor.role == UserRole.ADMIN.value
            and ticket.assigned_agent_id is not None
        ):
            candidates.add(ticket.assigned_agent_id)
        recipients = _active_user_ids(db, candidates)
    elif event_type is NotificationEventType.INTERNAL_NOTE_CREATED:
        recipients = _active_admin_ids(db, exclude_id=actor.id)
        if (
            ticket.assigned_agent_id is not None
            and ticket.assigned_agent_id != actor.id
        ):
            recipients |= _active_user_ids(db, {ticket.assigned_agent_id})
    elif event_type is NotificationEventType.PUBLIC_ATTACHMENT_UPLOADED:
        if details.get("message_id") is not None:
            return set()
        recipients = _public_counterpart_ids(db, ticket, actor)
    else:
        return set()

    recipients.discard(actor.id)
    return recipients


def create_notifications_for_activity(
    db: Session,
    *,
    ticket: Ticket,
    activity: TicketActivity,
    actor: User,
) -> list[TicketNotification]:
    """Add recipient notification rows to the caller's transaction.

    The caller owns the final commit. Unsupported activity events produce no
    notifications. No notification content is copied from the activity.
    """
    if activity.ticket_id != ticket.id:
        raise TicketNotificationError(
            "Notification activity must belong to the ticket"
        )

    if _notification_event_type(activity) is None:
        return []

    recipients = _resolve_recipient_ids(db, ticket, activity, actor)
    if not recipients:
        return []

    notifications = [
        TicketNotification(recipient_id=recipient_id, activity=activity)
        for recipient_id in sorted(recipients)
    ]
    db.add_all(notifications)
    return notifications


def _visible_notifications_statement(user: User):
    from app.services import ticket as ticket_service

    statement = (
        select(TicketNotification)
        .join(TicketNotification.activity)
        .join(TicketActivity.ticket)
        .where(TicketNotification.recipient_id == user.id)
    )

    criterion = ticket_service.visibility_criterion(user)
    if criterion is not None:
        statement = statement.where(criterion)

    if user.role == UserRole.CUSTOMER.value:
        statement = statement.where(
            TicketActivity.visibility == TicketActivityVisibility.PUBLIC.value
        )

    return statement


def _with_notification_relations(statement):
    return statement.options(
        selectinload(TicketNotification.activity).selectinload(
            TicketActivity.actor
        ),
        selectinload(TicketNotification.activity).selectinload(
            TicketActivity.ticket
        ),
    )


def list_notifications(
    db: Session,
    user: User,
    filters: NotificationListQuery,
) -> list[TicketNotification]:
    statement = _visible_notifications_statement(user)

    if filters.is_read is not None:
        if filters.is_read:
            statement = statement.where(TicketNotification.read_at.is_not(None))
        else:
            statement = statement.where(TicketNotification.read_at.is_(None))
    if filters.ticket_id is not None:
        statement = statement.where(
            TicketActivity.ticket_id == filters.ticket_id
        )
    if filters.event_type is not None:
        statement = statement.where(
            TicketActivity.event_type == filters.event_type.value
        )

    statement = _with_notification_relations(statement)
    statement = (
        statement.order_by(
            TicketActivity.created_at.desc(), TicketActivity.id.desc()
        )
        .offset(filters.skip)
        .limit(filters.limit)
    )
    return list(db.scalars(statement).all())


def unread_notification_count(db: Session, user: User) -> int:
    statement = _visible_notifications_statement(user).where(
        TicketNotification.read_at.is_(None)
    )
    count_statement = select(func.count()).select_from(statement.subquery())
    return int(db.scalar(count_statement) or 0)


def get_visible_notification(
    db: Session, notification_id: int, user: User
) -> TicketNotification:
    statement = _visible_notifications_statement(user).where(
        TicketNotification.id == notification_id
    )
    notification = db.scalar(_with_notification_relations(statement))
    if notification is None:
        raise TicketNotificationNotFoundError("Notification not found")
    return notification


def mark_notification_read(
    db: Session, notification_id: int, user: User
) -> TicketNotification:
    notification = get_visible_notification(db, notification_id, user)
    if notification.read_at is not None:
        return notification

    try:
        notification.read_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(notification)
    return notification


def mark_all_notifications_read(db: Session, user: User) -> int:
    visible_ids = _visible_notifications_statement(user).with_only_columns(
        TicketNotification.id
    )
    statement = (
        update(TicketNotification)
        .where(
            TicketNotification.id.in_(visible_ids),
            TicketNotification.read_at.is_(None),
        )
        .values(read_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    try:
        result = db.execute(statement)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return int(result.rowcount or 0)
