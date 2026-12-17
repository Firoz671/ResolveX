from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql, sqlite

from app.models import (
    Ticket,
    TicketCategory,
    TicketInternalNote,
    TicketMessage,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)
from app.schemas.dashboard import (
    AgentPerformanceQuery,
    DashboardQuery,
    TrendInterval,
    TrendQuery,
)
from app.services import dashboard as dashboard_service

UTC = timezone.utc


def _dt(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0):
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


@pytest.fixture()
def dashboard_data(db_session):
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
        created_at=_dt(1, 1),
    )
    agent = User(
        full_name="Alex Agent",
        email="agent@example.com",
        hashed_password="not-used",
        role=UserRole.AGENT.value,
        created_at=_dt(1, 1),
    )
    other_agent = User(
        full_name="Other Agent",
        email="other-agent@example.com",
        hashed_password="not-used",
        role=UserRole.AGENT.value,
        created_at=_dt(1, 1),
    )
    inactive_agent = User(
        full_name="Inactive Agent",
        email="inactive-agent@example.com",
        hashed_password="not-used",
        role=UserRole.AGENT.value,
        is_active=False,
        created_at=_dt(1, 1),
    )
    zero_agent = User(
        full_name="Zero Agent",
        email="zero-agent@example.com",
        hashed_password="not-used",
        role=UserRole.AGENT.value,
        created_at=_dt(1, 1),
    )
    customer = User(
        full_name="Customer One",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
        created_at=_dt(1, 1),
    )
    other_customer = User(
        full_name="Customer Two",
        email="other-customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
        created_at=_dt(2, 5),
    )
    inactive_customer = User(
        full_name="Customer Three",
        email="inactive-customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
        is_active=False,
        created_at=_dt(2, 10),
    )
    billing = TicketCategory(name="Billing", description="Billing tickets")
    technical = TicketCategory(name="Technical Support", description="Tech tickets")
    inactive_category = TicketCategory(name="Legacy", description="Legacy tickets", is_active=False)
    zero_category = TicketCategory(name="Unused", description="No tickets")

    db_session.add_all(
        [
            admin,
            agent,
            other_agent,
            inactive_agent,
            zero_agent,
            customer,
            other_customer,
            inactive_customer,
            billing,
            technical,
            inactive_category,
            zero_category,
        ]
    )
    db_session.commit()

    tickets = [
        Ticket(
            title="Open billing issue",
            description="Open ticket",
            customer_id=customer.id,
            category_id=billing.id,
            assigned_agent_id=agent.id,
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.HIGH.value,
            created_at=_dt(2, 2),
            updated_at=_dt(2, 2),
        ),
        Ticket(
            title="Resolved billing issue",
            description="Resolved ticket",
            customer_id=customer.id,
            category_id=billing.id,
            assigned_agent_id=agent.id,
            status=TicketStatus.RESOLVED.value,
            priority=TicketPriority.MEDIUM.value,
            created_at=_dt(2, 3),
            updated_at=_dt(2, 3, 12),
            resolved_at=_dt(2, 3, 12),
        ),
        Ticket(
            title="Pending technical issue",
            description="Pending ticket",
            customer_id=other_customer.id,
            category_id=technical.id,
            assigned_agent_id=other_agent.id,
            status=TicketStatus.PENDING.value,
            priority=TicketPriority.URGENT.value,
            created_at=_dt(2, 4),
            updated_at=_dt(2, 4),
        ),
        Ticket(
            title="Closed technical issue",
            description="Closed ticket",
            customer_id=other_customer.id,
            category_id=technical.id,
            assigned_agent_id=agent.id,
            status=TicketStatus.CLOSED.value,
            priority=TicketPriority.LOW.value,
            created_at=_dt(2, 5),
            updated_at=_dt(2, 6),
            resolved_at=_dt(2, 5, 11),
            closed_at=_dt(2, 6),
        ),
        Ticket(
            title="Unassigned in-progress issue",
            description="Unassigned active ticket",
            customer_id=customer.id,
            category_id=billing.id,
            assigned_agent_id=None,
            status=TicketStatus.IN_PROGRESS.value,
            priority=TicketPriority.HIGH.value,
            created_at=_dt(2, 9),
            updated_at=_dt(2, 9),
        ),
        Ticket(
            title="Inactive category issue",
            description="Inactive category ticket",
            customer_id=inactive_customer.id,
            category_id=inactive_category.id,
            assigned_agent_id=None,
            status=TicketStatus.RESOLVED.value,
            priority=TicketPriority.MEDIUM.value,
            created_at=_dt(2, 10),
            updated_at=_dt(2, 10, 10, 0, 30),
            resolved_at=_dt(2, 10, 10, 0, 30),
        ),
        Ticket(
            title="Old ticket resolved in range",
            description="Created before range, resolved inside range",
            customer_id=other_customer.id,
            category_id=technical.id,
            assigned_agent_id=agent.id,
            status=TicketStatus.RESOLVED.value,
            priority=TicketPriority.MEDIUM.value,
            created_at=_dt(1, 20),
            updated_at=_dt(2, 3, 9),
            resolved_at=_dt(2, 3, 9),
        ),
    ]
    db_session.add_all(tickets)
    db_session.commit()

    messages = [
        TicketMessage(
            ticket_id=tickets[0].id,
            author_id=customer.id,
            body="Customer message in range",
            created_at=_dt(2, 2, 11),
        ),
        TicketMessage(
            ticket_id=tickets[0].id,
            author_id=agent.id,
            body="Agent message in range",
            created_at=_dt(2, 2, 12),
        ),
        TicketMessage(
            ticket_id=tickets[2].id,
            author_id=admin.id,
            body="Admin message in range",
            created_at=_dt(2, 4, 11),
        ),
        TicketMessage(
            ticket_id=tickets[1].id,
            author_id=customer.id,
            body="Customer message in range",
            created_at=_dt(2, 10, 11),
        ),
        TicketMessage(
            ticket_id=tickets[1].id,
            author_id=customer.id,
            body="Customer message outside range",
            created_at=_dt(1, 15, 11),
        ),
    ]
    note = TicketInternalNote(
        ticket_id=tickets[0].id,
        author_id=agent.id,
        body="Internal note must not be counted as a public message",
        created_at=_dt(2, 3),
    )
    db_session.add_all([*messages, note])
    db_session.commit()

    return SimpleNamespace(
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        inactive_agent=inactive_agent,
        zero_agent=zero_agent,
        customer=customer,
        other_customer=other_customer,
        inactive_customer=inactive_customer,
        billing=billing,
        technical=technical,
        inactive_category=inactive_category,
        zero_category=zero_category,
        tickets=tickets,
    )


def _range(date_from: date | None = None, date_to: date | None = None):
    return DashboardQuery(date_from=date_from, date_to=date_to)


def _compiled_sql(expression, dialect) -> str:
    return str(
        select(expression).compile(
            dialect=dialect,
            compile_kwargs={"literal_binds": True},
        )
    )


def test_overview_period_and_all_time_metrics(db_session, dashboard_data):
    period = dashboard_service.get_overview(
        db_session,
        dashboard_data.admin,
        _range(date(2026, 2, 2), date(2026, 2, 15)),
    )
    assert period.total_tickets == 6
    assert period.open_tickets == 1
    assert period.in_progress_tickets == 1
    assert period.pending_tickets == 1
    assert period.resolved_tickets == 2
    assert period.closed_tickets == 1
    assert period.unassigned_tickets == 2
    assert period.unassigned_active_tickets == 1
    assert period.average_resolution_seconds == 3610.0
    assert period.resolved_tickets_measured == 3

    all_time = dashboard_service.get_overview(db_session, dashboard_data.admin, _range())
    assert all_time.period.date_from is None
    assert all_time.period.date_to is None
    assert all_time.total_tickets == 7
    assert all_time.resolved_tickets == 3
    assert all_time.closed_tickets == 1
    assert all_time.average_resolution_seconds == 304207.5
    assert all_time.resolved_tickets_measured == 4


def test_overview_role_scope_never_expands_visibility(db_session, dashboard_data):
    period = _range(date(2026, 2, 2), date(2026, 2, 8))

    agent = dashboard_service.get_overview(db_session, dashboard_data.agent, period)
    assert agent.total_tickets == 3
    assert agent.open_tickets == 1
    assert agent.resolved_tickets == 1
    assert agent.closed_tickets == 1
    assert agent.average_resolution_seconds == 5400.0

    customer = dashboard_service.get_overview(db_session, dashboard_data.customer, period)
    assert customer.total_tickets == 2
    assert customer.open_tickets == 1
    assert customer.resolved_tickets == 1
    assert customer.average_resolution_seconds == 7200.0

    other_customer = dashboard_service.get_overview(
        db_session, dashboard_data.other_customer, period
    )
    assert other_customer.total_tickets == 2
    assert other_customer.pending_tickets == 1
    assert other_customer.closed_tickets == 1
    assert other_customer.average_resolution_seconds == 3600.0


def test_overview_negative_resolution_is_not_averaged(db_session, dashboard_data):
    negative = Ticket(
        title="Invalid duration",
        description="Resolved before it was created",
        customer_id=dashboard_data.customer.id,
        category_id=dashboard_data.billing.id,
        assigned_agent_id=dashboard_data.agent.id,
        status=TicketStatus.RESOLVED.value,
        priority=TicketPriority.MEDIUM.value,
        created_at=_dt(3, 1, 12),
        updated_at=_dt(3, 1, 12),
        resolved_at=_dt(3, 1, 11),
    )
    db_session.add(negative)
    db_session.commit()

    result = dashboard_service.get_overview(
        db_session,
        dashboard_data.admin,
        _range(date(2026, 3, 1), date(2026, 3, 1)),
    )
    assert result.total_tickets == 1
    assert result.resolved_tickets == 1
    assert result.average_resolution_seconds is None
    assert result.resolved_tickets_measured == 1


def test_resolution_duration_expression_is_dialect_specific():
    sqlite_sql = _compiled_sql(
        dashboard_service._duration_expression("sqlite"),
        sqlite.dialect(),
    )
    assert "julianday(tickets.resolved_at)" in sqlite_sql
    assert "julianday(tickets.created_at)" in sqlite_sql
    assert "extract" not in sqlite_sql.lower()

    postgres_sql = _compiled_sql(
        dashboard_service._duration_expression("postgresql"),
        postgresql.dialect(),
    ).lower()
    assert "extract(epoch from" in postgres_sql
    assert "tickets.resolved_at - tickets.created_at" in postgres_sql
    assert "julianday" not in postgres_sql


def test_trend_day_bucket_is_utc_explicit_on_postgresql():
    sqlite_sql = _compiled_sql(
        dashboard_service._day_bucket_expression("sqlite", Ticket.created_at),
        sqlite.dialect(),
    )
    assert "date(tickets.created_at)" in sqlite_sql
    assert "timezone" not in sqlite_sql.lower()

    postgres_sql = _compiled_sql(
        dashboard_service._day_bucket_expression("postgresql", Ticket.created_at),
        postgresql.dialect(),
    ).lower()
    assert "timezone('utc', tickets.created_at)" in postgres_sql
    assert "cast(" in postgres_sql
    assert " as date" in postgres_sql


def test_dashboard_dialect_resolution_uses_the_bound_engine(db_session):
    bound_dialect = db_session.get_bind().dialect.name
    assert dashboard_service._dialect_name(db_session) == bound_dialect

    postgres_session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    dialect_name = dashboard_service._dialect_name(postgres_session)
    assert dialect_name == "postgresql"
    postgres_sql = _compiled_sql(
        dashboard_service._duration_expression(dialect_name),
        postgresql.dialect(),
    ).lower()
    assert "extract(epoch from" in postgres_sql


def test_daily_trends_use_created_at_and_resolved_at_with_zero_fill(db_session, dashboard_data):
    trends = dashboard_service.get_trends(
        db_session,
        dashboard_data.admin,
        TrendQuery(
            date_from=date(2026, 2, 2),
            date_to=date(2026, 2, 15),
            interval=TrendInterval.DAY,
        ),
    )
    assert len(trends.points) == 14
    assert [point.period_start for point in trends.points] == [
        date(2026, 2, 2) + timedelta(days=offset) for offset in range(14)
    ]
    by_day = {point.period_start: point for point in trends.points}
    assert by_day[date(2026, 2, 2)].tickets_created == 1
    assert by_day[date(2026, 2, 2)].tickets_resolved == 0
    assert by_day[date(2026, 2, 3)].tickets_created == 1
    assert by_day[date(2026, 2, 3)].tickets_resolved == 2
    assert by_day[date(2026, 2, 6)].tickets_created == 0
    assert by_day[date(2026, 2, 6)].tickets_resolved == 0
    assert by_day[date(2026, 2, 10)].tickets_created == 1
    assert by_day[date(2026, 2, 10)].tickets_resolved == 1
    assert sum(point.tickets_created for point in trends.points) == 6
    assert sum(point.tickets_resolved for point in trends.points) == 4


def test_weekly_trends_are_iso_weeks_clipped_to_the_range(db_session, dashboard_data):
    trends = dashboard_service.get_trends(
        db_session,
        dashboard_data.admin,
        TrendQuery(
            date_from=date(2026, 2, 4),
            date_to=date(2026, 2, 10),
            interval=TrendInterval.WEEK,
        ),
    )
    assert len(trends.points) == 2
    assert trends.points[0].period_start == date(2026, 2, 4)
    assert trends.points[0].period_end == date(2026, 2, 8)
    assert trends.points[0].tickets_created == 2
    assert trends.points[0].tickets_resolved == 1
    assert trends.points[1].period_start == date(2026, 2, 9)
    assert trends.points[1].period_end == date(2026, 2, 10)
    assert trends.points[1].tickets_created == 2
    assert trends.points[1].tickets_resolved == 1


def test_trends_role_scope_uses_current_ticket_visibility(db_session, dashboard_data):
    period = dict(date_from=date(2026, 2, 2), date_to=date(2026, 2, 15))

    agent = dashboard_service.get_trends(db_session, dashboard_data.agent, TrendQuery(**period))
    assert sum(point.tickets_created for point in agent.points) == 3
    assert sum(point.tickets_resolved for point in agent.points) == 3

    customer = dashboard_service.get_trends(
        db_session, dashboard_data.customer, TrendQuery(**period)
    )
    assert sum(point.tickets_created for point in customer.points) == 3
    assert sum(point.tickets_resolved for point in customer.points) == 1


def test_trends_default_to_last_thirty_utc_days(db_session, dashboard_data):
    trends = dashboard_service.get_trends(db_session, dashboard_data.admin, TrendQuery())
    today = datetime.now(timezone.utc).date()
    assert trends.period.date_to == today
    assert trends.period.date_from == today - timedelta(days=29)
    assert len(trends.points) == 30
    assert trends.interval == TrendInterval.DAY


def test_trend_range_validation(db_session, dashboard_data):
    with pytest.raises(dashboard_service.DashboardValidationError):
        dashboard_service.get_trends(
            db_session,
            dashboard_data.admin,
            TrendQuery(
                date_from=date(2025, 1, 1),
                date_to=date(2026, 1, 2),
            ),
        )

    with pytest.raises(ValidationError):
        TrendQuery(
            date_from=date(2026, 2, 10),
            date_to=date(2026, 2, 1),
        )


def test_distribution_includes_every_status_priority_and_category(db_session, dashboard_data):
    distribution = dashboard_service.get_distribution(
        db_session,
        dashboard_data.admin,
        _range(date(2026, 2, 2), date(2026, 2, 15)),
    )
    assert distribution.total_tickets == 6
    assert [(item.status, item.count) for item in distribution.by_status] == [
        ("open", 1),
        ("in_progress", 1),
        ("pending", 1),
        ("resolved", 2),
        ("closed", 1),
    ]
    assert [(item.priority, item.count) for item in distribution.by_priority] == [
        ("low", 1),
        ("medium", 2),
        ("high", 2),
        ("urgent", 1),
    ]
    assert [(item.category_name, item.count) for item in distribution.by_category] == [
        ("Billing", 3),
        ("Technical Support", 2),
        ("Legacy", 1),
        ("Unused", 0),
    ]


def test_distribution_role_scope_and_zero_fill(db_session, dashboard_data):
    period = _range(date(2026, 2, 2), date(2026, 2, 15))

    agent = dashboard_service.get_distribution(db_session, dashboard_data.agent, period)
    assert agent.total_tickets == 3
    assert [(item.status, item.count) for item in agent.by_status] == [
        ("open", 1),
        ("in_progress", 0),
        ("pending", 0),
        ("resolved", 1),
        ("closed", 1),
    ]
    assert [(item.priority, item.count) for item in agent.by_priority] == [
        ("low", 1),
        ("medium", 1),
        ("high", 1),
        ("urgent", 0),
    ]
    assert [(item.category_name, item.count) for item in agent.by_category] == [
        ("Billing", 2),
        ("Technical Support", 1),
        ("Legacy", 0),
        ("Unused", 0),
    ]

    customer = dashboard_service.get_distribution(db_session, dashboard_data.customer, period)
    assert customer.total_tickets == 3
    assert [(item.status, item.count) for item in customer.by_status] == [
        ("open", 1),
        ("in_progress", 1),
        ("pending", 0),
        ("resolved", 1),
        ("closed", 0),
    ]


def test_agent_performance_counts_current_assignment_and_avg(db_session, dashboard_data):
    performance = dashboard_service.get_agent_performance(
        db_session, dashboard_data.admin, AgentPerformanceQuery()
    )
    assert performance.total == 4
    assert performance.skip == 0
    assert performance.limit == 20
    assert [item.agent_id for item in performance.items][:2] == [
        dashboard_data.agent.id,
        dashboard_data.other_agent.id,
    ]

    by_id = {item.agent_id: item for item in performance.items}
    agent = by_id[dashboard_data.agent.id]
    assert agent.full_name == "Alex Agent"
    assert agent.is_active is True
    assert agent.assigned_tickets == 4
    assert agent.active_assigned_tickets == 1
    assert agent.resolved_tickets == 3
    assert agent.average_resolution_seconds == 405600.0

    other = by_id[dashboard_data.other_agent.id]
    assert other.assigned_tickets == 1
    assert other.active_assigned_tickets == 1
    assert other.resolved_tickets == 0
    assert other.average_resolution_seconds is None

    inactive = by_id[dashboard_data.inactive_agent.id]
    assert inactive.is_active is False
    assert inactive.assigned_tickets == 0
    assert inactive.average_resolution_seconds is None

    zero = by_id[dashboard_data.zero_agent.id]
    assert zero.assigned_tickets == 0


def test_agent_performance_date_range_self_scope_and_admin_filter(db_session, dashboard_data):
    period = dict(date_from=date(2026, 2, 2), date_to=date(2026, 2, 8))

    admin = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.admin,
        AgentPerformanceQuery(**period),
    )
    by_id = {item.agent_id: item for item in admin.items}
    assert by_id[dashboard_data.agent.id].assigned_tickets == 3
    assert by_id[dashboard_data.agent.id].resolved_tickets == 2
    assert by_id[dashboard_data.agent.id].average_resolution_seconds == 5400.0
    assert by_id[dashboard_data.other_agent.id].assigned_tickets == 1

    self_view = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.agent,
        AgentPerformanceQuery(**period),
    )
    assert self_view.total == 1
    assert len(self_view.items) == 1
    assert self_view.items[0].agent_id == dashboard_data.agent.id

    filtered = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.admin,
        AgentPerformanceQuery(agent_id=dashboard_data.other_agent.id),
    )
    assert filtered.total == 1
    assert filtered.items[0].agent_id == dashboard_data.other_agent.id

    missing = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.admin,
        AgentPerformanceQuery(agent_id=99999),
    )
    assert missing.total == 0
    assert missing.items == []

    with pytest.raises(dashboard_service.DashboardForbiddenError):
        dashboard_service.get_agent_performance(
            db_session,
            dashboard_data.agent,
            AgentPerformanceQuery(agent_id=dashboard_data.other_agent.id),
        )


def test_dashboard_services_enforce_agent_and_admin_roles(db_session, dashboard_data):
    with pytest.raises(dashboard_service.DashboardForbiddenError):
        dashboard_service.get_agent_performance(
            db_session,
            dashboard_data.customer,
            AgentPerformanceQuery(),
        )

    with pytest.raises(dashboard_service.DashboardForbiddenError):
        dashboard_service.get_customer_insights(
            db_session,
            dashboard_data.agent,
            _range(),
        )


def test_agent_performance_paginates_deterministically(db_session, dashboard_data):
    first = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.admin,
        AgentPerformanceQuery(skip=0, limit=2),
    )
    second = dashboard_service.get_agent_performance(
        db_session,
        dashboard_data.admin,
        AgentPerformanceQuery(skip=2, limit=2),
    )
    assert first.total == 4
    assert len(first.items) == 2
    assert len(second.items) == 2
    assert {item.agent_id for item in first.items}.isdisjoint(
        {item.agent_id for item in second.items}
    )
    assert [item.assigned_tickets for item in first.items] == [4, 1]


def test_customer_insights_uses_selected_period(db_session, dashboard_data):
    insights = dashboard_service.get_customer_insights(
        db_session,
        dashboard_data.admin,
        _range(date(2026, 2, 2), date(2026, 2, 15)),
    )
    assert insights.total_customers == 3
    assert insights.active_customers == 2
    assert insights.new_customers == 2
    assert insights.tickets_created == 6
    assert insights.customers_with_tickets == 3
    assert insights.repeat_customers == 2
    assert insights.customers_with_active_tickets == 2
    assert insights.average_tickets_per_customer == 2.0
    assert insights.public_messages_total == 4
    assert insights.public_messages_from_customers == 2
    assert insights.public_messages_from_staff == 2


def test_customer_insights_all_time_and_empty_period(db_session, dashboard_data):
    all_time = dashboard_service.get_customer_insights(db_session, dashboard_data.admin, _range())
    assert all_time.new_customers == 3
    assert all_time.tickets_created == 7
    assert all_time.average_tickets_per_customer == 2.33
    assert all_time.public_messages_total == 5
    assert all_time.public_messages_from_customers == 3
    assert all_time.public_messages_from_staff == 2

    empty = dashboard_service.get_customer_insights(
        db_session,
        dashboard_data.admin,
        _range(date(2025, 1, 1), date(2025, 1, 31)),
    )
    assert empty.new_customers == 0
    assert empty.tickets_created == 0
    assert empty.customers_with_tickets == 0
    assert empty.repeat_customers == 0
    assert empty.customers_with_active_tickets == 0
    assert empty.average_tickets_per_customer is None
    assert empty.public_messages_total == 0


def test_dashboard_queries_are_bounded(db_session, dashboard_data):
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        dashboard_service.get_overview(db_session, dashboard_data.admin, _range())
        assert len(statements) == 1
        statements.clear()

        dashboard_service.get_trends(db_session, dashboard_data.admin, TrendQuery())
        assert len(statements) == 2
        statements.clear()

        dashboard_service.get_distribution(db_session, dashboard_data.admin, _range())
        assert len(statements) == 3
        statements.clear()

        dashboard_service.get_agent_performance(
            db_session, dashboard_data.admin, AgentPerformanceQuery()
        )
        assert len(statements) == 2
        statements.clear()

        dashboard_service.get_customer_insights(db_session, dashboard_data.admin, _range())
        assert len(statements) == 5
    finally:
        event.remove(engine, "before_cursor_execute", record)
