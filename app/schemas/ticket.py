from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.ticket import TicketPriority, TicketStatus


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1)
    category_id: int = Field(gt=0)


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1)
    category_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_update_fields(self) -> "TicketUpdate":
        if not self.model_fields_set:
            raise ValueError(
                "At least one of title, description or category_id must be provided"
            )

        for field_name in ("title", "description", "category_id"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")

        return self


class TicketAssign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assigned_agent_id: int | None = Field(..., gt=0)


class TicketStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TicketStatus


class TicketPriorityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: TicketPriority


class TicketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_number: str
    title: str
    description: str
    status: str
    priority: str
    category_id: int
    customer_id: int
    assigned_agent_id: int | None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
