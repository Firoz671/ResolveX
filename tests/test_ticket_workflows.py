from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.security import hash_password
from app.models import Ticket, TicketCategory, User, UserRole

PASSWORD = "StrongPass123!"
ALL_STATUSES = ["open", "in_progress", "pending", "resolved", "closed"]

TICKET_RESPONSE_FIELDS = {
    "id",
    "ticket_number",
    "title",
    "description",
    "status",
    "priority",
    "category_id",
    "customer_id",
    "assigned_agent_id",
    "created_at",
    "updated_at",
    "resolved_at",
    "closed_at",
}

USER_RESPONSE_FIELDS = {
    "id",
    "full_name",
    "email",
    "role",
    "is_active",
    "created_at",
    "updated_at",
}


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


def _patch_status(client, ticket_id: int, value: str, headers: dict[str, str]):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/status",
        json={"status": value},
        headers=headers,
    )


def _patch_priority(client, ticket_id: int, value: str, headers: dict[str, str]):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/priority",
        json={"priority": value},
        headers=headers,
    )


def _assign(client, ticket_id: int, agent_id: int | None, headers: dict[str, str]):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=headers,
    )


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
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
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

    def stored_ticket(ticket_id: int) -> Ticket:
        with session_factory() as db:
            return db.get(Ticket, ticket_id)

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
        stored_ticket=stored_ticket,
    )


def test_complete_ticket_workflow_from_creation_to_closure(workspace):
    ticket = workspace.create_ticket(
        title="VPN access failure",
        description="The customer cannot reach the corporate VPN.",
    )
    assert ticket["status"] == "open"
    assert ticket["priority"] == "medium"
    assert ticket["assigned_agent_id"] is None
    assert ticket["resolved_at"] is None
    assert ticket["closed_at"] is None

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.customer_headers)
    ) == [ticket["id"]]
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}",
            headers=workspace.customer_headers,
        ).status_code
        == 200
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}",
            headers=workspace.admin_headers,
        ).status_code
        == 200
    )

    assignment = _assign(
        workspace.client, ticket["id"], workspace.agent.id, workspace.admin_headers
    )
    assert assignment.status_code == 200, assignment.text
    assert assignment.json()["assigned_agent_id"] == workspace.agent.id
    assert assignment.json()["status"] == "open"
    assert assignment.json()["priority"] == "medium"

    assert ticket["id"] in _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    )
    assert ticket["id"] in _ids(
        workspace.client.get(
            "/api/v1/tickets/assigned", headers=workspace.agent_headers
        )
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}",
            headers=workspace.other_agent_headers,
        ).status_code
        == 404
    )

    priority = _patch_priority(
        workspace.client, ticket["id"], "high", workspace.agent_headers
    )
    assert priority.status_code == 200, priority.text
    assert priority.json()["priority"] == "high"

    in_progress = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.agent_headers
    )
    assert in_progress.status_code == 200, in_progress.text
    assert in_progress.json()["status"] == "in_progress"

    resolved = _patch_status(
        workspace.client, ticket["id"], "resolved", workspace.agent_headers
    )
    assert resolved.status_code == 200, resolved.text
    resolved_data = resolved.json()
    assert resolved_data["status"] == "resolved"
    assert resolved_data["resolved_at"] is not None
    assert resolved_data["closed_at"] is None
    resolved_at = resolved_data["resolved_at"]

    customer_view = workspace.client.get(
        f"/api/v1/tickets/{ticket['id']}", headers=workspace.customer_headers
    )
    assert customer_view.status_code == 200, customer_view.text
    assert customer_view.json()["status"] == "resolved"

    customer_edit = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Customer edit after resolution"},
        headers=workspace.customer_headers,
    )
    assert customer_edit.status_code == 409, customer_edit.text

    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.customer_headers
        ).status_code
        == 403
    )
    assert (
        _patch_priority(
            workspace.client, ticket["id"], "urgent", workspace.customer_headers
        ).status_code
        == 403
    )
    assert (
        _assign(
            workspace.client,
            ticket["id"],
            workspace.agent.id,
            workspace.customer_headers,
        ).status_code
        == 403
    )

    closed = _patch_status(
        workspace.client, ticket["id"], "closed", workspace.admin_headers
    )
    assert closed.status_code == 200, closed.text
    closed_data = closed.json()
    assert closed_data["status"] == "closed"
    assert closed_data["resolved_at"] == resolved_at
    assert closed_data["closed_at"] is not None
    closed_at = closed_data["closed_at"]

    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}",
            headers=workspace.customer_headers,
        ).status_code
        == 200
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.agent_headers
        ).status_code
        == 200
    )

    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ).status_code
        == 409
    )
    assert (
        _patch_status(
            workspace.client, ticket["id"], "resolved", workspace.admin_headers
        ).status_code
        == 409
    )
    assert (
        workspace.client.patch(
            f"/api/v1/tickets/{ticket['id']}",
            json={"title": "Customer edit after closure"},
            headers=workspace.customer_headers,
        ).status_code
        == 409
    )

    admin_edit = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Admin corrected closed ticket"},
        headers=workspace.admin_headers,
    )
    assert admin_edit.status_code == 200, admin_edit.text
    assert admin_edit.json()["status"] == "closed"
    assert admin_edit.json()["closed_at"] == closed_at


def test_unassigned_ticket_is_visible_only_to_customer_and_admin(workspace):
    ticket = workspace.create_ticket(title="Unassigned ticket")

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.customer_headers)
    ) == [ticket["id"]]
    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    ) == []
    assert (
        workspace.client.get(
            "/api/v1/tickets/assigned", headers=workspace.agent_headers
        ).json()
        == []
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.agent_headers
        ).status_code
        == 404
    )
    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ).status_code
        == 404
    )
    assert (
        _patch_priority(
            workspace.client, ticket["id"], "high", workspace.agent_headers
        ).status_code
        == 404
    )

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.admin_headers)
    ) == [ticket["id"]]
    assert _ids(
        workspace.client.get(
            "/api/v1/tickets",
            params={"assigned_agent_id": 0},
            headers=workspace.admin_headers,
        )
    ) == [ticket["id"]]

    updated = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.admin_headers
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "in_progress"
    assert updated.json()["assigned_agent_id"] is None
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.agent_headers
        ).status_code
        == 404
    )


def test_reassignment_transfers_visibility_between_agents(workspace):
    ticket = workspace.create_ticket(title="Reassignment ticket")

    first = _assign(
        workspace.client, ticket["id"], workspace.agent.id, workspace.admin_headers
    )
    assert first.status_code == 200, first.text
    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    ) == [ticket["id"]]
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}",
            headers=workspace.other_agent_headers,
        ).status_code
        == 404
    )

    second = _assign(
        workspace.client,
        ticket["id"],
        workspace.other_agent.id,
        workspace.admin_headers,
    )
    assert second.status_code == 200, second.text
    assert second.json()["assigned_agent_id"] == workspace.other_agent.id
    assert second.json()["status"] == "open"
    assert second.json()["priority"] == "medium"

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    ) == []
    assert (
        workspace.client.get(
            "/api/v1/tickets/assigned", headers=workspace.agent_headers
        ).json()
        == []
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.agent_headers
        ).status_code
        == 404
    )
    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ).status_code
        == 404
    )
    assert (
        _patch_priority(
            workspace.client, ticket["id"], "high", workspace.agent_headers
        ).status_code
        == 404
    )

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets", headers=workspace.other_agent_headers
        )
    ) == [ticket["id"]]
    assert _ids(
        workspace.client.get(
            "/api/v1/tickets/assigned", headers=workspace.other_agent_headers
        )
    ) == [ticket["id"]]
    assert (
        _patch_status(
            workspace.client,
            ticket["id"],
            "in_progress",
            workspace.other_agent_headers,
        ).status_code
        == 200
    )

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.customer_headers)
    ) == [ticket["id"]]


def test_unassignment_removes_agent_access_but_not_customer_or_admin_access(
    workspace,
):
    ticket = workspace.create_ticket(title="Unassignment ticket")
    assert (
        _assign(
            workspace.client,
            ticket["id"],
            workspace.agent.id,
            workspace.admin_headers,
        ).status_code
        == 200
    )

    unassigned = _assign(
        workspace.client, ticket["id"], None, workspace.admin_headers
    )
    assert unassigned.status_code == 200, unassigned.text
    assert unassigned.json()["assigned_agent_id"] is None

    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    ) == []
    assert (
        workspace.client.get(
            "/api/v1/tickets/assigned", headers=workspace.agent_headers
        ).json()
        == []
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.agent_headers
        ).status_code
        == 404
    )
    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ).status_code
        == 404
    )

    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.admin_headers
        ).status_code
        == 200
    )
    assert _ids(
        workspace.client.get(
            "/api/v1/tickets",
            params={"assigned_agent_id": 0},
            headers=workspace.admin_headers,
        )
    ) == [ticket["id"]]
    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.customer_headers)
    ) == [ticket["id"]]

    reassigned = _assign(
        workspace.client, ticket["id"], workspace.agent.id, workspace.admin_headers
    )
    assert reassigned.status_code == 200, reassigned.text
    assert _ids(
        workspace.client.get("/api/v1/tickets", headers=workspace.agent_headers)
    ) == [ticket["id"]]


def test_reopening_a_resolved_ticket_allows_resolving_it_again(workspace):
    ticket = workspace.create_ticket(title="Reopen ticket")
    assert (
        _assign(
            workspace.client,
            ticket["id"],
            workspace.agent.id,
            workspace.admin_headers,
        ).status_code
        == 200
    )
    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ).status_code
        == 200
    )
    first_resolution = _patch_status(
        workspace.client, ticket["id"], "resolved", workspace.agent_headers
    )
    assert first_resolution.status_code == 200, first_resolution.text
    first_resolved_at = first_resolution.json()["resolved_at"]
    assert first_resolved_at is not None

    reopened = _patch_status(
        workspace.client, ticket["id"], "in_progress", workspace.admin_headers
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "in_progress"
    assert reopened.json()["resolved_at"] is None
    assert reopened.json()["closed_at"] is None

    second_resolution = _patch_status(
        workspace.client, ticket["id"], "resolved", workspace.agent_headers
    )
    assert second_resolution.status_code == 200, second_resolution.text
    second_resolved_at = second_resolution.json()["resolved_at"]
    assert second_resolved_at is not None
    assert second_resolved_at != first_resolved_at

    closed = _patch_status(
        workspace.client, ticket["id"], "closed", workspace.admin_headers
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["resolved_at"] == second_resolved_at
    assert closed.json()["closed_at"] is not None

    assert (
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.admin_headers
        ).status_code
        == 409
    )


def test_closed_ticket_rejects_every_status_change_for_assigned_agent(workspace):
    ticket = workspace.create_ticket(title="Closed ticket")
    _set_ticket(
        workspace.session_factory,
        ticket["id"],
        status="closed",
        assigned_agent_id=workspace.agent.id,
        resolved_at=datetime(2026, 3, 1, 10, 0, 0),
        closed_at=datetime(2026, 3, 2, 10, 0, 0),
    )

    for target in ALL_STATUSES:
        response = _patch_status(
            workspace.client, ticket["id"], target, workspace.agent_headers
        )
        assert response.status_code == 409, (target, response.text)

    stored = workspace.stored_ticket(ticket["id"])
    assert stored.status == "closed"
    assert stored.resolved_at == datetime(2026, 3, 1, 10, 0, 0)
    assert stored.closed_at == datetime(2026, 3, 2, 10, 0, 0)


def test_combined_filters_respect_role_visibility(workspace):
    customer_target = workspace.create_ticket(
        title="Combined login failure",
        description="A combined filter target.",
    )
    customer_resolved = workspace.create_ticket(
        title="Combined billing follow-up",
        category_id=workspace.billing.id,
    )
    other_customer_target = workspace.create_ticket(
        owner_headers=workspace.other_customer_headers,
        title="Combined other customer failure",
    )
    customer_wrong_priority = workspace.create_ticket(
        title="Combined wrong priority",
    )
    other_customer_unassigned = workspace.create_ticket(
        owner_headers=workspace.other_customer_headers,
        title="Combined unassigned",
        category_id=workspace.billing.id,
    )

    _set_ticket(
        workspace.session_factory,
        customer_target["id"],
        status="open",
        priority="high",
        category_id=workspace.technical.id,
        assigned_agent_id=workspace.agent.id,
        created_at=datetime(2026, 5, 10, 9, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        customer_resolved["id"],
        status="resolved",
        priority="low",
        category_id=workspace.billing.id,
        assigned_agent_id=None,
        created_at=datetime(2026, 5, 11, 9, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        other_customer_target["id"],
        status="open",
        priority="high",
        category_id=workspace.technical.id,
        assigned_agent_id=workspace.other_agent.id,
        created_at=datetime(2026, 5, 10, 9, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        customer_wrong_priority["id"],
        status="open",
        priority="low",
        category_id=workspace.technical.id,
        assigned_agent_id=workspace.other_agent.id,
        created_at=datetime(2026, 5, 10, 9, 0, 0),
    )
    _set_ticket(
        workspace.session_factory,
        other_customer_unassigned["id"],
        status="open",
        priority="high",
        category_id=workspace.billing.id,
        assigned_agent_id=None,
        created_at=datetime(2026, 5, 10, 9, 0, 0),
    )

    combined = {
        "search": "Combined",
        "status": "open",
        "priority": "high",
        "date_from": "2026-05-01",
        "date_to": "2026-05-31",
        "sort_by": "created_at",
        "sort_order": "asc",
    }

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets", params=combined, headers=workspace.customer_headers
        )
    ) == [customer_target["id"]]

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets",
            params={**combined, "assigned_agent_id": workspace.agent.id},
            headers=workspace.agent_headers,
        )
    ) == [customer_target["id"]]

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets", params=combined, headers=workspace.agent_headers
        )
    ) == [customer_target["id"]]

    assert set(
        _ids(
            workspace.client.get(
                "/api/v1/tickets", params=combined, headers=workspace.admin_headers
            )
        )
    ) == {
        customer_target["id"],
        other_customer_target["id"],
        other_customer_unassigned["id"],
    }

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets",
            params={**combined, "customer_id": workspace.customer.id},
            headers=workspace.admin_headers,
        )
    ) == [customer_target["id"]]

    assert _ids(
        workspace.client.get(
            "/api/v1/tickets",
            params={**combined, "category_id": workspace.technical.id},
            headers=workspace.admin_headers,
        )
    ) == [customer_target["id"], other_customer_target["id"]]

    assert (
        workspace.client.get(
            "/api/v1/tickets",
            params={"customer_id": workspace.other_customer.id},
            headers=workspace.customer_headers,
        ).status_code
        == 403
    )
    assert (
        workspace.client.get(
            "/api/v1/tickets",
            params={"assigned_agent_id": workspace.other_agent.id},
            headers=workspace.agent_headers,
        ).status_code
        == 403
    )


def test_ticket_and_user_responses_do_not_expose_sensitive_fields(workspace):
    ticket = workspace.create_ticket(title="Sensitive response ticket")

    responses = [
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}", headers=workspace.customer_headers
        ),
        workspace.client.get("/api/v1/tickets", headers=workspace.customer_headers),
        _assign(
            workspace.client,
            ticket["id"],
            workspace.agent.id,
            workspace.admin_headers,
        ),
        _patch_status(
            workspace.client, ticket["id"], "in_progress", workspace.agent_headers
        ),
        _patch_priority(
            workspace.client, ticket["id"], "urgent", workspace.agent_headers
        ),
    ]

    for response in responses:
        assert response.status_code == 200, response.text
        body = response.json()
        payloads = body if isinstance(body, list) else [body]
        for payload in payloads:
            assert set(payload) == TICKET_RESPONSE_FIELDS
            assert "email" not in payload
            assert "hashed_password" not in payload
            assert "password" not in payload

    users = workspace.client.get("/api/v1/users", headers=workspace.admin_headers)
    assert users.status_code == 200, users.text
    for payload in users.json():
        assert set(payload) == USER_RESPONSE_FIELDS
        assert "hashed_password" not in payload
        assert "password" not in payload

    user_detail = workspace.client.get(
        f"/api/v1/users/{workspace.customer.id}", headers=workspace.admin_headers
    )
    assert user_detail.status_code == 200, user_detail.text
    assert set(user_detail.json()) == USER_RESPONSE_FIELDS
    assert "hashed_password" not in user_detail.json()

    assert (
        workspace.client.get(
            "/api/v1/users/999999", headers=workspace.admin_headers
        ).status_code
        == 404
    )
    for headers in (workspace.customer_headers, workspace.agent_headers):
        assert workspace.client.get("/api/v1/users", headers=headers).status_code == 403
        assert (
            workspace.client.get(
                f"/api/v1/users/{workspace.admin.id}", headers=headers
            ).status_code
            == 403
        )
