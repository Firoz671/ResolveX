from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import Date, and_, case, cast, func, select
from sqlalchemy.orm import Session

from app.models.ticket import Ticket, TicketPriority, TicketStatus
from app.models.ticket_category import TicketCategory
from app.models.ticket_message import TicketMessage
from app.models.user import User, UserRole
from app.schemas.dashboard import (
    AgentPerformanceItem,
    AgentPerformanceQuery,
    CategoryDistributionItem,
    DashboardAgentPerformance,
    DashboardCustomerInsights,
    DashboardDistribution,
    DashboardOverview,
    DashboardPeriod,
    DashboardQuery,
    DashboardTrends,
    PriorityDistributionItem,
    StatusDistributionItem,
    TrendPoint,
    TrendQuery,
)
from app.services.ticket import visibility_criterion

ACTIVE_STATUSES = (
    TicketStatus.OPEN.value,
    TicketStatus.IN_PROGRESS.value,
    TicketStatus.PENDING.value,
)

STAFF_ROLES = (UserRole.ADMIN.value, UserRole.AGENT.value)

SECONDS_PER_DAY = 86400.0
DEFAULT_TREND_DAYS = 30
MAX_TREND_DAYS = 366
SUPPORTED_DIALECTS = ("postgresql", "sqlite")


class DashboardError(Exception):
    """Base class for dashboard-domain errors."""


class DashboardValidationError(DashboardError):
    """Raised when dashboard query parameters are invalid."""


class DashboardForbiddenError(DashboardError):
    """Raised when a role requests data outside its dashboard scope."""


def _start_of_day(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)


def _end_of_day(value: date) -> datetime:
    return datetime.combine(value, time.max, tzinfo=timezone.utc)


def _where(statement, conditions):
    return statement.where(*conditions) if conditions else statement


def _ticket_conditions(
    user: User,
    date_from: date | None,
    date_to: date | None,
    column,
):
    conditions = []
    criterion = visibility_criterion(user)
    if criterion is not None:
        conditions.append(criterion)
    if date_from is not None:
        conditions.append(column >= _start_of_day(date_from))
    if date_to is not None:
        conditions.append(column <= _end_of_day(date_to))
    return conditions


def _period(date_from: date | None, date_to: date | None) -> DashboardPeriod:
    return DashboardPeriod(date_from=date_from, date_to=date_to)


def _rounded(value) -> float | None:
    if value is None:
        return None
    return round(float(value), 2)


def _coalesced(value) -> int:
    return int(value or 0)


def resolve_trend_range(query: TrendQuery) -> tuple[date, date]:
    """Resolve inclusive trend bounds, applying the documented defaults."""
    today = datetime.now(timezone.utc).date()
    date_to = query.date_to or today
    date_from = query.date_from or (date_to - timedelta(days=DEFAULT_TREND_DAYS - 1))

    if date_to < date_from:
        raise DashboardValidationError("date_to must be on or after date_from")
    if (date_to - date_from).days + 1 > MAX_TREND_DAYS:
        raise DashboardValidationError(f"Trend ranges cannot exceed {MAX_TREND_DAYS} days")
    return date_from, date_to


def _dialect_name(db: Session) -> str:
    """Return the database dialect backing the session."""
    name = db.get_bind().dialect.name
    if name not in SUPPORTED_DIALECTS:
        raise DashboardError(f"Unsupported database dialect for dashboard metrics: {name}")
    return name


def _duration_expression(dialect_name: str):
    """Return resolution duration in seconds for the active database dialect."""
    if dialect_name == "postgresql":
        return func.extract("epoch", Ticket.resolved_at - Ticket.created_at)
    return (
        func.julianday(Ticket.resolved_at) - func.julianday(Ticket.created_at)
    ) * SECONDS_PER_DAY


def _day_bucket_expression(dialect_name: str, column):
    """Return a calendar-day expression normalized to UTC for trend grouping."""
    if dialect_name == "postgresql":
        return cast(func.timezone("UTC", column), Date)
    return func.date(column)


def _valid_resolution_condition():
    return and_(
        Ticket.resolved_at.is_not(None),
        Ticket.resolved_at >= Ticket.created_at,
    )


def get_overview(db: Session, user: User, query: DashboardQuery) -> DashboardOverview:
    conditions = _ticket_conditions(user, query.date_from, query.date_to, Ticket.created_at)
    duration_expression = _duration_expression(_dialect_name(db))

    statement = select(
        func.count(Ticket.id).label("total_tickets"),
        func.coalesce(
            func.sum(case((Ticket.status == TicketStatus.OPEN.value, 1), else_=0)),
            0,
        ).label("open_tickets"),
        func.coalesce(
            func.sum(
                case(
                    (Ticket.status == TicketStatus.IN_PROGRESS.value, 1),
                    else_=0,
                )
            ),
            0,
        ).label("in_progress_tickets"),
        func.coalesce(
            func.sum(case((Ticket.status == TicketStatus.PENDING.value, 1), else_=0)),
            0,
        ).label("pending_tickets"),
        func.coalesce(
            func.sum(case((Ticket.status == TicketStatus.RESOLVED.value, 1), else_=0)),
            0,
        ).label("resolved_tickets"),
        func.coalesce(
            func.sum(case((Ticket.status == TicketStatus.CLOSED.value, 1), else_=0)),
            0,
        ).label("closed_tickets"),
        func.coalesce(
            func.sum(case((Ticket.assigned_agent_id.is_(None), 1), else_=0)),
            0,
        ).label("unassigned_tickets"),
        func.coalesce(
            func.sum(
                case(
                    (
                        and_(
                            Ticket.assigned_agent_id.is_(None),
                            Ticket.status.in_(ACTIVE_STATUSES),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ).label("unassigned_active_tickets"),
        func.avg(
            case(
                (_valid_resolution_condition(), duration_expression),
                else_=None,
            )
        ).label("average_resolution_seconds"),
        func.coalesce(
            func.sum(case((Ticket.resolved_at.is_not(None), 1), else_=0)),
            0,
        ).label("resolved_tickets_measured"),
    ).select_from(Ticket)

    row = db.execute(_where(statement, conditions)).one()

    return DashboardOverview(
        period=_period(query.date_from, query.date_to),
        total_tickets=_coalesced(row.total_tickets),
        open_tickets=_coalesced(row.open_tickets),
        in_progress_tickets=_coalesced(row.in_progress_tickets),
        pending_tickets=_coalesced(row.pending_tickets),
        resolved_tickets=_coalesced(row.resolved_tickets),
        closed_tickets=_coalesced(row.closed_tickets),
        unassigned_tickets=_coalesced(row.unassigned_tickets),
        unassigned_active_tickets=_coalesced(row.unassigned_active_tickets),
        average_resolution_seconds=_rounded(row.average_resolution_seconds),
        resolved_tickets_measured=_coalesced(row.resolved_tickets_measured),
    )


def _daily_counts(rows) -> dict[date, int]:
    counts: dict[date, int] = {}
    for raw_day, count in rows:
        if raw_day is None:
            continue
        if isinstance(raw_day, datetime):
            day = raw_day.date()
        elif isinstance(raw_day, date):
            day = raw_day
        else:
            day = date.fromisoformat(str(raw_day)[:10])
        counts[day] = counts.get(day, 0) + int(count)
    return counts


def _day_range(date_from: date, date_to: date):
    current = date_from
    while current <= date_to:
        yield current
        current += timedelta(days=1)


def get_trends(db: Session, user: User, query: TrendQuery) -> DashboardTrends:
    date_from, date_to = resolve_trend_range(query)
    dialect_name = _dialect_name(db)
    created_day = _day_bucket_expression(dialect_name, Ticket.created_at)
    resolved_day = _day_bucket_expression(dialect_name, Ticket.resolved_at)

    created_statement = (
        select(
            created_day.label("day"),
            func.count(Ticket.id).label("count"),
        )
        .select_from(Ticket)
        .group_by(created_day)
    )
    created_rows = db.execute(
        _where(
            created_statement,
            _ticket_conditions(user, date_from, date_to, Ticket.created_at),
        )
    ).all()

    resolved_statement = (
        select(
            resolved_day.label("day"),
            func.count(Ticket.id).label("count"),
        )
        .select_from(Ticket)
        .where(Ticket.resolved_at.is_not(None))
        .group_by(resolved_day)
    )
    resolved_rows = db.execute(
        _where(
            resolved_statement,
            _ticket_conditions(user, date_from, date_to, Ticket.resolved_at),
        )
    ).all()

    created = _daily_counts(created_rows)
    resolved = _daily_counts(resolved_rows)

    points: list[TrendPoint] = []
    if query.interval.value == "day":
        for day in _day_range(date_from, date_to):
            points.append(
                TrendPoint(
                    period_start=day,
                    period_end=day,
                    tickets_created=created.get(day, 0),
                    tickets_resolved=resolved.get(day, 0),
                )
            )
    else:
        weeks: dict[date, dict[str, int]] = {}
        for day in _day_range(date_from, date_to):
            week_start = day - timedelta(days=day.weekday())
            bucket = weeks.setdefault(week_start, {"tickets_created": 0, "tickets_resolved": 0})
            bucket["tickets_created"] += created.get(day, 0)
            bucket["tickets_resolved"] += resolved.get(day, 0)

        for week_start in sorted(weeks):
            week_end = week_start + timedelta(days=6)
            points.append(
                TrendPoint(
                    period_start=max(week_start, date_from),
                    period_end=min(week_end, date_to),
                    tickets_created=weeks[week_start]["tickets_created"],
                    tickets_resolved=weeks[week_start]["tickets_resolved"],
                )
            )

    return DashboardTrends(
        period=_period(date_from, date_to),
        interval=query.interval,
        points=points,
    )


def get_distribution(db: Session, user: User, query: DashboardQuery) -> DashboardDistribution:
    conditions = _ticket_conditions(user, query.date_from, query.date_to, Ticket.created_at)

    status_statement = (
        select(Ticket.status, func.count(Ticket.id)).select_from(Ticket).group_by(Ticket.status)
    )
    status_counts = {
        str(status): int(count)
        for status, count in db.execute(_where(status_statement, conditions)).all()
    }

    priority_statement = (
        select(Ticket.priority, func.count(Ticket.id)).select_from(Ticket).group_by(Ticket.priority)
    )
    priority_counts = {
        str(priority): int(count)
        for priority, count in db.execute(_where(priority_statement, conditions)).all()
    }

    category_conditions = [Ticket.category_id == TicketCategory.id]
    criterion = visibility_criterion(user)
    if criterion is not None:
        category_conditions.append(criterion)
    if query.date_from is not None:
        category_conditions.append(Ticket.created_at >= _start_of_day(query.date_from))
    if query.date_to is not None:
        category_conditions.append(Ticket.created_at <= _end_of_day(query.date_to))

    category_statement = (
        select(
            TicketCategory.id,
            TicketCategory.name,
            func.count(Ticket.id),
        )
        .select_from(TicketCategory)
        .outerjoin(Ticket, and_(*category_conditions))
        .group_by(TicketCategory.id, TicketCategory.name)
        .order_by(TicketCategory.id.asc())
    )
    category_rows = db.execute(category_statement).all()

    by_status = [
        StatusDistributionItem(
            status=status.value,
            count=status_counts.get(status.value, 0),
        )
        for status in TicketStatus
    ]
    by_priority = [
        PriorityDistributionItem(
            priority=priority.value,
            count=priority_counts.get(priority.value, 0),
        )
        for priority in TicketPriority
    ]
    by_category = [
        CategoryDistributionItem(
            category_id=category_id,
            category_name=category_name,
            count=int(count),
        )
        for category_id, category_name, count in category_rows
    ]

    return DashboardDistribution(
        period=_period(query.date_from, query.date_to),
        total_tickets=sum(status_counts.values()),
        by_status=by_status,
        by_priority=by_priority,
        by_category=by_category,
    )


def get_agent_performance(
    db: Session, user: User, query: AgentPerformanceQuery
) -> DashboardAgentPerformance:
    if user.role not in (UserRole.ADMIN.value, UserRole.AGENT.value):
        raise DashboardForbiddenError("Staff access required")

    effective_agent_id: int | None
    if user.role == UserRole.AGENT.value:
        if query.agent_id is not None and query.agent_id != user.id:
            raise DashboardForbiddenError("Agents can only view their own performance")
        effective_agent_id = user.id
    else:
        effective_agent_id = query.agent_id

    agent_conditions = [User.role == UserRole.AGENT.value]
    if effective_agent_id is not None:
        agent_conditions.append(User.id == effective_agent_id)

    ticket_conditions = [Ticket.assigned_agent_id == User.id]
    if query.date_from is not None:
        ticket_conditions.append(Ticket.created_at >= _start_of_day(query.date_from))
    if query.date_to is not None:
        ticket_conditions.append(Ticket.created_at <= _end_of_day(query.date_to))

    assigned_tickets = func.count(Ticket.id)
    duration_expression = _duration_expression(_dialect_name(db))
    statement = (
        select(
            User.id,
            User.full_name,
            User.is_active,
            assigned_tickets.label("assigned_tickets"),
            func.coalesce(
                func.sum(case((Ticket.status.in_(ACTIVE_STATUSES), 1), else_=0)),
                0,
            ).label("active_assigned_tickets"),
            func.coalesce(
                func.sum(case((Ticket.resolved_at.is_not(None), 1), else_=0)),
                0,
            ).label("resolved_tickets"),
            func.avg(
                case(
                    (_valid_resolution_condition(), duration_expression),
                    else_=None,
                )
            ).label("average_resolution_seconds"),
        )
        .select_from(User)
        .outerjoin(Ticket, and_(*ticket_conditions))
        .where(*agent_conditions)
        .group_by(User.id, User.full_name, User.is_active)
        .order_by(assigned_tickets.desc(), User.id.asc())
        .offset(query.skip)
        .limit(query.limit)
    )
    rows = db.execute(statement).all()

    count_statement = select(func.count(User.id)).select_from(User)
    total = _coalesced(db.execute(_where(count_statement, agent_conditions)).scalar_one())

    items = [
        AgentPerformanceItem(
            agent_id=row.id,
            full_name=row.full_name,
            is_active=bool(row.is_active),
            assigned_tickets=_coalesced(row.assigned_tickets),
            active_assigned_tickets=_coalesced(row.active_assigned_tickets),
            resolved_tickets=_coalesced(row.resolved_tickets),
            average_resolution_seconds=_rounded(row.average_resolution_seconds),
        )
        for row in rows
    ]

    return DashboardAgentPerformance(
        period=_period(query.date_from, query.date_to),
        items=items,
        total=total,
        skip=query.skip,
        limit=query.limit,
    )


def get_customer_insights(
    db: Session, user: User, query: DashboardQuery
) -> DashboardCustomerInsights:
    if user.role != UserRole.ADMIN.value:
        raise DashboardForbiddenError("Administrator access required")

    customer_conditions = [User.role == UserRole.CUSTOMER.value]

    snapshot_statement = select(
        func.count(User.id),
        func.coalesce(
            func.sum(case((User.is_active.is_(True), 1), else_=0)),
            0,
        ),
    ).where(*customer_conditions)
    total_customers, active_customers = db.execute(snapshot_statement).one()

    new_customer_conditions = list(customer_conditions)
    if query.date_from is not None:
        new_customer_conditions.append(User.created_at >= _start_of_day(query.date_from))
    if query.date_to is not None:
        new_customer_conditions.append(User.created_at <= _end_of_day(query.date_to))
    new_customers = db.execute(
        _where(
            select(func.count(User.id)).select_from(User),
            new_customer_conditions,
        )
    ).scalar_one()

    ticket_conditions = _ticket_conditions(user, query.date_from, query.date_to, Ticket.created_at)
    ticket_statement = select(
        func.count(Ticket.id),
        func.count(func.distinct(Ticket.customer_id)),
        func.count(
            func.distinct(
                case(
                    (
                        Ticket.status.in_(ACTIVE_STATUSES),
                        Ticket.customer_id,
                    ),
                    else_=None,
                )
            )
        ),
    ).select_from(Ticket)
    (
        tickets_created,
        customers_with_tickets,
        customers_with_active_tickets,
    ) = db.execute(_where(ticket_statement, ticket_conditions)).one()

    repeat_statement = select(func.count()).select_from(
        select(Ticket.customer_id)
        .where(*ticket_conditions)
        .group_by(Ticket.customer_id)
        .having(func.count(Ticket.id) >= 2)
        .subquery()
    )
    repeat_customers = db.execute(repeat_statement).scalar_one()

    message_conditions = []
    if query.date_from is not None:
        message_conditions.append(TicketMessage.created_at >= _start_of_day(query.date_from))
    if query.date_to is not None:
        message_conditions.append(TicketMessage.created_at <= _end_of_day(query.date_to))
    message_statement = (
        select(
            func.count(TicketMessage.id),
            func.coalesce(
                func.sum(
                    case(
                        (User.role == UserRole.CUSTOMER.value, 1),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(case((User.role.in_(STAFF_ROLES), 1), else_=0)),
                0,
            ),
        )
        .select_from(TicketMessage)
        .join(User, TicketMessage.author_id == User.id)
    )
    (
        public_messages_total,
        public_messages_from_customers,
        public_messages_from_staff,
    ) = db.execute(_where(message_statement, message_conditions)).one()

    tickets_created = _coalesced(tickets_created)
    customers_with_tickets = _coalesced(customers_with_tickets)
    average_tickets_per_customer = (
        round(tickets_created / customers_with_tickets, 2) if customers_with_tickets else None
    )

    return DashboardCustomerInsights(
        period=_period(query.date_from, query.date_to),
        total_customers=_coalesced(total_customers),
        active_customers=_coalesced(active_customers),
        new_customers=_coalesced(new_customers),
        tickets_created=tickets_created,
        customers_with_tickets=customers_with_tickets,
        repeat_customers=_coalesced(repeat_customers),
        customers_with_active_tickets=_coalesced(customers_with_active_tickets),
        average_tickets_per_customer=average_tickets_per_customer,
        public_messages_total=_coalesced(public_messages_total),
        public_messages_from_customers=_coalesced(public_messages_from_customers),
        public_messages_from_staff=_coalesced(public_messages_from_staff),
    )
