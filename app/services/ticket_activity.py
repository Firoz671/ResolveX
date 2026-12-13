from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket import TicketPriority, TicketStatus
from app.models.ticket_activity import (
    TicketActivity,
    TicketActivityEventType,
    TicketActivityVisibility,
)
from app.models.user import User, UserRole


class TicketActivityError(Exception):
    """Base class for ticket-activity domain errors."""


class TicketActivityDetailsError(TicketActivityError):
    """Raised when activity details do not match the event contract."""


EVENT_VISIBILITY: dict[TicketActivityEventType, TicketActivityVisibility] = {
    TicketActivityEventType.TICKET_CREATED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.STATUS_CHANGED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.PRIORITY_CHANGED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.ASSIGNMENT_CHANGED: TicketActivityVisibility.INTERNAL,
    TicketActivityEventType.PUBLIC_MESSAGE_CREATED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.INTERNAL_NOTE_CREATED: TicketActivityVisibility.INTERNAL,
    TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED: TicketActivityVisibility.PUBLIC,
    TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED: (
        TicketActivityVisibility.INTERNAL
    ),
    TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED: (
        TicketActivityVisibility.INTERNAL
    ),
}

EVENT_DETAIL_KEYS: dict[TicketActivityEventType, frozenset[str]] = {
    TicketActivityEventType.TICKET_CREATED: frozenset({"category_id"}),
    TicketActivityEventType.STATUS_CHANGED: frozenset(
        {"from_status", "to_status"}
    ),
    TicketActivityEventType.PRIORITY_CHANGED: frozenset(
        {"from_priority", "to_priority"}
    ),
    TicketActivityEventType.ASSIGNMENT_CHANGED: frozenset(
        {"from_agent_id", "to_agent_id"}
    ),
    TicketActivityEventType.PUBLIC_MESSAGE_CREATED: frozenset({"message_id"}),
    TicketActivityEventType.INTERNAL_NOTE_CREATED: frozenset(
        {"internal_note_id"}
    ),
    TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED: frozenset(
        {"attachment_id", "message_id"}
    ),
    TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED: frozenset(
        {"attachment_id", "message_id"}
    ),
    TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED: frozenset(
        {"attachment_id", "internal_note_id"}
    ),
    TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED: frozenset(
        {"attachment_id", "internal_note_id"}
    ),
}

_STATUS_VALUES = frozenset(status.value for status in TicketStatus)
_PRIORITY_VALUES = frozenset(priority.value for priority in TicketPriority)


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise TicketActivityDetailsError(
            f"Activity detail '{field}' must be a positive integer"
        )
    return value


def _optional_positive_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return _positive_int(value, field)


def _enum_value(value: Any, allowed: frozenset[str], field: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise TicketActivityDetailsError(
            f"Activity detail '{field}' is not a valid value"
        )
    return value


def validate_activity_details(
    event_type: TicketActivityEventType, details: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate and normalize allowlisted metadata for one event type."""
    if not isinstance(details, Mapping):
        raise TicketActivityDetailsError("Activity details must be a mapping")

    expected_keys = EVENT_DETAIL_KEYS[event_type]
    if set(details) != expected_keys:
        raise TicketActivityDetailsError(
            f"Activity details for '{event_type.value}' must contain exactly "
            f"{sorted(expected_keys)}"
        )

    normalized = dict(details)

    if event_type is TicketActivityEventType.TICKET_CREATED:
        normalized["category_id"] = _positive_int(
            normalized["category_id"], "category_id"
        )
    elif event_type is TicketActivityEventType.STATUS_CHANGED:
        normalized["from_status"] = _enum_value(
            normalized["from_status"], _STATUS_VALUES, "from_status"
        )
        normalized["to_status"] = _enum_value(
            normalized["to_status"], _STATUS_VALUES, "to_status"
        )
        if normalized["from_status"] == normalized["to_status"]:
            raise TicketActivityDetailsError(
                "Status change details must contain different statuses"
            )
    elif event_type is TicketActivityEventType.PRIORITY_CHANGED:
        normalized["from_priority"] = _enum_value(
            normalized["from_priority"], _PRIORITY_VALUES, "from_priority"
        )
        normalized["to_priority"] = _enum_value(
            normalized["to_priority"], _PRIORITY_VALUES, "to_priority"
        )
        if normalized["from_priority"] == normalized["to_priority"]:
            raise TicketActivityDetailsError(
                "Priority change details must contain different priorities"
            )
    elif event_type is TicketActivityEventType.ASSIGNMENT_CHANGED:
        normalized["from_agent_id"] = _optional_positive_int(
            normalized["from_agent_id"], "from_agent_id"
        )
        normalized["to_agent_id"] = _optional_positive_int(
            normalized["to_agent_id"], "to_agent_id"
        )
        if (
            normalized["from_agent_id"] is None
            and normalized["to_agent_id"] is None
        ):
            raise TicketActivityDetailsError(
                "Assignment change details must include an agent"
            )
        if (
            normalized["from_agent_id"] is not None
            and normalized["from_agent_id"] == normalized["to_agent_id"]
        ):
            raise TicketActivityDetailsError(
                "Assignment change details must describe a change"
            )
    elif event_type is TicketActivityEventType.PUBLIC_MESSAGE_CREATED:
        normalized["message_id"] = _positive_int(
            normalized["message_id"], "message_id"
        )
    elif event_type is TicketActivityEventType.INTERNAL_NOTE_CREATED:
        normalized["internal_note_id"] = _positive_int(
            normalized["internal_note_id"], "internal_note_id"
        )
    elif event_type in (
        TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED,
        TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED,
    ):
        normalized["attachment_id"] = _positive_int(
            normalized["attachment_id"], "attachment_id"
        )
        normalized["message_id"] = _optional_positive_int(
            normalized["message_id"], "message_id"
        )
    elif event_type in (
        TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED,
        TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED,
    ):
        normalized["attachment_id"] = _positive_int(
            normalized["attachment_id"], "attachment_id"
        )
        normalized["internal_note_id"] = _positive_int(
            normalized["internal_note_id"], "internal_note_id"
        )

    return normalized


def record_activity(
    db: Session,
    *,
    ticket_id: int,
    actor: User,
    event_type: TicketActivityEventType | str,
    details: Mapping[str, Any],
    created_at: datetime | None = None,
    is_backfilled: bool = False,
) -> TicketActivity:
    """Add an immutable activity row to the caller's transaction.

    The caller owns the final commit. No activity is flushed here, so it
    commits or rolls back atomically with the operation being recorded.
    """
    try:
        normalized_event_type = TicketActivityEventType(event_type)
    except ValueError as exc:
        raise TicketActivityError(
            f"Unknown ticket activity event type: {event_type!r}"
        ) from exc

    visibility = EVENT_VISIBILITY.get(normalized_event_type)
    if visibility is None:
        raise TicketActivityError(
            f"No visibility is configured for event type "
            f"'{normalized_event_type.value}'"
        )

    if isinstance(ticket_id, bool) or not isinstance(ticket_id, int) or ticket_id <= 0:
        raise TicketActivityError("Ticket activity must reference a ticket")
    if actor is None or actor.id is None:
        raise TicketActivityError("Ticket activity must reference an actor")

    validated_details = validate_activity_details(
        normalized_event_type, details
    )

    activity = TicketActivity(
        ticket_id=ticket_id,
        actor_id=actor.id,
        event_type=normalized_event_type.value,
        visibility=visibility.value,
        details=validated_details,
        is_backfilled=is_backfilled,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(activity)
    return activity


def list_activity(
    db: Session,
    ticket_id: int,
    user: User,
    skip: int = 0,
    limit: int = 20,
) -> list[TicketActivity]:
    """Return the visible activity timeline for one ticket, oldest first."""
    from app.services import ticket as ticket_service

    ticket = ticket_service.get_ticket(db, ticket_id, user)

    statement = select(TicketActivity).where(
        TicketActivity.ticket_id == ticket.id
    )
    if user.role == UserRole.CUSTOMER.value:
        statement = statement.where(
            TicketActivity.visibility == TicketActivityVisibility.PUBLIC.value
        )

    statement = (
        statement.options(selectinload(TicketActivity.actor))
        .order_by(TicketActivity.created_at.asc(), TicketActivity.id.asc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())
