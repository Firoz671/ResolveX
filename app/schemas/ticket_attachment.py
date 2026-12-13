from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AttachmentUploaderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    role: str


class TicketAttachmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    message_id: int | None
    original_filename: str
    content_type: str
    size_bytes: int
    created_at: datetime
    uploaded_by: AttachmentUploaderRead
