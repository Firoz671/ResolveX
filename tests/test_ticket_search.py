from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.security import hash_password
from app.models import Ticket, TicketCategory, User, UserRole

PASSWORD = "StrongPass123!"


def _create_user(session_factory, role: UserRole, email: str) -> User:
    with session_factory() as db:
        user = User(
            full_name=f"{role.value.title()} User",
            email=email,
            hashed_password=hash_password(PASSWORD),
            role=role.value,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _create_category(
    session_factory, name: str = "Technical Support"
) -> TicketCategory:
    with session_factory() as db:
        category = TicketCategory(
            name=name,
            description=f"{name} tickets",
            is_active=True,
        )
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


def _create_ticket(
    client,
    headers: dict[str, str],
    category_id: int,
    *,
    title: str = "Unable to log in",
    description: str = "The customer cannot access their account.",
) -> dict:
    response = client.post(
        "/api/v1/tickets",
        json={
            "title": title,
            "description": description,
            "category_id": category_id,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _set_ticket(session_factory, ticket_id: int, **values) -> None:
    with session_factory() as db:
        ticket = db.get(Ticket, ticket_id)
        for field, value in values.items():
            setattr(ticket, field, value)
        db.commit()


def _list(client, headers: dict[str, str], **params):
    return client.get("/api/v1/tickets", params=params, headers=headers)


def _ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [ticket["id"] for ticket in response.json()]


@pytest.fixture()
def workspace(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(
        session_factory, UserRole.AGENT, "other-agent@example.com"
    )
    customer = _create_user(
        session_factory, UserRole.CUSTOMER, "customer@example.com"
    )
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    technical = _create_category(session_factory, "Technical Support")
    billing = _create_category(session_factory, "Billing")

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)
    other_customer_headers = _login(client, other_customer.email)

    def create_ticket(
        *,
        owner_headers: dict[str, str] | None = None,
        category_id: int | None = None,
        title: str = "Unable to log in",
        description: str = "The customer cannot access their account.",
    ) -> dict:
        return _create_ticket(
            client,
            owner_headers or customer_headers,
            category_id or technical.id,
            title=title,
            description=description,
        )

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        other_customer=other_customer,
        technical=technical,
        billing=billing,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        other_customer_headers=other_customer_headers,
        create_ticket=create_ticket,
    )


def test_search_matches_ticket_number_title_and_description(workspace):
    ticket = workspace.create_ticket(
        title="Database outage",
        description="Primary database is unavailable for writes.",
    )

    for search in (
        ticket["ticket_number"],
        "Database outage",
        "unavailable for writes",
    ):
        response = _list(
            workspace.client, workspace.admin_headers, search=search
        )
        assert _ids(response) == [ticket["id"]], search


def test_search_is_case_insensitive(workspace):
    ticket = workspace.create_ticket(
        title="Login Failure",
        description="Customer cannot AUTHENTICATE after the update.",
    )

    for search in (
        "login failure",
        "LOGIN FAILURE",
        "authenticate",
        ticket["ticket_number"].lower(),
    ):
        response = _list(
            workspace.client, workspace.admin_headers, search=search
        )
        assert _ids(response) == [ticket["id"]], search


def test_search_treats_like_wildcards_literally(workspace):
    percent_ticket = workspace.create_ticket(title="Disk usage at 100%")
    underscore_ticket = workspace.create_ticket(title="Error_code lookup")
    workspace.create_ticket(title="Unrelated ticket")

    percent_response = _list(
        workspace.client, workspace.admin_headers, search="100%"
    )
    assert _ids(percent_response) == [percent_ticket["id"]]

    underscore_response = _list(
        workspace.client, workspace.admin_headers, search="error_code"
    )
    assert _ids(underscore_response) == [underscore_ticket["id"]]


def test_status_priority_and_category_filters(workspace):
    open_ticket = workspace.create_ticket(title="Open technical")
    high_ticket = workspace.create_ticket(
        title="High priority billing", category_id=workspace.billing.id
    )
    resolved_ticket = workspace.create_ticket(title="Resolved technical")

    _set_ticket(
        workspace.session_factory,
        open_ticket["id"],
        status="open",
        priority="low",
    )
    _set_ticket(
        workspace.session_factory,
        high_ticket["id"],
        status="in_progress",
        priority="high",
    )
    _set_ticket(
        workspace.session_factory,
        resolved_ticket["id"],
        status="resolved",
        priority="urgent",
    )

    assert _ids(
        _list(workspace.client, workspace.admin_headers, status="open")
    ) == [open_ticket["id"]]
    assert _ids(
        _list(workspace.client, workspace.admin_headers, priority="high")
    ) == [high_ticket["id"]]
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            category_id=workspace.billing.id,
        )
    ) == [high_ticket["id"]]


def test_assigned_agent_and_customer_filters(workspace):
    assigned = workspace.create_ticket(title="Assigned ticket")
    other_assigned = workspace.create_ticket(
        owner_headers=workspace.other_customer_headers,
        title="Other agent ticket",
    )
    unassigned = workspace.create_ticket(title="Unassigned ticket")

    _set_ticket(
        workspace.session_factory,
        assigned["id"],
        assigned_agent_id=workspace.agent.id,
    )
    _set_ticket(
        workspace.session_factory,
        other_assigned["id"],
        assigned_agent_id=workspace.other_agent.id,
    )

    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            assigned_agent_id=workspace.agent.id,
        )
    ) == [assigned["id"]]
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            assigned_agent_id=workspace.other_agent.id,
        )
    ) == [other_assigned["id"]]
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            assigned_agent_id=0,
        )
    ) == [unassigned["id"]]
    assert set(
        _ids(
            _list(
                workspace.client,
                workspace.admin_headers,
                customer_id=workspace.customer.id,
            )
        )
    ) == {assigned["id"], unassigned["id"]}
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            customer_id=workspace.other_customer.id,
        )
    ) == [other_assigned["id"]]


def test_date_filters_include_full_boundary_days(workspace):
    prior = workspace.create_ticket(title="Prior day")
    boundary_start = workspace.create_ticket(title="Boundary start")
    boundary_end = workspace.create_ticket(title="Boundary end")
    next_day = workspace.create_ticket(title="Next day")

    _set_ticket(
        workspace.session_factory,
        prior["id"],
        created_at=datetime(2026, 2, 28, 23, 59, 59, 999999),
    )
    _set_ticket(
        workspace.session_factory,
        boundary_start["id"],
        created_at=datetime(2026, 3, 1, 0, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        boundary_end["id"],
        created_at=datetime(2026, 3, 15, 23, 59, 59, 999999),
    )
    _set_ticket(
        workspace.session_factory,
        next_day["id"],
        created_at=datetime(2026, 3, 16, 0, 0, 0),
    )

    assert set(
        _ids(
            _list(
                workspace.client,
                workspace.admin_headers,
                date_from="2026-03-01",
                date_to="2026-03-15",
            )
        )
    ) == {boundary_start["id"], boundary_end["id"]}
    assert set(
        _ids(
            _list(
                workspace.client,
                workspace.admin_headers,
                date_from="2026-03-01",
            )
        )
    ) == {boundary_start["id"], boundary_end["id"], next_day["id"]}
    assert set(
        _ids(
            _list(
                workspace.client,
                workspace.admin_headers,
                date_to="2026-03-15",
            )
        )
    ) == {prior["id"], boundary_start["id"], boundary_end["id"]}
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            date_from="2026-02-28",
            date_to="2026-02-28",
        )
    ) == [prior["id"]]
    assert _ids(
        _list(
            workspace.client,
            workspace.admin_headers,
            date_from="2026-03-16",
        )
    ) == [next_day["id"]]
    assert set(
        _ids(
            _list(
                workspace.client,
                workspace.admin_headers,
                date_to="9999-12-31",
            )
        )
    ) == {
        prior["id"],
        boundary_start["id"],
        boundary_end["id"],
        next_day["id"],
    }


def test_reversed_date_range_is_rejected(workspace):
    response = _list(
        workspace.client,
        workspace.admin_headers,
        date_from="2026-03-10",
        date_to="2026-03-09",
    )

    assert response.status_code == 422


def test_combined_filters_use_and_logic(workspace):
    target = workspace.create_ticket(title="Combined target")
    wrong_status = workspace.create_ticket(title="Combined wrong status")
    wrong_agent = workspace.create_ticket(title="Combined wrong agent")

    _set_ticket(
        workspace.session_factory,
        target["id"],
        status="open",
        priority="high",
        assigned_agent_id=workspace.agent.id,
        created_at=datetime(2026, 5, 10, 12, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        wrong_status["id"],
        status="in_progress",
        priority="high",
        assigned_agent_id=workspace.agent.id,
        created_at=datetime(2026, 5, 10, 12, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        wrong_agent["id"],
        status="open",
        priority="high",
        assigned_agent_id=workspace.other_agent.id,
        created_at=datetime(2026, 5, 10, 12, 0, 0),
    )

    response = _list(
        workspace.client,
        workspace.admin_headers,
        search="Combined",
        status="open",
        priority="high",
        category_id=workspace.technical.id,
        assigned_agent_id=workspace.agent.id,
        customer_id=workspace.customer.id,
        date_from="2026-05-01",
        date_to="2026-05-31",
    )

    assert _ids(response) == [target["id"]]


def test_sort_by_created_at_uses_id_as_tiebreaker(workspace):
    tickets = [workspace.create_ticket(title=f"Tied {index}") for index in range(3)]
    shared_created_at = datetime(2026, 6, 1, 12, 0, 0)
    for ticket in tickets:
        _set_ticket(
            workspace.session_factory,
            ticket["id"],
            created_at=shared_created_at,
        )

    ids = [ticket["id"] for ticket in tickets]

    ascending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="created_at",
        sort_order="asc",
    )
    assert _ids(ascending) == ids

    descending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="created_at",
        sort_order="desc",
    )
    assert _ids(descending) == list(reversed(ids))

    default_listing = _list(workspace.client, workspace.admin_headers)
    assert _ids(default_listing) == list(reversed(ids))


def test_sort_by_updated_at_both_directions(workspace):
    first = workspace.create_ticket(title="Updated first")
    second = workspace.create_ticket(title="Updated second")
    third = workspace.create_ticket(title="Updated third")

    _set_ticket(
        workspace.session_factory,
        first["id"],
        updated_at=datetime(2026, 7, 1, 8, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        second["id"],
        updated_at=datetime(2026, 7, 2, 8, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        third["id"],
        updated_at=datetime(2026, 7, 3, 8, 0, 0),
    )

    ascending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="updated_at",
        sort_order="asc",
    )
    assert _ids(ascending) == [first["id"], second["id"], third["id"]]

    descending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="updated_at",
        sort_order="desc",
    )
    assert _ids(descending) == [third["id"], second["id"], first["id"]]


def test_sort_by_priority_is_semantic_and_deterministic(workspace):
    low = workspace.create_ticket(title="Low")
    urgent_first = workspace.create_ticket(title="Urgent first")
    high = workspace.create_ticket(title="High")
    urgent_second = workspace.create_ticket(title="Urgent second")
    medium = workspace.create_ticket(title="Medium")

    _set_ticket(workspace.session_factory, low["id"], priority="low")
    _set_ticket(workspace.session_factory, urgent_first["id"], priority="urgent")
    _set_ticket(workspace.session_factory, high["id"], priority="high")
    _set_ticket(workspace.session_factory, urgent_second["id"], priority="urgent")
    _set_ticket(workspace.session_factory, medium["id"], priority="medium")

    descending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="priority",
        sort_order="desc",
        limit=100,
    )
    assert _ids(descending) == [
        urgent_second["id"],
        urgent_first["id"],
        high["id"],
        medium["id"],
        low["id"],
    ]

    ascending = _list(
        workspace.client,
        workspace.admin_headers,
        sort_by="priority",
        sort_order="asc",
        limit=100,
    )
    assert _ids(ascending) == [
        low["id"],
        medium["id"],
        high["id"],
        urgent_first["id"],
        urgent_second["id"],
    ]


def test_listing_remains_newest_first_by_default(workspace):
    oldest = workspace.create_ticket(title="Oldest")
    middle = workspace.create_ticket(title="Middle")
    newest = workspace.create_ticket(title="Newest")

    _set_ticket(
        workspace.session_factory,
        oldest["id"],
        created_at=datetime(2026, 8, 1, 8, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        middle["id"],
        created_at=datetime(2026, 8, 2, 8, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        newest["id"],
        created_at=datetime(2026, 8, 3, 8, 0, 0),
    )

    response = _list(workspace.client, workspace.admin_headers)

    assert _ids(response) == [newest["id"], middle["id"], oldest["id"]]


def test_pagination_with_filters(workspace):
    tickets = [workspace.create_ticket(title=f"Ticket {index}") for index in range(5)]
    for index, ticket in enumerate(tickets):
        _set_ticket(
            workspace.session_factory,
            ticket["id"],
            created_at=datetime(2026, 9, 1, 8, 0, index),
        )

    ids = [ticket["id"] for ticket in tickets]
    params = {"status": "open", "sort_by": "created_at", "sort_order": "asc"}

    first_page = _list(
        workspace.client, workspace.admin_headers, skip=0, limit=2, **params
    )
    assert _ids(first_page) == ids[:2]

    second_page = _list(
        workspace.client, workspace.admin_headers, skip=2, limit=2, **params
    )
    assert _ids(second_page) == ids[2:4]

    third_page = _list(
        workspace.client, workspace.admin_headers, skip=4, limit=2, **params
    )
    assert _ids(third_page) == ids[4:]

    beyond_last_page = _list(
        workspace.client, workspace.admin_headers, skip=10, limit=2, **params
    )
    assert _ids(beyond_last_page) == []

    maximum_page_size = _list(
        workspace.client, workspace.admin_headers, limit=100, **params
    )
    assert _ids(maximum_page_size) == ids


def test_customer_filters_cannot_escape_own_visibility(workspace):
    own_ticket = workspace.create_ticket(title="Own visible ticket")
    hidden_ticket = workspace.create_ticket(
        owner_headers=workspace.other_customer_headers,
        title="Hidden ticket",
    )
    _set_ticket(
        workspace.session_factory,
        own_ticket["id"],
        assigned_agent_id=workspace.agent.id,
    )
    _set_ticket(
        workspace.session_factory,
        hidden_ticket["id"],
        assigned_agent_id=workspace.agent.id,
    )

    hidden_search = _list(
        workspace.client,
        workspace.customer_headers,
        search="Hidden",
    )
    assert _ids(hidden_search) == []

    own_agent_filter = _list(
        workspace.client,
        workspace.customer_headers,
        assigned_agent_id=workspace.agent.id,
    )
    assert _ids(own_agent_filter) == [own_ticket["id"]]

    own_customer_filter = _list(
        workspace.client,
        workspace.customer_headers,
        customer_id=workspace.customer.id,
    )
    assert _ids(own_customer_filter) == [own_ticket["id"]]

    other_customer_filter = _list(
        workspace.client,
        workspace.customer_headers,
        customer_id=workspace.other_customer.id,
    )
    assert other_customer_filter.status_code == 403


def test_agent_filters_cannot_escape_assigned_visibility(workspace):
    mine = workspace.create_ticket(title="Agent mine")
    other = workspace.create_ticket(title="Agent other")
    unassigned = workspace.create_ticket(title="Agent unassigned")

    _set_ticket(
        workspace.session_factory,
        mine["id"],
        assigned_agent_id=workspace.agent.id,
    )
    _set_ticket(
        workspace.session_factory,
        other["id"],
        assigned_agent_id=workspace.other_agent.id,
    )

    search_response = _list(
        workspace.client, workspace.agent_headers, search="Agent"
    )
    assert _ids(search_response) == [mine["id"]]

    own_agent_filter = _list(
        workspace.client,
        workspace.agent_headers,
        assigned_agent_id=workspace.agent.id,
    )
    assert _ids(own_agent_filter) == [mine["id"]]

    customer_filter = _list(
        workspace.client,
        workspace.agent_headers,
        customer_id=workspace.customer.id,
    )
    assert _ids(customer_filter) == [mine["id"]]

    assert (
        _list(
            workspace.client,
            workspace.agent_headers,
            assigned_agent_id=workspace.other_agent.id,
        ).status_code
        == 403
    )
    assert (
        _list(
            workspace.client,
            workspace.agent_headers,
            assigned_agent_id=0,
        ).status_code
        == 403
    )
    assert (
        _list(
            workspace.client, workspace.agent_headers, search=unassigned["title"]
        ).json()
        == []
    )


def test_admin_can_filter_across_all_visibility_scopes(workspace):
    assigned = workspace.create_ticket(title="Assigned")
    unassigned = workspace.create_ticket(title="Unassigned")
    other_customer_ticket = workspace.create_ticket(
        owner_headers=workspace.other_customer_headers,
        title="Other customer",
    )
    _set_ticket(
        workspace.session_factory,
        assigned["id"],
        assigned_agent_id=workspace.agent.id,
    )
    _set_ticket(
        workspace.session_factory,
        other_customer_ticket["id"],
        assigned_agent_id=workspace.other_agent.id,
    )

    all_tickets = _list(workspace.client, workspace.admin_headers)
    assert set(_ids(all_tickets)) == {
        assigned["id"],
        unassigned["id"],
        other_customer_ticket["id"],
    }

    customer_tickets = _list(
        workspace.client,
        workspace.admin_headers,
        customer_id=workspace.customer.id,
    )
    assert set(_ids(customer_tickets)) == {assigned["id"], unassigned["id"]}

    unassigned_tickets = _list(
        workspace.client,
        workspace.admin_headers,
        assigned_agent_id=0,
    )
    assert _ids(unassigned_tickets) == [unassigned["id"]]


@pytest.mark.parametrize(
    "params",
    [
        {"status": "invalid"},
        {"status": "OPEN"},
        {"priority": "critical"},
        {"priority": "HIGH"},
        {"category_id": 0},
        {"category_id": -1},
        {"category_id": "not-an-id"},
        {"assigned_agent_id": -1},
        {"customer_id": 0},
        {"sort_by": "title"},
        {"sort_order": "random"},
        {"sort_order": "ASC"},
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
        {"date_from": "not-a-date"},
        {"date_to": "2026-13-01"},
        {"date_from": "2026-03-10", "date_to": "2026-03-09"},
    ],
)
def test_invalid_query_parameters_are_rejected(workspace, params):
    response = _list(workspace.client, workspace.admin_headers, **params)

    assert response.status_code == 422, response.text


def test_empty_search_and_empty_results(workspace):
    ticket = workspace.create_ticket(title="Only ticket")
    _set_ticket(workspace.session_factory, ticket["id"], status="open")

    blank_search = _list(
        workspace.client, workspace.admin_headers, search="   "
    )
    assert _ids(blank_search) == [ticket["id"]]

    for params in (
        {"search": "no such ticket"},
        {"status": "closed"},
        {"priority": "urgent"},
        {"category_id": 999999},
        {"date_from": "2030-01-01"},
    ):
        response = _list(workspace.client, workspace.admin_headers, **params)
        assert _ids(response) == [], params


def test_search_escapes_backslashes_and_like_wildcards(workspace):
    backslash_ticket = workspace.create_ticket(
        title=r"Path C:\Temp\resolvex.log",
        description=r"Log written under C:\Temp and not elsewhere.",
    )
    percent_ticket = workspace.create_ticket(title="Disk usage at 100%")
    underscore_ticket = workspace.create_ticket(title="Error_code lookup")
    workspace.create_ticket(title="Unrelated ticket")

    assert _ids(
        _list(workspace.client, workspace.admin_headers, search=r"C:\Temp")
    ) == [backslash_ticket["id"]]
    assert _ids(
        _list(workspace.client, workspace.admin_headers, search="100%")
    ) == [percent_ticket["id"]]
    assert _ids(
        _list(workspace.client, workspace.admin_headers, search="error_code")
    ) == [underscore_ticket["id"]]


@pytest.mark.parametrize(
    "search",
    [
        "' OR 1=1 --",
        '" OR "1"="1',
        "100%' OR '1'='1",
        "'; DROP TABLE tickets; --",
        "\\",
    ],
)
def test_search_treats_sql_and_like_metacharacters_as_literal_text(
    workspace, search
):
    ticket = workspace.create_ticket(title="Safe ticket")

    response = _list(workspace.client, workspace.admin_headers, search=search)

    assert _ids(response) == []
    # The table is still intact and readable after the search.
    assert _ids(_list(workspace.client, workspace.admin_headers)) == [ticket["id"]]
