import enum
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.ticket import TicketPriority, TicketStatus


class TicketSortField(str, enum.Enum):
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"
    PRIORITY = "priority"


class TicketSortOrder(str, enum.Enum):
    ASC = "asc"
    DESC = "desc"


class TicketListQuery(BaseModel):
    """Validated query parameters for ticket listing."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    search: str | None = Field(
        default=None,
        description=(
            "Case-insensitive substring match against ticket number, title "
            "and description."
        ),
    )
    status: TicketStatus | None = Field(default=None, description="Filter by status.")
    priority: TicketPriority | None = Field(
        default=None, description="Filter by priority."
    )
    category_id: int | None = Field(
        default=None, gt=0, description="Filter by ticket category."
    )
    assigned_agent_id: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Filter by assigned agent. Use 0 to return unassigned tickets."
        ),
    )
    customer_id: int | None = Field(
        default=None, gt=0, description="Filter by ticket customer."
    )
    date_from: date | None = Field(
        default=None,
        description="Include tickets created on or after this UTC date.",
    )
    date_to: date | None = Field(
        default=None,
        description="Include tickets created on or before this UTC date.",
    )
    sort_by: TicketSortField = Field(
        default=TicketSortField.CREATED_AT, description="Field used for sorting."
    )
    sort_order: TicketSortOrder = Field(
        default=TicketSortOrder.DESC, description="Sort direction."
    )
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def validate_date_range(self) -> "TicketListQuery":
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_to < self.date_from
        ):
            raise ValueError("date_to must be on or after date_from")
        return self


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
