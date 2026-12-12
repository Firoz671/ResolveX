from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_db,
    require_admin,
    require_agent,
    require_customer,
    require_staff,
)
from app.models.user import User
from app.schemas.ticket import (
    TicketAssign,
    TicketCreate,
    TicketListQuery,
    TicketPriorityUpdate,
    TicketRead,
    TicketStatusUpdate,
    TicketUpdate,
)
from app.schemas.ticket_internal_note import (
    TicketInternalNoteCreate,
    TicketInternalNoteRead,
)
from app.schemas.ticket_message import TicketMessageCreate, TicketMessageRead
from app.services import ticket as ticket_service
from app.services import ticket_internal_note as ticket_internal_note_service
from app.services import ticket_message as ticket_message_service

router = APIRouter(prefix="/tickets", tags=["Tickets"])


@router.post("", response_model=TicketRead, status_code=status.HTTP_201_CREATED)
def create_ticket(
    payload: TicketCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_customer),
):
    try:
        return ticket_service.create_ticket(db, current_user, payload)
    except ticket_service.TicketCategoryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.InactiveTicketCategoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("", response_model=list[TicketRead])
def list_tickets(
    filters: Annotated[TicketListQuery, Query()],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_service.list_tickets(db, current_user, filters=filters)
    except ticket_service.TicketFilterForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/assigned", response_model=list[TicketRead])
def list_assigned_tickets(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_agent),
):
    return ticket_service.list_assigned_tickets(db, current_user, skip, limit)


@router.get("/{ticket_id}", response_model=TicketRead)
def get_ticket(
    ticket_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_service.get_ticket(db, ticket_id, current_user)
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/{ticket_id}/messages",
    response_model=TicketMessageRead,
    status_code=status.HTTP_201_CREATED,
)
def create_ticket_message(
    ticket_id: int,
    payload: TicketMessageCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_message_service.create_message(
            db, ticket_id, payload, current_user
        )
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_message_service.TicketClosedForMessagingError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/{ticket_id}/messages", response_model=list[TicketMessageRead])
def list_ticket_messages(
    ticket_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_message_service.list_messages(
            db, ticket_id, current_user, skip, limit
        )
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/{ticket_id}/internal-notes",
    response_model=TicketInternalNoteRead,
    status_code=status.HTTP_201_CREATED,
)
def create_ticket_internal_note(
    ticket_id: int,
    payload: TicketInternalNoteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return ticket_internal_note_service.create_internal_note(
            db, ticket_id, payload, current_user
        )
    except ticket_internal_note_service.TicketInternalNoteInactiveUserError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except ticket_internal_note_service.TicketInternalNoteStaffRequiredError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ticket_internal_note_service.TicketInternalNoteTicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get(
    "/{ticket_id}/internal-notes",
    response_model=list[TicketInternalNoteRead],
)
def list_ticket_internal_notes(
    ticket_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return ticket_internal_note_service.list_internal_notes(
            db, ticket_id, current_user, skip, limit
        )
    except ticket_internal_note_service.TicketInternalNoteInactiveUserError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except ticket_internal_note_service.TicketInternalNoteStaffRequiredError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ticket_internal_note_service.TicketInternalNoteTicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.patch("/{ticket_id}", response_model=TicketRead)
def update_ticket(
    ticket_id: int,
    payload: TicketUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_service.update_ticket(db, ticket_id, payload, current_user)
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.TicketEditForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ticket_service.TicketNotEditableError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ticket_service.TicketCategoryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.InactiveTicketCategoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.patch("/{ticket_id}/assign", response_model=TicketRead)
def assign_ticket(
    ticket_id: int,
    payload: TicketAssign,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    try:
        return ticket_service.assign_ticket(db, ticket_id, payload.assigned_agent_id)
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.AssignedAgentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.InvalidAssignedAgentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.patch("/{ticket_id}/status", response_model=TicketRead)
def update_ticket_status(
    ticket_id: int,
    payload: TicketStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return ticket_service.update_ticket_status(
            db, ticket_id, payload.status, current_user
        )
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.TicketStaffActionForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ticket_service.InvalidTicketStatusTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch("/{ticket_id}/priority", response_model=TicketRead)
def update_ticket_priority(
    ticket_id: int,
    payload: TicketPriorityUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return ticket_service.update_ticket_priority(
            db, ticket_id, payload.priority, current_user
        )
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.TicketStaffActionForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
