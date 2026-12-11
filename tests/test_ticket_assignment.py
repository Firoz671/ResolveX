from datetime import datetime

import pytest

from app.core.security import hash_password
from app.models import Ticket, TicketCategory, User, UserRole

PASSWORD = "StrongPass123!"


def _create_user(
    session_factory, role: UserRole, email: str, is_active: bool = True
) -> User:
    with session_factory() as db:
        user = User(
            full_name=f"{role.value.title()} User",
            email=email,
            hashed_password=hash_password(PASSWORD),
            role=role.value,
            is_active=is_active,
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
    title: str = "Unable to log in",
) -> dict:
    response = client.post(
        "/api/v1/tickets",
        json={
            "title": title,
            "description": "The customer cannot access their account.",
            "category_id": category_id,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _assign(client, headers: dict[str, str], ticket_id: int, agent_id: int | None):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=headers,
    )


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def test_admin_assigns_ticket_to_agent(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], agent.id)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == ticket["id"]
    assert data["assigned_agent_id"] == agent.id
    assert data["ticket_number"] == ticket["ticket_number"]
    assert data["title"] == ticket["title"]
    assert data["description"] == ticket["description"]
    assert data["status"] == "open"
    assert data["priority"] == "medium"
    assert data["category_id"] == category.id
    assert data["customer_id"] == customer.id

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id == agent.id


def test_admin_reassigns_ticket(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    first_agent = _create_user(session_factory, UserRole.AGENT, "first@example.com")
    second_agent = _create_user(session_factory, UserRole.AGENT, "second@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    first_response = _assign(client, admin_headers, ticket["id"], first_agent.id)
    assert first_response.status_code == 200, first_response.text
    assert first_response.json()["assigned_agent_id"] == first_agent.id

    second_response = _assign(client, admin_headers, ticket["id"], second_agent.id)
    assert second_response.status_code == 200, second_response.text
    assert second_response.json()["assigned_agent_id"] == second_agent.id

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id == second_agent.id


def test_admin_unassigns_ticket(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    assigned = _assign(client, admin_headers, ticket["id"], agent.id)
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["assigned_agent_id"] == agent.id

    response = _assign(client, admin_headers, ticket["id"], None)

    assert response.status_code == 200, response.text
    assert response.json()["assigned_agent_id"] is None

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


def test_unassigning_an_unassigned_ticket_is_allowed(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], None)

    assert response.status_code == 200, response.text
    assert response.json()["assigned_agent_id"] is None


def test_assign_rejects_nonexistent_agent(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], 999999)

    assert response.status_code == 404
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


def test_assign_rejects_nonexistent_ticket(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    admin_headers = _login(client, admin.email)

    response = _assign(client, admin_headers, 999999, agent.id)

    assert response.status_code == 404


@pytest.mark.parametrize("agent_id", [0, -1, "not-an-id"])
def test_assign_rejects_invalid_agent_ids(client, session_factory, agent_id):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], agent_id)

    assert response.status_code == 422
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"assigned_agent_id": None, "status": "closed"},
        {"assigned_agent_id": 1, "unexpected": True},
    ],
)
def test_assign_rejects_malformed_payloads(client, session_factory, payload):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}/assign",
        json=payload,
        headers=admin_headers,
    )

    assert response.status_code == 422
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


@pytest.mark.parametrize("role", [UserRole.CUSTOMER, UserRole.ADMIN])
def test_assign_rejects_non_agent_users(client, session_factory, role):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    target = _create_user(
        session_factory, role, f"target-{role.value}@example.com"
    )
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], target.id)

    assert response.status_code == 422
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


@pytest.mark.parametrize("role", [UserRole.AGENT, UserRole.CUSTOMER])
def test_non_admin_cannot_assign_ticket(client, session_factory, role):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    requester = _create_user(
        session_factory, role, f"requester-{role.value}@example.com"
    )
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    requester_headers = _login(client, requester.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, requester_headers, ticket["id"], agent.id)

    assert response.status_code == 403
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


def test_assign_requires_authentication(client, session_factory):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}/assign",
        json={"assigned_agent_id": agent.id},
    )

    assert response.status_code == 401
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None


def test_assigned_tickets_requires_authentication(client):
    assert client.get("/api/v1/tickets/assigned").status_code == 401


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.CUSTOMER])
def test_assigned_tickets_is_agent_only(client, session_factory, role):
    user = _create_user(
        session_factory, role, f"requester-{role.value}@example.com"
    )
    headers = _login(client, user.email)

    response = client.get("/api/v1/tickets/assigned", headers=headers)

    assert response.status_code == 403


def test_agents_see_only_their_assigned_tickets(client, session_factory):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(
        session_factory, UserRole.AGENT, "other-agent@example.com"
    )
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)

    own_ticket = _create_ticket(
        client, customer_headers, category.id, title="Own ticket"
    )
    other_ticket = _create_ticket(
        client, customer_headers, category.id, title="Other ticket"
    )
    _create_ticket(client, customer_headers, category.id, title="Unassigned ticket")

    assert _assign(client, admin_headers, own_ticket["id"], agent.id).status_code == 200
    assert (
        _assign(client, admin_headers, other_ticket["id"], other_agent.id).status_code
        == 200
    )

    agent_headers = _login(client, agent.email)
    listing = client.get("/api/v1/tickets/assigned", headers=agent_headers)

    assert listing.status_code == 200, listing.text
    assert [ticket["id"] for ticket in listing.json()] == [own_ticket["id"]]
    assert listing.json()[0]["assigned_agent_id"] == agent.id

    other_headers = _login(client, other_agent.email)
    other_listing = client.get("/api/v1/tickets/assigned", headers=other_headers)

    assert other_listing.status_code == 200, other_listing.text
    assert [ticket["id"] for ticket in other_listing.json()] == [other_ticket["id"]]


def test_assigned_tickets_pagination_and_newest_first(client, session_factory):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)

    tickets = [
        _create_ticket(client, customer_headers, category.id, title=f"Ticket {index}")
        for index in range(1, 6)
    ]
    for ticket in tickets:
        response = _assign(client, admin_headers, ticket["id"], agent.id)
        assert response.status_code == 200, response.text

    agent_headers = _login(client, agent.email)

    first_page = client.get(
        "/api/v1/tickets/assigned",
        params={"skip": 0, "limit": 2},
        headers=agent_headers,
    )
    assert first_page.status_code == 200, first_page.text
    assert [ticket["id"] for ticket in first_page.json()] == [
        tickets[4]["id"],
        tickets[3]["id"],
    ]

    second_page = client.get(
        "/api/v1/tickets/assigned",
        params={"skip": 2, "limit": 2},
        headers=agent_headers,
    )
    assert second_page.status_code == 200, second_page.text
    assert [ticket["id"] for ticket in second_page.json()] == [
        tickets[2]["id"],
        tickets[1]["id"],
    ]

    third_page = client.get(
        "/api/v1/tickets/assigned",
        params={"skip": 4, "limit": 2},
        headers=agent_headers,
    )
    assert third_page.status_code == 200, third_page.text
    assert [ticket["id"] for ticket in third_page.json()] == [tickets[0]["id"]]

    beyond_last_page = client.get(
        "/api/v1/tickets/assigned",
        params={"skip": 10, "limit": 2},
        headers=agent_headers,
    )
    assert beyond_last_page.status_code == 200, beyond_last_page.text
    assert beyond_last_page.json() == []


@pytest.mark.parametrize(
    "params",
    [
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
    ],
)
def test_assigned_tickets_rejects_invalid_pagination(
    client, session_factory, params
):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    headers = _login(client, agent.email)

    response = client.get(
        "/api/v1/tickets/assigned", params=params, headers=headers
    )

    assert response.status_code == 422


def test_assignment_is_reflected_in_existing_agent_visibility(
    client, session_factory
):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    assert _assign(client, admin_headers, ticket["id"], agent.id).status_code == 200

    agent_headers = _login(client, agent.email)
    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=agent_headers)
    assert detail.status_code == 200
    assert detail.json()["assigned_agent_id"] == agent.id

    general_listing = client.get("/api/v1/tickets", headers=agent_headers)
    assert general_listing.status_code == 200
    assert [item["id"] for item in general_listing.json()] == [ticket["id"]]


def test_assigning_the_same_agent_twice_is_idempotent(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    first = _assign(client, admin_headers, ticket["id"], agent.id)
    second = _assign(client, admin_headers, ticket["id"], agent.id)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["assigned_agent_id"] == agent.id
    assert _stored_ticket(session_factory, ticket["id"]).assigned_agent_id == agent.id


def test_assignment_preserves_lifecycle_fields(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    resolved_at = datetime(2026, 4, 1, 9, 30, 0)
    with session_factory() as db:
        stored = db.get(Ticket, ticket["id"])
        stored.status = "resolved"
        stored.priority = "urgent"
        stored.resolved_at = resolved_at
        db.commit()

    response = _assign(client, admin_headers, ticket["id"], agent.id)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["assigned_agent_id"] == agent.id
    assert data["status"] == "resolved"
    assert data["priority"] == "urgent"
    assert data["resolved_at"] is not None
    assert data["closed_at"] is None

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.status == "resolved"
    assert stored.priority == "urgent"
    assert stored.resolved_at == resolved_at
    assert stored.closed_at is None


def test_assign_rejects_inactive_agent(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    inactive_agent = _create_user(
        session_factory, UserRole.AGENT, "inactive@example.com", is_active=False
    )
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    admin_headers = _login(client, admin.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = _assign(client, admin_headers, ticket["id"], inactive_agent.id)

    assert response.status_code == 422, response.text
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.assigned_agent_id is None
