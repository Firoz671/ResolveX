from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.core.security import hash_password
from app.models import (
    Ticket,
    TicketActivity,
    TicketActivityEventType,
    TicketActivityVisibility,
    TicketAttachment,
    TicketCategory,
    TicketInternalNote,
    TicketInternalNoteAttachment,
    TicketMessage,
    TicketStatus,
    User,
    UserRole,
)
from app.services import ticket as ticket_service
from app.services import ticket_activity as ticket_activity_service
from app.services.ticket_activity import (
    EVENT_DETAIL_KEYS,
    EVENT_VISIBILITY,
    TicketActivityDetailsError,
    TicketActivityError,
    record_activity,
    validate_activity_details,
)

PASSWORD = "StrongPass123!"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
INTERNAL_PDF_BYTES = b"%PDF-1.4\ninternal\n%%EOF\n"

ACTIVITY_RESPONSE_FIELDS = {
    "id",
    "ticket_id",
    "event_type",
    "visibility",
    "actor",
    "details",
    "is_backfilled",
    "created_at",
}
ACTOR_RESPONSE_FIELDS = {"id", "full_name", "role"}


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


def _create_category(session_factory, name: str = "Technical Support") -> TicketCategory:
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


def _list_activity(
    client,
    headers: dict[str, str],
    ticket_id: int,
    skip: int = 0,
    limit: int = 20,
):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/activity",
        params={"skip": skip, "limit": limit},
        headers=headers,
    )


def _post_message(client, headers, ticket_id: int, body: str):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json={"body": body},
        headers=headers,
    )


def _post_note(client, headers, ticket_id: int, body: str):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        json={"body": body},
        headers=headers,
    )


def _upload_public(
    client,
    headers,
    ticket_id: int,
    *,
    filename: str = "public.pdf",
    content: bytes = PDF_BYTES,
    message_id: int | None = None,
):
    data = {} if message_id is None else {"message_id": str(message_id)}
    return client.post(
        f"/api/v1/tickets/{ticket_id}/attachments",
        files={"file": (filename, content, "application/pdf")},
        data=data,
        headers=headers,
    )


def _upload_internal(
    client,
    headers,
    ticket_id: int,
    note_id: int,
    *,
    filename: str = "internal.pdf",
    content: bytes = INTERNAL_PDF_BYTES,
):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments",
        files={"file": (filename, content, "application/pdf")},
        headers=headers,
    )


def _event_dicts(session_factory, ticket_id: int) -> list[dict]:
    with session_factory() as db:
        rows = db.scalars(
            select(TicketActivity)
            .where(TicketActivity.ticket_id == ticket_id)
            .order_by(TicketActivity.created_at.asc(), TicketActivity.id.asc())
        ).all()
        return [
            {
                "id": row.id,
                "ticket_id": row.ticket_id,
                "actor_id": row.actor_id,
                "event_type": row.event_type,
                "visibility": row.visibility,
                "details": row.details,
                "is_backfilled": row.is_backfilled,
                "created_at": row.created_at,
            }
            for row in rows
        ]


def _event_count(session_factory, ticket_id: int) -> int:
    with session_factory() as db:
        return db.scalar(
            select(func.count())
            .select_from(TicketActivity)
            .where(TicketActivity.ticket_id == ticket_id)
        )


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def _stored_files(storage) -> list:
    return sorted(
        path for path in storage.root.rglob("*") if path.is_file()
    )


def _set_ticket_state(session_factory, ticket_id: int, **values) -> None:
    with session_factory() as db:
        ticket = db.get(Ticket, ticket_id)
        for field, value in values.items():
            setattr(ticket, field, value)
        db.commit()


def _set_activity_created_at(
    session_factory, activity_id: int, created_at: datetime
) -> None:
    with session_factory() as db:
        activity = db.get(TicketActivity, activity_id)
        activity.created_at = created_at
        db.commit()


@pytest.fixture()
def workspace(client, session_factory, attachment_storage):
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
    category = _create_category(session_factory)

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)
    other_customer_headers = _login(client, other_customer.email)

    def create_ticket(
        *, owner_headers: dict[str, str] | None = None, title: str = "Unable to log in"
    ) -> dict:
        return _create_ticket(
            client,
            owner_headers or customer_headers,
            category.id,
            title=title,
        )

    def assign(ticket_id: int, agent_id: int | None):
        return client.patch(
            f"/api/v1/tickets/{ticket_id}/assign",
            json={"assigned_agent_id": agent_id},
            headers=admin_headers,
        )

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        storage=attachment_storage,
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        other_customer=other_customer,
        category=category,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        other_customer_headers=other_customer_headers,
        create_ticket=create_ticket,
        assign=assign,
        list_activity=lambda ticket_id, headers, **kwargs: _list_activity(
            client, headers, ticket_id, **kwargs
        ),
        post_message=lambda ticket_id, headers, body: _post_message(
            client, headers, ticket_id, body
        ),
        post_note=lambda ticket_id, headers, body: _post_note(
            client, headers, ticket_id, body
        ),
        upload_public=lambda ticket_id, headers, **kwargs: _upload_public(
            client, headers, ticket_id, **kwargs
        ),
        upload_internal=lambda ticket_id, headers, note_id, **kwargs: _upload_internal(
            client, headers, ticket_id, note_id, **kwargs
        ),
    )


def test_ticket_creation_records_public_activity(workspace):
    ticket = workspace.create_ticket()

    response = workspace.list_activity(ticket["id"], workspace.customer_headers)

    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data) == 1
    event = data[0]
    assert set(event) == ACTIVITY_RESPONSE_FIELDS
    assert set(event["actor"]) == ACTOR_RESPONSE_FIELDS
    assert event["ticket_id"] == ticket["id"]
    assert event["event_type"] == "ticket_created"
    assert event["visibility"] == "public"
    assert event["actor"] == {
        "id": workspace.customer.id,
        "full_name": "Customer User",
        "role": "customer",
    }
    assert event["details"] == {"category_id": workspace.category.id}
    assert event["is_backfilled"] is False
    assert event["created_at"]

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    assert len(stored) == 1
    assert stored[0]["actor_id"] == workspace.customer.id
    assert stored[0]["visibility"] == "public"


def test_customer_sees_masked_staff_actors(workspace):
    ticket = workspace.create_ticket()
    status = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.admin_headers,
    )
    assert status.status_code == 200, status.text
    message = workspace.post_message(
        ticket["id"], workspace.admin_headers, "We are looking into this."
    )
    assert message.status_code == 201, message.text

    response = workspace.list_activity(ticket["id"], workspace.customer_headers)

    assert response.status_code == 200, response.text
    staff_events = [
        event
        for event in response.json()
        if event["event_type"] in {"status_changed", "public_message_created"}
    ]
    assert len(staff_events) == 2
    for event in staff_events:
        assert event["actor"] == {
            "id": None,
            "full_name": "Support team",
            "role": "admin",
        }
    assert "Admin User" not in response.text
    assert "admin@example.com" not in response.text

    admin_response = workspace.list_activity(ticket["id"], workspace.admin_headers)
    assert admin_response.status_code == 200
    admin_events = [
        event
        for event in admin_response.json()
        if event["event_type"] in {"status_changed", "public_message_created"}
    ]
    assert all(event["actor"]["full_name"] == "Admin User" for event in admin_events)
    assert all(event["actor"]["id"] == workspace.admin.id for event in admin_events)


def test_agent_and_admin_see_assignment_history_and_real_actors(workspace):
    ticket = workspace.create_ticket()
    assigned = workspace.assign(ticket["id"], workspace.agent.id)
    assert assigned.status_code == 200, assigned.text

    agent_response = workspace.list_activity(ticket["id"], workspace.agent_headers)
    assert agent_response.status_code == 200, agent_response.text
    assignment = [
        event
        for event in agent_response.json()
        if event["event_type"] == "assignment_changed"
    ]
    assert len(assignment) == 1
    assert assignment[0]["visibility"] == "internal"
    assert assignment[0]["details"] == {
        "from_agent_id": None,
        "to_agent_id": workspace.agent.id,
    }
    assert assignment[0]["actor"] == {
        "id": workspace.admin.id,
        "full_name": "Admin User",
        "role": "admin",
    }

    customer_response = workspace.list_activity(
        ticket["id"], workspace.customer_headers
    )
    assert customer_response.status_code == 200
    assert all(
        event["event_type"] != "assignment_changed"
        for event in customer_response.json()
    )

    admin_response = workspace.list_activity(ticket["id"], workspace.admin_headers)
    assert admin_response.status_code == 200
    assert any(
        event["event_type"] == "assignment_changed"
        for event in admin_response.json()
    )


def test_internal_events_are_hidden_from_customers(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    note_response = workspace.post_note(
        ticket["id"], workspace.agent_headers, "Secret internal context"
    )
    assert note_response.status_code == 201, note_response.text
    note_id = note_response.json()["id"]

    internal_upload = workspace.upload_internal(
        ticket["id"], workspace.agent_headers, note_id
    )
    assert internal_upload.status_code == 201, internal_upload.text
    internal_attachment_id = internal_upload.json()["id"]

    message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "Any update?"
    )
    assert message.status_code == 201, message.text
    public_upload = workspace.upload_public(
        ticket["id"], workspace.customer_headers
    )
    assert public_upload.status_code == 201, public_upload.text
    public_attachment_id = public_upload.json()["id"]

    customer_response = workspace.list_activity(
        ticket["id"], workspace.customer_headers
    )
    assert customer_response.status_code == 200, customer_response.text
    customer_events = customer_response.json()
    customer_types = {event["event_type"] for event in customer_events}
    assert "internal_note_created" not in customer_types
    assert "internal_attachment_uploaded" not in customer_types
    assert "assignment_changed" not in customer_types
    assert "public_message_created" in customer_types
    assert "public_attachment_uploaded" in customer_types
    assert "Secret internal context" not in customer_response.text
    assert "internal.pdf" not in customer_response.text
    assert "storage" not in customer_response.text.lower()

    agent_response = workspace.list_activity(ticket["id"], workspace.agent_headers)
    assert agent_response.status_code == 200
    agent_types = {event["event_type"] for event in agent_response.json()}
    assert "internal_note_created" in agent_types
    assert "internal_attachment_uploaded" in agent_types
    assert "assignment_changed" in agent_types

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    internal_note_event = next(
        event for event in stored if event["event_type"] == "internal_note_created"
    )
    internal_attachment_event = next(
        event
        for event in stored
        if event["event_type"] == "internal_attachment_uploaded"
    )
    assert internal_note_event["details"] == {"internal_note_id": note_id}
    assert internal_attachment_event["details"] == {
        "attachment_id": internal_attachment_id,
        "internal_note_id": note_id,
    }
    assert "Secret internal context" not in str(internal_note_event["details"])
    assert "internal.pdf" not in str(internal_attachment_event["details"])
    assert "storage_key" not in str(internal_attachment_event["details"])


def test_public_event_metadata_is_minimal_and_allowlisted(workspace):
    ticket = workspace.create_ticket()
    status = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.admin_headers,
    )
    assert status.status_code == 200, status.text
    priority = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json={"priority": "high"},
        headers=workspace.admin_headers,
    )
    assert priority.status_code == 200, priority.text
    message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "Please help"
    )
    assert message.status_code == 201, message.text
    upload = workspace.upload_public(
        ticket["id"],
        workspace.customer_headers,
        message_id=message.json()["id"],
        filename="private-name.pdf",
    )
    assert upload.status_code == 201, upload.text
    attachment_id = upload.json()["id"]
    delete = workspace.client.delete(
        f"/api/v1/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=workspace.customer_headers,
    )
    assert delete.status_code == 204, delete.text

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    by_type = {event["event_type"]: event for event in stored}
    assert set(by_type) == {
        "ticket_created",
        "status_changed",
        "priority_changed",
        "public_message_created",
        "public_attachment_uploaded",
        "public_attachment_deleted",
    }
    assert by_type["status_changed"]["details"] == {
        "from_status": "open",
        "to_status": "in_progress",
    }
    assert by_type["priority_changed"]["details"] == {
        "from_priority": "medium",
        "to_priority": "high",
    }
    assert by_type["public_message_created"]["details"] == {
        "message_id": message.json()["id"]
    }
    assert by_type["public_attachment_uploaded"]["details"] == {
        "attachment_id": attachment_id,
        "message_id": message.json()["id"],
    }
    assert by_type["public_attachment_deleted"]["details"] == {
        "attachment_id": attachment_id,
        "message_id": message.json()["id"],
    }
    for event in stored:
        assert set(event["details"]) == EVENT_DETAIL_KEYS[
            TicketActivityEventType(event["event_type"])
        ]
        assert "private-name.pdf" not in str(event["details"])
        assert "Please help" not in str(event["details"])
        assert "storage" not in str(event["details"]).lower()
        assert event["visibility"] in {"public", "internal"}


def test_event_visibility_mapping_is_exact():
    expected = {
        TicketActivityEventType.TICKET_CREATED: "public",
        TicketActivityEventType.STATUS_CHANGED: "public",
        TicketActivityEventType.PRIORITY_CHANGED: "public",
        TicketActivityEventType.ASSIGNMENT_CHANGED: "internal",
        TicketActivityEventType.PUBLIC_MESSAGE_CREATED: "public",
        TicketActivityEventType.INTERNAL_NOTE_CREATED: "internal",
        TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED: "public",
        TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED: "public",
        TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED: "internal",
        TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED: "internal",
    }

    assert {
        event_type: visibility.value
        for event_type, visibility in EVENT_VISIBILITY.items()
    } == expected


@pytest.mark.parametrize(
    ("event_type", "details"),
    [
        (TicketActivityEventType.TICKET_CREATED, {"category_id": 1}),
        (
            TicketActivityEventType.STATUS_CHANGED,
            {"from_status": "open", "to_status": "in_progress"},
        ),
        (
            TicketActivityEventType.PRIORITY_CHANGED,
            {"from_priority": "low", "to_priority": "urgent"},
        ),
        (
            TicketActivityEventType.ASSIGNMENT_CHANGED,
            {"from_agent_id": None, "to_agent_id": 2},
        ),
        (TicketActivityEventType.PUBLIC_MESSAGE_CREATED, {"message_id": 3}),
        (
            TicketActivityEventType.INTERNAL_NOTE_CREATED,
            {"internal_note_id": 4},
        ),
        (
            TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED,
            {"attachment_id": 5, "message_id": None},
        ),
        (
            TicketActivityEventType.PUBLIC_ATTACHMENT_DELETED,
            {"attachment_id": 6, "message_id": 7},
        ),
        (
            TicketActivityEventType.INTERNAL_ATTACHMENT_UPLOADED,
            {"attachment_id": 8, "internal_note_id": 9},
        ),
        (
            TicketActivityEventType.INTERNAL_ATTACHMENT_DELETED,
            {"attachment_id": 10, "internal_note_id": 11},
        ),
    ],
)
def test_all_event_details_are_validated(event_type, details):
    assert set(details) == EVENT_DETAIL_KEYS[event_type]
    assert validate_activity_details(event_type, details) == details


def test_unknown_events_and_invalid_details_fail_closed(db_session):
    customer = User(
        full_name="Customer",
        email="activity-customer@example.com",
        hashed_password=hash_password(PASSWORD),
        role=UserRole.CUSTOMER.value,
    )
    category = TicketCategory(name="Activity category")
    db_session.add_all([customer, category])
    db_session.commit()
    ticket = Ticket(
        title="Activity ticket",
        description="Activity description",
        customer_id=customer.id,
        category_id=category.id,
    )
    db_session.add(ticket)
    db_session.commit()

    with pytest.raises(TicketActivityError):
        record_activity(
            db_session,
            ticket_id=ticket.id,
            actor=customer,
            event_type="not_a_real_event",
            details={"message_id": 1},
        )

    invalid_cases = [
        (
            TicketActivityEventType.PUBLIC_MESSAGE_CREATED,
            {"message_id": 1, "body": "must not be stored"},
        ),
        (
            TicketActivityEventType.STATUS_CHANGED,
            {"from_status": "open", "to_status": "not_a_status"},
        ),
        (
            TicketActivityEventType.PRIORITY_CHANGED,
            {"from_priority": "high", "to_priority": "high"},
        ),
        (
            TicketActivityEventType.ASSIGNMENT_CHANGED,
            {"from_agent_id": None, "to_agent_id": None},
        ),
        (
            TicketActivityEventType.PUBLIC_ATTACHMENT_UPLOADED,
            {"attachment_id": 0, "message_id": None},
        ),
    ]
    for event_type, details in invalid_cases:
        with pytest.raises(TicketActivityDetailsError):
            record_activity(
                db_session,
                ticket_id=ticket.id,
                actor=customer,
                event_type=event_type,
                details=details,
            )

    db_session.rollback()
    assert (
        db_session.scalar(
            select(func.count()).select_from(TicketActivity)
        )
        == 0
    )


def test_activity_access_matrix(workspace):
    ticket = workspace.create_ticket()

    own = workspace.list_activity(ticket["id"], workspace.customer_headers)
    assert own.status_code == 200

    other_customer = workspace.list_activity(
        ticket["id"], workspace.other_customer_headers
    )
    assert other_customer.status_code == 404

    unassigned_agent = workspace.list_activity(
        ticket["id"], workspace.agent_headers
    )
    assert unassigned_agent.status_code == 404

    assert workspace.assign(ticket["id"], workspace.other_agent.id).status_code == 200
    other_agents = workspace.list_activity(
        ticket["id"], workspace.agent_headers
    )
    assert other_agents.status_code == 404

    assigned = workspace.list_activity(
        ticket["id"], workspace.other_agent_headers
    )
    assert assigned.status_code == 200

    admin = workspace.list_activity(ticket["id"], workspace.admin_headers)
    assert admin.status_code == 200

    unauthenticated = workspace.client.get(
        f"/api/v1/tickets/{ticket['id']}/activity"
    )
    assert unauthenticated.status_code == 401


def test_activity_is_oldest_first_with_stable_id_tiebreaker(workspace):
    ticket = workspace.create_ticket()
    messages = []
    for body in ("First", "Second", "Third"):
        response = workspace.post_message(ticket["id"], workspace.customer_headers, body)
        assert response.status_code == 201, response.text
        messages.append(response.json())

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    assert len(stored) == 4
    same_time = datetime(2026, 5, 1, 12, 0, 0)
    for event in stored[:2]:
        _set_activity_created_at(
            workspace.session_factory, event["id"], same_time
        )
    _set_activity_created_at(
        workspace.session_factory, stored[2]["id"], datetime(2026, 5, 1, 13, 0, 0)
    )
    _set_activity_created_at(
        workspace.session_factory, stored[3]["id"], datetime(2026, 5, 1, 14, 0, 0)
    )

    response = workspace.list_activity(ticket["id"], workspace.customer_headers)
    assert response.status_code == 200, response.text
    assert [event["id"] for event in response.json()] == [
        event["id"] for event in stored
    ]


def test_customer_pagination_filters_internal_events_first(workspace):
    ticket = workspace.create_ticket()
    first_message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "First public"
    )
    assert first_message.status_code == 201
    note = workspace.post_note(
        ticket["id"], workspace.admin_headers, "Hidden middle"
    )
    assert note.status_code == 201
    second_message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "Second public"
    )
    assert second_message.status_code == 201

    first_page = workspace.list_activity(
        ticket["id"], workspace.customer_headers, skip=0, limit=1
    )
    second_page = workspace.list_activity(
        ticket["id"], workspace.customer_headers, skip=1, limit=1
    )
    third_page = workspace.list_activity(
        ticket["id"], workspace.customer_headers, skip=2, limit=1
    )
    beyond = workspace.list_activity(
        ticket["id"], workspace.customer_headers, skip=3, limit=1
    )

    assert first_page.status_code == 200
    assert [event["event_type"] for event in first_page.json()] == [
        "ticket_created"
    ]
    assert [event["details"] for event in second_page.json()] == [
        {"message_id": first_message.json()["id"]}
    ]
    assert [event["details"] for event in third_page.json()] == [
        {"message_id": second_message.json()["id"]}
    ]
    assert beyond.json() == []

    agent_response = workspace.list_activity(
        ticket["id"], workspace.admin_headers, skip=0, limit=100
    )
    assert agent_response.status_code == 200
    assert any(
        event["event_type"] == "internal_note_created"
        for event in agent_response.json()
    )


@pytest.mark.parametrize(
    "params",
    [
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
        {"skip": "not-a-number"},
    ],
)
def test_activity_rejects_invalid_pagination(workspace, params):
    ticket = workspace.create_ticket()

    response = workspace.client.get(
        f"/api/v1/tickets/{ticket['id']}/activity",
        params=params,
        headers=workspace.customer_headers,
    )

    assert response.status_code == 422, response.text
    assert _event_count(workspace.session_factory, ticket["id"]) == 1


def test_missing_ticket_and_invalid_ticket_id_return_404_or_422(workspace):
    missing = workspace.list_activity(999999, workspace.customer_headers)
    assert missing.status_code == 404

    malformed = workspace.client.get(
        "/api/v1/tickets/not-an-int/activity",
        headers=workspace.customer_headers,
    )
    assert malformed.status_code == 422


def test_invalid_operations_create_no_activity(workspace):
    ticket = workspace.create_ticket()
    baseline = _event_count(workspace.session_factory, ticket["id"])

    invalid_transition = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "closed"},
        headers=workspace.admin_headers,
    )
    assert invalid_transition.status_code == 409

    invalid_assignment = workspace.assign(ticket["id"], 999999)
    assert invalid_assignment.status_code == 404

    non_agent_assignment = workspace.assign(ticket["id"], workspace.customer.id)
    assert non_agent_assignment.status_code == 422

    customer_status = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.customer_headers,
    )
    assert customer_status.status_code == 403

    invalid_payload = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json={"priority": "critical"},
        headers=workspace.admin_headers,
    )
    assert invalid_payload.status_code == 422

    _set_ticket_state(workspace.session_factory, ticket["id"], status="closed")
    closed_message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "Too late"
    )
    assert closed_message.status_code == 409

    assert _event_count(workspace.session_factory, ticket["id"]) == baseline


def test_noop_assignment_and_priority_create_no_activity(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    count_after_assignment = _event_count(
        workspace.session_factory, ticket["id"]
    )

    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    assert _event_count(workspace.session_factory, ticket["id"]) == count_after_assignment

    same_priority = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json={"priority": "medium"},
        headers=workspace.agent_headers,
    )
    assert same_priority.status_code == 200
    assert _event_count(workspace.session_factory, ticket["id"]) == count_after_assignment

    unassigned_ticket = workspace.create_ticket(title="Already unassigned")
    unassign = workspace.assign(unassigned_ticket["id"], None)
    assert unassign.status_code == 200
    assert _event_count(
        workspace.session_factory, unassigned_ticket["id"]
    ) == 1


def test_activity_insertion_failure_rolls_back_ticket_operation(workspace, monkeypatch):
    ticket = workspace.create_ticket()

    def fail_record(*args, **kwargs):
        raise RuntimeError("activity insertion failed")

    monkeypatch.setattr(ticket_activity_service, "record_activity", fail_record)

    with workspace.session_factory() as db:
        admin = db.get(User, workspace.admin.id)
        stored_ticket = db.get(Ticket, ticket["id"])
        with pytest.raises(RuntimeError):
            ticket_service.update_ticket_status(
                db, stored_ticket.id, TicketStatus.IN_PROGRESS, admin
            )
        db.rollback()

    assert _stored_ticket(workspace.session_factory, ticket["id"]).status == "open"
    assert _event_count(workspace.session_factory, ticket["id"]) == 1


def test_commit_failure_rolls_back_ticket_and_activity(workspace, monkeypatch):
    ticket = workspace.create_ticket()

    with workspace.session_factory() as db:
        admin = db.get(User, workspace.admin.id)
        stored_ticket = db.get(Ticket, ticket["id"])

        def fail_commit():
            raise RuntimeError("commit failed")

        monkeypatch.setattr(db, "commit", fail_commit)
        with pytest.raises(RuntimeError):
            ticket_service.update_ticket_status(
                db, stored_ticket.id, TicketStatus.IN_PROGRESS, admin
            )
        db.rollback()

    assert _stored_ticket(workspace.session_factory, ticket["id"]).status == "open"
    assert _event_count(workspace.session_factory, ticket["id"]) == 1


def test_public_attachment_upload_and_delete_consistency(workspace):
    ticket = workspace.create_ticket()
    ticket_before = _stored_ticket(workspace.session_factory, ticket["id"])

    upload = workspace.upload_public(
        ticket["id"], workspace.customer_headers, filename="customer-file.pdf"
    )
    assert upload.status_code == 201, upload.text
    attachment_id = upload.json()["id"]
    assert len(_stored_files(workspace.storage)) == 1
    ticket_after_upload = _stored_ticket(workspace.session_factory, ticket["id"])
    assert ticket_after_upload.updated_at > ticket_before.updated_at

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    upload_event = next(
        event
        for event in stored
        if event["event_type"] == "public_attachment_uploaded"
    )
    assert upload_event["visibility"] == "public"
    assert upload_event["details"] == {
        "attachment_id": attachment_id,
        "message_id": None,
    }
    assert "customer-file.pdf" not in str(upload_event["details"])
    assert "storage" not in str(upload_event["details"]).lower()

    delete = workspace.client.delete(
        f"/api/v1/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=workspace.customer_headers,
    )
    assert delete.status_code == 204, delete.text
    assert _stored_files(workspace.storage) == []
    with workspace.session_factory() as db:
        assert db.get(TicketAttachment, attachment_id) is None

    stored = _event_dicts(workspace.session_factory, ticket["id"])
    delete_event = next(
        event
        for event in stored
        if event["event_type"] == "public_attachment_deleted"
    )
    assert delete_event["details"] == {
        "attachment_id": attachment_id,
        "message_id": None,
    }
    assert "customer-file.pdf" not in str(delete_event["details"])


def test_activity_insertion_failure_cleans_up_uploaded_file(
    workspace, monkeypatch
):
    ticket = workspace.create_ticket()
    baseline = _event_count(workspace.session_factory, ticket["id"])

    def fail_record(*args, **kwargs):
        raise RuntimeError("activity insertion failed")

    monkeypatch.setattr(ticket_activity_service, "record_activity", fail_record)

    with pytest.raises(RuntimeError):
        workspace.upload_public(ticket["id"], workspace.customer_headers)

    with workspace.session_factory() as db:
        assert (
            db.scalar(select(func.count()).select_from(TicketAttachment))
            == 0
        )
    assert _stored_files(workspace.storage) == []
    assert _event_count(workspace.session_factory, ticket["id"]) == baseline


def test_internal_note_and_attachment_activity_preserves_ticket_updated_at(
    workspace,
):
    ticket = workspace.create_ticket()
    before = _stored_ticket(workspace.session_factory, ticket["id"]).updated_at

    note = workspace.post_note(
        ticket["id"], workspace.admin_headers, "Internal follow-up"
    )
    assert note.status_code == 201, note.text
    after_note = _stored_ticket(workspace.session_factory, ticket["id"]).updated_at
    assert after_note == before

    upload = workspace.upload_internal(
        ticket["id"], workspace.admin_headers, note.json()["id"]
    )
    assert upload.status_code == 201, upload.text
    after_upload = _stored_ticket(workspace.session_factory, ticket["id"]).updated_at
    assert after_upload == before

    listing = workspace.list_activity(ticket["id"], workspace.admin_headers)
    assert listing.status_code == 200
    after_listing = _stored_ticket(workspace.session_factory, ticket["id"]).updated_at
    assert after_listing == before

    message = workspace.post_message(
        ticket["id"], workspace.customer_headers, "Public follow-up"
    )
    assert message.status_code == 201
    after_message = _stored_ticket(workspace.session_factory, ticket["id"]).updated_at
    assert after_message > before


def test_actor_and_event_relationships_are_loaded(workspace):
    ticket = workspace.create_ticket()
    with workspace.session_factory() as db:
        activity = db.scalar(
            select(TicketActivity)
            .where(TicketActivity.ticket_id == ticket["id"])
            .options(selectinload(TicketActivity.actor))
        )
        assert activity is not None
        assert activity.ticket.id == ticket["id"]
        assert activity.actor.id == workspace.customer.id


def test_model_defaults_json_and_relationships(db_session):
    customer = User(
        full_name="Model Customer",
        email="model-customer@example.com",
        hashed_password=hash_password(PASSWORD),
        role=UserRole.CUSTOMER.value,
    )
    category = TicketCategory(name="Model Category")
    db_session.add_all([customer, category])
    db_session.commit()
    ticket = Ticket(
        title="Model ticket",
        description="Model description",
        customer_id=customer.id,
        category_id=category.id,
    )
    db_session.add(ticket)
    db_session.commit()

    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type=TicketActivityEventType.PUBLIC_MESSAGE_CREATED.value,
        visibility=TicketActivityVisibility.PUBLIC.value,
        details={"message_id": 123},
    )
    db_session.add(activity)
    db_session.commit()
    db_session.refresh(activity)

    assert activity.is_backfilled is False
    assert activity.details == {"message_id": 123}
    assert activity.ticket.id == ticket.id
    assert activity.actor.id == customer.id
    assert activity.created_at is not None
    assert ticket.activities == [activity]
    assert customer.authored_activities == [activity]


@pytest.mark.parametrize(
    ("event_type", "visibility"),
    [
        ("not_a_real_event", "public"),
        ("ticket_created", "not_a_visibility"),
    ],
)
def test_model_rejects_invalid_event_type_and_visibility(
    db_session, event_type, visibility
):
    customer = User(
        full_name="Constraint Customer",
        email=f"constraint-{event_type}@example.com",
        hashed_password=hash_password(PASSWORD),
        role=UserRole.CUSTOMER.value,
    )
    category = TicketCategory(name=f"Constraint {event_type}")
    db_session.add_all([customer, category])
    db_session.commit()
    ticket = Ticket(
        title="Constraint ticket",
        description="Constraint description",
        customer_id=customer.id,
        category_id=category.id,
    )
    db_session.add(ticket)
    db_session.commit()

    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type=event_type,
        visibility=visibility,
        details=None,
    )
    db_session.add(activity)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_activity_foreign_keys_cascade_and_actor_restrict(db_session):
    customer = User(
        full_name="FK Customer",
        email="fk-customer@example.com",
        hashed_password=hash_password(PASSWORD),
        role=UserRole.CUSTOMER.value,
    )
    actor = User(
        full_name="FK Actor",
        email="fk-actor@example.com",
        hashed_password=hash_password(PASSWORD),
        role=UserRole.AGENT.value,
    )
    category = TicketCategory(name="FK Category")
    db_session.add_all([customer, actor, category])
    db_session.commit()
    ticket = Ticket(
        title="FK ticket",
        description="FK description",
        customer_id=customer.id,
        category_id=category.id,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=actor.id,
        event_type=TicketActivityEventType.TICKET_CREATED.value,
        visibility=TicketActivityVisibility.PUBLIC.value,
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.commit()

    with pytest.raises(IntegrityError):
        db_session.delete(actor)
        db_session.commit()
    db_session.rollback()

    db_session.delete(ticket)
    db_session.commit()
    assert (
        db_session.scalar(
            select(func.count()).select_from(TicketActivity)
        )
        == 0
    )
