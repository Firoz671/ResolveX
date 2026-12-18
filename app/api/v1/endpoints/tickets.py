import logging
from collections.abc import Iterator
from typing import Annotated, BinaryIO, NoReturn, Protocol
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.types import Receive, Scope, Send

from app.api.deps import (
    get_attachment_storage,
    get_current_user,
    get_db,
    require_admin,
    require_agent,
    require_customer,
    require_staff,
)
from app.core.config import settings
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
from app.schemas.ticket_activity import (
    TicketActivityRead,
    build_ticket_activity_read,
)
from app.schemas.ticket_attachment import TicketAttachmentRead
from app.schemas.ticket_internal_note import (
    TicketInternalNoteCreate,
    TicketInternalNoteRead,
)
from app.schemas.ticket_internal_note_attachment import (
    TicketInternalNoteAttachmentRead,
)
from app.schemas.ticket_message import TicketMessageCreate, TicketMessageRead
from app.services import ticket as ticket_service
from app.services import ticket_activity as ticket_activity_service
from app.services import ticket_attachment as ticket_attachment_service
from app.services import ticket_internal_note as ticket_internal_note_service
from app.services import (
    ticket_internal_note_attachment as ticket_internal_note_attachment_service,
)
from app.services import ticket_message as ticket_message_service
from app.services.attachment_errors import (
    AttachmentClosedError,
    AttachmentForbiddenError,
    AttachmentNotFoundError,
)
from app.services.attachment_storage import (
    AttachmentDownload,
    AttachmentStorageBackend,
    AttachmentStorageError,
)
from app.services.attachment_validation import (
    AttachmentTooLargeError,
    AttachmentValidationError,
    EmptyAttachmentError,
)

router = APIRouter(prefix="/tickets", tags=["Tickets"])
logger = logging.getLogger(__name__)

_ATTACHMENT_DOWNLOAD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
}

_ATTACHMENT_REQUEST_BODY_LIMIT = settings.attachment_max_size_bytes + (64 * 1024)
_ATTACHMENT_STREAM_CHUNK_SIZE = 64 * 1024


class _DownloadableAttachment(Protocol):
    content_type: str
    original_filename: str


def _close_attachment_download(download: AttachmentDownload) -> None:
    try:
        download.close()
    except Exception:
        logger.warning("Failed to close attachment download stream")


def _content_disposition(filename: str) -> str:
    encoded_filename = quote(filename)
    if encoded_filename != filename:
        return f"attachment; filename*=utf-8''{encoded_filename}"
    return f'attachment; filename="{filename}"'


def _iter_attachment_download(download: AttachmentDownload) -> Iterator[bytes]:
    stream: BinaryIO | None = download.stream
    failure: BaseException | None = None
    try:
        if stream is None:
            raise AttachmentStorageError("Stored attachment is unavailable")
        while True:
            try:
                chunk = stream.read(_ATTACHMENT_STREAM_CHUNK_SIZE)
            except Exception as exc:
                failure = exc
                break
            if not chunk:
                break
            yield chunk
    finally:
        _close_attachment_download(download)
    if failure is not None:
        logger.warning(
            "Attachment download stream read failed (%s)",
            type(failure).__name__,
        )
        raise AttachmentStorageError("Stored attachment is unavailable") from None


class _AttachmentStreamingResponse(StreamingResponse):
    def __init__(
        self,
        download: AttachmentDownload,
        *,
        media_type: str,
        headers: dict[str, str],
    ) -> None:
        self._download = download
        super().__init__(
            _iter_attachment_download(download),
            media_type=media_type,
            headers=headers,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            _close_attachment_download(self._download)


def _attachment_download_response(
    attachment: _DownloadableAttachment,
    download: AttachmentDownload,
) -> FileResponse | StreamingResponse:
    if download.path is not None:
        download.close()
        return FileResponse(
            download.path,
            media_type=attachment.content_type,
            filename=attachment.original_filename,
            content_disposition_type="attachment",
            headers=_ATTACHMENT_DOWNLOAD_HEADERS,
        )

    try:
        if download.stream is None:
            raise AttachmentStorageError("Stored attachment is unavailable")
        headers = dict(_ATTACHMENT_DOWNLOAD_HEADERS)
        headers["Content-Disposition"] = _content_disposition(attachment.original_filename)
        if download.content_length is not None:
            headers["Content-Length"] = str(download.content_length)
        return _AttachmentStreamingResponse(
            download,
            media_type=attachment.content_type,
            headers=headers,
        )
    except Exception:
        _close_attachment_download(download)
        raise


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


@router.get("/{ticket_id}/activity", response_model=list[TicketActivityRead])
def list_ticket_activity(
    ticket_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        activities = ticket_activity_service.list_activity(db, ticket_id, current_user, skip, limit)
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return [build_ticket_activity_read(activity, current_user) for activity in activities]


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
        return ticket_message_service.create_message(db, ticket_id, payload, current_user)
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
        return ticket_message_service.list_messages(db, ticket_id, current_user, skip, limit)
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
    current_user: User = Depends(require_admin),
):
    try:
        return ticket_service.assign_ticket(db, ticket_id, payload.assigned_agent_id, current_user)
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
        return ticket_service.update_ticket_status(db, ticket_id, payload.status, current_user)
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
        return ticket_service.update_ticket_priority(db, ticket_id, payload.priority, current_user)
    except ticket_service.TicketNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ticket_service.TicketStaffActionForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


def _raise_attachment_http_error(exc: Exception) -> NoReturn:
    if isinstance(exc, AttachmentTooLargeError):
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
    if isinstance(exc, EmptyAttachmentError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if isinstance(exc, AttachmentValidationError):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc
    if isinstance(exc, AttachmentStorageError):
        logger.error("Attachment storage failure (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Attachment storage is unavailable",
        ) from exc
    if isinstance(
        exc,
        (
            ticket_service.TicketNotFoundError,
            ticket_internal_note_service.TicketInternalNoteTicketNotFoundError,
            AttachmentNotFoundError,
        ),
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, AttachmentClosedError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(
        exc,
        (
            AttachmentForbiddenError,
            ticket_internal_note_service.TicketInternalNoteStaffRequiredError,
        ),
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, ticket_internal_note_service.TicketInternalNoteInactiveUserError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    raise exc


@router.post(
    "/{ticket_id}/attachments",
    response_model=TicketAttachmentRead,
    status_code=status.HTTP_201_CREATED,
    max_body_size=_ATTACHMENT_REQUEST_BODY_LIMIT,
)
def upload_ticket_attachment(
    ticket_id: int,
    file: UploadFile = File(...),
    message_id: int | None = Form(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        return ticket_attachment_service.create_attachment(
            db,
            ticket_id,
            file,
            current_user,
            storage,
            message_id=message_id,
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.get(
    "/{ticket_id}/attachments",
    response_model=list[TicketAttachmentRead],
)
def list_ticket_attachments(
    ticket_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    message_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return ticket_attachment_service.list_attachments(
            db, ticket_id, current_user, skip, limit, message_id
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.get("/{ticket_id}/attachments/{attachment_id}/download")
def download_ticket_attachment(
    ticket_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        attachment, download = ticket_attachment_service.get_attachment_for_download(
            db, ticket_id, attachment_id, current_user, storage
        )
        return _attachment_download_response(attachment, download)
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.delete(
    "/{ticket_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_ticket_attachment(
    ticket_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        ticket_attachment_service.delete_attachment(
            db, ticket_id, attachment_id, current_user, storage
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{ticket_id}/internal-notes/{note_id}/attachments",
    response_model=TicketInternalNoteAttachmentRead,
    status_code=status.HTTP_201_CREATED,
    max_body_size=_ATTACHMENT_REQUEST_BODY_LIMIT,
)
def upload_internal_note_attachment(
    ticket_id: int,
    note_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        return ticket_internal_note_attachment_service.create_internal_note_attachment(
            db, ticket_id, note_id, file, current_user, storage
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.get(
    "/{ticket_id}/internal-notes/{note_id}/attachments",
    response_model=list[TicketInternalNoteAttachmentRead],
)
def list_internal_note_attachments(
    ticket_id: int,
    note_id: int,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
):
    try:
        return ticket_internal_note_attachment_service.list_internal_note_attachments(
            db, ticket_id, note_id, current_user, skip, limit
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.get("/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}/download")
def download_internal_note_attachment(
    ticket_id: int,
    note_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        attachment, download = (
            ticket_internal_note_attachment_service.get_internal_note_attachment_for_download(
                db, ticket_id, note_id, attachment_id, current_user, storage
            )
        )
        return _attachment_download_response(attachment, download)
    except Exception as exc:
        _raise_attachment_http_error(exc)


@router.delete(
    "/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_internal_note_attachment(
    ticket_id: int,
    note_id: int,
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    storage: AttachmentStorageBackend = Depends(get_attachment_storage),
):
    try:
        ticket_internal_note_attachment_service.delete_internal_note_attachment(
            db, ticket_id, note_id, attachment_id, current_user, storage
        )
    except Exception as exc:
        _raise_attachment_http_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
