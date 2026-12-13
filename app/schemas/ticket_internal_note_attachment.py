from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.schemas.ticket_attachment import AttachmentUploaderRead


class TicketInternalNoteAttachmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    internal_note_id: int
    original_filename: str
    content_type: str
    size_bytes: int
    created_at: datetime
    uploaded_by: AttachmentUploaderRead
