from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.ticket_activity import TicketActivity
from app.models.user import User, UserRole

SUPPORT_TEAM_DISPLAY_NAME = "Support team"
_STAFF_ROLES = frozenset({UserRole.ADMIN.value, UserRole.AGENT.value})


class TicketActivityActorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None
    full_name: str
    role: str


class TicketActivityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    event_type: str
    visibility: str
    actor: TicketActivityActorRead
    details: dict[str, Any] | None
    is_backfilled: bool
    created_at: datetime


def build_ticket_activity_read(
    activity: TicketActivity, viewer: User
) -> TicketActivityRead:
    """Serialize one activity row, masking individual staff for customers."""
    actor = activity.actor
    if (
        viewer.role == UserRole.CUSTOMER.value
        and actor.role in _STAFF_ROLES
    ):
        actor_read = TicketActivityActorRead(
            id=None,
            full_name=SUPPORT_TEAM_DISPLAY_NAME,
            role=actor.role,
        )
    else:
        actor_read = TicketActivityActorRead.model_validate(actor)

    return TicketActivityRead(
        id=activity.id,
        ticket_id=activity.ticket_id,
        event_type=activity.event_type,
        visibility=activity.visibility,
        actor=actor_read,
        details=activity.details,
        is_backfilled=activity.is_backfilled,
        created_at=activity.created_at,
    )
