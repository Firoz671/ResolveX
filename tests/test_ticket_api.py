from datetime import datetime

import pytest
from sqlalchemy import func, select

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
    session_factory, name: str = "Technical Support", is_active: bool = True
) -> TicketCategory:
    with session_factory() as db:
        category = TicketCategory(
            name=name,
            description=f"{name} tickets",
            is_active=is_active,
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


def _update_ticket_record(session_factory, ticket_id: int, **values) -> None:
    with session_factory() as db:
        ticket = db.get(Ticket, ticket_id)
        for field, value in values.items():
            setattr(ticket, field, value)
        db.commit()


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def _ticket_count(session_factory) -> int:
    with session_factory() as db:
        return db.scalar(select(func.count()).select_from(Ticket))


def test_customer_can_create_ticket(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)

    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Unable to log in",
            "description": "The customer cannot access their account.",
            "category_id": category.id,
        },
        headers=headers,
    )

    assert response.status_code == 201, response.text
    data = response.json()
    assert data["ticket_number"].startswith("TKT-")
    assert data["title"] == "Unable to log in"
    assert data["description"] == "The customer cannot access their account."
    assert data["status"] == "open"
    assert data["priority"] == "medium"
    assert data["category_id"] == category.id
    assert data["customer_id"] == customer.id
    assert data["assigned_agent_id"] is None
    assert data["resolved_at"] is None
    assert data["closed_at"] is None
    assert data["created_at"] is not None
    assert data["updated_at"] is not None

    stored = _stored_ticket(session_factory, data["id"])
    assert stored.customer_id == customer.id
    assert stored.category_id == category.id
    assert stored.status == "open"
    assert stored.priority == "medium"


def test_create_rejects_server_owned_fields(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    category = _create_category(session_factory)
    headers = _login(client, customer.email)

    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Ticket",
            "description": "Description",
            "category_id": category.id,
            "customer_id": other_customer.id,
            "status": "closed",
            "priority": "urgent",
            "ticket_number": "TKT-CLIENT-SUPPLIED",
        },
        headers=headers,
    )

    assert response.status_code == 422
    assert _ticket_count(session_factory) == 0


@pytest.mark.parametrize("role", [UserRole.AGENT, UserRole.ADMIN])
def test_only_customers_can_create_tickets(client, session_factory, role):
    user = _create_user(session_factory, role, f"{role.value}@example.com")
    category = _create_category(session_factory)
    headers = _login(client, user.email)

    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Ticket",
            "description": "Description",
            "category_id": category.id,
        },
        headers=headers,
    )

    assert response.status_code == 403
    assert _ticket_count(session_factory) == 0


def test_customer_only_sees_own_tickets(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    other_headers = _login(client, other_customer.email)

    own_ticket = _create_ticket(client, customer_headers, category.id, title="Own ticket")
    other_ticket = _create_ticket(
        client, other_headers, category.id, title="Other ticket"
    )

    listing = client.get("/api/v1/tickets", headers=customer_headers)
    assert listing.status_code == 200
    assert [ticket["id"] for ticket in listing.json()] == [own_ticket["id"]]

    own_detail = client.get(
        f"/api/v1/tickets/{own_ticket['id']}", headers=customer_headers
    )
    assert own_detail.status_code == 200
    assert own_detail.json()["id"] == own_ticket["id"]

    other_detail = client.get(
        f"/api/v1/tickets/{other_ticket['id']}", headers=customer_headers
    )
    assert other_detail.status_code == 404

    missing_detail = client.get("/api/v1/tickets/999999", headers=customer_headers)
    assert missing_detail.status_code == 404


def test_agent_only_sees_assigned_tickets(client, session_factory):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(
        session_factory, UserRole.AGENT, "other-agent@example.com"
    )
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)

    assigned_ticket = _create_ticket(
        client, customer_headers, category.id, title="Assigned ticket"
    )
    unassigned_ticket = _create_ticket(
        client, customer_headers, category.id, title="Unassigned ticket"
    )
    _update_ticket_record(
        session_factory, assigned_ticket["id"], assigned_agent_id=agent.id
    )

    agent_headers = _login(client, agent.email)
    listing = client.get("/api/v1/tickets", headers=agent_headers)
    assert listing.status_code == 200
    assert [ticket["id"] for ticket in listing.json()] == [assigned_ticket["id"]]

    assigned_detail = client.get(
        f"/api/v1/tickets/{assigned_ticket['id']}", headers=agent_headers
    )
    assert assigned_detail.status_code == 200

    unassigned_detail = client.get(
        f"/api/v1/tickets/{unassigned_ticket['id']}", headers=agent_headers
    )
    assert unassigned_detail.status_code == 404

    other_agent_headers = _login(client, other_agent.email)
    other_agent_listing = client.get("/api/v1/tickets", headers=other_agent_headers)
    assert other_agent_listing.status_code == 200
    assert other_agent_listing.json() == []


def test_admin_can_list_and_view_all_tickets(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    other_headers = _login(client, other_customer.email)

    first_ticket = _create_ticket(
        client, customer_headers, category.id, title="First ticket"
    )
    second_ticket = _create_ticket(
        client, other_headers, category.id, title="Second ticket"
    )
    _update_ticket_record(
        session_factory,
        first_ticket["id"],
        assigned_agent_id=agent.id,
        status="in_progress",
    )

    admin_headers = _login(client, admin.email)
    listing = client.get("/api/v1/tickets", headers=admin_headers)
    assert listing.status_code == 200
    assert {ticket["id"] for ticket in listing.json()} == {
        first_ticket["id"],
        second_ticket["id"],
    }

    for ticket_id in (first_ticket["id"], second_ticket["id"]):
        detail = client.get(f"/api/v1/tickets/{ticket_id}", headers=admin_headers)
        assert detail.status_code == 200
        assert detail.json()["id"] == ticket_id

    missing_detail = client.get("/api/v1/tickets/999999", headers=admin_headers)
    assert missing_detail.status_code == 404


def test_customer_can_edit_own_open_ticket(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    original_category = _create_category(session_factory, "Technical Support")
    new_category = _create_category(session_factory, "Billing")
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, original_category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={
            "title": "Updated title",
            "description": "Updated description",
            "category_id": new_category.id,
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == "Updated title"
    assert data["description"] == "Updated description"
    assert data["category_id"] == new_category.id
    assert data["ticket_number"] == ticket["ticket_number"]
    assert data["status"] == "open"
    assert data["priority"] == "medium"
    assert data["customer_id"] == customer.id
    assert data["assigned_agent_id"] is None

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == "Updated title"
    assert stored.description == "Updated description"
    assert stored.category_id == new_category.id


def test_customer_cannot_edit_another_customers_ticket(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    other_headers = _login(client, other_customer.email)
    ticket = _create_ticket(client, customer_headers, category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Hijacked title"},
        headers=other_headers,
    )

    assert response.status_code == 404
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == ticket["title"]


def test_customer_cannot_edit_non_open_ticket(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, category.id)
    _update_ticket_record(session_factory, ticket["id"], status="in_progress")

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Should not change"},
        headers=headers,
    )

    assert response.status_code == 409
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == ticket["title"]
    assert stored.status == "in_progress"


def test_agent_cannot_edit_assigned_ticket(client, session_factory):
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    ticket = _create_ticket(client, customer_headers, category.id)
    _update_ticket_record(
        session_factory, ticket["id"], assigned_agent_id=agent.id
    )

    agent_headers = _login(client, agent.email)
    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Agent edit"},
        headers=agent_headers,
    )

    assert response.status_code == 403
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == ticket["title"]


def test_admin_can_edit_non_open_ticket(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    ticket = _create_ticket(client, customer_headers, category.id)
    _update_ticket_record(
        session_factory,
        ticket["id"],
        assigned_agent_id=agent.id,
        status="resolved",
    )

    admin_headers = _login(client, admin.email)
    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Admin updated title", "description": "Admin updated description"},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == "Admin updated title"
    assert data["description"] == "Admin updated description"
    assert data["status"] == "resolved"
    assert data["assigned_agent_id"] == agent.id


def test_edit_rejects_unauthorized_fields(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(
        session_factory, UserRole.CUSTOMER, "other@example.com"
    )
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={
            "title": "Updated title",
            "customer_id": other_customer.id,
            "assigned_agent_id": agent.id,
            "ticket_number": "TKT-REASSIGNED",
            "status": "closed",
            "priority": "urgent",
            "created_at": "2020-01-01T00:00:00Z",
            "updated_at": "2020-01-01T00:00:00Z",
            "resolved_at": "2020-01-01T00:00:00Z",
            "closed_at": "2020-01-01T00:00:00Z",
        },
        headers=headers,
    )

    assert response.status_code == 422
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == ticket["title"]
    assert stored.customer_id == customer.id
    assert stored.assigned_agent_id is None
    assert stored.ticket_number == ticket["ticket_number"]
    assert stored.status == "open"
    assert stored.priority == "medium"
    assert stored.resolved_at is None
    assert stored.closed_at is None


def test_create_rejects_missing_or_inactive_category(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    inactive_category = _create_category(
        session_factory, "Archived", is_active=False
    )
    headers = _login(client, customer.email)

    missing_response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Ticket",
            "description": "Description",
            "category_id": 999999,
        },
        headers=headers,
    )
    assert missing_response.status_code == 404

    inactive_response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Ticket",
            "description": "Description",
            "category_id": inactive_category.id,
        },
        headers=headers,
    )
    assert inactive_response.status_code == 422

    assert _ticket_count(session_factory) == 0


def test_edit_rejects_missing_or_inactive_category(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    active_category = _create_category(session_factory, "Technical Support")
    inactive_category = _create_category(session_factory, "Archived", is_active=False)
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, active_category.id)

    missing_response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"category_id": 999999},
        headers=headers,
    )
    assert missing_response.status_code == 404

    inactive_response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"category_id": inactive_category.id},
        headers=headers,
    )
    assert inactive_response.status_code == 422

    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.category_id == active_category.id


def test_ticket_pagination(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)

    tickets = [
        _create_ticket(client, headers, category.id, title=f"Ticket {index}")
        for index in range(1, 6)
    ]

    first_page = client.get(
        "/api/v1/tickets", params={"skip": 0, "limit": 2}, headers=headers
    )
    assert first_page.status_code == 200
    assert [ticket["id"] for ticket in first_page.json()] == [
        tickets[4]["id"],
        tickets[3]["id"],
    ]

    second_page = client.get(
        "/api/v1/tickets", params={"skip": 2, "limit": 2}, headers=headers
    )
    assert second_page.status_code == 200
    assert [ticket["id"] for ticket in second_page.json()] == [
        tickets[2]["id"],
        tickets[1]["id"],
    ]

    third_page = client.get(
        "/api/v1/tickets", params={"skip": 4, "limit": 2}, headers=headers
    )
    assert third_page.status_code == 200
    assert [ticket["id"] for ticket in third_page.json()] == [tickets[0]["id"]]

    beyond_last_page = client.get(
        "/api/v1/tickets", params={"skip": 10, "limit": 2}, headers=headers
    )
    assert beyond_last_page.status_code == 200
    assert beyond_last_page.json() == []


def test_ticket_endpoints_require_authentication(client):
    assert client.get("/api/v1/tickets").status_code == 401
    assert client.get("/api/v1/tickets/1").status_code == 401
    assert (
        client.post(
            "/api/v1/tickets",
            json={"title": "Ticket", "description": "Description", "category_id": 1},
        ).status_code
        == 401
    )
    assert client.patch("/api/v1/tickets/1", json={"title": "Update"}).status_code == 401


def test_customer_can_view_own_closed_ticket(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, category.id)
    _update_ticket_record(
        session_factory,
        ticket["id"],
        status="closed",
        resolved_at=datetime(2026, 1, 1),
        closed_at=datetime(2026, 1, 2),
    )

    listing = client.get("/api/v1/tickets", headers=headers)
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [ticket["id"]]
    assert listing.json()[0]["status"] == "closed"

    detail = client.get(f"/api/v1/tickets/{ticket['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "closed"


def test_admin_can_edit_closed_ticket(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    customer_headers = _login(client, customer.email)
    ticket = _create_ticket(client, customer_headers, category.id)
    _update_ticket_record(
        session_factory,
        ticket["id"],
        status="closed",
        assigned_agent_id=agent.id,
        resolved_at=datetime(2026, 1, 1),
        closed_at=datetime(2026, 1, 2),
    )

    admin_headers = _login(client, admin.email)
    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Admin corrected title", "description": "Corrected description"},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == "Admin corrected title"
    assert data["description"] == "Corrected description"
    assert data["status"] == "closed"
    assert data["assigned_agent_id"] == agent.id
    assert data["resolved_at"] is not None
    assert data["closed_at"] is not None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": "", "description": "Description", "category_id": 1},
        {"title": "   ", "description": "Description", "category_id": 1},
        {"title": "x" * 201, "description": "Description", "category_id": 1},
        {"title": "Ticket", "description": "", "category_id": 1},
        {"title": "Ticket", "description": "   ", "category_id": 1},
        {"title": "Ticket", "description": "Description", "category_id": 0},
        {"title": "Ticket", "description": "Description", "category_id": -1},
        {"title": "Ticket", "description": "Description", "category_id": "abc"},
        {
            "title": "Ticket",
            "description": "Description",
            "category_id": 1,
            "unexpected": True,
        },
    ],
)
def test_create_ticket_validates_payload(client, session_factory, payload):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)
    if payload.get("category_id") == 1:
        payload = {**payload, "category_id": category.id}

    response = client.post("/api/v1/tickets", json=payload, headers=headers)

    assert response.status_code == 422, response.text
    assert _ticket_count(session_factory) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": None},
        {"title": ""},
        {"title": "   "},
        {"title": "x" * 201},
        {"description": None},
        {"description": ""},
        {"description": "   "},
        {"category_id": None},
        {"category_id": 0},
        {"category_id": -1},
        {"title": "Updated title", "unexpected": True},
    ],
)
def test_update_ticket_validates_payload(client, session_factory, payload):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)
    headers = _login(client, customer.email)
    ticket = _create_ticket(client, headers, category.id)

    response = client.patch(
        f"/api/v1/tickets/{ticket['id']}", json=payload, headers=headers
    )

    assert response.status_code == 422, response.text
    stored = _stored_ticket(session_factory, ticket["id"])
    assert stored.title == ticket["title"]
    assert stored.description == ticket["description"]
    assert stored.category_id == category.id


def test_update_missing_ticket_returns_404_for_authorized_roles(
    client, session_factory
):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")

    for headers in (
        _login(client, admin.email),
        _login(client, customer.email),
    ):
        response = client.patch(
            "/api/v1/tickets/999999", json={"title": "Missing"}, headers=headers
        )
        assert response.status_code == 404, response.text


def test_ticket_detail_rejects_non_integer_and_missing_ids(client, session_factory):
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    headers = _login(client, customer.email)

    assert client.get("/api/v1/tickets/not-a-number", headers=headers).status_code == 422
    assert client.get("/api/v1/tickets/1.5", headers=headers).status_code == 422
    assert client.get("/api/v1/tickets/-1", headers=headers).status_code == 404
    assert client.get("/api/v1/tickets/0", headers=headers).status_code == 404
