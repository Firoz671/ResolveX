import hashlib
import io
import json
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest
from datetime_utils import as_naive_utc
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.models import (
    Ticket,
    TicketAttachment,
    TicketCategory,
    TicketMessage,
    User,
    UserRole,
)
from app.services.attachment_storage import (
    AttachmentStorage,
    AttachmentStorageError,
    InvalidStorageKeyError,
)
from app.services.attachment_validation import sanitize_filename

PASSWORD = "StrongPass123!"

PUBLIC_ATTACHMENT_FIELDS = {
    "id",
    "ticket_id",
    "message_id",
    "original_filename",
    "content_type",
    "size_bytes",
    "created_at",
    "uploaded_by",
}
UPLOADER_FIELDS = {"id", "full_name", "role"}

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 24
GIF_BYTES = b"GIF89a" + b"\x00" * 24
WEBP_BYTES = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 24
TEXT_BYTES = b"hello\nworld\n"
CSV_BYTES = b"name,value\nalice,1\n"


def _make_office_document(extension: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        if extension == ".docx":
            archive.writestr("word/document.xml", "<w:document/>")
        else:
            archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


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


def _assign(client, admin_headers, ticket_id: int, agent_id: int) -> dict:
    response = client.patch(
        f"/api/v1/tickets/{ticket_id}/assign",
        json={"assigned_agent_id": agent_id},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _post_message(
    client, headers: dict[str, str], ticket_id: int, body: str = "A public update"
) -> dict:
    response = client.post(
        f"/api/v1/tickets/{ticket_id}/messages",
        json={"body": body},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _post_note(
    client, headers: dict[str, str], ticket_id: int, body: str = "Internal context"
) -> dict:
    response = client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes",
        json={"body": body},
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


def _stored_attachments(session_factory, ticket_id: int) -> list[TicketAttachment]:
    with session_factory() as db:
        return list(
            db.scalars(
                select(TicketAttachment).where(TicketAttachment.ticket_id == ticket_id)
            ).all()
        )


def _upload_public(
    client,
    headers: dict[str, str],
    ticket_id: int,
    filename: str,
    content: bytes,
    content_type: str = "application/octet-stream",
    message_id: int | None = None,
):
    data = {}
    if message_id is not None:
        data["message_id"] = str(message_id)
    return client.post(
        f"/api/v1/tickets/{ticket_id}/attachments",
        files={"file": (filename, content, content_type)},
        data=data,
        headers=headers,
    )


def _list_public(client, headers: dict[str, str], ticket_id: int, **params):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/attachments",
        params=params,
        headers=headers,
    )


def _download_public(client, headers: dict[str, str], ticket_id: int, attachment_id: int):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download",
        headers=headers,
    )


def _delete_public(client, headers: dict[str, str], ticket_id: int, attachment_id: int):
    return client.delete(
        f"/api/v1/tickets/{ticket_id}/attachments/{attachment_id}",
        headers=headers,
    )


@pytest.fixture()
def workspace(client, session_factory, attachment_storage):
    admin = _create_user(session_factory, UserRole.ADMIN, "admin@example.com")
    agent = _create_user(session_factory, UserRole.AGENT, "agent@example.com")
    other_agent = _create_user(session_factory, UserRole.AGENT, "other-agent@example.com")
    customer = _create_user(session_factory, UserRole.CUSTOMER, "customer@example.com")
    other_customer = _create_user(session_factory, UserRole.CUSTOMER, "other@example.com")
    category = _create_category(session_factory)

    admin_headers = _login(client, admin.email)
    agent_headers = _login(client, agent.email)
    other_agent_headers = _login(client, other_agent.email)
    customer_headers = _login(client, customer.email)
    other_customer_headers = _login(client, other_customer.email)

    ticket = _create_ticket(client, customer_headers, category.id)
    _assign(client, admin_headers, ticket["id"], agent.id)
    other_ticket = _create_ticket(
        client,
        other_customer_headers,
        category.id,
        title="Other customer ticket",
    )

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        attachment_storage=attachment_storage,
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
        ticket=ticket,
        other_ticket=other_ticket,
    )


def test_public_attachment_upload_list_download_delete_lifecycle(workspace):
    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "report.pdf",
        PDF_BYTES,
        "application/pdf",
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert set(data) == PUBLIC_ATTACHMENT_FIELDS
    assert set(data["uploaded_by"]) == UPLOADER_FIELDS
    assert data["ticket_id"] == workspace.ticket["id"]
    assert data["message_id"] is None
    assert data["original_filename"] == "report.pdf"
    assert data["content_type"] == "application/pdf"
    assert data["size_bytes"] == len(PDF_BYTES)
    assert data["uploaded_by"]["id"] == workspace.customer.id
    assert "storage_key" not in data
    assert "path" not in data
    assert "public/" not in json.dumps(data)

    attachment_id = data["id"]
    stored = _stored_attachments(workspace.session_factory, workspace.ticket["id"])
    assert len(stored) == 1
    assert stored[0].storage_key.startswith("public/")
    assert stored[0].checksum_sha256 == hashlib.sha256(PDF_BYTES).hexdigest()
    assert workspace.attachment_storage.exists(stored[0].storage_key, scope="public")

    listing = _list_public(workspace.client, workspace.customer_headers, workspace.ticket["id"])
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [attachment_id]

    download = _download_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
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
    assert "report.pdf" in download.headers["content-disposition"]
    assert "public/" not in download.text if download.text else True
    assert "public/" not in str(download.headers)

    deleted = _delete_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        attachment_id,
    )
    assert deleted.status_code == 204, deleted.text
    assert _stored_attachments(workspace.session_factory, workspace.ticket["id"]) == []
    assert not workspace.attachment_storage.exists(stored[0].storage_key, scope="public")
    empty = _list_public(workspace.client, workspace.customer_headers, workspace.ticket["id"])
    assert empty.status_code == 200
    assert empty.json() == []


def test_public_attachment_authorization_matrix(workspace):
    ticket_id = workspace.ticket["id"]

    other_customer = _upload_public(
        workspace.client,
        workspace.other_customer_headers,
        ticket_id,
        "blocked.pdf",
        PDF_BYTES,
    )
    assert other_customer.status_code == 404, other_customer.text

    other_agent = _upload_public(
        workspace.client,
        workspace.other_agent_headers,
        ticket_id,
        "blocked.pdf",
        PDF_BYTES,
    )
    assert other_agent.status_code == 404, other_agent.text

    customer_upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "customer.pdf",
        PDF_BYTES,
    )
    assert customer_upload.status_code == 201, customer_upload.text

    agent_upload = _upload_public(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        "agent.pdf",
        PDF_BYTES,
    )
    assert agent_upload.status_code == 201, agent_upload.text

    admin_upload = _upload_public(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        "admin.pdf",
        PDF_BYTES,
    )
    assert admin_upload.status_code == 201, admin_upload.text

    attachment_id = customer_upload.json()["id"]
    assert (
        _download_public(
            workspace.client,
            workspace.other_customer_headers,
            ticket_id,
            attachment_id,
        ).status_code
        == 404
    )
    assert (
        _download_public(
            workspace.client,
            workspace.other_agent_headers,
            ticket_id,
            attachment_id,
        ).status_code
        == 404
    )
    assert (
        _download_public(
            workspace.client, workspace.admin_headers, ticket_id, attachment_id
        ).status_code
        == 200
    )


def test_public_and_internal_attachments_are_isolated(workspace):
    ticket_id = workspace.ticket["id"]
    public = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "public.txt",
        TEXT_BYTES,
    )
    assert public.status_code == 201, public.text

    note = _post_note(workspace.client, workspace.agent_headers, ticket_id)
    internal = workspace.client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note['id']}/attachments",
        files={"file": ("secret.txt", TEXT_BYTES, "text/plain")},
        headers=workspace.agent_headers,
    )
    assert internal.status_code == 201, internal.text
    second_internal = workspace.client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note['id']}/attachments",
        files={"file": ("secret-2.txt", TEXT_BYTES, "text/plain")},
        headers=workspace.agent_headers,
    )
    assert second_internal.status_code == 201, second_internal.text
    # Separate tables have separate ID sequences. Use an internal ID that does
    # not exist in the public table to prove public routes cannot resolve it.
    internal_id = second_internal.json()["id"]
    public_id = public.json()["id"]

    public_list = _list_public(workspace.client, workspace.customer_headers, ticket_id)
    assert [item["id"] for item in public_list.json()] == [public_id]

    internal_list = workspace.client.get(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note['id']}/attachments",
        headers=workspace.agent_headers,
    )
    assert internal_list.status_code == 200
    assert [item["id"] for item in internal_list.json()] == [
        internal.json()["id"],
        internal_id,
    ]

    assert (
        _download_public(
            workspace.client,
            workspace.agent_headers,
            ticket_id,
            999_999,
        ).status_code
        == 404
    )
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket_id}/internal-notes/{note['id']}/attachments/999999/download",
            headers=workspace.agent_headers,
        ).status_code
        == 404
    )
    assert public_id != internal_id
    assert (
        workspace.client.get(
            f"/api/v1/tickets/{ticket_id}/internal-notes/{note['id']}/attachments",
            headers=workspace.customer_headers,
        ).status_code
        == 403
    )


def test_closed_ticket_public_upload_rejected_but_download_allowed(workspace):
    ticket_id = workspace.ticket["id"]
    uploaded = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "before-close.pdf",
        PDF_BYTES,
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]

    _set_ticket(workspace.session_factory, ticket_id, status="closed")

    blocked = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "after-close.pdf",
        PDF_BYTES,
    )
    assert blocked.status_code == 409, blocked.text

    download = _download_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        attachment_id,
    )
    assert download.status_code == 200
    deleted = _delete_public(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        attachment_id,
    )
    assert deleted.status_code == 409, deleted.text


def test_public_upload_updates_ticket_updated_at(workspace):
    old_updated_at = datetime(2020, 1, 1, 0, 0, 0)
    _set_ticket(workspace.session_factory, workspace.ticket["id"], updated_at=old_updated_at)

    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "timestamp.txt",
        TEXT_BYTES,
    )
    assert response.status_code == 201, response.text
    stored = _stored_ticket(workspace.session_factory, workspace.ticket["id"])
    assert as_naive_utc(stored.updated_at) > old_updated_at


def test_public_attachment_can_link_to_public_message(workspace):
    ticket_id = workspace.ticket["id"]
    message = _post_message(workspace.client, workspace.customer_headers, ticket_id)

    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "message.txt",
        TEXT_BYTES,
        message_id=message["id"],
    )
    assert response.status_code == 201, response.text
    assert response.json()["message_id"] == message["id"]

    filtered = _list_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        message_id=message["id"],
    )
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1

    other_message = _post_message(
        workspace.client,
        workspace.other_customer_headers,
        workspace.other_ticket["id"],
    )
    mismatch = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "mismatch.txt",
        TEXT_BYTES,
        message_id=other_message["id"],
    )
    assert mismatch.status_code == 404, mismatch.text

    missing = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "missing.txt",
        TEXT_BYTES,
        message_id=999_999,
    )
    assert missing.status_code == 404, missing.text


@pytest.mark.parametrize(
    ("filename", "content", "expected_status"),
    [
        ("empty.txt", b"", 422),
        ("payload.exe", b"MZ\x90\x00", 415),
        ("payload.dll", b"MZ\x90\x00", 415),
        ("payload.sh", b"#!/bin/sh\n", 415),
        ("page.html", b"<html><script>alert(1)</script></html>", 415),
        ("image.svg", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", 415),
        ("archive.zip", b"PK\x03\x04" + b"\x00" * 20, 415),
        ("macro.docm", b"PK\x03\x04" + b"\x00" * 20, 415),
        ("fake.docx", b"PK\x03\x04not-a-real-office-file", 415),
        ("pdf.exe", b"MZ\x90\x00", 415),
        ("mismatch.pdf", PNG_BYTES, 415),
        ("mismatch.png", PDF_BYTES, 415),
        ("html.txt", b"<!doctype html><html></html>", 415),
        ("binary.txt", b"\x00\x01\x02\xff", 415),
    ],
)
def test_public_upload_rejects_invalid_content(workspace, filename, content, expected_status):
    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        filename,
        content,
    )
    assert response.status_code == expected_status, response.text


def test_public_upload_rejects_oversized_file(workspace):
    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "large.pdf",
        b"%PDF-" + b"0" * (10 * 1024 * 1024),
    )
    assert response.status_code == 413, response.text
    assert "10485760-byte limit" in response.text


def test_public_upload_accepts_exact_size_limit(workspace):
    content = b"%PDF-" + b"0" * ((10 * 1024 * 1024) - len(b"%PDF-"))

    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "boundary.pdf",
        content,
    )

    assert response.status_code == 201, response.text
    assert response.json()["size_bytes"] == 10 * 1024 * 1024


def test_public_upload_rejects_one_byte_over_limit(workspace):
    content = b"%PDF-" + b"0" * ((10 * 1024 * 1024) - len(b"%PDF-") + 1)

    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "boundary.pdf",
        content,
    )

    assert response.status_code == 413, response.text
    assert "10485760-byte limit" in response.text


@pytest.mark.parametrize(
    ("filename", "content", "expected_type"),
    [
        ("document.pdf", PDF_BYTES, "application/pdf"),
        ("image.png", PNG_BYTES, "image/png"),
        ("image.jpg", JPEG_BYTES, "image/jpeg"),
        ("image.jpeg", JPEG_BYTES, "image/jpeg"),
        ("image.gif", GIF_BYTES, "image/gif"),
        ("image.webp", WEBP_BYTES, "image/webp"),
        ("notes.txt", TEXT_BYTES, "text/plain"),
        ("data.csv", CSV_BYTES, "text/csv"),
        (
            "document.docx",
            _make_office_document(".docx"),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        (
            "sheet.xlsx",
            _make_office_document(".xlsx"),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ],
)
def test_public_upload_accepts_allowed_types(workspace, filename, content, expected_type):
    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        filename,
        content,
    )
    assert response.status_code == 201, response.text
    assert response.json()["content_type"] == expected_type


def test_public_filename_traversal_and_header_injection_are_sanitized(workspace):
    response = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "../../private/report.pdf",
        PDF_BYTES,
    )
    assert response.status_code == 201, response.text
    assert response.json()["original_filename"] == "report.pdf"

    backslash = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "..\\..\\report.pdf",
        PDF_BYTES,
    )
    assert backslash.status_code == 201, backslash.text
    assert backslash.json()["original_filename"] == "report.pdf"

    injected = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "report\r\nX-Injected: yes.pdf",
        PDF_BYTES,
    )
    assert injected.status_code == 201, injected.text
    assert "\r" not in injected.json()["original_filename"]
    assert "\n" not in injected.json()["original_filename"]
    download = _download_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        injected.json()["id"],
    )
    assert download.status_code == 200
    assert all("\r" not in value and "\n" not in value for value in download.headers.values())

    bidi = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        "safe\u202egnp.pdf",
        PDF_BYTES,
    )
    assert bidi.status_code == 201, bidi.text
    assert "\u202e" not in bidi.json()["original_filename"]

    long_name = _upload_public(
        workspace.client,
        workspace.customer_headers,
        workspace.ticket["id"],
        ("a" * 300) + ".pdf",
        PDF_BYTES,
    )
    assert long_name.status_code == 201, long_name.text
    assert len(long_name.json()["original_filename"]) <= 255
    assert long_name.json()["original_filename"].endswith(".pdf")


def test_public_delete_requires_uploader_or_admin(workspace):
    ticket_id = workspace.ticket["id"]
    upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "owned-by-customer.pdf",
        PDF_BYTES,
    )
    attachment_id = upload.json()["id"]

    forbidden = _delete_public(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        attachment_id,
    )
    assert forbidden.status_code == 403, forbidden.text

    allowed = _delete_public(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        attachment_id,
    )
    assert allowed.status_code == 204, allowed.text


def test_public_delete_commits_metadata_before_file_cleanup(workspace, monkeypatch):
    ticket_id = workspace.ticket["id"]
    upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "cleanup-failure.pdf",
        PDF_BYTES,
    )
    assert upload.status_code == 201, upload.text
    attachment_id = upload.json()["id"]
    stored = _stored_attachments(workspace.session_factory, ticket_id)
    assert len(stored) == 1
    storage_key = stored[0].storage_key

    def fail_delete(key, scope=None):
        raise AttachmentStorageError("simulated cleanup failure")

    monkeypatch.setattr(workspace.attachment_storage, "delete_key", fail_delete)

    deleted = _delete_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        attachment_id,
    )
    assert deleted.status_code == 204, deleted.text
    assert _stored_attachments(workspace.session_factory, ticket_id) == []
    # The bytes may remain as an orphan, but the deleted metadata can never
    # reference or serve them again.
    assert workspace.attachment_storage.exists(storage_key, scope="public")


def test_public_attachment_mismatched_ticket_returns_404(workspace):
    ticket_id = workspace.ticket["id"]
    upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "ticket-one.pdf",
        PDF_BYTES,
    )
    attachment_id = upload.json()["id"]

    other_ticket_id = workspace.other_ticket["id"]
    # The other ticket belongs to another customer; even the owner of the
    # attachment gets 404 because the attachment is not linked to that ticket.
    response = _download_public(
        workspace.client,
        workspace.other_customer_headers,
        other_ticket_id,
        attachment_id,
    )
    assert response.status_code == 404

    # An admin can see both tickets, so the attachment/ticket mismatch itself
    # must produce 404 rather than resolving the attachment through its own
    # ticket.
    mismatch = _download_public(
        workspace.client,
        workspace.admin_headers,
        other_ticket_id,
        attachment_id,
    )
    assert mismatch.status_code == 404, mismatch.text


def test_attachment_database_constraints_and_ticket_cascade(db_session):
    customer = User(
        full_name="Constraint Customer",
        email="constraints@example.com",
        hashed_password="unused",
        role=UserRole.CUSTOMER.value,
    )
    category = TicketCategory(name="Constraints", description="Constraint tests")
    db_session.add_all([customer, category])
    db_session.commit()
    db_session.refresh(customer)
    db_session.refresh(category)

    ticket = Ticket(
        title="Constraint ticket",
        description="Constraint ticket description",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    db_session.refresh(ticket)

    message = TicketMessage(ticket=ticket, author=customer, body="Public message")
    db_session.add(message)
    db_session.commit()
    db_session.refresh(message)

    attachment = TicketAttachment(
        ticket=ticket,
        message=message,
        uploaded_by=customer,
        original_filename="constraint.pdf",
        storage_key="public/aa/bb/" + "a" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="a" * 64,
    )
    db_session.add(attachment)
    db_session.commit()
    db_session.refresh(attachment)
    assert attachment.ticket == ticket
    assert attachment.message == message
    assert attachment in ticket.attachments
    assert attachment in message.attachments
    assert attachment in customer.uploaded_ticket_attachments

    duplicate = TicketAttachment(
        ticket=ticket,
        uploaded_by=customer,
        original_filename="duplicate.pdf",
        storage_key=attachment.storage_key,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="b" * 64,
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    wrong_scope = TicketAttachment(
        ticket=ticket,
        uploaded_by=customer,
        original_filename="internal.pdf",
        storage_key="internal/aa/bb/" + "b" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="c" * 64,
    )
    db_session.add(wrong_scope)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    traversal = TicketAttachment(
        ticket=ticket,
        uploaded_by=customer,
        original_filename="traversal.pdf",
        storage_key="public/aa/../bb/" + "b" * 32,
        content_type="application/pdf",
        size_bytes=10,
        checksum_sha256="c" * 64,
    )
    db_session.add(traversal)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    zero_size = TicketAttachment(
        ticket=ticket,
        uploaded_by=customer,
        original_filename="zero.pdf",
        storage_key="public/cc/dd/" + "c" * 32,
        content_type="application/pdf",
        size_bytes=0,
        checksum_sha256="d" * 64,
    )
    db_session.add(zero_size)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    attachment_id = attachment.id
    db_session.delete(ticket)
    db_session.commit()
    assert (
        db_session.scalar(select(TicketAttachment).where(TicketAttachment.id == attachment_id))
        is None
    )


def test_storage_keys_and_paths_are_contained(tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    public_key = storage.new_key("public")
    internal_key = storage.new_key("internal")
    assert public_key.startswith("public/")
    assert internal_key.startswith("internal/")

    with pytest.raises(InvalidStorageKeyError):
        storage.resolve_key("../escape.pdf")
    with pytest.raises(InvalidStorageKeyError):
        storage.resolve_key(public_key, scope="internal")
    with pytest.raises(ValueError):
        storage.new_key("other")


def test_filename_sanitizer_strips_dangerous_content():
    assert sanitize_filename("../../report.pdf") == "report.pdf"
    assert sanitize_filename("..\\..\\report.pdf") == "report.pdf"
    assert "\r" not in sanitize_filename("a\r\nb.pdf")
    assert "\n" not in sanitize_filename("a\r\nb.pdf")
    assert "\u202e" not in sanitize_filename("a\u202eb.pdf")
    assert sanitize_filename("..") == "attachment"
    assert sanitize_filename("..／..／report.pdf") == "report.pdf"
    assert "/" not in sanitize_filename("safe／name.pdf")
    assert "\\" not in sanitize_filename("safe＼name.pdf")
    assert len(sanitize_filename(("x" * 500) + ".pdf")) <= 255
