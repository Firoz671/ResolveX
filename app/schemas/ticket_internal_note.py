from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TicketInternalNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    body: str = Field(min_length=1, max_length=5000)


class TicketInternalNoteAuthorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    role: str


class TicketInternalNoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    body: str
    created_at: datetime
    author: TicketInternalNoteAuthorRead
