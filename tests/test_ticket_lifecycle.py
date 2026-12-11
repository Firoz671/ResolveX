from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.security import hash_password
from app.models import Ticket, TicketCategory, User, UserRole

PASSWORD = "StrongPass123!"

ALL_STATUSES = ["open", "in_progress", "pending", "resolved", "closed"]

ALLOWED_TRANSITIONS = {
    ("open", "in_progress"),
    ("in_progress", "pending"),
    ("in_progress", "resolved"),
    ("pending", "in_progress"),
    ("pending", "resolved"),
    ("resolved", "closed"),
    ("resolved", "in_progress"),
}

INVALID_TRANSITIONS = [
    (initial, target)
    for initial in ALL_STATUSES
    for target in ALL_STATUSES
    if (initial, target) not in ALLOWED_TRANSITIONS
]

OLD_RESOLVED_AT = datetime(2026, 1, 2, 3, 4, 5)
OLD_CLOSED_AT = datetime(2026, 2, 3, 4, 5, 6)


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


def _create_category(session_factory, name: str = "Technical Support") -> TicketCategory:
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


def _create_ticket_via_api(
    client, headers: dict[str, str], category_id: int
) -> dict:
    response = client.post(
        "/api/v1/tickets",
        json={
            "title": "Unable to log in",
            "description": "The customer cannot access their account.",
            "category_id": category_id,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _set_ticket_state(session_factory, ticket_id: int, **values) -> None:
    with session_factory() as db:
        ticket = db.get(Ticket, ticket_id)
        for field, value in values.items():
            setattr(ticket, field, value)
        db.commit()


def _patch_status(client, ticket_id: int, value, headers: dict[str, str]):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        json={"status": value},
        headers=headers,
    )


def _patch_priority(client, ticket_id: int, value, headers: dict[str, str]):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/priority",
        json={"priority": value},
        headers=headers,
    )


@pytest.fixture()
def workspace(client, session_factory):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(
        session_factory, UserRole.AGENT, "other-agent@example.com"
    )
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)

    def create_ticket(
        *,
        status: str = "open",
        priority: str = "medium",
        assigned_agent_id: int | None = None,
        resolved_at: datetime | None = None,
        closed_at: datetime | None = None,
    ) -> dict:
        ticket = _create_ticket_via_api(client, customer_headers, category.id)
        _set_ticket_state(
            session_factory,
            ticket["id"],
            status=status,
            priority=priority,
            assigned_agent_id=assigned_agent_id,
            resolved_at=resolved_at,
            closed_at=closed_at,
        )
        return ticket

    def stored_ticket(ticket_id: int) -> Ticket:
        with session_factory() as db:
            return db.get(Ticket, ticket_id)

    return SimpleNamespace(
        client=client,
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        category=category,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        create_ticket=create_ticket,
        stored_ticket=stored_ticket,
    )


@pytest.mark.parametrize(("initial", "target"), sorted(ALLOWED_TRANSITIONS))
def test_allowed_status_transitions(workspace, initial, target):
    resolved_at = OLD_RESOLVED_AT if initial == "resolved" else None
    ticket = workspace.create_ticket(
        status=initial,
        assigned_agent_id=workspace.agent.id,
        resolved_at=resolved_at,
    )

    response = _patch_status(
        workspace.client, ticket["id"], target, workspace.admin_headers
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == ticket["id"]
    assert data["ticket_number"] == ticket["ticket_number"]
    assert data["title"] == ticket["title"]
    assert data["category_id"] == workspace.category.id
    assert data["customer_id"] == workspace.customer.id
    assert data["assigned_agent_id"] == workspace.agent.id
    assert data["status"] == target

    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == target

    if target == "resolved":
        assert stored.resolved_at is not None
        assert stored.closed_at is None
    elif target == "closed":
        assert stored.resolved_at == OLD_RESOLVED_AT
        assert stored.closed_at is not None
    elif target == "in_progress" and initial == "resolved":
        assert stored.resolved_at is None
        assert stored.closed_at is None
    else:
        assert stored.resolved_at is None
        assert stored.closed_at is None


@pytest.mark.parametrize(("initial", "target"), INVALID_TRANSITIONS)
def test_invalid_status_transitions_are_rejected(workspace, initial, target):
    resolved_at = OLD_RESOLVED_AT if initial in {"resolved", "closed"} else None
    closed_at = OLD_CLOSED_AT if initial == "closed" else None
    ticket = workspace.create_ticket(
        status=initial,
        assigned_agent_id=workspace.agent.id,
        resolved_at=resolved_at,
        closed_at=closed_at,
    )

    response = _patch_status(
        workspace.client, ticket["id"], target, workspace.admin_headers
    )

    assert response.status_code == 409, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == initial
    assert stored.resolved_at == resolved_at
    assert stored.closed_at == closed_at


@pytest.mark.parametrize("target", ALL_STATUSES)
def test_closed_ticket_rejects_every_status_change(workspace, target):
    ticket = workspace.create_ticket(
        status="closed",
        assigned_agent_id=workspace.agent.id,
        resolved_at=OLD_RESOLVED_AT,
        closed_at=OLD_CLOSED_AT,
    )

    response = _patch_status(
        workspace.client, ticket["id"], target, workspace.admin_headers
    )

    assert response.status_code == 409, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "closed"
    assert stored.resolved_at == OLD_RESOLVED_AT
    assert stored.closed_at == OLD_CLOSED_AT


def test_resolving_sets_resolved_at(workspace):
    ticket = workspace.create_ticket(
        status="in_progress", assigned_agent_id=workspace.agent.id
    )

    response = _patch_status(
        workspace.client, ticket["id"], "resolved", workspace.agent_headers
    )

    assert response.status_code == 200, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "resolved"
    assert stored.resolved_at is not None
    assert stored.closed_at is None


def test_closing_keeps_resolved_at_and_sets_closed_at(workspace):
    ticket = workspace.create_ticket(
        status="resolved",
        assigned_agent_id=workspace.agent.id,
        resolved_at=OLD_RESOLVED_AT,
    )

    response = _patch_status(
        workspace.client, ticket["id"], "closed", workspace.admin_headers
    )

    assert response.status_code == 200, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "closed"
    assert stored.resolved_at == OLD_RESOLVED_AT
    assert stored.closed_at is not None
    assert stored.closed_at != stored.resolved_at


def test_reopening_clears_resolved_and_closed_timestamps(workspace):
    ticket = workspace.create_ticket(
        status="resolved",
        assigned_agent_id=workspace.agent.id,
        resolved_at=OLD_RESOLVED_AT,
        closed_at=OLD_CLOSED_AT,
    )

    response = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.agent_headers
    )

    assert response.status_code == 200, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "in_progress"
    assert stored.resolved_at is None
    assert stored.closed_at is None


def test_admin_can_change_status_of_unassigned_and_other_agents_tickets(workspace):
    unassigned = workspace.create_ticket()
    other_agents_ticket = workspace.create_ticket(
        assigned_agent_id=workspace.other_agent.id
    )

    for ticket in (unassigned, other_agents_ticket):
        response = _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.admin_headers
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "in_progress"


@pytest.mark.parametrize("priority", ["low", "medium", "high", "urgent"])
def test_admin_can_change_priority(workspace, priority):
    ticket = workspace.create_ticket(
        status="resolved",
        priority="medium",
        assigned_agent_id=workspace.other_agent.id,
        resolved_at=OLD_RESOLVED_AT,
    )

    response = _patch_priority(
        workspace.client, ticket["id"], priority, workspace.admin_headers
    )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["priority"] == priority
    assert data["status"] == "resolved"
    assert data["resolved_at"] is not None
    assert data["closed_at"] is None
    assert data["assigned_agent_id"] == workspace.other_agent.id

    stored = workspace.stored_ticket(ticket["id"])
    assert stored.priority == priority
    assert stored.status == "resolved"
    assert stored.resolved_at == OLD_RESOLVED_AT
    assert stored.closed_at is None


def test_assigned_agent_can_change_status(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.agent_headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_progress"
    assert workspace.stored_ticket(ticket["id"]).status == "in_progress"


def test_assigned_agent_can_change_priority(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = _patch_priority(
        workspace.client, ticket["id"], "urgent", workspace.agent_headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["priority"] == "urgent"
    assert workspace.stored_ticket(ticket["id"]).priority == "urgent"


def test_agent_cannot_change_status_of_unassigned_ticket(workspace):
    ticket = workspace.create_ticket()

    response = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.agent_headers
    )

    assert response.status_code == 404, response.text
    assert workspace.stored_ticket(ticket["id"]).status == "open"


def test_agent_cannot_change_status_of_another_agents_ticket(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.other_agent.id)

    response = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.agent_headers
    )

    assert response.status_code == 404, response.text
    assert workspace.stored_ticket(ticket["id"]).status == "open"


def test_agent_cannot_change_priority_of_unassigned_ticket(workspace):
    ticket = workspace.create_ticket()

    response = _patch_priority(
        workspace.client, ticket["id"], "high", workspace.agent_headers
    )

    assert response.status_code == 404, response.text
    assert workspace.stored_ticket(ticket["id"]).priority == "medium"


def test_agent_cannot_change_priority_of_another_agents_ticket(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.other_agent.id)

    response = _patch_priority(
        workspace.client, ticket["id"], "high", workspace.agent_headers
    )

    assert response.status_code == 404, response.text
    assert workspace.stored_ticket(ticket["id"]).priority == "medium"


def test_customer_cannot_change_status(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.customer_headers
    )

    assert response.status_code == 403, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "open"
    assert stored.resolved_at is None
    assert stored.closed_at is None


def test_customer_cannot_change_priority(workspace):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = _patch_priority(
        workspace.client, ticket["id"], "urgent", workspace.customer_headers
    )

    assert response.status_code == 403, response.text
    assert workspace.stored_ticket(ticket["id"]).priority == "medium"


def test_status_change_requires_authentication(workspace):
    ticket = workspace.create_ticket()

    response = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
    )

    assert response.status_code == 401
    assert workspace.stored_ticket(ticket["id"]).status == "open"


def test_priority_change_requires_authentication(workspace):
    ticket = workspace.create_ticket()

    response = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json={"priority": "high"},
    )

    assert response.status_code == 401
    assert workspace.stored_ticket(ticket["id"]).priority == "medium"


def test_status_change_returns_404_for_missing_ticket(workspace):
    for headers in (workspace.admin_headers, workspace.agent_headers):
        response = _patch_status(workspace.client, 999999, "in_progress", headers)
        assert response.status_code == 404, response.text


def test_priority_change_returns_404_for_missing_ticket(workspace):
    for headers in (workspace.admin_headers, workspace.agent_headers):
        response = _patch_priority(workspace.client, 999999, "high", headers)
        assert response.status_code == 404, response.text


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"status": None},
        {"status": "OPEN"},
        {"status": "invalid"},
        {"status": "open", "extra": True},
        {"status": 1},
    ],
)
def test_status_change_validates_payload(workspace, payload):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json=payload,
        headers=workspace.admin_headers,
    )

    assert response.status_code == 422, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "open"
    assert stored.resolved_at is None
    assert stored.closed_at is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"priority": None},
        {"priority": "URGENT"},
        {"priority": "critical"},
        {"priority": "high", "extra": True},
        {"priority": 1},
    ],
)
def test_priority_change_validates_payload(workspace, payload):
    ticket = workspace.create_ticket(assigned_agent_id=workspace.agent.id)

    response = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json=payload,
        headers=workspace.admin_headers,
    )

    assert response.status_code == 422, response.text
    assert workspace.stored_ticket(ticket["id"]).priority == "medium"


def test_priority_change_preserves_lifecycle_timestamps(workspace):
    ticket = workspace.create_ticket(
        status="closed",
        priority="low",
        assigned_agent_id=workspace.agent.id,
        resolved_at=OLD_RESOLVED_AT,
        closed_at=OLD_CLOSED_AT,
    )

    response = _patch_priority(
        workspace.client, ticket["id"], "urgent", workspace.agent_headers
    )

    assert response.status_code == 200, response.text
    stored = workspace.stored_ticket(ticket["id"])
    assert stored.priority == "urgent"
    assert stored.status == "closed"
    assert stored.resolved_at == OLD_RESOLVED_AT
    assert stored.closed_at == OLD_CLOSED_AT
