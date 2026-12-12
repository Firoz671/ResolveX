from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.security import create_access_token, hash_password
from app.models import (
    Ticket,
    TicketCategory,
    TicketInternalNote,
    TicketMessage,
    User,
    UserRole,
)
from app.schemas.ticket_internal_note import TicketInternalNoteCreate
from app.services import ticket_internal_note as internal_note_service

PASSWORD = "StrongPass123!"

NOTE_RESPONSE_FIELDS = {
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

MESSAGE_RESPONSE_FIELDS = {
    "id",
    "ticket_id",
    "body",
    "created_at",
    "author",
}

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


def _create_user(
    session_factory,
    role: UserRole,
    email: str,
    full_name: str | None = None,
    is_active: bool = True,
) -> User:
    with session_factory() as db:
        user = User(
            full_name=full_name or f"{role.value.title()} User",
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


def _post_note(client, headers: dict[str, str], ticket_id: int, payload: dict):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        json=payload,
        headers=headers,
    )


def _list_notes(client, headers: dict[str, str], ticket_id: int, **params):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        params=params,
        headers=headers,
    )


def _post_message(client, headers: dict[str, str], ticket_id: int, payload: dict):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json=payload,
        headers=headers,
    )


def _list_messages(client, headers: dict[str, str], ticket_id: int, **params):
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


def _set_note_created_at(
    session_factory, note_id: int, created_at: datetime
) -> None:
    with session_factory() as db:
        note = db.get(TicketInternalNote, note_id)
        note.created_at = created_at
        db.commit()


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def _stored_note(session_factory, note_id: int) -> TicketInternalNote:
    with session_factory() as db:
        return db.get(TicketInternalNote, note_id)


def _note_count(session_factory) -> int:
    with session_factory() as db:
        return db.scalar(select(func.count()).select_from(TicketInternalNote))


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
    technical = _create_category(session_factory)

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


def test_admin_can_create_and_list_internal_notes(workspace):
    ticket = workspace.create_ticket()

    response = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": "  VIP customer; handle with care.  "},
    )

    assert response.status_code == 201, response.text
    data = response.json()
    assert set(data) == NOTE_RESPONSE_FIELDS
    assert data["ticket_id"] == ticket["id"]
    assert data["body"] == "VIP customer; handle with care."
    assert data["created_at"] is not None
    assert set(data["author"]) == AUTHOR_RESPONSE_FIELDS
    assert data["author"] == {
        "id": workspace.admin.id,
        "full_name": "Admin User",
        "role": "admin",
    }
    assert "email" not in data["author"]
    assert "hashed_password" not in data["author"]
    assert "password" not in data

    stored = _stored_note(workspace.session_factory, data["id"])
    assert stored.ticket_id == ticket["id"]
    assert stored.author_id == workspace.admin.id
    assert stored.body == "VIP customer; handle with care."

    listing = _list_notes(
        workspace.client, workspace.admin_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert listing.json() == [data]


def test_assigned_agent_can_create_and_list_internal_notes(workspace):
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

    response = _post_note(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": "I am investigating the account state."},
    )

    assert response.status_code == 201, response.text
    assert response.json()["author"] == {
        "id": workspace.agent.id,
        "full_name": "Agent User",
        "role": "agent",
    }

    listing = _list_notes(
        workspace.client, workspace.agent_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [note["id"] for note in listing.json()] == [response.json()["id"]]


def test_customer_cannot_access_internal_notes(workspace):
    ticket = workspace.create_ticket()

    for headers in (
        workspace.customer_headers,
        workspace.other_customer_headers,
    ):
        post = _post_note(
            workspace.client,
            headers,
            ticket["id"],
            {"body": "Customer must not write notes."},
        )
        listing = _list_notes(workspace.client, headers, ticket["id"])

        assert post.status_code == 403, post.text
        assert listing.status_code == 403, listing.text

    assert _note_count(workspace.session_factory) == 0


def test_agents_cannot_access_unassigned_or_other_agents_tickets(workspace):
    unassigned = workspace.create_ticket(title="Unassigned ticket")

    assert (
        _post_note(
            workspace.client,
            workspace.agent_headers,
            unassigned["id"],
            {"body": "Should not be created."},
        ).status_code
        == 404
    )
    assert (
        _list_notes(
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
        _post_note(
            workspace.client,
            workspace.agent_headers,
            assigned["id"],
            {"body": "Should not be created."},
        ).status_code
        == 404
    )
    assert (
        _list_notes(
            workspace.client, workspace.agent_headers, assigned["id"]
        ).status_code
        == 404
    )
    assert _note_count(workspace.session_factory) == 0


def test_internal_note_endpoints_return_404_for_missing_ticket(workspace):
    post = _post_note(
        workspace.client,
        workspace.admin_headers,
        999_999,
        {"body": "Missing ticket"},
    )
    listing = _list_notes(
        workspace.client, workspace.admin_headers, 999_999
    )

    assert post.status_code == 404, post.text
    assert listing.status_code == 404, listing.text


def test_internal_note_endpoints_require_authentication(workspace):
    ticket = workspace.create_ticket()

    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}/internal-notes"
        ).status_code
        == 401
    )
    assert (
        workspace.client.post(
            f"/api/v1/tickets/{ticket['id']}/internal-notes",
            json={"body": "Unauthenticated note"},
        ).status_code
        == 401
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket['id']}/internal-notes",
            headers={"Authorization": "Bearer not-a-valid-token"},
        ).status_code
        == 401
    )
    assert (
        workspace.client.post(
            f"/api/v1/tickets/{ticket['id']}/internal-notes",
            json={"body": "Unauthenticated note"},
            headers={"Authorization": "Bearer not-a-valid-token"},
        ).status_code
        == 401
    )


def test_inactive_users_receive_401(workspace):
    ticket = workspace.create_ticket()
    inactive_agent = _create_user(
        workspace.session_factory,
        UserRole.AGENT,
        "inactive-agent@example.com",
        is_active=False,
    )
    inactive_headers = {
        "Authorization": f"Bearer {create_access_token(str(inactive_agent.id))}"
    }

    post = _post_note(
        workspace.client,
        inactive_headers,
        ticket["id"],
        {"body": "Inactive user note"},
    )
    listing = _list_notes(
        workspace.client, inactive_headers, ticket["id"]
    )

    assert post.status_code == 401, post.text
    assert listing.status_code == 401, listing.text
    assert _note_count(workspace.session_factory) == 0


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
        {"body": "Valid", "author_id": 999_999},
        {"body": "Valid", "ticket_id": 999_999},
        {"body": "Valid", "created_at": "2020-01-01T00:00:00Z"},
        {"body": "Valid", "id": 999_999},
        {"body": "Valid", "role": "admin"},
    ],
)
def test_internal_note_payload_validation(workspace, payload):
    ticket = workspace.create_ticket()

    response = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        payload,
    )

    assert response.status_code == 422, response.text
    assert _note_count(workspace.session_factory) == 0


def test_internal_note_body_at_maximum_length_is_accepted(workspace):
    ticket = workspace.create_ticket()
    body = "x" * 5000

    response = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": body},
    )

    assert response.status_code == 201, response.text
    assert response.json()["body"] == body


def test_internal_notes_are_chronological_with_stable_id_tiebreaker(workspace):
    ticket = workspace.create_ticket()
    notes = []
    for body in ("First", "Second", "Third"):
        response = _post_note(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            {"body": body},
        )
        assert response.status_code == 201, response.text
        notes.append(response.json())

    same_time = datetime(2026, 5, 1, 12, 0, 0)
    _set_note_created_at(
        workspace.session_factory, notes[0]["id"], same_time
    )
    _set_note_created_at(
        workspace.session_factory, notes[1]["id"], same_time
    )
    _set_note_created_at(
        workspace.session_factory,
        notes[2]["id"],
        datetime(2026, 5, 1, 13, 0, 0),
    )

    listing = _list_notes(
        workspace.client, workspace.admin_headers, ticket["id"]
    )

    assert listing.status_code == 200, listing.text
    assert [note["id"] for note in listing.json()] == [
        notes[0]["id"],
        notes[1]["id"],
        notes[2]["id"],
    ]


def test_internal_note_listing_paginates(workspace):
    ticket = workspace.create_ticket()
    notes = []
    for index in range(1, 6):
        response = _post_note(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            {"body": f"Note {index}"},
        )
        assert response.status_code == 201, response.text
        notes.append(response.json())

    first_page = _list_notes(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        skip=0,
        limit=2,
    )
    second_page = _list_notes(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        skip=2,
        limit=2,
    )
    third_page = _list_notes(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        skip=4,
        limit=2,
    )
    beyond_last_page = _list_notes(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        skip=10,
        limit=2,
    )

    assert first_page.status_code == 200
    assert [note["id"] for note in first_page.json()] == [
        notes[0]["id"],
        notes[1]["id"],
    ]
    assert [note["id"] for note in second_page.json()] == [
        notes[2]["id"],
        notes[3]["id"],
    ]
    assert [note["id"] for note in third_page.json()] == [notes[4]["id"]]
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
def test_internal_note_listing_rejects_invalid_pagination(workspace, params):
    ticket = workspace.create_ticket()

    response = _list_notes(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        **params,
    )

    assert response.status_code == 422, response.text


def test_internal_note_listing_is_empty_for_visible_ticket(workspace):
    ticket = workspace.create_ticket()

    response = _list_notes(
        workspace.client, workspace.admin_headers, ticket["id"]
    )

    assert response.status_code == 200, response.text
    assert response.json() == []


@pytest.mark.parametrize("status", ["resolved", "closed"])
def test_internal_notes_are_allowed_on_resolved_and_closed_tickets(
    workspace, status
):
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
    values = {"status": status}
    if status == "resolved":
        values["resolved_at"] = datetime(2026, 1, 2, 3, 4, 5)
    else:
        values["resolved_at"] = datetime(2026, 1, 2, 3, 4, 5)
        values["closed_at"] = datetime(2026, 2, 3, 4, 5, 6)
    _set_ticket(workspace.session_factory, ticket["id"], **values)

    admin_response = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": f"Admin note on {status} ticket."},
    )
    agent_response = _post_note(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": f"Agent note on {status} ticket."},
    )
    listing = _list_notes(
        workspace.client, workspace.agent_headers, ticket["id"]
    )

    assert admin_response.status_code == 201, admin_response.text
    assert agent_response.status_code == 201, agent_response.text
    assert listing.status_code == 200, listing.text
    assert [note["body"] for note in listing.json()] == [
        f"Admin note on {status} ticket.",
        f"Agent note on {status} ticket.",
    ]
    stored = _stored_ticket(workspace.session_factory, ticket["id"])
    assert stored.status == status


def test_internal_note_does_not_update_ticket_updated_at(workspace):
    ticket = workspace.create_ticket()
    old_updated_at = datetime(2020, 1, 1, 0, 0, 0)
    _set_ticket(
        workspace.session_factory,
        ticket["id"],
        updated_at=old_updated_at,
    )

    response = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": "This must not refresh the ticket."},
    )
    listing = _list_notes(
        workspace.client, workspace.admin_headers, ticket["id"]
    )

    assert response.status_code == 201, response.text
    assert listing.status_code == 200, listing.text
    stored = _stored_ticket(workspace.session_factory, ticket["id"])
    assert stored.updated_at == old_updated_at


def test_reassignment_changes_internal_note_access(workspace):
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
    first_note = _post_note(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": "Note from the first agent."},
    )
    assert first_note.status_code == 201, first_note.text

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
        _list_notes(
            workspace.client, workspace.agent_headers, ticket["id"]
        ).status_code
        == 404
    )
    assert (
        _post_note(
            workspace.client,
            workspace.agent_headers,
            ticket["id"],
            {"body": "Old agent follow-up"},
        ).status_code
        == 404
    )

    listing = _list_notes(
        workspace.client, workspace.other_agent_headers, ticket["id"]
    )
    assert listing.status_code == 200, listing.text
    assert [note["id"] for note in listing.json()] == [
        first_note.json()["id"]
    ]

    second_note = _post_note(
        workspace.client,
        workspace.other_agent_headers,
        ticket["id"],
        {"body": "Note from the new agent."},
    )
    assert second_note.status_code == 201, second_note.text

    assert (
        _assign(
            workspace.client,
            workspace.admin_headers,
            ticket["id"],
            None,
        ).status_code
        == 200
    )
    assert (
        _list_notes(
            workspace.client, workspace.other_agent_headers, ticket["id"]
        ).status_code
        == 404
    )


def test_internal_notes_are_isolated_from_public_messages(workspace):
    ticket = workspace.create_ticket()

    public_message = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "Customer-visible message."},
    )
    internal_note = _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": "Staff-only internal note."},
    )
    assert public_message.status_code == 201, public_message.text
    assert internal_note.status_code == 201, internal_note.text

    customer_messages = _list_messages(
        workspace.client, workspace.customer_headers, ticket["id"]
    )
    admin_messages = _list_messages(
        workspace.client, workspace.admin_headers, ticket["id"]
    )
    admin_notes = _list_notes(
        workspace.client, workspace.admin_headers, ticket["id"]
    )
    ticket_response = workspace.client.get(
        f"/api/v1/tickets/{ticket['id']}",
        headers=workspace.customer_headers,
    )
    ticket_list_response = workspace.client.get(
        "/api/v1/tickets",
        headers=workspace.customer_headers,
    )

    assert customer_messages.status_code == 200
    assert [message["id"] for message in customer_messages.json()] == [
        public_message.json()["id"]
    ]
    assert admin_messages.status_code == 200
    assert [message["id"] for message in admin_messages.json()] == [
        public_message.json()["id"]
    ]
    assert admin_notes.status_code == 200
    assert [note["id"] for note in admin_notes.json()] == [
        internal_note.json()["id"]
    ]
    assert "Staff-only internal note." not in customer_messages.text
    assert "Staff-only internal note." not in admin_messages.text
    assert "Customer-visible message." not in admin_notes.text

    assert ticket_response.status_code == 200
    ticket_data = ticket_response.json()
    assert set(ticket_data) == TICKET_RESPONSE_FIELDS
    assert "internal_notes" not in ticket_data
    assert "internal_note_count" not in ticket_data
    assert "note_count" not in ticket_data
    assert "Staff-only internal note." not in ticket_response.text

    assert ticket_list_response.status_code == 200, ticket_list_response.text
    ticket_list = ticket_list_response.json()
    assert [item["id"] for item in ticket_list] == [ticket["id"]]
    for item in ticket_list:
        assert set(item) == TICKET_RESPONSE_FIELDS
        assert "internal_notes" not in item
        assert "internal_note_count" not in item
        assert "note_count" not in item
    assert "Staff-only internal note." not in ticket_list_response.text

    customer_notes = _list_notes(
        workspace.client, workspace.customer_headers, ticket["id"]
    )
    assert customer_notes.status_code == 403

    assert _message_count(workspace.session_factory) == 1
    assert _note_count(workspace.session_factory) == 1


def test_internal_note_responses_only_expose_minimal_author_data(workspace):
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

    created = _post_note(
        workspace.client,
        workspace.agent_headers,
        ticket["id"],
        {"body": "Privacy check"},
    )
    assert created.status_code == 201, created.text

    responses = [
        created,
        _list_notes(
            workspace.client, workspace.agent_headers, ticket["id"]
        ),
    ]

    for response in responses:
        assert response.status_code in (200, 201), response.text
        body = response.json()
        payloads = body if isinstance(body, list) else [body]
        for payload in payloads:
            assert set(payload) == NOTE_RESPONSE_FIELDS
            assert set(payload["author"]) == AUTHOR_RESPONSE_FIELDS
            assert "email" not in payload["author"]
            assert "hashed_password" not in payload["author"]
            assert "is_active" not in payload["author"]
            assert "password" not in payload
            assert "hashed_password" not in payload
            assert "author_id" not in payload


def test_message_response_fields_are_unchanged_by_internal_notes(workspace):
    ticket = workspace.create_ticket()
    _post_note(
        workspace.client,
        workspace.admin_headers,
        ticket["id"],
        {"body": "Internal note"},
    )
    message = _post_message(
        workspace.client,
        workspace.customer_headers,
        ticket["id"],
        {"body": "Public message"},
    )

    assert message.status_code == 201, message.text
    assert set(message.json()) == MESSAGE_RESPONSE_FIELDS
    assert set(message.json()["author"]) == AUTHOR_RESPONSE_FIELDS


def test_service_layer_enforces_staff_authorization(workspace):
    ticket = workspace.create_ticket()
    payload = TicketInternalNoteCreate(body="Service-layer note")

    with workspace.session_factory() as db:
        customer = db.get(User, workspace.customer.id)
        agent = db.get(User, workspace.agent.id)
        admin = db.get(User, workspace.admin.id)

        with pytest.raises(
            internal_note_service.TicketInternalNoteStaffRequiredError
        ):
            internal_note_service.create_internal_note(
                db, ticket["id"], payload, customer
            )
        with pytest.raises(
            internal_note_service.TicketInternalNoteStaffRequiredError
        ):
            internal_note_service.list_internal_notes(
                db, ticket["id"], customer
            )

        with pytest.raises(
            internal_note_service.TicketInternalNoteTicketNotFoundError
        ):
            internal_note_service.create_internal_note(
                db, ticket["id"], payload, agent
            )
        with pytest.raises(
            internal_note_service.TicketInternalNoteTicketNotFoundError
        ):
            internal_note_service.list_internal_notes(db, ticket["id"], agent)

        note = internal_note_service.create_internal_note(
            db, ticket["id"], payload, admin
        )
        assert note.author_id == admin.id
        assert internal_note_service.list_internal_notes(
            db, ticket["id"], admin
        ) == [note]

        ticket_record = db.get(Ticket, ticket["id"])
        ticket_record.assigned_agent_id = agent.id
        db.commit()
        notes = internal_note_service.list_internal_notes(
            db, ticket["id"], agent
        )
        assert [item.id for item in notes] == [note.id]

    assert _note_count(workspace.session_factory) == 1


def test_service_layer_rejects_inactive_users(workspace):
    ticket = workspace.create_ticket()
    inactive_admin = _create_user(
        workspace.session_factory,
        UserRole.ADMIN,
        "inactive-admin@example.com",
        is_active=False,
    )
    payload = TicketInternalNoteCreate(body="Inactive note")

    with workspace.session_factory() as db:
        user = db.get(User, inactive_admin.id)
        with pytest.raises(
            internal_note_service.TicketInternalNoteInactiveUserError
        ):
            internal_note_service.create_internal_note(
                db, ticket["id"], payload, user
            )
        with pytest.raises(
            internal_note_service.TicketInternalNoteInactiveUserError
        ):
            internal_note_service.list_internal_notes(db, ticket["id"], user)

    assert _note_count(workspace.session_factory) == 0
