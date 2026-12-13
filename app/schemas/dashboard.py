import enum
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DashboardQuery(BaseModel):
    """Validated, inclusive UTC date range shared by dashboard endpoints."""

    model_config = ConfigDict(extra="forbid")

    date_from: date | None = Field(
        default=None,
        description="Include tickets created on or after this UTC date.",
    )
    date_to: date | None = Field(
        default=None,
        description="Include tickets created on or before this UTC date.",
    )

    @model_validator(mode="after")
    def validate_date_range(self) -> "DashboardQuery":
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_to < self.date_from
        ):
            raise ValueError("date_to must be on or after date_from")
        return self


class TrendInterval(str, enum.Enum):
    DAY = "day"
    WEEK = "week"


class TrendQuery(DashboardQuery):
    interval: TrendInterval = Field(
        default=TrendInterval.DAY,
        description="Bucket tickets by UTC calendar day or ISO week.",
    )


class AgentPerformanceQuery(DashboardQuery):
    agent_id: int | None = Field(
        default=None,
        gt=0,
        description="Admin-only filter for one agent's performance row.",
    )
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class DashboardPeriod(BaseModel):
    date_from: date | None
    date_to: date | None


class DashboardOverview(BaseModel):
    period: DashboardPeriod
    total_tickets: int
    open_tickets: int
    in_progress_tickets: int
    pending_tickets: int
    resolved_tickets: int
    closed_tickets: int
    unassigned_tickets: int
    unassigned_active_tickets: int
    average_resolution_seconds: float | None
    resolved_tickets_measured: int


class TrendPoint(BaseModel):
    period_start: date
    period_end: date
    tickets_created: int
    tickets_resolved: int


class DashboardTrends(BaseModel):
    period: DashboardPeriod
    interval: TrendInterval
    points: list[TrendPoint]


class StatusDistributionItem(BaseModel):
    status: str
    count: int


class PriorityDistributionItem(BaseModel):
    priority: str
    count: int


class CategoryDistributionItem(BaseModel):
    category_id: int
    category_name: str
    count: int


class DashboardDistribution(BaseModel):
    period: DashboardPeriod
    total_tickets: int
    by_status: list[StatusDistributionItem]
    by_priority: list[PriorityDistributionItem]
    by_category: list[CategoryDistributionItem]


class AgentPerformanceItem(BaseModel):
    agent_id: int
    full_name: str
    is_active: bool
    assigned_tickets: int
    active_assigned_tickets: int
    resolved_tickets: int
    average_resolution_seconds: float | None


class DashboardAgentPerformance(BaseModel):
    period: DashboardPeriod
    items: list[AgentPerformanceItem]
    total: int
    skip: int
    limit: int


class DashboardCustomerInsights(BaseModel):
    period: DashboardPeriod
    total_customers: int
    active_customers: int
    new_customers: int
    tickets_created: int
    customers_with_tickets: int
    repeat_customers: int
    customers_with_active_tickets: int
    average_tickets_per_customer: float | None
    public_messages_total: int
    public_messages_from_customers: int
    public_messages_from_staff: int
