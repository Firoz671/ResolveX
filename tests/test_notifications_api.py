from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.security import hash_password
from app.models import (
    TicketActivity,
    TicketCategory,
    TicketNotification,
    User,
    UserRole,
)

PASSWORD = "StrongPass123!"
PDF_BYTES = b"%PDF-1.4\napi notification test\n%%EOF\n"

NOTIFICATION_RESPONSE_FIELDS = {
    "id",
    "ticket_id",
    "ticket_number",
    "ticket_title",
    "event_type",
    "actor",
    "is_read",
    "read_at",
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


def _create_category(session_factory) -> TicketCategory:
    with session_factory() as db:
        category = TicketCategory(
            name="Technical Support", description="Technical support tickets"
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


def _create_ticket(client, headers, category_id: int, title: str = "Unable to log in"):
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


def _assign(client, headers, ticket_id: int, agent_id: int):
    response = client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _post_message(client, headers, ticket_id: int, body: str):
    response = client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json={"body": body},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _post_note(client, headers, ticket_id: int, body: str):
    response = client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        json={"body": body},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _list_notifications(client, headers, **params):
    return client.get(
        "/api/v1/notifications", params=params, headers=headers
    )


def _unread_count(client, headers) -> int:
    response = client.get(
        "/api/v1/notifications/unread-count", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["unread_count"]


def _notification_ids_for(
    session_factory,
    recipient_id: int,
    *,
    ticket_id: int | None = None,
    event_type: str | None = None,
) -> list[int]:
    with session_factory() as db:
        statement = (
            select(TicketNotification.id)
            .join(
                TicketActivity,
                TicketNotification.activity_id == TicketActivity.id,
            )
            .where(TicketNotification.recipient_id == recipient_id)
            .order_by(TicketActivity.created_at.desc(), TicketActivity.id.desc())
        )
        if ticket_id is not None:
            statement = statement.where(
                TicketActivity.ticket_id == ticket_id
            )
        if event_type is not None:
            statement = statement.where(
                TicketActivity.event_type == event_type
            )
        return list(db.scalars(statement).all())


def _set_activity_time(
    session_factory, ticket_id: int, event_type: str, created_at: datetime
) -> None:
    with session_factory() as db:
        activities = db.scalars(
            select(TicketActivity).where(
                TicketActivity.ticket_id == ticket_id,
                TicketActivity.event_type == event_type,
            )
        ).all()
        for activity in activities:
            activity.created_at = created_at
        db.commit()


@pytest.fixture()
def workspace(client, session_factory):
    admin = _create_user(
        session_factory,
        UserRole.ADMIN,
        "admin@example.com",
        full_name="Admin User",
    )
    second_admin = _create_user(
        session_factory,
        UserRole.ADMIN,
        "second-admin@example.com",
        full_name="Second Admin",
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

    headers = {
        "admin": _login(client, admin.email),
        "second_admin": _login(client, second_admin.email),
        "agent": _login(client, agent.email),
        "other_agent": _login(client, other_agent.email),
        "customer": _login(client, customer.email),
        "other_customer": _login(client, other_customer.email),
    }

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        admin=admin,
        second_admin=second_admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        other_customer=other_customer,
        category=category,
        headers=headers,
        create_ticket=lambda title="Unable to log in": _create_ticket(
            client, headers["customer"], category.id, title
        ),
        assign=lambda ticket_id, agent_id: _assign(
            client, headers["admin"], ticket_id, agent_id
        ),
        post_message=lambda ticket_id, actor, body: _post_message(
            client, headers[actor], ticket_id, body
        ),
        post_note=lambda ticket_id, actor, body: _post_note(
            client, headers[actor], ticket_id, body
        ),
    )


def test_notifications_require_authentication(client):
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.get("/api/v1/notifications/unread-count").status_code == 401
    assert client.patch("/api/v1/notifications/read-all").status_code == 401
    assert (
        client.patch("/api/v1/notifications/1/read").status_code == 401
    )


def test_own_inbox_isolation(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(ticket["id"], "customer", "A message for the agent")

    admin_response = _list_notifications(
        workspace.client, workspace.headers["admin"]
    )
    assert admin_response.status_code == 200, admin_response.text
    admin_data = admin_response.json()
    assert {item["event_type"] for item in admin_data} == {"ticket_created"}
    assert all(
        item["id"] in _notification_ids_for(
            workspace.session_factory, workspace.admin.id
        )
        for item in admin_data
    )

    other_customer = _list_notifications(
        workspace.client, workspace.headers["other_customer"]
    )
    assert other_customer.status_code == 200
    assert other_customer.json() == []

    agent_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        ticket_id=ticket["id"],
    ).json()
    agent_notification_ids = {item["id"] for item in agent_data}
    assert agent_notification_ids.isdisjoint(
        {item["id"] for item in admin_data}
    )


def test_customer_response_shape_and_staff_actor_masking(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(
        ticket["id"], "admin", "ADMIN_PUBLIC_REPLY_BODY"
    )
    workspace.post_note(ticket["id"], "admin", "INTERNAL_NOTE_BODY")

    response = _list_notifications(
        workspace.client, workspace.headers["customer"]
    )
    assert response.status_code == 200, response.text
    data = response.json()

    assert len(data) == 1
    notification = data[0]
    assert set(notification) == NOTIFICATION_RESPONSE_FIELDS
    assert set(notification["actor"]) == ACTOR_RESPONSE_FIELDS
    assert notification["ticket_id"] == ticket["id"]
    assert notification["ticket_number"] == ticket["ticket_number"]
    assert notification["ticket_title"] == ticket["title"]
    assert notification["event_type"] == "public_message_created"
    assert notification["actor"] == {
        "id": None,
        "full_name": "Support team",
        "role": "admin",
    }
    assert notification["is_read"] is False
    assert notification["read_at"] is None
    assert notification["created_at"]

    serialized = response.text
    assert "ADMIN_PUBLIC_REPLY_BODY" not in serialized
    assert "INTERNAL_NOTE_BODY" not in serialized
    assert "Admin User" not in serialized
    assert "details" not in serialized
    assert "message_id" not in serialized
    assert "internal_note_id" not in serialized
    assert "filename" not in serialized
    assert "storage" not in serialized.lower()


def test_staff_see_actual_actor(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(ticket["id"], "customer", "Customer message")

    response = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        event_type="public_message_created",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data) == 1
    assert data[0]["actor"] == {
        "id": workspace.customer.id,
        "full_name": "Customer User",
        "role": "customer",
    }


def test_customer_cannot_see_seeded_internal_note_notification(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    note = workspace.post_note(
        ticket["id"], "admin", "CUSTOMER_MUST_NEVER_SEE_THIS"
    )

    with workspace.session_factory() as db:
        activities = db.scalars(
            select(TicketActivity).where(
                TicketActivity.ticket_id == ticket["id"],
                TicketActivity.event_type == "internal_note_created",
            )
        ).all()
        activity = next(
            item
            for item in activities
            if item.details["internal_note_id"] == note["id"]
        )
        notification = TicketNotification(
            recipient_id=workspace.customer.id,
            activity_id=activity.id,
        )
        db.add(notification)
        db.commit()
        db.refresh(notification)
        seeded_id = notification.id

    response = _list_notifications(
        workspace.client, workspace.headers["customer"]
    )
    assert response.status_code == 200
    assert response.json() == []
    assert _unread_count(workspace.client, workspace.headers["customer"]) == 0

    mark_read = workspace.client.patch(
        f"/api/v1/notifications/{seeded_id}/read",
        headers=workspace.headers["customer"],
    )
    assert mark_read.status_code == 404

    read_all = workspace.client.patch(
        "/api/v1/notifications/read-all",
        headers=workspace.headers["customer"],
    )
    assert read_all.status_code == 200
    assert read_all.json() == {"updated": 0}

    with workspace.session_factory() as db:
        assert db.get(TicketNotification, seeded_id).read_at is None


def test_admin_sees_internal_note_notification_without_note_text(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_note(
        ticket["id"], "admin", "ADMIN_INTERNAL_NOTE_SECRET"
    )

    response = _list_notifications(
        workspace.client,
        workspace.headers["second_admin"],
        event_type="internal_note_created",
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data) == 1
    assert data[0]["ticket_id"] == ticket["id"]
    assert data[0]["actor"] == {
        "id": workspace.admin.id,
        "full_name": "Admin User",
        "role": "admin",
    }
    assert "ADMIN_INTERNAL_NOTE_SECRET" not in response.text
    assert "internal_note_id" not in response.text
    assert "details" not in response.text

    agent_response = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        event_type="internal_note_created",
    )
    assert agent_response.status_code == 200, agent_response.text
    assert len(agent_response.json()) == 1

    customer_response = _list_notifications(
        workspace.client,
        workspace.headers["customer"],
        event_type="internal_note_created",
    )
    assert customer_response.status_code == 200
    assert customer_response.json() == []


def test_agent_loses_access_after_reassignment(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(ticket["id"], "customer", "Old agent notification")

    old_notification_ids = _notification_ids_for(
        workspace.session_factory,
        workspace.agent.id,
        ticket_id=ticket["id"],
        event_type="public_message_created",
    )
    assert old_notification_ids

    workspace.assign(ticket["id"], workspace.other_agent.id)

    response = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        ticket_id=ticket["id"],
    )
    assert response.status_code == 200
    assert response.json() == []
    assert _unread_count(workspace.client, workspace.headers["agent"]) == 0

    mark_read = workspace.client.patch(
        f"/api/v1/notifications/{old_notification_ids[0]}/read",
        headers=workspace.headers["agent"],
    )
    assert mark_read.status_code == 404

    read_all = workspace.client.patch(
        "/api/v1/notifications/read-all",
        headers=workspace.headers["agent"],
    )
    assert read_all.status_code == 200
    assert read_all.json() == {"updated": 0}

    with workspace.session_factory() as db:
        assert (
            db.get(TicketNotification, old_notification_ids[0]).read_at
            is None
        )

    new_agent_data = _list_notifications(
        workspace.client,
        workspace.headers["other_agent"],
        ticket_id=ticket["id"],
    ).json()
    assert len(new_agent_data) == 1
    assert new_agent_data[0]["event_type"] == "assignment_changed"


def test_admin_cannot_read_another_users_notification(workspace):
    ticket = workspace.create_ticket()
    other_admin_notifications = _notification_ids_for(
        workspace.session_factory, workspace.second_admin.id
    )
    assert len(other_admin_notifications) == 1

    response = workspace.client.patch(
        f"/api/v1/notifications/{other_admin_notifications[0]}/read",
        headers=workspace.headers["admin"],
    )
    assert response.status_code == 404

    admin_data = _list_notifications(
        workspace.client, workspace.headers["admin"]
    ).json()
    assert other_admin_notifications[0] not in {
        item["id"] for item in admin_data
    }

    with workspace.session_factory() as db:
        notification = db.get(
            TicketNotification, other_admin_notifications[0]
        )
        assert notification.read_at is None


def test_ordering_pagination_and_tiebreaker(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    for index in range(3):
        workspace.post_message(
            ticket["id"], "customer", f"Message {index}"
        )

    fixed_time = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    _set_activity_time(
        workspace.session_factory,
        ticket["id"],
        "public_message_created",
        fixed_time,
    )

    expected_ids = _notification_ids_for(
        workspace.session_factory,
        workspace.agent.id,
        ticket_id=ticket["id"],
        event_type="public_message_created",
    )
    assert len(expected_ids) == 3

    first_page = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        ticket_id=ticket["id"],
        event_type="public_message_created",
        skip=0,
        limit=2,
    )
    assert first_page.status_code == 200, first_page.text
    assert [item["id"] for item in first_page.json()] == expected_ids[:2]

    second_page = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        ticket_id=ticket["id"],
        event_type="public_message_created",
        skip=2,
        limit=2,
    )
    assert second_page.status_code == 200, second_page.text
    assert [item["id"] for item in second_page.json()] == expected_ids[2:]

    for params in (
        {"limit": 0},
        {"limit": 101},
        {"skip": -1},
        {"ticket_id": 0},
        {"event_type": "priority_changed"},
        {"unknown": "value"},
    ):
        invalid = _list_notifications(
            workspace.client, workspace.headers["agent"], **params
        )
        assert invalid.status_code == 422, (params, invalid.text)


def test_filters_by_read_state_ticket_and_event(workspace):
    first_ticket = workspace.create_ticket(title="First ticket")
    workspace.assign(first_ticket["id"], workspace.agent.id)
    workspace.post_message(
        first_ticket["id"], "customer", "First ticket message"
    )

    second_ticket = workspace.create_ticket(title="Second ticket")
    workspace.assign(second_ticket["id"], workspace.agent.id)
    status = workspace.client.patch(
        f"/api/v1/tickets/{second_ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.headers["admin"],
    )
    assert status.status_code == 200, status.text

    first_ticket_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        ticket_id=first_ticket["id"],
    ).json()
    assert all(
        item["ticket_id"] == first_ticket["id"] for item in first_ticket_data
    )
    assert {item["event_type"] for item in first_ticket_data} == {
        "assignment_changed",
        "public_message_created",
    }

    status_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        event_type="status_changed",
    ).json()
    assert len(status_data) == 1
    assert status_data[0]["ticket_id"] == second_ticket["id"]

    unread_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        is_read=False,
    ).json()
    assert len(unread_data) == 4

    target_id = unread_data[0]["id"]
    mark_read = workspace.client.patch(
        f"/api/v1/notifications/{target_id}/read",
        headers=workspace.headers["agent"],
    )
    assert mark_read.status_code == 200, mark_read.text

    read_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        is_read=True,
    ).json()
    assert [item["id"] for item in read_data] == [target_id]

    unread_data = _list_notifications(
        workspace.client,
        workspace.headers["agent"],
        is_read=False,
    ).json()
    assert target_id not in {item["id"] for item in unread_data}
    assert len(unread_data) == 3


def test_unread_count_and_idempotent_mark_read(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(ticket["id"], "customer", "Unread message")

    assert _unread_count(workspace.client, workspace.headers["agent"]) == 2
    notification_ids = _notification_ids_for(
        workspace.session_factory, workspace.agent.id
    )
    target_id = notification_ids[0]

    first_read = workspace.client.patch(
        f"/api/v1/notifications/{target_id}/read",
        headers=workspace.headers["agent"],
    )
    assert first_read.status_code == 200, first_read.text
    first_read_at = first_read.json()["read_at"]
    assert first_read.json()["is_read"] is True
    assert first_read_at is not None

    second_read = workspace.client.patch(
        f"/api/v1/notifications/{target_id}/read",
        headers=workspace.headers["agent"],
    )
    assert second_read.status_code == 200, second_read.text
    assert second_read.json()["read_at"] == first_read_at

    assert _unread_count(workspace.client, workspace.headers["agent"]) == 1


def test_mark_all_read_is_scoped_to_caller(workspace):
    ticket = workspace.create_ticket()
    workspace.assign(ticket["id"], workspace.agent.id)
    workspace.post_message(ticket["id"], "customer", "Agent unread message")
    workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.headers["admin"],
    )

    assert _unread_count(workspace.client, workspace.headers["agent"]) == 3
    assert _unread_count(workspace.client, workspace.headers["customer"]) == 1

    response = workspace.client.patch(
        "/api/v1/notifications/read-all",
        headers=workspace.headers["agent"],
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 3}

    assert _unread_count(workspace.client, workspace.headers["agent"]) == 0
    assert _unread_count(workspace.client, workspace.headers["customer"]) == 1

    with workspace.session_factory() as db:
        customer_notifications = db.scalars(
            select(TicketNotification)
            .where(TicketNotification.recipient_id == workspace.customer.id)
            .options(selectinload(TicketNotification.activity))
        ).all()
        assert customer_notifications
        assert all(
            notification.read_at is None
            for notification in customer_notifications
        )

    unknown = workspace.client.patch(
        "/api/v1/notifications/999999/read",
        headers=workspace.headers["agent"],
    )
    assert unknown.status_code == 404


def test_read_all_does_not_mark_another_users_notifications(workspace):
    ticket = workspace.create_ticket()
    admin_notifications = _notification_ids_for(
        workspace.session_factory, workspace.admin.id
    )
    assert admin_notifications

    response = workspace.client.patch(
        "/api/v1/notifications/read-all",
        headers=workspace.headers["second_admin"],
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 1}

    with workspace.session_factory() as db:
        assert (
            db.get(TicketNotification, admin_notifications[0]).read_at
            is None
        )
        second_admin_notifications = _notification_ids_for(
            workspace.session_factory, workspace.second_admin.id
        )
        assert db.get(
            TicketNotification, second_admin_notifications[0]
        ).read_at is not None
