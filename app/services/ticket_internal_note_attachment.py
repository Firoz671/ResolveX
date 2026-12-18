import logging

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.models.ticket import TicketStatus
from app.models.ticket_activity import TicketActivityEventType
from app.models.ticket_internal_note import TicketInternalNote
from app.models.ticket_internal_note_attachment import TicketInternalNoteAttachment
from app.models.user import User, UserRole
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
from app.services.attachment_validation import store_upload
from app.services.ticket_activity import record_activity
from app.services.ticket_internal_note import get_staff_ticket

logger = logging.getLogger(__name__)


def _delete_stored_file(storage: AttachmentStorageBackend, storage_key: str, scope: str) -> None:
    try:
        storage.delete_key(storage_key, scope=scope)
    except AttachmentStorageError:
        logger.warning("Failed to delete stored attachment")


def _get_note(db: Session, ticket_id: int, note_id: int, user: User) -> TicketInternalNote:
    ticket = get_staff_ticket(db, ticket_id, user)
    note = db.get(TicketInternalNote, note_id)
    if note is None or note.ticket_id != ticket.id:
        raise AttachmentNotFoundError("Internal note not found")
    return note


def create_internal_note_attachment(
    db: Session,
    ticket_id: int,
    note_id: int,
    upload: UploadFile,
    user: User,
    storage: AttachmentStorageBackend,
) -> TicketInternalNoteAttachment:
    note = _get_note(db, ticket_id, note_id, user)

    storage_key, validated = store_upload(
        upload,
        storage,
        "internal",
        max_size=settings.attachment_max_size_bytes,
    )

    attachment = TicketInternalNoteAttachment(
        internal_note_id=note.id,
        uploaded_by=user,
        original_filename=validated.original_filename,
        storage_key=storage_key,
        content_type=validated.content_type,
        size_bytes=validated.size_bytes,
        checksum_sha256=validated.checksum_sha256,
    )

    try:
        db.add(attachment)
        db.flush()
        record_activity(
            db,
            ticket_id=note.ticket_id,
            actor=user,
            event_type=TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED,
            details={
                "attachment_id": attachment.id,
                "internal_note_id": note.id,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        _delete_stored_file(storage, storage_key, "internal")
        raise

    db.refresh(attachment)
    return attachment


def list_internal_note_attachments(
    db: Session,
    ticket_id: int,
    note_id: int,
    user: User,
    skip: int = 0,
    limit: int = 20,
) -> list[TicketInternalNoteAttachment]:
    note = _get_note(db, ticket_id, note_id, user)

    statement = (
        select(TicketInternalNoteAttachment)
        .where(TicketInternalNoteAttachment.internal_note_id == note.id)
        .options(selectinload(TicketInternalNoteAttachment.uploaded_by))
        .order_by(
            TicketInternalNoteAttachment.created_at.asc(),
            TicketInternalNoteAttachment.id.asc(),
        )
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


def get_internal_note_attachment(
    db: Session,
    ticket_id: int,
    note_id: int,
    attachment_id: int,
    user: User,
) -> TicketInternalNoteAttachment:
    note = _get_note(db, ticket_id, note_id, user)
    attachment = db.scalar(
        select(TicketInternalNoteAttachment).where(
            TicketInternalNoteAttachment.id == attachment_id,
            TicketInternalNoteAttachment.internal_note_id == note.id,
        )
    )
    if attachment is None:
        raise AttachmentNotFoundError("Attachment not found")
    return attachment


def get_internal_note_attachment_for_download(
    db: Session,
    ticket_id: int,
    note_id: int,
    attachment_id: int,
    user: User,
    storage: AttachmentStorageBackend,
) -> tuple[TicketInternalNoteAttachment, AttachmentDownload]:
    attachment = get_internal_note_attachment(db, ticket_id, note_id, attachment_id, user)
    download = storage.open_download(attachment.storage_key, scope="internal")
    return attachment, download


def delete_internal_note_attachment(
    db: Session,
    ticket_id: int,
    note_id: int,
    attachment_id: int,
    user: User,
    storage: AttachmentStorageBackend,
) -> None:
    note = _get_note(db, ticket_id, note_id, user)
    attachment = db.scalar(
        select(TicketInternalNoteAttachment).where(
            TicketInternalNoteAttachment.id == attachment_id,
            TicketInternalNoteAttachment.internal_note_id == note.id,
        )
    )
    if attachment is None:
        raise AttachmentNotFoundError("Attachment not found")

    ticket = get_staff_ticket(db, ticket_id, user)
    if ticket.status == TicketStatus.CLOSED.value:
        raise AttachmentClosedError("Closed tickets cannot have attachments deleted")
    if attachment.uploaded_by_id != user.id and user.role != UserRole.ADMIN.value:
        raise AttachmentForbiddenError(
            "Only the uploader or an administrator can delete this attachment"
        )

    storage_key = attachment.storage_key
    attachment_id = attachment.id
    try:
        record_activity(
            db,
            ticket_id=ticket.id,
            actor=user,
            event_type=TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED,
            details={
                "attachment_id": attachment_id,
                "internal_note_id": note.id,
            },
        )
        db.delete(attachment)
        db.commit()
    except Exception:
        db.rollback()
        raise

    _delete_stored_file(storage, storage_key, "internal")
