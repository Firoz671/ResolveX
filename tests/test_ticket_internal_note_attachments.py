import hashlib
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from datetime_utils import as_naive_utc
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.models import (
    Ticket,
    TicketCategory,
    TicketInternalNote,
    TicketInternalNoteAttachment,
    User,
    UserRole,
)

PASSWORD = "StrongPass123!"

INTERNAL_ATTACHMENT_FIELDS = {
    "id",
    "internal_note_id",
    "original_filename",
    "content_type",
    "size_bytes",
    "created_at",
    "uploaded_by",
}
UPLOADER_FIELDS = {"id", "full_name", "role"}

TEXT_BYTES = b"internal attachment content\n"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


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


def _assign(client, admin_headers, ticket_id: int, agent_id: int) -> None:
    response = client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text


def _post_note(client, headers: dict[str, str], ticket_id: int) -> dict:
    response = client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        json={"body": "Internal context"},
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


def _stored_ticket(session_factory, ticket_id: int) -> Ticket:
    with session_factory() as db:
        return db.get(Ticket, ticket_id)


def _stored_internal_attachments(
    session_factory, note_id: int
) -> list[TicketInternalNoteAttachment]:
    with session_factory() as db:
        return list(
            db.scalars(
                select(TicketInternalNoteAttachment).where(
                    TicketInternalNoteAttachment.internal_note_id == note_id
                )
            ).all()
        )


def _upload_internal(
    client,
    headers: dict[str, str],
    ticket_id: int,
    note_id: int,
    filename: str,
    content: bytes,
):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments",
        files={"file": (filename, content, "application/octet-stream")},
        headers=headers,
    )


def _list_internal(client, headers: dict[str, str], ticket_id: int, note_id: int, **params):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments",
        params=params,
        headers=headers,
    )


def _download_internal(
    client,
    headers: dict[str, str],
    ticket_id: int,
    note_id: int,
    attachment_id: int,
):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}/download",
        headers=headers,
    )


def _delete_internal(
    client,
    headers: dict[str, str],
    ticket_id: int,
    note_id: int,
    attachment_id: int,
):
    return client.delete(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}",
        headers=headers,
    )


@pytest.fixture()
def workspace(client, session_factory, attachment_storage):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(session_factory, UserRole.AGENT, "other-agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    category = _create_category(session_factory)

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)

    ticket = _create_ticket(client, customer_headers, category.id)
    _assign(client, admin_headers, ticket["id"], agent.id)
    second_ticket = _create_ticket(client, customer_headers, category.id, title="Second ticket")
    _assign(client, admin_headers, second_ticket["id"], agent.id)
    note = _post_note(client, agent_headers, ticket["id"])
    second_note = _post_note(client, agent_headers, second_ticket["id"])

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        attachment_storage=attachment_storage,
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        ticket=ticket,
        second_ticket=second_ticket,
        note=note,
        second_note=second_note,
    )


def test_internal_attachment_upload_list_download_delete_lifecycle(workspace):
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]

    response = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        "private.pdf",
        PDF_BYTES,
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert set(data) == INTERNAL_ATTACHMENT_FIELDS
    assert set(data["uploaded_by"]) == UPLOADER_FIELDS
    assert data["internal_note_id"] == note_id
    assert data["original_filename"] == "private.pdf"
    assert data["content_type"] == "application/pdf"
    assert data["size_bytes"] == len(PDF_BYTES)
    assert data["uploaded_by"]["id"] == workspace.agent.id
    assert "storage_key" not in data
    assert "path" not in data
    assert "internal/" not in json.dumps(data)

    attachment_id = data["id"]
    stored = _stored_internal_attachments(workspace.session_factory, note_id)
    assert len(stored) == 1
    assert stored[0].storage_key.startswith("internal/")
    assert stored[0].checksum_sha256 == hashlib.sha256(PDF_BYTES).hexdigest()
    assert workspace.attachment_storage.exists(stored[0].storage_key, scope="internal")

    listing = _list_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
    )
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [attachment_id]

    download = _download_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        attachment_id,
    )
    assert download.status_code == 200, download.text
    assert download.content == PDF_BYTES
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["x-frame-options"] == "DENY"
    assert download.headers["referrer-policy"] == "no-referrer"
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert download.headers["cross-origin-resource-policy"] == "same-origin"
    assert len(download.headers.get_list("x-content-type-options")) == 1
    assert "attachment" in download.headers["content-disposition"]
    assert "internal/" not in str(download.headers)

    deleted = _delete_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        attachment_id,
    )
    assert deleted.status_code == 204, deleted.text
    assert _stored_internal_attachments(workspace.session_factory, note_id) == []
    assert not workspace.attachment_storage.exists(stored[0].storage_key, scope="internal")


def test_internal_upload_rejects_one_byte_over_limit(workspace):
    content = b"%PDF-" + b"0" * ((10 * 1024 * 1024) - len(b"%PDF-") + 1)

    response = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        workspace.ticket["id"],
        workspace.note["id"],
        "boundary.pdf",
        content,
    )

    assert response.status_code == 413, response.text
    assert "10485760-byte limit" in response.text


def test_internal_attachment_authorization_matrix(workspace):
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]

    assert (
        _upload_internal(
            workspace.client,
            workspace.customer_headers,
            ticket_id,
            note_id,
            "customer.txt",
            TEXT_BYTES,
        ).status_code
        == 403
    )
    assert (
        _upload_internal(
            workspace.client,
            workspace.other_agent_headers,
            ticket_id,
            note_id,
            "other-agent.txt",
            TEXT_BYTES,
        ).status_code
        == 404
    )

    agent_upload = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        "agent.txt",
        TEXT_BYTES,
    )
    assert agent_upload.status_code == 201, agent_upload.text
    attachment_id = agent_upload.json()["id"]

    assert (
        _download_internal(
            workspace.client,
            workspace.other_agent_headers,
            ticket_id,
            note_id,
            attachment_id,
        ).status_code
        == 404
    )
    assert (
        _download_internal(
            workspace.client,
            workspace.customer_headers,
            ticket_id,
            note_id,
            attachment_id,
        ).status_code
        == 403
    )
    assert (
        _download_internal(
            workspace.client,
            workspace.admin_headers,
            ticket_id,
            note_id,
            attachment_id,
        ).status_code
        == 200
    )

    admin_upload = _upload_internal(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        note_id,
        "admin.txt",
        TEXT_BYTES,
    )
    admin_attachment_id = admin_upload.json()["id"]

    # An assigned agent can see the attachment but is neither its uploader nor
    # an administrator, so deletion is forbidden.
    assert (
        _delete_internal(
            workspace.client,
            workspace.agent_headers,
            ticket_id,
            note_id,
            admin_attachment_id,
        ).status_code
        == 403
    )
    assert (
        _delete_internal(
            workspace.client,
            workspace.admin_headers,
            ticket_id,
            note_id,
            admin_attachment_id,
        ).status_code
        == 204
    )


def test_internal_upload_allowed_on_closed_ticket_but_delete_is_not(workspace):
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]
    _set_ticket(workspace.session_factory, ticket_id, status="closed")
    before = _stored_ticket(workspace.session_factory, ticket_id).updated_at

    uploaded = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        "closed-context.txt",
        TEXT_BYTES,
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]
    assert _stored_ticket(workspace.session_factory, ticket_id).updated_at == before

    assert (
        _download_internal(
            workspace.client,
            workspace.agent_headers,
            ticket_id,
            note_id,
            attachment_id,
        ).status_code
        == 200
    )
    assert (
        _delete_internal(
            workspace.client,
            workspace.agent_headers,
            ticket_id,
            note_id,
            attachment_id,
        ).status_code
        == 409
    )


def test_internal_upload_does_not_update_ticket_updated_at(workspace):
    old_updated_at = datetime(2020, 1, 1, 0, 0, 0)
    _set_ticket(workspace.session_factory, workspace.ticket["id"], updated_at=old_updated_at)

    response = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        workspace.ticket["id"],
        workspace.note["id"],
        "no-timestamp-change.txt",
        TEXT_BYTES,
    )
    assert response.status_code == 201, response.text
    stored = _stored_ticket(workspace.session_factory, workspace.ticket["id"])
    assert as_naive_utc(stored.updated_at) == old_updated_at


def test_internal_attachment_note_must_belong_to_ticket(workspace):
    response = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        workspace.second_ticket["id"],
        workspace.note["id"],
        "wrong-note.txt",
        TEXT_BYTES,
    )
    assert response.status_code == 404, response.text


def test_internal_attachment_not_visible_to_public_endpoints(workspace):
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]
    internal = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        "secret.txt",
        TEXT_BYTES,
    )
    assert internal.status_code == 201, internal.text
    internal_id = internal.json()["id"]

    public_list = workspace.client.get(
        f"/api/v1/tickets/{ticket_id}/attachments",
        headers=workspace.agent_headers,
    )
    assert public_list.status_code == 200
    assert public_list.json() == []

    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket_id}/attachments/{internal_id}/download",
            headers=workspace.agent_headers,
        ).status_code
        == 404
    )


def test_internal_attachment_database_constraints_and_cascade(db_session):
    customer = User(
        full_name="Internal Customer",
        email="internal-constraints@example.com",
        hashed_password="unused",
        role=UserRole.CUSTOMER.value,
    )
    agent = User(
        full_name="Internal Agent",
        email="internal-agent@example.com",
        hashed_password="unused",
        role=UserRole.AGENT.value,
    )
    category = TicketCategory(name="Internal Constraints", description="Tests")
    db_session.add_all([customer, agent, category])
    db_session.commit()
    db_session.refresh(customer)
    db_session.refresh(agent)
    db_session.refresh(category)

    ticket = Ticket(
        title="Internal attachment ticket",
        description="Internal attachment ticket description",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    db_session.refresh(ticket)

    note = TicketInternalNote(ticket=ticket, author=agent, body="Internal note")
    db_session.add(note)
    db_session.commit()
    db_session.refresh(note)

    attachment = TicketInternalNoteAttachment(
        internal_note=note,
        uploaded_by=agent,
        original_filename="internal.pdf",
        storage_key="internal/aa/bb/" + "a" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="a" * 64,
    )
    db_session.add(attachment)
    db_session.commit()
    db_session.refresh(attachment)
    assert attachment.internal_note == note
    assert attachment in note.attachments
    assert attachment in agent.uploaded_internal_note_attachments

    wrong_scope = TicketInternalNoteAttachment(
        internal_note=note,
        uploaded_by=agent,
        original_filename="public.pdf",
        storage_key="public/aa/bb/" + "b" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="b" * 64,
    )
    db_session.add(wrong_scope)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    traversal = TicketInternalNoteAttachment(
        internal_note=note,
        uploaded_by=agent,
        original_filename="traversal.pdf",
        storage_key="internal/aa/../bb/" + "b" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="d" * 64,
    )
    db_session.add(traversal)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    zero_size = TicketInternalNoteAttachment(
        internal_note=note,
        uploaded_by=agent,
        original_filename="zero.pdf",
        storage_key="internal/cc/dd/" + "c" * 32,
        content_type="application/pdf",
        size_bytes=0,
        checksum_sha256="c" * 64,
    )
    db_session.add(zero_size)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    attachment_id = attachment.id
    db_session.delete(note)
    db_session.commit()
    assert (
        db_session.scalar(
            select(TicketInternalNoteAttachment).where(
                TicketInternalNoteAttachment.id == attachment_id
            )
        )
        is None
    )
