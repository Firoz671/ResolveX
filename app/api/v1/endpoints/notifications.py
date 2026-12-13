from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.schemas.ticket_notification import (
    NotificationListQuery,
    NotificationReadAllResult,
    NotificationUnreadCountRead,
    TicketNotificationRead,
    build_ticket_notification_read,
)
from app.services import ticket_notification as ticket_notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=list[TicketNotificationRead])
def list_notifications(
    filters: Annotated[NotificationListQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    notifications = ticket_notification_service.list_notifications(
        db, current_user, filters
    )
    return [
        build_ticket_notification_read(notification, current_user)
        for notification in notifications
    ]


@router.get("/unread-count", response_model=NotificationUnreadCountRead)
def get_unread_notification_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return NotificationUnreadCountRead(
        unread_count=ticket_notification_service.unread_notification_count(
            db, current_user
        )
    )


@router.patch("/read-all", response_model=NotificationReadAllResult)
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return NotificationReadAllResult(
        updated=ticket_notification_service.mark_all_notifications_read(
            db, current_user
        )
    )


@router.patch(
    "/{notification_id}/read",
    response_model=TicketNotificationRead,
)
def mark_notification_read(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        notification = ticket_notification_service.mark_notification_read(
            db, notification_id, current_user
        )
    except ticket_notification_service.TicketNotificationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    return build_ticket_notification_read(notification, current_user)
