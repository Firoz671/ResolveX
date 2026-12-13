from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.core.security import hash_password
from app.models import (
    Ticket,
    TicketActivity,
    TicketCategory,
    TicketMessage,
    TicketNotification,
    TicketStatus,
    User,
    UserRole,
)
from app.schemas.ticket import TicketCreate
from app.schemas.ticket_message import TicketMessageCreate
from app.services import ticket as ticket_service
from app.services import ticket_message as ticket_message_service
from app.services import ticket_notification as ticket_notification_service

PASSWORD = "StrongPass123!"
PDF_BYTES = b"%PDF-1.4\nnotification test\n%%EOF\n"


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


def _assign(client, headers, ticket_id: int, agent_id: int | None):
    return client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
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
    message_id: int | None = None,
):
    data = {} if message_id is None else {"message_id": str(message_id)}
    return client.post(
        f"/api/v1/tickets/{ticket_id}/attachments",
        files={"file": (filename, PDF_BYTES, "application/pdf")},
        data=data,
        headers=headers,
    )


def _set_user_active(session_factory, user_id: int, is_active: bool) -> None:
    with session_factory() as db:
        user = db.get(User, user_id)
        user.is_active = is_active
        db.commit()


def _notification_rows(
    session_factory,
    *,
    recipient_id: int | None = None,
    ticket_id: int | None = None,
) -> list[TicketNotification]:
    with session_factory() as db:
        statement = (
            select(TicketNotification)
            .join(
                TicketActivity,
                TicketNotification.activity_id == TicketActivity.id,
            )
            .options(
                selectinload(TicketNotification.activity).selectinload(
                    TicketActivity.actor
                ),
                selectinload(TicketNotification.activity).selectinload(
                    TicketActivity.ticket
                ),
            )
            .order_by(TicketActivity.created_at, TicketActivity.id)
        )
        if recipient_id is not None:
            statement = statement.where(
                TicketNotification.recipient_id == recipient_id
            )
        if ticket_id is not None:
            statement = statement.where(
                TicketActivity.ticket_id == ticket_id
            )
        return list(db.scalars(statement).all())


def _recipient_ids(notifications) -> set[int]:
    return {notification.recipient_id for notification in notifications}


@pytest.fixture()
def workspace(client, session_factory, attachment_storage):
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
    inactive_admin = _create_user(
        session_factory,
        UserRole.ADMIN,
        "inactive-admin@example.com",
        is_active=False,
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
    inactive_agent = _create_user(
        session_factory,
        UserRole.AGENT,
        "inactive-agent@example.com",
        is_active=False,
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
        storage=attachment_storage,
        admin=admin,
        second_admin=second_admin,
        inactive_admin=inactive_admin,
        agent=agent,
        other_agent=other_agent,
        inactive_agent=inactive_agent,
        customer=customer,
        other_customer=other_customer,
        category=category,
        headers=headers,
        create_ticket=lambda title="Unable to log in", owner="customer": _create_ticket(
            client, headers[owner], category.id, title=title
        ),
        assign=lambda ticket_id, agent_id, actor="admin": _assign(
            client, headers[actor], ticket_id, agent_id
        ),
        post_message=lambda ticket_id, actor, body: _post_message(
            client, headers[actor], ticket_id, body
        ),
        post_note=lambda ticket_id, actor, body: _post_note(
            client, headers[actor], ticket_id, body
        ),
        upload_public=lambda ticket_id, actor, **kwargs: _upload_public(
            client, headers[actor], ticket_id, **kwargs
        ),
        notifications=lambda **kwargs: _notification_rows(
            session_factory, **kwargs
        ),
    )


def test_model_defaults_and_relationships(db_session):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Notification model",
        description="Test notification relationships.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()

    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.flush()

    notification = TicketNotification(
        recipient_id=admin.id,
        activity_id=activity.id,
    )
    db_session.add(notification)
    db_session.commit()
    db_session.refresh(notification)
    db_session.expire(activity)
    db_session.expire(admin)

    assert notification.id is not None
    assert notification.recipient_id == admin.id
    assert notification.activity_id == activity.id
    assert notification.read_at is None
    assert notification.recipient == admin
    assert notification.activity == activity
    assert notification in activity.notifications
    assert notification in admin.received_notifications


def test_notification_unique_recipient_activity(db_session):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Duplicate notification",
        description="Duplicate notification test.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.commit()

    db_session.add(
        TicketNotification(recipient_id=admin.id, activity_id=activity.id)
    )
    db_session.commit()
    db_session.add(
        TicketNotification(recipient_id=admin.id, activity_id=activity.id)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


@pytest.mark.parametrize("column", ["recipient_id", "activity_id"])
def test_notification_foreign_keys_are_enforced(db_session, column):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Foreign key notification",
        description="Foreign key notification test.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.commit()

    values = {
        "recipient_id": admin.id,
        "activity_id": activity.id,
        "read_at": None,
    }
    values[column] = 999_999

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO ticket_notifications (
                    recipient_id, activity_id, read_at
                ) VALUES (
                    :recipient_id, :activity_id, :read_at
                )
                """
            ),
            values,
        )
    db_session.rollback()


def test_deleting_activity_cascades_notifications(db_session):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Cascade notification",
        description="Cascade notification test.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.flush()
    notification = TicketNotification(
        recipient_id=admin.id, activity_id=activity.id
    )
    db_session.add(notification)
    db_session.commit()
    notification_id = notification.id
    activity_id = activity.id

    db_session.execute(
        text("DELETE FROM ticket_activities WHERE id = :activity_id"),
        {"activity_id": activity_id},
    )
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(TicketNotification, notification_id) is None


def test_deleting_ticket_cascades_through_activity(db_session):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Ticket cascade",
        description="Ticket cascade test.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.flush()
    notification = TicketNotification(
        recipient_id=admin.id, activity_id=activity.id
    )
    db_session.add(notification)
    db_session.commit()
    notification_id = notification.id
    ticket_id = ticket.id

    db_session.execute(
        text("DELETE FROM tickets WHERE id = :ticket_id"),
        {"ticket_id": ticket_id},
    )
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(TicketNotification, notification_id) is None


def test_deleting_recipient_cascades_notifications(db_session):
    customer = User(
        full_name="Customer User",
        email="customer@example.com",
        hashed_password="not-used",
        role=UserRole.CUSTOMER.value,
    )
    admin = User(
        full_name="Admin User",
        email="admin@example.com",
        hashed_password="not-used",
        role=UserRole.ADMIN.value,
    )
    category = TicketCategory(name="General")
    db_session.add_all([customer, admin, category])
    db_session.commit()

    ticket = Ticket(
        title="Recipient cascade",
        description="Recipient cascade test.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    activity = TicketActivity(
        ticket_id=ticket.id,
        actor_id=customer.id,
        event_type="ticket_created",
        visibility="public",
        details={"category_id": category.id},
    )
    db_session.add(activity)
    db_session.flush()
    notification = TicketNotification(
        recipient_id=admin.id, activity_id=activity.id
    )
    db_session.add(notification)
    db_session.commit()
    notification_id = notification.id
    admin_id = admin.id

    db_session.execute(
        text("DELETE FROM users WHERE id = :admin_id"),
        {"admin_id": admin_id},
    )
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(TicketNotification, notification_id) is None


def test_ticket_creation_notifies_only_active_admins(workspace):
    ticket = workspace.create_ticket()

    notifications = workspace.notifications(ticket_id=ticket["id"])
    assert _recipient_ids(notifications) == {
        workspace.admin.id,
        workspace.second_admin.id,
    }
    assert workspace.inactive_admin.id not in _recipient_ids(notifications)
    assert workspace.customer.id not in _recipient_ids(notifications)
    assert {notification.activity.event_type for notification in notifications} == {
        "ticket_created"
    }


def test_assignment_notifies_new_agent_and_skips_noop(workspace):
    ticket = workspace.create_ticket()

    response = workspace.assign(ticket["id"], workspace.agent.id)
    assert response.status_code == 200, response.text

    agent_notifications = workspace.notifications(
        recipient_id=workspace.agent.id, ticket_id=ticket["id"]
    )
    assert len(agent_notifications) == 1
    assert agent_notifications[0].activity.event_type == "assignment_changed"
    assert workspace.other_agent.id not in _recipient_ids(
        workspace.notifications(ticket_id=ticket["id"])
    )
    assert workspace.customer.id not in _recipient_ids(
        workspace.notifications(ticket_id=ticket["id"])
    )

    response = workspace.assign(ticket["id"], workspace.agent.id)
    assert response.status_code == 200, response.text
    assert len(
        workspace.notifications(
            recipient_id=workspace.agent.id, ticket_id=ticket["id"]
        )
    ) == 1


def test_reassignment_notifies_only_new_agent(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    assert (
        workspace.assign(ticket["id"], workspace.other_agent.id).status_code
        == 200
    )

    agent_notifications = workspace.notifications(
        recipient_id=workspace.agent.id, ticket_id=ticket["id"]
    )
    other_notifications = workspace.notifications(
        recipient_id=workspace.other_agent.id, ticket_id=ticket["id"]
    )
    assert len(agent_notifications) == 1
    assert len(other_notifications) == 1
    assert other_notifications[0].activity.event_type == "assignment_changed"


def test_customer_message_notifies_assigned_agent(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    response = workspace.post_message(
        ticket["id"], "customer", "A new public question"
    )
    assert response.status_code == 201, response.text

    notifications = workspace.notifications(ticket_id=ticket["id"])
    message_notifications = [
        notification
        for notification in notifications
        if notification.activity.event_type == "public_message_created"
    ]
    assert _recipient_ids(message_notifications) == {workspace.agent.id}
    assert workspace.admin.id not in _recipient_ids(message_notifications)
    assert workspace.customer.id not in _recipient_ids(message_notifications)


def test_unassigned_customer_message_notifies_active_admins(workspace):
    ticket = workspace.create_ticket()

    response = workspace.post_message(
        ticket["id"], "customer", "No agent has been assigned yet"
    )
    assert response.status_code == 201, response.text

    notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_message_created"
    ]
    assert _recipient_ids(notifications) == {
        workspace.admin.id,
        workspace.second_admin.id,
    }
    assert workspace.inactive_admin.id not in _recipient_ids(notifications)


def test_inactive_assigned_agent_falls_back_to_admins(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    _set_user_active(workspace.session_factory, workspace.agent.id, False)

    response = workspace.post_message(
        ticket["id"], "customer", "The assigned agent is now inactive"
    )
    assert response.status_code == 201, response.text

    notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_message_created"
    ]
    assert _recipient_ids(notifications) == {
        workspace.admin.id,
        workspace.second_admin.id,
    }
    assert workspace.agent.id not in _recipient_ids(notifications)


def test_staff_messages_notify_customer_and_admin_reply_notifies_agent(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    admin_reply = workspace.post_message(
        ticket["id"], "admin", "An administrator is helping"
    )
    assert admin_reply.status_code == 201, admin_reply.text

    notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_message_created"
    ]
    assert _recipient_ids(notifications) == {
        workspace.customer.id,
        workspace.agent.id,
    }
    assert workspace.admin.id not in _recipient_ids(notifications)

    agent_reply = workspace.post_message(
        ticket["id"], "agent", "The assigned agent is helping"
    )
    assert agent_reply.status_code == 201, agent_reply.text

    notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_message_created"
    ]
    agent_reply_notifications = [
        notification
        for notification in notifications
        if notification.activity.details["message_id"] == agent_reply.json()["id"]
    ]
    assert _recipient_ids(agent_reply_notifications) == {
        workspace.customer.id
    }
    assert workspace.agent.id not in _recipient_ids(agent_reply_notifications)


def test_status_change_notifies_customer_and_applicable_agent(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    admin_status = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "in_progress"},
        headers=workspace.headers["admin"],
    )
    assert admin_status.status_code == 200, admin_status.text

    status_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "status_changed"
    ]
    assert _recipient_ids(status_notifications) == {
        workspace.customer.id,
        workspace.agent.id,
    }

    agent_status = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/status",
        json={"status": "pending"},
        headers=workspace.headers["agent"],
    )
    assert agent_status.status_code == 200, agent_status.text

    agent_status_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "status_changed"
        and notification.activity.details["from_status"] == "in_progress"
        and notification.activity.details["to_status"] == "pending"
    ]
    assert _recipient_ids(agent_status_notifications) == {
        workspace.customer.id
    }


def test_internal_notes_notify_staff_only(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    admin_note = workspace.post_note(
        ticket["id"], "admin", "Confidential admin note"
    )
    assert admin_note.status_code == 201, admin_note.text

    note_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "internal_note_created"
    ]
    assert _recipient_ids(note_notifications) == {
        workspace.second_admin.id,
        workspace.agent.id,
    }
    assert workspace.admin.id not in _recipient_ids(note_notifications)
    assert workspace.customer.id not in _recipient_ids(note_notifications)

    agent_note = workspace.post_note(
        ticket["id"], "agent", "Confidential agent note"
    )
    assert agent_note.status_code == 201, agent_note.text

    agent_note_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "internal_note_created"
        and notification.activity.details["internal_note_id"]
        == agent_note.json()["id"]
    ]
    assert _recipient_ids(agent_note_notifications) == {
        workspace.admin.id,
        workspace.second_admin.id,
    }
    assert workspace.agent.id not in _recipient_ids(agent_note_notifications)
    assert workspace.customer.id not in _recipient_ids(
        agent_note_notifications
    )


def test_standalone_public_attachments_notify_counterpart(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200

    customer_upload = workspace.upload_public(
        ticket["id"], "customer", filename="customer.pdf"
    )
    assert customer_upload.status_code == 201, customer_upload.text

    attachment_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_attachment_uploaded"
    ]
    assert _recipient_ids(attachment_notifications) == {workspace.agent.id}

    admin_upload = workspace.upload_public(
        ticket["id"], "admin", filename="admin.pdf"
    )
    assert admin_upload.status_code == 201, admin_upload.text

    attachment_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_attachment_uploaded"
    ]
    assert workspace.customer.id in _recipient_ids(attachment_notifications)
    assert workspace.agent.id in _recipient_ids(attachment_notifications)
    assert workspace.admin.id not in _recipient_ids(attachment_notifications)

    agent_upload = workspace.upload_public(
        ticket["id"], "agent", filename="agent.pdf"
    )
    assert agent_upload.status_code == 201, agent_upload.text

    latest_attachment_notifications = [
        notification
        for notification in workspace.notifications(ticket_id=ticket["id"])
        if notification.activity.event_type == "public_attachment_uploaded"
        and notification.activity.details["attachment_id"]
        == agent_upload.json()["id"]
    ]
    assert _recipient_ids(latest_attachment_notifications) == {
        workspace.customer.id
    }


def test_message_linked_attachment_does_not_duplicate_notification(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    message = workspace.post_message(
        ticket["id"], "customer", "See the attached file"
    )
    assert message.status_code == 201, message.text

    before = workspace.notifications(ticket_id=ticket["id"])
    upload = workspace.upload_public(
        ticket["id"],
        "customer",
        filename="linked.pdf",
        message_id=message.json()["id"],
    )
    assert upload.status_code == 201, upload.text

    after = workspace.notifications(ticket_id=ticket["id"])
    assert len(after) == len(before)
    assert not any(
        notification.activity.event_type == "public_attachment_uploaded"
        for notification in after
    )


def test_priority_content_edits_and_attachment_deletes_create_no_notifications(
    workspace,
):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    baseline = len(workspace.notifications(ticket_id=ticket["id"]))

    priority = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}/priority",
        json={"priority": "high"},
        headers=workspace.headers["agent"],
    )
    assert priority.status_code == 200, priority.text
    assert len(workspace.notifications(ticket_id=ticket["id"])) == baseline

    edit = workspace.client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        json={"title": "Updated title"},
        headers=workspace.headers["customer"],
    )
    assert edit.status_code == 200, edit.text
    assert len(workspace.notifications(ticket_id=ticket["id"])) == baseline

    upload = workspace.upload_public(
        ticket["id"], "customer", filename="delete-me.pdf"
    )
    assert upload.status_code == 201, upload.text
    after_upload = len(workspace.notifications(ticket_id=ticket["id"]))
    delete = workspace.client.delete(
        f"/api/v1/tickets/{ticket['id']}/attachments/{upload.json()['id']}",
        headers=workspace.headers["customer"],
    )
    assert delete.status_code == 204, delete.text
    assert len(workspace.notifications(ticket_id=ticket["id"])) == after_upload


def test_internal_attachments_create_no_additional_notifications(workspace):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    note = workspace.post_note(ticket["id"], "admin", "Note with an attachment")
    assert note.status_code == 201, note.text
    baseline = len(workspace.notifications(ticket_id=ticket["id"]))

    upload = workspace.client.post(
        f"/api/v1/tickets/{ticket['id']}/internal-notes/{note.json()['id']}/attachments",
        files={"file": ("internal.pdf", PDF_BYTES, "application/pdf")},
        headers=workspace.headers["admin"],
    )
    assert upload.status_code == 201, upload.text
    assert len(workspace.notifications(ticket_id=ticket["id"])) == baseline


def test_notification_creation_failure_rolls_back_ticket_creation(
    workspace, monkeypatch
):
    def fail(*args, **kwargs):
        raise RuntimeError("notification insertion failed")

    monkeypatch.setattr(
        ticket_notification_service,
        "create_notifications_for_activity",
        fail,
    )

    with workspace.session_factory() as db:
        customer = db.get(User, workspace.customer.id)
        before = db.scalar(
            select(func.count())
            .select_from(Ticket)
            .where(Ticket.customer_id == customer.id)
        )
        with pytest.raises(RuntimeError):
            ticket_service.create_ticket(
                db,
                customer,
                TicketCreate(
                    title="Rolled back ticket",
                    description="This ticket must not survive.",
                    category_id=workspace.category.id,
                ),
            )
        db.rollback()
        after = db.scalar(
            select(func.count())
            .select_from(Ticket)
            .where(Ticket.customer_id == customer.id)
        )

    assert after == before


def test_notification_creation_failure_rolls_back_message(
    workspace, monkeypatch
):
    ticket = workspace.create_ticket()
    with workspace.session_factory() as db:
        before_messages = db.scalar(
            select(func.count())
            .select_from(TicketMessage)
            .where(TicketMessage.ticket_id == ticket["id"])
        )
        before_activity = db.scalar(
            select(func.count())
            .select_from(TicketActivity)
            .where(TicketActivity.ticket_id == ticket["id"])
        )

    def fail(*args, **kwargs):
        raise RuntimeError("notification insertion failed")

    monkeypatch.setattr(
        ticket_notification_service,
        "create_notifications_for_activity",
        fail,
    )

    with workspace.session_factory() as db:
        customer = db.get(User, workspace.customer.id)
        with pytest.raises(RuntimeError):
            ticket_message_service.create_message(
                db,
                ticket["id"],
                TicketMessageCreate(body="This message must not survive."),
                customer,
            )
        db.rollback()
        after_messages = db.scalar(
            select(func.count())
            .select_from(TicketMessage)
            .where(TicketMessage.ticket_id == ticket["id"])
        )
        after_activity = db.scalar(
            select(func.count())
            .select_from(TicketActivity)
            .where(TicketActivity.ticket_id == ticket["id"])
        )

    assert after_messages == before_messages
    assert after_activity == before_activity


def test_commit_failure_rolls_back_status_and_notification(
    workspace, monkeypatch
):
    ticket = workspace.create_ticket()
    assert workspace.assign(ticket["id"], workspace.agent.id).status_code == 200
    with workspace.session_factory() as db:
        before_status_notifications = db.scalar(
            select(func.count())
            .select_from(TicketNotification)
            .join(TicketActivity)
            .where(
                TicketActivity.ticket_id == ticket["id"],
                TicketActivity.event_type == "status_changed",
            )
        )

    with workspace.session_factory() as db:
        admin = db.get(User, workspace.admin.id)
        stored_ticket = db.get(Ticket, ticket["id"])
        original_commit = db.commit

        def fail_commit():
            raise RuntimeError("commit failed")

        monkeypatch.setattr(db, "commit", fail_commit)
        with pytest.raises(RuntimeError):
            ticket_service.update_ticket_status(
                db, stored_ticket.id, TicketStatus.IN_PROGRESS, admin
            )
        db.rollback()
        monkeypatch.setattr(db, "commit", original_commit)

        after_status_notifications = db.scalar(
            select(func.count())
            .select_from(TicketNotification)
            .join(TicketActivity)
            .where(
                TicketActivity.ticket_id == ticket["id"],
                TicketActivity.event_type == "status_changed",
            )
        )
        stored_ticket = db.get(Ticket, ticket["id"])

    assert after_status_notifications == before_status_notifications
    assert stored_ticket.status == "open"


def test_notification_service_missing_notification_raises(workspace):
    with workspace.session_factory() as db:
        admin = db.get(User, workspace.admin.id)
        with pytest.raises(
            ticket_notification_service.TicketNotificationNotFoundError
        ):
            ticket_notification_service.get_visible_notification(
                db, 999_999, admin
            )
