from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.core.security import create_access_token, hash_password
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

PASSWORD = "StrongPass123!"
UTC = timezone.utc

OVERVIEW_FIELDS = {
    "period",
    "total_tickets",
    "open_tickets",
    "in_progress_tickets",
    "pending_tickets",
    "resolved_tickets",
    "closed_tickets",
    "unassigned_tickets",
    "unassigned_active_tickets",
    "average_resolution_seconds",
    "resolved_tickets_measured",
}
TREND_FIELDS = {"period", "interval", "points"}
TREND_POINT_FIELDS = {
    "period_start",
    "period_end",
    "tickets_created",
    "tickets_resolved",
}
DISTRIBUTION_FIELDS = {
    "period",
    "total_tickets",
    "by_status",
    "by_priority",
    "by_category",
}
AGENT_PERFORMANCE_FIELDS = {"period", "items", "total", "skip", "limit"}
AGENT_ITEM_FIELDS = {
    "agent_id",
    "full_name",
    "is_active",
    "assigned_tickets",
    "active_assigned_tickets",
    "resolved_tickets",
    "average_resolution_seconds",
}
CUSTOMER_FIELDS = {
    "period",
    "total_customers",
    "active_customers",
    "new_customers",
    "tickets_created",
    "customers_with_tickets",
    "repeat_customers",
    "customers_with_active_tickets",
    "average_tickets_per_customer",
    "public_messages_total",
    "public_messages_from_customers",
    "public_messages_from_staff",
}


def _dt(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0):
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


def _create_user(
    session_factory,
    role: UserRole,
    email: str,
    full_name: str,
    *,
    is_active: bool = True,
    created_at: datetime | None = None,
) -> User:
    with session_factory() as db:
        user = User(
            full_name=full_name,
            email=email,
            hashed_password=hash_password(PASSWORD),
            role=role.value,
            is_active=is_active,
            created_at=created_at or _dt(3, 1),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _create_category(session_factory, name: str) -> TicketCategory:
    with session_factory() as db:
        category = TicketCategory(name=name, description=f"{name} tickets")
        db.add(category)
        db.commit()
        db.refresh(category)
        return category


def _login(client, email: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture()
def workspace(client, session_factory):
    admin = _create_user(
        session_factory, UserRole.ADMIN, "admin@example.com", "Admin User"
    )
    agent = _create_user(
        session_factory, UserRole.AGENT, "agent@example.com", "Alex Agent"
    )
    other_agent = _create_user(
        session_factory,
        UserRole.AGENT,
        "other-agent@example.com",
        "Other Agent",
    )
    customer = _create_user(
        session_factory,
        UserRole.CUSTOMER,
        "customer@example.com",
        "Customer One",
        created_at=_dt(3, 1),
    )
    other_customer = _create_user(
        session_factory,
        UserRole.CUSTOMER,
        "other@example.com",
        "Customer Two",
        created_at=_dt(4, 2),
    )
    inactive_customer = _create_user(
        session_factory,
        UserRole.CUSTOMER,
        "inactive@example.com",
        "Inactive Customer",
        is_active=False,
    )
    billing = _create_category(session_factory, "Billing")
    technical = _create_category(session_factory, "Technical Support")
    unused = _create_category(session_factory, "Unused")

    with session_factory() as db:
        tickets = [
            Ticket(
                title="Open ticket",
                description="Open ticket description",
                customer_id=customer.id,
                category_id=billing.id,
                assigned_agent_id=agent.id,
                status=TicketStatus.OPEN.value,
                priority=TicketPriority.HIGH.value,
                created_at=_dt(4, 1, 0, 0, 0),
                updated_at=_dt(4, 1, 0, 0, 0),
            ),
            Ticket(
                title="Resolved ticket",
                description="Resolved ticket description",
                customer_id=customer.id,
                category_id=billing.id,
                assigned_agent_id=agent.id,
                status=TicketStatus.RESOLVED.value,
                priority=TicketPriority.MEDIUM.value,
                created_at=_dt(4, 2),
                updated_at=_dt(4, 2, 12),
                resolved_at=_dt(4, 2, 12),
            ),
            Ticket(
                title="Pending ticket",
                description="Pending ticket description",
                customer_id=other_customer.id,
                category_id=technical.id,
                assigned_agent_id=other_agent.id,
                status=TicketStatus.PENDING.value,
                priority=TicketPriority.URGENT.value,
                created_at=_dt(4, 3, 23, 59, 59),
                updated_at=_dt(4, 3, 23, 59, 59),
            ),
            Ticket(
                title="Closed ticket",
                description="Closed ticket description",
                customer_id=other_customer.id,
                category_id=technical.id,
                assigned_agent_id=None,
                status=TicketStatus.CLOSED.value,
                priority=TicketPriority.LOW.value,
                created_at=_dt(4, 4),
                updated_at=_dt(4, 5),
                resolved_at=_dt(4, 4, 11),
                closed_at=_dt(4, 5),
            ),
        ]
        db.add_all(tickets)
        db.commit()
        for ticket in tickets:
            db.refresh(ticket)

        messages = [
            TicketMessage(
                ticket_id=tickets[0].id,
                author_id=customer.id,
                body="Customer public message",
                created_at=_dt(4, 1, 11),
            ),
            TicketMessage(
                ticket_id=tickets[0].id,
                author_id=agent.id,
                body="Staff public message",
                created_at=_dt(4, 1, 12),
            ),
        ]
        note = TicketInternalNote(
            ticket_id=tickets[0].id,
            author_id=agent.id,
            body="Secret internal note",
            created_at=_dt(4, 1, 13),
        )
        db.add_all([*messages, note])
        db.commit()

        tickets = [
            SimpleNamespace(
                id=ticket.id,
                number=ticket.ticket_number,
                title=ticket.title,
            )
            for ticket in tickets
        ]

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)
    other_customer_headers = _login(client, other_customer.email)
    inactive_headers = {
        "Authorization": f"Bearer {create_access_token(str(inactive_customer.id))}"
    }

    return SimpleNamespace(
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        other_customer=other_customer,
        inactive_customer=inactive_customer,
        billing=billing,
        technical=technical,
        unused=unused,
        tickets=tickets,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        other_customer_headers=other_customer_headers,
        inactive_headers=inactive_headers,
    )


def _get(client, path: str, headers, **params):
    return client.get(path, headers=headers, params=params)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/dashboard/overview",
        "/api/v1/dashboard/trends",
        "/api/v1/dashboard/distribution",
        "/api/v1/dashboard/agents",
        "/api/v1/dashboard/customers",
    ],
)
def test_dashboard_endpoints_require_authentication(client, path):
    response = client.get(path)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_inactive_user_cannot_use_dashboard(client, workspace):
    response = _get(
        client, "/api/v1/dashboard/overview", workspace.inactive_headers
    )
    assert response.status_code == 401


def test_dashboard_role_matrix(client, workspace):
    for headers in (
        workspace.admin_headers,
        workspace.agent_headers,
        workspace.customer_headers,
    ):
        for path in (
            "/api/v1/dashboard/overview",
            "/api/v1/dashboard/trends",
            "/api/v1/dashboard/distribution",
        ):
            assert _get(client, path, headers).status_code == 200

    assert (
        _get(client, "/api/v1/dashboard/agents", workspace.admin_headers).status_code
        == 200
    )
    assert (
        _get(client, "/api/v1/dashboard/agents", workspace.agent_headers).status_code
        == 200
    )
    assert (
        _get(
            client, "/api/v1/dashboard/agents", workspace.customer_headers
        ).status_code
        == 403
    )

    assert (
        _get(
            client, "/api/v1/dashboard/customers", workspace.admin_headers
        ).status_code
        == 200
    )
    assert (
        _get(
            client, "/api/v1/dashboard/customers", workspace.agent_headers
        ).status_code
        == 403
    )
    assert (
        _get(
            client, "/api/v1/dashboard/customers", workspace.customer_headers
        ).status_code
        == 403
    )


def test_overview_metrics_and_role_scope(client, workspace):
    params = {"date_from": "2026-04-01", "date_to": "2026-04-04"}

    admin = _get(
        client, "/api/v1/dashboard/overview", workspace.admin_headers, **params
    )
    assert admin.status_code == 200, admin.text
    body = admin.json()
    assert body["period"] == params
    assert body["total_tickets"] == 4
    assert body["open_tickets"] == 1
    assert body["in_progress_tickets"] == 0
    assert body["pending_tickets"] == 1
    assert body["resolved_tickets"] == 1
    assert body["closed_tickets"] == 1
    assert body["unassigned_tickets"] == 1
    assert body["unassigned_active_tickets"] == 0
    assert body["average_resolution_seconds"] == 5400.0
    assert body["resolved_tickets_measured"] == 2

    agent = _get(
        client, "/api/v1/dashboard/overview", workspace.agent_headers, **params
    )
    assert agent.status_code == 200, agent.text
    assert agent.json()["total_tickets"] == 2
    assert agent.json()["open_tickets"] == 1
    assert agent.json()["resolved_tickets"] == 1
    assert agent.json()["average_resolution_seconds"] == 7200.0

    customer = _get(
        client, "/api/v1/dashboard/overview", workspace.customer_headers, **params
    )
    assert customer.status_code == 200, customer.text
    assert customer.json()["total_tickets"] == 2

    other_customer = _get(
        client,
        "/api/v1/dashboard/overview",
        workspace.other_customer_headers,
        **params,
    )
    assert other_customer.status_code == 200, other_customer.text
    assert other_customer.json()["total_tickets"] == 2
    assert other_customer.json()["pending_tickets"] == 1
    assert other_customer.json()["closed_tickets"] == 1


def test_overview_date_filter_includes_boundary_days(client, workspace):
    response = _get(
        client,
        "/api/v1/dashboard/overview",
        workspace.admin_headers,
        date_from="2026-04-02",
        date_to="2026-04-03",
    )
    assert response.status_code == 200, response.text
    assert response.json()["total_tickets"] == 2
    assert response.json()["resolved_tickets"] == 1
    assert response.json()["pending_tickets"] == 1


def test_overview_all_time_defaults(client, workspace):
    response = _get(
        client, "/api/v1/dashboard/overview", workspace.admin_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["period"] == {"date_from": None, "date_to": None}
    assert body["total_tickets"] == 4


def test_daily_and_weekly_trends(client, workspace):
    daily = _get(
        client,
        "/api/v1/dashboard/trends",
        workspace.admin_headers,
        date_from="2026-04-01",
        date_to="2026-04-04",
    )
    assert daily.status_code == 200, daily.text
    body = daily.json()
    assert body["period"] == {"date_from": "2026-04-01", "date_to": "2026-04-04"}
    assert body["interval"] == "day"
    assert [point["tickets_created"] for point in body["points"]] == [1, 1, 1, 1]
    assert [point["tickets_resolved"] for point in body["points"]] == [0, 1, 0, 1]

    weekly = _get(
        client,
        "/api/v1/dashboard/trends",
        workspace.admin_headers,
        date_from="2026-04-01",
        date_to="2026-04-04",
        interval="week",
    )
    assert weekly.status_code == 200, weekly.text
    points = weekly.json()["points"]
    assert len(points) == 1
    assert points[0] == {
        "period_start": "2026-04-01",
        "period_end": "2026-04-04",
        "tickets_created": 4,
        "tickets_resolved": 2,
    }


def test_trends_default_to_thirty_days(client, workspace):
    response = _get(
        client, "/api/v1/dashboard/trends", workspace.admin_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    today = datetime.now(timezone.utc).date()
    assert len(body["points"]) == 30
    assert body["period"]["date_to"] == today.isoformat()


def test_trends_role_scope(client, workspace):
    params = {"date_from": "2026-04-01", "date_to": "2026-04-04"}

    agent = _get(
        client, "/api/v1/dashboard/trends", workspace.agent_headers, **params
    )
    assert agent.status_code == 200, agent.text
    assert sum(point["tickets_created"] for point in agent.json()["points"]) == 2
    assert sum(point["tickets_resolved"] for point in agent.json()["points"]) == 1

    customer = _get(
        client, "/api/v1/dashboard/trends", workspace.customer_headers, **params
    )
    assert customer.status_code == 200, customer.text
    assert sum(point["tickets_created"] for point in customer.json()["points"]) == 2
    assert sum(point["tickets_resolved"] for point in customer.json()["points"]) == 1


def test_distribution_includes_zero_count_values(client, workspace):
    response = _get(
        client,
        "/api/v1/dashboard/distribution",
        workspace.admin_headers,
        date_from="2026-04-01",
        date_to="2026-04-04",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_tickets"] == 4
    assert [(item["status"], item["count"]) for item in body["by_status"]] == [
        ("open", 1),
        ("in_progress", 0),
        ("pending", 1),
        ("resolved", 1),
        ("closed", 1),
    ]
    assert [
        (item["priority"], item["count"]) for item in body["by_priority"]
    ] == [
        ("low", 1),
        ("medium", 1),
        ("high", 1),
        ("urgent", 1),
    ]
    assert [
        (item["category_name"], item["count"]) for item in body["by_category"]
    ] == [
        ("Billing", 2),
        ("Technical Support", 2),
        ("Unused", 0),
    ]


def test_distribution_role_scope(client, workspace):
    params = {"date_from": "2026-04-01", "date_to": "2026-04-04"}
    agent = _get(
        client,
        "/api/v1/dashboard/distribution",
        workspace.agent_headers,
        **params,
    )
    assert agent.status_code == 200, agent.text
    assert agent.json()["total_tickets"] == 2
    assert [
        item["count"] for item in agent.json()["by_category"]
    ] == [2, 0, 0]

    customer = _get(
        client,
        "/api/v1/dashboard/distribution",
        workspace.customer_headers,
        **params,
    )
    assert customer.status_code == 200, customer.text
    assert customer.json()["total_tickets"] == 2


def test_agent_performance_admin_list_self_and_forbidden_filter(
    client, workspace
):
    params = {"date_from": "2026-04-01", "date_to": "2026-04-04"}
    admin = _get(
        client, "/api/v1/dashboard/agents", workspace.admin_headers, **params
    )
    assert admin.status_code == 200, admin.text
    body = admin.json()
    assert body["total"] == 2
    assert body["skip"] == 0
    assert body["limit"] == 20
    assert [item["full_name"] for item in body["items"]] == [
        "Alex Agent",
        "Other Agent",
    ]
    alex = body["items"][0]
    assert alex["assigned_tickets"] == 2
    assert alex["active_assigned_tickets"] == 1
    assert alex["resolved_tickets"] == 1
    assert alex["average_resolution_seconds"] == 7200.0
    other = body["items"][1]
    assert other["assigned_tickets"] == 1
    assert other["active_assigned_tickets"] == 1
    assert other["resolved_tickets"] == 0
    assert other["average_resolution_seconds"] is None

    self_view = _get(
        client, "/api/v1/dashboard/agents", workspace.agent_headers, **params
    )
    assert self_view.status_code == 200, self_view.text
    assert self_view.json()["total"] == 1
    assert [item["agent_id"] for item in self_view.json()["items"]] == [
        workspace.agent.id
    ]

    forbidden = _get(
        client,
        "/api/v1/dashboard/agents",
        workspace.agent_headers,
        agent_id=workspace.other_agent.id,
    )
    assert forbidden.status_code == 403

    filtered = _get(
        client,
        "/api/v1/dashboard/agents",
        workspace.admin_headers,
        agent_id=workspace.other_agent.id,
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["agent_id"] == workspace.other_agent.id


def test_agent_performance_pagination(client, workspace):
    response = _get(
        client,
        "/api/v1/dashboard/agents",
        workspace.admin_headers,
        skip=1,
        limit=1,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["skip"] == 1
    assert body["limit"] == 1
    assert [item["agent_id"] for item in body["items"]] == [
        workspace.other_agent.id
    ]


def test_customer_insights_period_and_privacy(client, workspace):
    response = _get(
        client,
        "/api/v1/dashboard/customers",
        workspace.admin_headers,
        date_from="2026-04-01",
        date_to="2026-04-04",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_customers"] == 3
    assert body["active_customers"] == 2
    assert body["new_customers"] == 1
    assert body["tickets_created"] == 4
    assert body["customers_with_tickets"] == 2
    assert body["repeat_customers"] == 2
    assert body["customers_with_active_tickets"] == 2
    assert body["average_tickets_per_customer"] == 2.0
    assert body["public_messages_total"] == 2
    assert body["public_messages_from_customers"] == 1
    assert body["public_messages_from_staff"] == 1

    raw = response.text
    assert "customer@example.com" not in raw
    assert "Customer One" not in raw
    assert "Secret internal note" not in raw
    assert "Customer public message" not in raw


@pytest.mark.parametrize(
    "path,params",
    [
        ("/api/v1/dashboard/trends", {"interval": "month"}),
        ("/api/v1/dashboard/trends", {"date_from": "not-a-date"}),
        (
            "/api/v1/dashboard/trends",
            {"date_from": "2026-04-05", "date_to": "2026-04-01"},
        ),
        (
            "/api/v1/dashboard/trends",
            {"date_from": "2025-01-01", "date_to": "2026-01-02"},
        ),
        ("/api/v1/dashboard/overview", {"date_to": "not-a-date"}),
        (
            "/api/v1/dashboard/overview",
            {"date_from": "2026-04-05", "date_to": "2026-04-01"},
        ),
        ("/api/v1/dashboard/agents", {"agent_id": "0"}),
        ("/api/v1/dashboard/agents", {"limit": "101"}),
        ("/api/v1/dashboard/agents", {"skip": "-1"}),
    ],
)
def test_invalid_dashboard_query_values_return_422(
    client, workspace, path, params
):
    headers = (
        workspace.agent_headers
        if path.endswith("/agents")
        else workspace.admin_headers
    )
    response = _get(client, path, headers, **params)
    assert response.status_code == 422, response.text


def test_dashboard_response_fields_are_allowlisted(client, workspace):
    overview = _get(
        client, "/api/v1/dashboard/overview", workspace.admin_headers
    )
    assert set(overview.json()) == OVERVIEW_FIELDS

    trends = _get(client, "/api/v1/dashboard/trends", workspace.admin_headers)
    assert set(trends.json()) == TREND_FIELDS
    assert set(trends.json()["points"][0]) == TREND_POINT_FIELDS

    distribution = _get(
        client, "/api/v1/dashboard/distribution", workspace.admin_headers
    )
    assert set(distribution.json()) == DISTRIBUTION_FIELDS
    assert set(distribution.json()["by_status"][0]) == {"status", "count"}
    assert set(distribution.json()["by_priority"][0]) == {"priority", "count"}
    assert set(distribution.json()["by_category"][0]) == {
        "category_id",
        "category_name",
        "count",
    }

    agents = _get(
        client, "/api/v1/dashboard/agents", workspace.admin_headers
    )
    assert set(agents.json()) == AGENT_PERFORMANCE_FIELDS
    assert set(agents.json()["items"][0]) == AGENT_ITEM_FIELDS

    customers = _get(
        client, "/api/v1/dashboard/customers", workspace.admin_headers
    )
    assert set(customers.json()) == CUSTOMER_FIELDS

    combined = " ".join(
        response.text
        for response in (
            overview,
            trends,
            distribution,
            agents,
            customers,
        )
    )
    for forbidden in (
        "email",
        "hashed_password",
        "description",
        "ticket_number",
        "body",
        "storage_key",
    ):
        assert forbidden not in combined
