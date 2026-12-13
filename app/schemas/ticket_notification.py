import enum
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.ticket_notification import TicketNotification
from app.models.user import User, UserRole
from app.schemas.ticket_activity import SUPPORT_TEAM_DISPLAY_NAME

_STAFF_ROLES = frozenset({UserRole.ADMIN.value, UserRole.AGENT.value})


class NotificationEventType(str, enum.Enum):
    TICKET_CREATED = "ticket_created"
    ASSIGNMENT_CHANGED = "assignment_changed"
    PUBLIC_MESSAGE_CREATED = "public_message_created"
    STATUS_CHANGED = "status_changed"
    INTERNAL_NOTE_CREATED = "internal_note_created"
    PUBLIC_ATTACHMENT_UPLOADED = "public_attachment_uploaded"


class NotificationListQuery(BaseModel):
    """Validated query parameters for notification listing."""

    model_config = ConfigDict(extra="forbid")

    is_read: bool | None = Field(
        default=None, description="Filter by read state."
    )
    ticket_id: int | None = Field(
        default=None, gt=0, description="Filter by ticket."
    )
    event_type: NotificationEventType | None = Field(
        default=None, description="Filter by notification event type."
    )
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class TicketNotificationActorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None
    full_name: str
    role: str


class TicketNotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    ticket_number: str
    ticket_title: str
    event_type: str
    actor: TicketNotificationActorRead
    is_read: bool
    read_at: datetime | None
    created_at: datetime


class NotificationUnreadCountRead(BaseModel):
    unread_count: int


class NotificationReadAllResult(BaseModel):
    updated: int


def build_ticket_notification_read(
    notification: TicketNotification, viewer: User
) -> TicketNotificationRead:
    """Serialize one notification without exposing private activity data."""
    activity = notification.activity
    actor = activity.actor

    if (
        viewer.role == UserRole.CUSTOMER.value
        and actor.role in _STAFF_ROLES
    ):
        actor_read = TicketNotificationActorRead(
            id=None,
            full_name=SUPPORT_TEAM_DISPLAY_NAME,
            role=actor.role,
        )
    else:
        actor_read = TicketNotificationActorRead.model_validate(actor)

    return TicketNotificationRead(
        id=notification.id,
        ticket_id=activity.ticket_id,
        ticket_number=activity.ticket.ticket_number,
        ticket_title=activity.ticket.title,
        event_type=activity.event_type,
        actor=actor_read,
        is_read=notification.read_at is not None,
        read_at=notification.read_at,
        created_at=activity.created_at,
    )
