from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.security import hash_password
from app.models import Ticket, TicketCategory, TicketMessage, User, UserRole

PASSWORD = "StrongPass123!"

MESSAGE_RESPONSE_FIELDS = {
    "id",
    "ticket_id",
    "body",
    "created_at",
    "author",
}

AUTHOR_RESPONSE_FIELDS = {
    "id",
    "full_name",
    "role",
}


def _create_user(
    session_factory,
    role: UserRole,
    email: str,
    full_name: str | None = None,
) -> User:
    with session_factory() as db:
        user = User(
            full_name=full_name or f"{role.value.title()} User",
            email=email,
            hashed_password=hash_password(PASSWORD),
            role=role.value,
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


def _post_message(client, headers: dict[str, str], ticket_id: int, payload: dict):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json=payload,
        headers=headers,
    )


def _list_messages(
    client, headers: dict[str, str], ticket_id: int, **params
):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/messages",
        params=params,
        headers=headers,
    )


def _assign(
    client,
    headers: dict[str, str],
    ticket_id: int,
    agent_id: int | None,
):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=headers,
    )


def _set_ticket(session_factory, ticket_id: int, **values) -> None:
    with session_factory() as db:
        ticket = db.get(Ticket, ticket_id)
        for field, value in values.items():
            setattr(ticket, field, value)
        db.commit()


def _set_message_created_at(
    session_factory, message_id: int, created_at: datetime
) -> None:
    with session_factory() as db:
        message = db.get(TicketMessage, message_id)
        message.created_at = created_at
        db.commit()


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def _stored_message(session_factory, message_id: int) -> TicketMessage:
    with session_factory() as db:
        return db.get(TicketMessage, message_id)


def _message_count(session_factory) -> int:
    with session_factory() as db:
        return db.scalar(select(func.count()).select_from(TicketMessage))


@pytest.fixture()
def workspace(client, session_factory):
    admin = _create_user(
        session_factory,
        UserRole.ADMIN,
        "admin@example.com",
        full_name="Admin User",
    )
    agent = _create_user(
        session_factory,
        UserRole.AGENT,
        "agent@example.com",
        full_name="Agent User",
    )
    other_agent = _create_user(
        session_factory,
        UserRole.AGENT,
        "other-agent@example.com",
        full_name="Other Agent",
    )
    customer = _create_user(
        session_factory,
        UserRole.CUSTOMER,
        "customer@example.com",
        full_name="Customer User",
    )
    other_customer = _create_user(
        session_factory,
        UserRole.CUSTOMER,
        "other@example.com",
        full_name="Other Customer",
    )
    technical = _create_category(session_factory, "Technical Support")

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)
    other_customer_headers = _login(client, other_customer.email)

    def create_ticket(
        *,
        owner_headers: dict[str, str] | None = None,
        title: str = "Unable to log in",
    ) -> dict:
        return _create_ticket(
            client,
            owner_headers or customer_headers,
            technical.id,
            title=title,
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
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        other_customer_headers=other_customer_headers,
        create_ticket=create_ticket,
    )


def test_customer_can_create_and_list_messages_on_own_ticket(workspace):
    ticket = workspace.create_ticket()

    response = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "  I still cannot log in.  "},
    )

    assert response.status_code == 201, response.text
    data = response.json()
    assert set(data) == MESSAGE_RESPONSE_FIELDS
    assert data["ticket_id"] == ticket["id"]
    assert data["body"] == "I still cannot log in."
    assert data["created_at"] is not None
    assert set(data["author"]) == AUTHOR_RESPONSE_FIELDS
    assert data["author"] == {
        "id": workspace.customer.id,
        "full_name": "Customer User",
        "role": "customer",
    }
    assert "email" not in data["author"]
    assert "hashed_password" not in data["author"]
    assert "password" not in data

    stored = _stored_message(workspace.session_factory, data["id"])
    assert stored.ticket_id == ticket["id"]
    assert stored.author_id == workspace.customer.id
    assert stored.body == "I still cannot log in."

    listing = _list_messages(
        workspace.client, workspace.customer_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [message["id"] for message in listing.json()] == [data["id"]]


def test_assigned_agent_can_create_and_list_messages(workspace):
    ticket = workspace.create_ticket()
    assigned = _assign(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        workspace.agent.id,
    )
    assert assigned.status_code == 200, assigned.text

    response = _post_message(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": "I am looking into this now."},
    )
    assert response.status_code == 201, response.text
    assert response.json()["author"] == {
        "id": workspace.agent.id,
        "full_name": "Agent User",
        "role": "agent",
    }

    listing = _list_messages(
        workspace.client, workspace.agent_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [message["id"] for message in listing.json()] == [response.json()["id"]]


def test_admin_can_message_on_unassigned_ticket(workspace):
    ticket = workspace.create_ticket()

    response = _post_message(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": "An administrator reply."},
    )
    assert response.status_code == 201, response.text
    assert response.json()["author"]["role"] == "admin"

    listing = _list_messages(
        workspace.client, workspace.admin_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [message["id"] for message in listing.json()] == [response.json()["id"]]


def test_customer_cannot_access_another_customers_messages(workspace):
    ticket = workspace.create_ticket()

    post = _post_message(
        workspace.client,
        workspace.other_customer_headers,
        ticket["id"],
        {"body": "Hijacked message"},
    )
    listing = _list_messages(
        workspace.client,
        workspace.other_customer_headers,
        ticket["id"],
    )

    assert post.status_code == 404, post.text
    assert listing.status_code == 404, listing.text
    assert _message_count(workspace.session_factory) == 0


def test_agents_cannot_access_unassigned_or_other_agents_tickets(workspace):
    unassigned = workspace.create_ticket(title="Unassigned ticket")
    assert (
        _post_message(
            workspace.client,
            workspace.agent_headers,
            unassigned["id"],
            {"body": "Should not be posted"},
        ).status_code
        == 404
    )
    assert (
        _list_messages(
            workspace.client, workspace.agent_headers, unassigned["id"]
        ).status_code
        == 404
    )

    assigned = workspace.create_ticket(title="Assigned elsewhere")
    assert (
        _assign(
            workspace.client,
            workspace.admin_headers,
            assigned["id"],
            workspace.other_agent.id,
        ).status_code
        == 200
    )
    assert (
        _post_message(
            workspace.client,
            workspace.agent_headers,
            assigned["id"],
            {"body": "Should not be posted"},
        ).status_code
        == 404
    )
    assert (
        _list_messages(
            workspace.client, workspace.agent_headers, assigned["id"]
        ).status_code
        == 404
    )
    assert _message_count(workspace.session_factory) == 0


def test_reassignment_changes_message_access(workspace):
    ticket = workspace.create_ticket()
    assert (
        _assign(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            workspace.agent.id,
        ).status_code
        == 200
    )
    first_message = _post_message(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": "Message from the first agent."},
    )
    assert first_message.status_code == 201, first_message.text

    assert (
        _assign(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            workspace.other_agent.id,
        ).status_code
        == 200
    )

    assert (
        _list_messages(
            workspace.client, workspace.agent_headers, ticket["id"]
        ).status_code
        == 404
    )
    assert (
        _post_message(
            workspace.client,
            workspace.agent_headers,
            ticket["id"],
            {"body": "Old agent follow-up"},
        ).status_code
        == 404
    )

    listing = _list_messages(
        workspace.client, workspace.other_agent_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [message["id"] for message in listing.json()] == [
        first_message.json()["id"]
    ]

    second_message = _post_message(
        workspace.client,
        workspace.other_agent_headers,
        ticket["id"],
        {"body": "Message from the new agent."},
    )
    assert second_message.status_code == 201, second_message.text


def test_closed_ticket_allows_reading_but_rejects_new_messages(workspace):
    ticket = workspace.create_ticket()
    assert (
        _assign(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            workspace.agent.id,
        ).status_code
        == 200
    )
    existing = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "Message before closure."},
    )
    assert existing.status_code == 201, existing.text
    _set_ticket(workspace.session_factory, ticket["id"], status="closed")

    for headers in (
        workspace.customer_headers,
        workspace.agent_headers,
        workspace.admin_headers,
    ):
        listing = _list_messages(workspace.client, headers, ticket["id"])
        assert listing.status_code == 200, listing.text
        assert [message["id"] for message in listing.json()] == [
            existing.json()["id"]
        ]
        response = _post_message(
            workspace.client,
            headers,
            ticket["id"],
            {"body": "Message after closure."},
        )
        assert response.status_code == 409, response.text

    assert _message_count(workspace.session_factory) == 1


def test_message_endpoints_require_authentication(workspace):
    ticket = workspace.create_ticket()

    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}/messages"
        ).status_code
        == 401
    )
    assert (
        workspace.client.post(
            f"/api/v1/tickets/{ticket['id']}/messages",
            json={"body": "Unauthenticated message"},
        ).status_code
        == 401
    )


def test_message_endpoints_return_404_for_missing_ticket(workspace):
    post = _post_message(
        workspace.client,
        workspace.customer_headers,
        999_999,
        {"body": "Missing ticket"},
    )
    listing = _list_messages(
        workspace.client, workspace.customer_headers, 999_999
    )

    assert post.status_code == 404, post.text
    assert listing.status_code == 404, listing.text


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"body": None},
        {"body": ""},
        {"body": "   "},
        {"body": "\n\t"},
        {"body": "x" * 5001},
        {"body": 123},
        {"body": "Valid", "unexpected": True},
    ],
)
def test_message_payload_validation(workspace, payload):
    ticket = workspace.create_ticket()

    response = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        payload,
    )

    assert response.status_code == 422, response.text
    assert _message_count(workspace.session_factory) == 0


def test_message_body_at_maximum_length_is_accepted(workspace):
    ticket = workspace.create_ticket()
    body = "x" * 5000

    response = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": body},
    )

    assert response.status_code == 201, response.text
    assert response.json()["body"] == body


@pytest.mark.parametrize(
    "payload",
    [
        {"body": "Valid", "author_id": 999_999},
        {"body": "Valid", "ticket_id": 999_999},
        {"body": "Valid", "created_at": "2020-01-01T00:00:00Z"},
        {"body": "Valid", "id": 999_999},
        {"body": "Valid", "role": "admin"},
    ],
)
def test_server_owned_message_fields_are_rejected(workspace, payload):
    ticket = workspace.create_ticket()

    response = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        payload,
    )

    assert response.status_code == 422, response.text
    assert _message_count(workspace.session_factory) == 0


def test_messages_are_chronological_with_stable_id_tiebreaker(workspace):
    ticket = workspace.create_ticket()
    messages = []
    for body in ("First", "Second", "Third"):
        response = _post_message(
            workspace.client,
            workspace.customer_headers,
            ticket["id"],
            {"body": body},
        )
        assert response.status_code == 201, response.text
        messages.append(response.json())

    same_time = datetime(2026, 5, 1, 12, 0, 0)
    _set_message_created_at(
        workspace.session_factory, messages[0]["id"], same_time
    )
    _set_message_created_at(
        workspace.session_factory, messages[1]["id"], same_time
    )
    _set_message_created_at(
        workspace.session_factory, messages[2]["id"], datetime(2026, 5, 1, 13, 0, 0)
    )

    listing = _list_messages(
        workspace.client, workspace.customer_headers, ticket["id"]
    )

    assert listing.status_code == 200, listing.text
    assert [message["id"] for message in listing.json()] == [
        messages[0]["id"],
        messages[1]["id"],
        messages[2]["id"],
    ]


def test_message_listing_paginates(workspace):
    ticket = workspace.create_ticket()
    messages = []
    for index in range(1, 6):
        response = _post_message(
            workspace.client,
            workspace.customer_headers,
            ticket["id"],
            {"body": f"Message {index}"},
        )
        assert response.status_code == 201, response.text
        messages.append(response.json())

    first_page = _list_messages(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        skip=0,
        limit=2,
    )
    second_page = _list_messages(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        skip=2,
        limit=2,
    )
    third_page = _list_messages(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        skip=4,
        limit=2,
    )
    beyond_last_page = _list_messages(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        skip=10,
        limit=2,
    )

    assert first_page.status_code == 200
    assert [message["id"] for message in first_page.json()] == [
        messages[0]["id"],
        messages[1]["id"],
    ]
    assert [message["id"] for message in second_page.json()] == [
        messages[2]["id"],
        messages[3]["id"],
    ]
    assert [message["id"] for message in third_page.json()] == [
        messages[4]["id"]
    ]
    assert beyond_last_page.json() == []


@pytest.mark.parametrize(
    "params",
    [
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
        {"skip": "not-a-number"},
    ],
)
def test_message_listing_rejects_invalid_pagination(workspace, params):
    ticket = workspace.create_ticket()

    response = _list_messages(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        **params,
    )

    assert response.status_code == 422, response.text


def test_message_listing_is_empty_for_visible_ticket_without_messages(workspace):
    ticket = workspace.create_ticket()

    response = _list_messages(
        workspace.client, workspace.customer_headers, ticket["id"]
    )

    assert response.status_code == 200, response.text
    assert response.json() == []


def test_ticket_updated_at_is_refreshed_when_message_is_created(workspace):
    ticket = workspace.create_ticket()
    old_updated_at = datetime(2020, 1, 1, 0, 0, 0)
    _set_ticket(
        workspace.session_factory,
        ticket["id"],
        updated_at=old_updated_at,
    )

    response = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "This should refresh the ticket."},
    )

    assert response.status_code == 201, response.text
    stored = _stored_ticket(workspace.session_factory, ticket["id"])
    assert stored.updated_at > old_updated_at


def test_message_responses_do_not_expose_sensitive_author_fields(workspace):
    ticket = workspace.create_ticket()
    created = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "Privacy check"},
    )
    assert created.status_code == 201, created.text

    responses = [
        created,
        _list_messages(
            workspace.client, workspace.customer_headers, ticket["id"]
        ),
    ]

    for response in responses:
        assert response.status_code in (200, 201), response.text
        body = response.json()
        payloads = body if isinstance(body, list) else [body]
        for payload in payloads:
            assert set(payload) == MESSAGE_RESPONSE_FIELDS
            assert set(payload["author"]) == AUTHOR_RESPONSE_FIELDS
            assert "email" not in payload["author"]
            assert "hashed_password" not in payload["author"]
            assert "password" not in payload
            assert "hashed_password" not in payload
