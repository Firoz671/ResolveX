import logging
from datetime import datetime, timezone

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.models.ticket import TicketStatus
from app.models.ticket_activity import TicketActivityEventType
from app.models.ticket_attachment import TicketAttachment
from app.models.ticket_message import TicketMessage
from app.models.user import User, UserRole
from app.services import ticket as ticket_service
from app.services import ticket_activity as ticket_activity_service
from app.services import ticket_notification as ticket_notification_service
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

logger = logging.getLogger(__name__)


def _delete_stored_file(storage: AttachmentStorageBackend, storage_key: str, scope: str) -> None:
    try:
        storage.delete_key(storage_key, scope=scope)
    except AttachmentStorageError:
        logger.warning("Failed to delete stored attachment")


def create_attachment(
    db: Session,
    ticket_id: int,
    upload: UploadFile,
    user: User,
    storage: AttachmentStorageBackend,
    message_id: int | None = None,
) -> TicketAttachment:
    ticket = ticket_service.get_ticket(db, ticket_id, user)
    if ticket.status == TicketStatus.CLOSED.value:
        raise AttachmentClosedError("Closed tickets cannot receive new public attachments")

    message = None
    if message_id is not None:
        message = db.get(TicketMessage, message_id)
        if message is None or message.ticket_id != ticket.id:
            raise AttachmentNotFoundError("Message not found")

    storage_key, validated = store_upload(
        upload,
        storage,
        "public",
        max_size=settings.attachment_max_size_bytes,
    )

    attachment = TicketAttachment(
        ticket_id=ticket.id,
        message_id=message.id if message is not None else None,
        uploaded_by=user,
        original_filename=validated.original_filename,
        storage_key=storage_key,
        content_type=validated.content_type,
        size_bytes=validated.size_bytes,
        checksum_sha256=validated.checksum_sha256,
    )

    now = datetime.now(timezone.utc)
    try:
        db.add(attachment)
        ticket.updated_at = now
        db.flush()
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=user,
            event_type=TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED,
            details={
                "attachment_id": attachment.id,
                "message_id": message.id if message is not None else None,
            },
            created_at=now,
        )
        ticket_notification_service.create_notifications_for_activity(
            db,
            ticket=ticket,
            activity=activity,
            actor=user,
        )
        db.commit()
    except Exception:
        db.rollback()
        _delete_stored_file(storage, storage_key, "public")
        raise

    db.refresh(attachment)
    return attachment


def list_attachments(
    db: Session,
    ticket_id: int,
    user: User,
    skip: int = 0,
    limit: int = 20,
    message_id: int | None = None,
) -> list[TicketAttachment]:
    ticket = ticket_service.get_ticket(db, ticket_id, user)

    statement = (
        select(TicketAttachment)
        .where(TicketAttachment.ticket_id == ticket.id)
        .options(selectinload(TicketAttachment.uploaded_by))
        .order_by(TicketAttachment.created_at.asc(), TicketAttachment.id.asc())
        .offset(skip)
        .limit(limit)
    )
    if message_id is not None:
        statement = statement.where(TicketAttachment.message_id == message_id)
    return list(db.scalars(statement).all())


def get_attachment(db: Session, ticket_id: int, attachment_id: int, user: User) -> TicketAttachment:
    ticket = ticket_service.get_ticket(db, ticket_id, user)
    attachment = db.scalar(
        select(TicketAttachment).where(
            TicketAttachment.id == attachment_id,
            TicketAttachment.ticket_id == ticket.id,
        )
    )
    if attachment is None:
        raise AttachmentNotFoundError("Attachment not found")
    return attachment


def get_attachment_for_download(
    db: Session,
    ticket_id: int,
    attachment_id: int,
    user: User,
    storage: AttachmentStorageBackend,
) -> tuple[TicketAttachment, AttachmentDownload]:
    attachment = get_attachment(db, ticket_id, attachment_id, user)
    download = storage.open_download(attachment.storage_key, scope="public")
    return attachment, download


def delete_attachment(
    db: Session,
    ticket_id: int,
    attachment_id: int,
    user: User,
    storage: AttachmentStorageBackend,
) -> None:
    ticket = ticket_service.get_ticket(db, ticket_id, user)
    attachment = db.scalar(
        select(TicketAttachment).where(
            TicketAttachment.id == attachment_id,
            TicketAttachment.ticket_id == ticket.id,
        )
    )
    if attachment is None:
        raise AttachmentNotFoundError("Attachment not found")

    if ticket.status == TicketStatus.CLOSED.value:
        raise AttachmentClosedError("Closed tickets cannot have attachments deleted")
    if attachment.uploaded_by_id != user.id and user.role != UserRole.ADMIN.value:
        raise AttachmentForbiddenError(
            "Only the uploader or an administrator can delete this attachment"
        )

    storage_key = attachment.storage_key
    attachment_id = attachment.id
    message_id = attachment.message_id
    now = datetime.now(timezone.utc)
    try:
        ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=user,
            event_type=TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED,
            details={
                "attachment_id": attachment_id,
                "message_id": message_id,
            },
            created_at=now,
        )
        db.delete(attachment)
        db.commit()
    except Exception:
        db.rollback()
        raise

    _delete_stored_file(storage, storage_key, "public")
