import asyncio
import io
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.api.deps as deps_module
import app.services.supabase_attachment_storage as supabase_module
from app.api.deps import close_attachment_storage, get_attachment_storage
from app.api.v1.endpoints.tickets import _attachment_download_response
from app.core.config import Settings
from app.core.security import hash_password
from app.main import app
from app.models import (
    Ticket,
    TicketActivity,
    TicketAttachment,
    TicketCategory,
    TicketInternalNoteAttachment,
    TicketNotification,
    User,
    UserRole,
)
from app.services import ticket_attachment as ticket_attachment_service
from app.services import ticket_internal_note_attachment as internal_attachment_service
from app.services.attachment_storage import (
    AttachmentDownload,
    AttachmentStorage,
    AttachmentStorageError,
)
from app.services.supabase_attachment_storage import SupabaseAttachmentStorage

PASSWORD = "StrongPass123!"
TEST_SECRET_KEY = "test-only-0123456789abcdef0123456789abcdef"

SUPABASE_BUCKET = "resolvex-test-attachments"
SUPABASE_ACCESS_KEY = "test-access-key-id"
SUPABASE_SECRET_KEY = "test-supabase-credential-value"
SUPABASE_ENDPOINT = "https://test-project-ref.storage.supabase.co/storage/v1/s3"
SUPABASE_REGION = "ap-northeast-1"
SENSITIVE_SDK_MESSAGE = "sensitive-sdk-message access-secret-value"

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"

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
INTERNAL_ATTACHMENT_FIELDS = {
    "id",
    "internal_note_id",
    "original_filename",
    "content_type",
    "size_bytes",
    "created_at",
    "uploaded_by",
}


class TrackingStream(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        super().close()


def _client_error(
    code: str = "AccessDenied",
    *,
    status: int = 403,
    message: str = SENSITIVE_SDK_MESSAGE,
    operation: str = "S3Operation",
) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        operation,
    )


class FakeSupabaseClient:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.failures: dict[str, BaseException] = {}
        self.put_calls: list[dict[str, Any]] = []
        self.put_bodies: list[Any] = []
        self.get_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []
        self.streams: list[TrackingStream] = []
        self.close_calls = 0

    def _raise_if_failed(self, operation: str) -> None:
        failure = self.failures.get(operation)
        if failure is not None:
            raise failure

    def close(self) -> None:
        self.close_calls += 1

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.put_calls.append(kwargs)
        self._raise_if_failed("put_object")
        body = kwargs["Body"]
        self.put_bodies.append(body)
        payload = body.read()
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = payload
        return {}

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.get_calls.append(kwargs)
        self._raise_if_failed("get_object")
        key = (kwargs["Bucket"], kwargs["Key"])
        payload = self.objects.get(key)
        if payload is None:
            raise _client_error("NoSuchKey", status=404, operation="GetObject")
        stream = TrackingStream(payload)
        self.streams.append(stream)
        return {"Body": stream, "ContentLength": len(payload)}

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.delete_calls.append(kwargs)
        self._raise_if_failed("delete_object")
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)
        return {}

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self._raise_if_failed("head_object")
        key = (kwargs["Bucket"], kwargs["Key"])
        payload = self.objects.get(key)
        if payload is None:
            raise _client_error("404", status=404, operation="HeadObject")
        return {"ContentLength": len(payload)}


@pytest.fixture(autouse=True)
def reset_supabase_storage_singleton():
    close_attachment_storage()
    yield
    close_attachment_storage()


def _supabase_settings(
    *,
    bucket: str = SUPABASE_BUCKET,
    endpoint: str = SUPABASE_ENDPOINT,
    region: str = SUPABASE_REGION,
) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        secret_key=TEST_SECRET_KEY,
        database_url="sqlite://",
        attachment_storage_backend="supabase",
        supabase_storage_bucket_name=bucket,
        supabase_storage_access_key_id=SUPABASE_ACCESS_KEY,
        supabase_storage_secret_access_key=SUPABASE_SECRET_KEY,
        supabase_storage_endpoint_url=endpoint,
        supabase_storage_region=region,
    )


def _configure_supabase_backend(
    monkeypatch: pytest.MonkeyPatch,
    fake_client: FakeSupabaseClient,
) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []

    def fake_boto3_client(service_name: str, **kwargs: Any) -> FakeSupabaseClient:
        created.append({"service_name": service_name, **kwargs})
        return fake_client

    monkeypatch.setattr(supabase_module.boto3, "client", fake_boto3_client)
    monkeypatch.setattr(deps_module, "settings", _supabase_settings())
    app.dependency_overrides.pop(get_attachment_storage, None)
    return created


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
            is_active=True,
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


@pytest.fixture()
def supabase_workspace(client, session_factory):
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
    note = _post_note(client, agent_headers, ticket["id"])

    return SimpleNamespace(
        client=client,
        session_factory=session_factory,
        admin=admin,
        agent=agent,
        other_agent=other_agent,
        customer=customer,
        admin_headers=admin_headers,
        agent_headers=agent_headers,
        other_agent_headers=other_agent_headers,
        customer_headers=customer_headers,
        ticket=ticket,
        note=note,
    )


def _upload_public(
    client,
    headers: dict[str, str],
    ticket_id: int,
    filename: str = "report.pdf",
    content: bytes = PDF_BYTES,
    content_type: str = "application/pdf",
):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/attachments",
        files={"file": (filename, content, content_type)},
        headers=headers,
    )


def _upload_internal(
    client,
    headers: dict[str, str],
    ticket_id: int,
    note_id: int,
    filename: str = "private.pdf",
    content: bytes = PDF_BYTES,
    content_type: str = "application/pdf",
):
    return client.post(
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments",
        files={"file": (filename, content, content_type)},
        headers=headers,
    )


def _download_public(client, headers: dict[str, str], ticket_id: int, attachment_id: int):
    return client.get(
        f"/api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download",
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
        f"/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/"
        f"{attachment_id}/download",
        headers=headers,
    )


def _delete_public(client, headers: dict[str, str], ticket_id: int, attachment_id: int):
    return client.delete(
        f"/api/v1/tickets/{ticket_id}/attachments/{attachment_id}",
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


def _upload_for_scope(workspace, scope: str, headers: dict[str, str]):
    if scope == "public":
        return _upload_public(
            workspace.client,
            headers,
            workspace.ticket["id"],
        )
    return _upload_internal(
        workspace.client,
        headers,
        workspace.ticket["id"],
        workspace.note["id"],
    )


def _download_for_scope(
    workspace,
    scope: str,
    headers: dict[str, str],
    attachment_id: int,
):
    if scope == "public":
        return _download_public(
            workspace.client,
            headers,
            workspace.ticket["id"],
            attachment_id,
        )
    return _download_internal(
        workspace.client,
        headers,
        workspace.ticket["id"],
        workspace.note["id"],
        attachment_id,
    )


def _delete_for_scope(
    workspace,
    scope: str,
    headers: dict[str, str],
    attachment_id: int,
):
    if scope == "public":
        return _delete_public(
            workspace.client,
            headers,
            workspace.ticket["id"],
            attachment_id,
        )
    return _delete_internal(
        workspace.client,
        headers,
        workspace.ticket["id"],
        workspace.note["id"],
        attachment_id,
    )


def _stored_attachments(session_factory, workspace, scope: str) -> list[Any]:
    with session_factory() as db:
        if scope == "public":
            return list(
                db.scalars(
                    select(TicketAttachment).where(
                        TicketAttachment.ticket_id == workspace.ticket["id"]
                    )
                ).all()
            )
        return list(
            db.scalars(
                select(TicketInternalNoteAttachment).where(
                    TicketInternalNoteAttachment.internal_note_id == workspace.note["id"]
                )
            ).all()
        )


def _activity_count(
    session_factory,
    ticket_id: int,
    event_type: str,
) -> int:
    with session_factory() as db:
        return (
            db.scalar(
                select(func.count())
                .select_from(TicketActivity)
                .where(
                    TicketActivity.ticket_id == ticket_id,
                    TicketActivity.event_type == event_type,
                )
            )
            or 0
        )


def _notification_count(session_factory, activity_id: int) -> int:
    with session_factory() as db:
        return (
            db.scalar(
                select(func.count())
                .select_from(TicketNotification)
                .where(TicketNotification.activity_id == activity_id)
            )
            or 0
        )


def _assert_download_headers(
    response,
    *,
    content_type: str = "application/pdf",
    content_length: int = len(PDF_BYTES),
    filename: str = "report.pdf",
) -> None:
    assert response.headers["content-type"] == content_type
    assert response.headers["content-length"] == str(content_length)
    assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
    assert len(response.headers.get_list("content-length")) == 1
    assert len(response.headers.get_list("content-disposition")) == 1
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert len(response.headers.get_list("x-content-type-options")) == 1


def test_get_attachment_storage_selects_local_and_reuses_supabase_instance(monkeypatch, tmp_path):
    local_settings = Settings(
        _env_file=None,
        environment="test",
        secret_key=TEST_SECRET_KEY,
        database_url="sqlite://",
        attachment_storage_backend="local",
        attachment_storage_dir=str(tmp_path / "attachments"),
    )
    monkeypatch.setattr(deps_module, "settings", local_settings)

    local_storage = get_attachment_storage()

    assert isinstance(local_storage, AttachmentStorage)
    assert not isinstance(local_storage, SupabaseAttachmentStorage)
    assert local_storage.root == (tmp_path / "attachments").resolve()

    fake_client = FakeSupabaseClient()
    created = _configure_supabase_backend(monkeypatch, fake_client)

    first = get_attachment_storage()
    second = get_attachment_storage()

    assert isinstance(first, SupabaseAttachmentStorage)
    assert second is first
    assert first.bucket_name == SUPABASE_BUCKET
    assert first.region == SUPABASE_REGION
    assert len(created) == 1
    assert created[0]["service_name"] == "s3"
    assert created[0]["endpoint_url"] == SUPABASE_ENDPOINT
    assert created[0]["region_name"] == SUPABASE_REGION

    close_attachment_storage()
    assert fake_client.close_calls == 1

    third = get_attachment_storage()
    assert third is not first
    assert len(created) == 2

    close_attachment_storage()
    close_attachment_storage()
    assert fake_client.close_calls == 2


def test_get_attachment_storage_recreates_supabase_instance_when_settings_change(monkeypatch):
    fake_client = FakeSupabaseClient()
    created = _configure_supabase_backend(monkeypatch, fake_client)
    first = get_attachment_storage()

    monkeypatch.setattr(deps_module, "settings", _supabase_settings(bucket="other-bucket"))
    second = get_attachment_storage()

    assert second is not first
    assert isinstance(second, SupabaseAttachmentStorage)
    assert second.bucket_name == "other-bucket"
    assert fake_client.close_calls == 1
    assert len(created) == 2

    monkeypatch.setattr(deps_module, "settings", _supabase_settings(region="eu-central-1"))
    third = get_attachment_storage()

    assert third is not second
    assert third.region == "eu-central-1"
    assert fake_client.close_calls == 2
    assert len(created) == 3

    alternate_endpoint = "https://other-project-ref.storage.supabase.co/storage/v1/s3"
    monkeypatch.setattr(
        deps_module,
        "settings",
        _supabase_settings(endpoint=alternate_endpoint),
    )
    fourth = get_attachment_storage()

    assert fourth is not third
    assert fourth.endpoint_url == alternate_endpoint
    assert fake_client.close_calls == 3
    assert len(created) == 4


def test_get_attachment_storage_supabase_initialization_failure_is_generic(
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
):
    monkeypatch.setattr(deps_module, "settings", _supabase_settings())

    def fail_from_settings(cls, settings, *, client=None):
        raise RuntimeError(SENSITIVE_SDK_MESSAGE)

    monkeypatch.setattr(
        deps_module.SupabaseAttachmentStorage,
        "from_settings",
        classmethod(fail_from_settings),
    )

    with caplog.at_level(logging.ERROR, logger="app.api.deps"):
        with pytest.raises(HTTPException) as exc_info:
            get_attachment_storage()

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "Attachment storage is unavailable"
    assert SENSITIVE_SDK_MESSAGE not in str(exc_info.value)
    assert SENSITIVE_SDK_MESSAGE not in caplog.text
    assert SUPABASE_SECRET_KEY not in caplog.text


def test_supabase_storage_close_closes_underlying_client_once():
    fake_client = FakeSupabaseClient()
    storage = SupabaseAttachmentStorage(bucket_name=SUPABASE_BUCKET, client=fake_client)
    temp_path = storage.temp_path()
    temp_path.write_bytes(PDF_BYTES)

    storage.close()
    storage.close()

    assert fake_client.close_calls == 1
    assert not temp_path.exists()
    assert not temp_path.parent.exists()


def test_supabase_public_attachment_lifecycle_headers_and_stream_cleanup(
    supabase_workspace,
    monkeypatch,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    created = _configure_supabase_backend(monkeypatch, fake_client)
    ticket_id = workspace.ticket["id"]

    upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        "report.pdf",
        PDF_BYTES,
    )

    assert upload.status_code == 201, upload.text
    data = upload.json()
    assert set(data) == PUBLIC_ATTACHMENT_FIELDS
    assert data["ticket_id"] == ticket_id
    assert data["original_filename"] == "report.pdf"
    assert data["content_type"] == "application/pdf"
    assert data["size_bytes"] == len(PDF_BYTES)
    assert "public/" not in upload.text
    assert SUPABASE_BUCKET not in upload.text
    assert SUPABASE_ACCESS_KEY not in upload.text
    assert SUPABASE_SECRET_KEY not in upload.text

    stored = _stored_attachments(workspace.session_factory, workspace, "public")
    assert len(stored) == 1
    storage_key = stored[0].storage_key
    assert storage_key.startswith("public/")
    assert "storage_key" not in data
    assert "path" not in data
    assert storage_key not in upload.text
    assert fake_client.objects[(SUPABASE_BUCKET, storage_key)] == PDF_BYTES
    assert len(fake_client.put_calls) == 1
    call = fake_client.put_calls[0]
    assert call["Bucket"] == SUPABASE_BUCKET
    assert call["Key"] == storage_key
    assert call["ContentLength"] == len(PDF_BYTES)
    assert "ACL" not in call
    assert fake_client.put_bodies[0].closed
    assert len(created) == 1

    with workspace.session_factory() as db:
        upload_activity = db.scalar(
            select(TicketActivity).where(
                TicketActivity.ticket_id == ticket_id,
                TicketActivity.event_type == "public_attachment_uploaded",
            )
        )
    assert upload_activity is not None
    assert upload_activity.details == {
        "attachment_id": data["id"],
        "message_id": None,
    }
    assert _notification_count(workspace.session_factory, upload_activity.id) == 1
    notifications_before_delete = _notification_count(
        workspace.session_factory,
        upload_activity.id,
    )

    download = _download_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        data["id"],
    )

    assert download.status_code == 200, download.text
    assert download.content == PDF_BYTES
    _assert_download_headers(download)
    assert storage_key not in str(download.headers)
    assert SUPABASE_BUCKET not in str(download.headers)
    assert "public/" not in str(download.headers)
    assert fake_client.get_calls == [{"Bucket": SUPABASE_BUCKET, "Key": storage_key}]
    stream = fake_client.streams[-1]
    assert stream.closed
    assert stream.close_calls == 1
    assert len(created) == 1

    deleted = _delete_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        data["id"],
    )

    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert _stored_attachments(workspace.session_factory, workspace, "public") == []
    assert (SUPABASE_BUCKET, storage_key) not in fake_client.objects
    assert fake_client.delete_calls == [{"Bucket": SUPABASE_BUCKET, "Key": storage_key}]
    assert _activity_count(workspace.session_factory, ticket_id, "public_attachment_deleted") == 1
    assert (
        _notification_count(workspace.session_factory, upload_activity.id)
        == notifications_before_delete
    )


def test_supabase_internal_attachment_lifecycle_headers_and_stream_cleanup(
    supabase_workspace,
    monkeypatch,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    created = _configure_supabase_backend(monkeypatch, fake_client)
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]

    upload = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        "private.pdf",
        PDF_BYTES,
    )

    assert upload.status_code == 201, upload.text
    data = upload.json()
    assert set(data) == INTERNAL_ATTACHMENT_FIELDS
    assert data["internal_note_id"] == note_id
    assert data["original_filename"] == "private.pdf"
    assert data["content_type"] == "application/pdf"
    assert data["size_bytes"] == len(PDF_BYTES)
    assert "internal/" not in upload.text
    assert "storage_key" not in data
    assert "path" not in data
    assert SUPABASE_BUCKET not in upload.text

    stored = _stored_attachments(workspace.session_factory, workspace, "internal")
    assert len(stored) == 1
    storage_key = stored[0].storage_key
    assert storage_key.startswith("internal/")
    assert storage_key not in upload.text
    assert fake_client.objects[(SUPABASE_BUCKET, storage_key)] == PDF_BYTES
    assert fake_client.put_bodies[0].closed
    assert (
        _activity_count(workspace.session_factory, ticket_id, "internal_attachment_uploaded") == 1
    )

    download = _download_internal(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        note_id,
        data["id"],
    )

    assert download.status_code == 200, download.text
    assert download.content == PDF_BYTES
    _assert_download_headers(download, filename="private.pdf")
    assert storage_key not in str(download.headers)
    assert SUPABASE_BUCKET not in str(download.headers)
    assert "internal/" not in str(download.headers)
    assert fake_client.get_calls == [{"Bucket": SUPABASE_BUCKET, "Key": storage_key}]
    stream = fake_client.streams[-1]
    assert stream.closed
    assert stream.close_calls == 1
    assert len(created) == 1

    deleted = _delete_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        data["id"],
    )

    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert _stored_attachments(workspace.session_factory, workspace, "internal") == []
    assert (SUPABASE_BUCKET, storage_key) not in fake_client.objects
    assert fake_client.delete_calls == [{"Bucket": SUPABASE_BUCKET, "Key": storage_key}]
    assert _activity_count(workspace.session_factory, ticket_id, "internal_attachment_deleted") == 1


def test_supabase_attachment_authorization_public_and_internal(supabase_workspace, monkeypatch):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    ticket_id = workspace.ticket["id"]
    note_id = workspace.note["id"]

    denied_public_upload = _upload_public(
        workspace.client,
        workspace.other_agent_headers,
        ticket_id,
    )
    assert denied_public_upload.status_code == 404
    assert fake_client.put_calls == []

    public_upload = _upload_public(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
    )
    assert public_upload.status_code == 201, public_upload.text
    public_id = public_upload.json()["id"]

    denied_public_download = _download_public(
        workspace.client,
        workspace.other_agent_headers,
        ticket_id,
        public_id,
    )
    assert denied_public_download.status_code == 404
    assert fake_client.get_calls == []

    allowed_public_download = _download_public(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        public_id,
    )
    assert allowed_public_download.status_code == 200, allowed_public_download.text
    assert allowed_public_download.content == PDF_BYTES
    assert len(fake_client.get_calls) == 1

    forbidden_public_delete = _delete_public(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        public_id,
    )
    assert forbidden_public_delete.status_code == 403
    assert fake_client.delete_calls == []

    allowed_public_delete = _delete_public(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        public_id,
    )
    assert allowed_public_delete.status_code == 204, allowed_public_delete.text
    assert len(fake_client.delete_calls) == 1

    denied_internal_upload_customer = _upload_internal(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        note_id,
    )
    assert denied_internal_upload_customer.status_code == 403
    denied_internal_upload_other = _upload_internal(
        workspace.client,
        workspace.other_agent_headers,
        ticket_id,
        note_id,
    )
    assert denied_internal_upload_other.status_code == 404
    assert len(fake_client.put_calls) == 1

    internal_upload = _upload_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
    )
    assert internal_upload.status_code == 201, internal_upload.text
    internal_id = internal_upload.json()["id"]

    denied_internal_download_customer = _download_internal(
        workspace.client,
        workspace.customer_headers,
        ticket_id,
        note_id,
        internal_id,
    )
    assert denied_internal_download_customer.status_code == 403
    denied_internal_download_other = _download_internal(
        workspace.client,
        workspace.other_agent_headers,
        ticket_id,
        note_id,
        internal_id,
    )
    assert denied_internal_download_other.status_code == 404
    assert len(fake_client.get_calls) == 1

    admin_internal_upload = _upload_internal(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        note_id,
    )
    assert admin_internal_upload.status_code == 201, admin_internal_upload.text
    admin_internal_id = admin_internal_upload.json()["id"]
    forbidden_internal_delete = _delete_internal(
        workspace.client,
        workspace.agent_headers,
        ticket_id,
        note_id,
        admin_internal_id,
    )
    assert forbidden_internal_delete.status_code == 403
    assert len(fake_client.delete_calls) == 1

    admin_internal_delete = _delete_internal(
        workspace.client,
        workspace.admin_headers,
        ticket_id,
        note_id,
        admin_internal_id,
    )
    assert admin_internal_delete.status_code == 204, admin_internal_delete.text
    assert len(fake_client.delete_calls) == 2


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_supabase_upload_failure_returns_generic_error_and_creates_no_metadata(
    supabase_workspace,
    monkeypatch,
    scope: str,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    fake_client.failures["put_object"] = _client_error(
        "AccessDenied",
        status=403,
        operation="PutObject",
    )
    headers = workspace.customer_headers if scope == "public" else workspace.agent_headers

    response = _upload_for_scope(workspace, scope, headers)

    assert response.status_code == 500, response.text
    assert response.json() == {"detail": "Attachment storage is unavailable"}
    assert _stored_attachments(workspace.session_factory, workspace, scope) == []
    event_type = f"{scope}_attachment_uploaded"
    assert _activity_count(workspace.session_factory, workspace.ticket["id"], event_type) == 0
    assert fake_client.objects == {}
    assert len(fake_client.put_calls) == 1
    storage_key = fake_client.put_calls[0]["Key"]
    for sensitive in (
        SENSITIVE_SDK_MESSAGE,
        SUPABASE_ACCESS_KEY,
        SUPABASE_SECRET_KEY,
        SUPABASE_BUCKET,
        SUPABASE_ENDPOINT,
        storage_key,
        f"{scope}/",
    ):
        assert sensitive not in response.text
        assert sensitive not in str(response.headers)
    storage = get_attachment_storage()
    assert isinstance(storage, SupabaseAttachmentStorage)
    assert list(storage.temp_dir.iterdir()) == []


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_supabase_missing_or_failed_download_returns_generic_error_and_hides_sdk_details(
    supabase_workspace,
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    scope: str,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    upload_headers = workspace.customer_headers if scope == "public" else workspace.agent_headers
    upload = _upload_for_scope(workspace, scope, upload_headers)
    assert upload.status_code == 201, upload.text
    attachment_id = upload.json()["id"]
    stored = _stored_attachments(workspace.session_factory, workspace, scope)
    assert len(stored) == 1
    storage_key = stored[0].storage_key
    fake_client.objects.pop((SUPABASE_BUCKET, storage_key))
    caplog.clear()

    missing_response = _download_for_scope(
        workspace,
        scope,
        upload_headers,
        attachment_id,
    )

    assert missing_response.status_code == 500, missing_response.text
    assert missing_response.json() == {"detail": "Attachment storage is unavailable"}
    for sensitive in (
        SENSITIVE_SDK_MESSAGE,
        SUPABASE_ACCESS_KEY,
        SUPABASE_SECRET_KEY,
        SUPABASE_BUCKET,
        SUPABASE_ENDPOINT,
        storage_key,
        f"{scope}/",
    ):
        assert sensitive not in missing_response.text
        assert sensitive not in str(missing_response.headers)
    assert len(fake_client.streams) == 0
    assert len(_stored_attachments(workspace.session_factory, workspace, scope)) == 1

    fake_client.failures["get_object"] = _client_error(
        "AccessDenied",
        status=403,
        operation="GetObject",
    )
    failed_response = _download_for_scope(
        workspace,
        scope,
        upload_headers,
        attachment_id,
    )

    assert failed_response.status_code == 500, failed_response.text
    assert failed_response.json() == {"detail": "Attachment storage is unavailable"}
    assert len(fake_client.streams) == 0
    assert len(_stored_attachments(workspace.session_factory, workspace, scope)) == 1
    for sensitive in (
        SENSITIVE_SDK_MESSAGE,
        SUPABASE_ACCESS_KEY,
        SUPABASE_SECRET_KEY,
        SUPABASE_BUCKET,
        SUPABASE_ENDPOINT,
        storage_key,
    ):
        assert sensitive not in failed_response.text
        assert sensitive not in str(failed_response.headers)
        assert sensitive not in caplog.text
    assert storage_key not in caplog.text


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_supabase_upload_commit_failure_rolls_back_and_removes_stored_object(
    supabase_workspace,
    monkeypatch,
    scope: str,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    storage = get_attachment_storage()
    ticket_before = None
    db = workspace.session_factory()
    try:
        ticket = db.get(Ticket, workspace.ticket["id"])
        if scope == "public":
            actor = db.get(User, workspace.customer.id)
            ticket_before = ticket.updated_at
            note_id = None
        else:
            actor = db.get(User, workspace.agent.id)
            note_id = workspace.note["id"]

        def fail_commit(_self: Session) -> None:
            raise RuntimeError("simulated commit failure")

        upload = UploadFile(filename="report.pdf", file=io.BytesIO(PDF_BYTES))
        with monkeypatch.context() as patch:
            patch.setattr(Session, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="simulated commit failure"):
                if scope == "public":
                    ticket_attachment_service.create_attachment(
                        db,
                        workspace.ticket["id"],
                        upload,
                        actor,
                        storage,
                    )
                else:
                    internal_attachment_service.create_internal_note_attachment(
                        db,
                        workspace.ticket["id"],
                        note_id,
                        upload,
                        actor,
                        storage,
                    )
    finally:
        db.close()

    assert _stored_attachments(workspace.session_factory, workspace, scope) == []
    assert (
        _activity_count(
            workspace.session_factory,
            workspace.ticket["id"],
            f"{scope}_attachment_uploaded",
        )
        == 0
    )
    assert fake_client.objects == {}
    assert len(fake_client.put_calls) == 1
    assert fake_client.put_bodies[0].closed
    assert fake_client.delete_calls == [
        {"Bucket": SUPABASE_BUCKET, "Key": fake_client.put_calls[0]["Key"]}
    ]
    if scope == "public":
        with workspace.session_factory() as check_db:
            ticket_after = check_db.get(Ticket, workspace.ticket["id"])
            assert ticket_after.updated_at == ticket_before


def test_supabase_commit_failure_cleanup_failure_keeps_original_error(
    supabase_workspace,
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    storage = get_attachment_storage()
    fake_client.failures["delete_object"] = _client_error(
        "AccessDenied",
        status=403,
        operation="DeleteObject",
    )
    db = workspace.session_factory()
    caplog.clear()
    try:
        actor = db.get(User, workspace.customer.id)

        def fail_commit(_self: Session) -> None:
            raise RuntimeError("simulated commit failure")

        upload = UploadFile(filename="report.pdf", file=io.BytesIO(PDF_BYTES))
        with monkeypatch.context() as patch:
            patch.setattr(Session, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="simulated commit failure"):
                ticket_attachment_service.create_attachment(
                    db,
                    workspace.ticket["id"],
                    upload,
                    actor,
                    storage,
                )
    finally:
        db.close()

    storage_key = fake_client.put_calls[0]["Key"]
    assert _stored_attachments(workspace.session_factory, workspace, "public") == []
    assert fake_client.objects[(SUPABASE_BUCKET, storage_key)] == PDF_BYTES
    assert len(fake_client.delete_calls) == 1
    for sensitive in (
        SENSITIVE_SDK_MESSAGE,
        SUPABASE_ACCESS_KEY,
        SUPABASE_SECRET_KEY,
        SUPABASE_BUCKET,
        SUPABASE_ENDPOINT,
        storage_key,
    ):
        assert sensitive not in caplog.text


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_supabase_post_commit_delete_failure_returns_204_and_metadata_stays_deleted(
    supabase_workspace,
    monkeypatch,
    caplog: pytest.LogCaptureFixture,
    scope: str,
):
    workspace = supabase_workspace
    fake_client = FakeSupabaseClient()
    _configure_supabase_backend(monkeypatch, fake_client)
    headers = workspace.customer_headers if scope == "public" else workspace.agent_headers
    upload = _upload_for_scope(workspace, scope, headers)
    assert upload.status_code == 201, upload.text
    attachment_id = upload.json()["id"]
    stored = _stored_attachments(workspace.session_factory, workspace, scope)
    assert len(stored) == 1
    storage_key = stored[0].storage_key
    fake_client.failures["delete_object"] = _client_error(
        "AccessDenied",
        status=403,
        operation="DeleteObject",
    )
    caplog.clear()

    deleted = _delete_for_scope(workspace, scope, headers, attachment_id)

    assert deleted.status_code == 204, deleted.text
    assert deleted.content == b""
    assert _stored_attachments(workspace.session_factory, workspace, scope) == []
    assert fake_client.objects[(SUPABASE_BUCKET, storage_key)] == PDF_BYTES
    assert fake_client.delete_calls == [{"Bucket": SUPABASE_BUCKET, "Key": storage_key}]
    assert (
        _activity_count(
            workspace.session_factory,
            workspace.ticket["id"],
            f"{scope}_attachment_deleted",
        )
        == 1
    )
    for sensitive in (
        SENSITIVE_SDK_MESSAGE,
        SUPABASE_ACCESS_KEY,
        SUPABASE_SECRET_KEY,
        SUPABASE_BUCKET,
        SUPABASE_ENDPOINT,
        storage_key,
    ):
        assert sensitive not in deleted.text
        assert sensitive not in str(deleted.headers)
        assert sensitive not in caplog.text
    assert storage_key not in caplog.text


def test_streaming_download_closes_when_client_disconnects():
    payload = b"%PDF-" + b"x" * (128 * 1024)
    stream = TrackingStream(payload)
    download = AttachmentDownload(stream=stream, content_length=len(payload))
    attachment = SimpleNamespace(
        content_type="application/pdf",
        original_filename="report.pdf",
    )
    response = _attachment_download_response(attachment, download)
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    }
    asyncio.run(response(scope, receive, send))

    assert stream.closed
    assert stream.close_calls == 1
    download.close()
    assert stream.close_calls == 1


def test_streaming_download_sanitizes_midstream_failure_and_closes(
    caplog: pytest.LogCaptureFixture,
):
    storage_key = f"public/aa/bb/{'a' * 32}"
    sensitive_error = (
        f"sensitive-midstream-error bucket={SUPABASE_BUCKET} "
        f"key={storage_key} secret={SUPABASE_SECRET_KEY}"
    )

    class FailingStream:
        def __init__(self) -> None:
            self.close_calls = 0

        def read(self, size: int) -> bytes:
            raise RuntimeError(sensitive_error)

        def close(self) -> None:
            self.close_calls += 1

    stream = FailingStream()
    download = AttachmentDownload(stream=stream, content_length=len(PDF_BYTES))
    attachment = SimpleNamespace(
        content_type="application/pdf",
        original_filename="report.pdf",
    )
    response = _attachment_download_response(attachment, download)
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    }

    with caplog.at_level(logging.WARNING, logger="app.api.v1.endpoints.tickets"):
        with pytest.raises(AttachmentStorageError) as exc_info:
            asyncio.run(response(scope, receive, send))

    assert type(exc_info.value) is AttachmentStorageError
    assert str(exc_info.value) == "Stored attachment is unavailable"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert stream.close_calls == 1
    assert [message["type"] for message in messages] == ["http.response.start"]
    assert messages[0]["status"] == 200
    assert "RuntimeError" in caplog.text
    for sensitive in (sensitive_error, SUPABASE_BUCKET, SUPABASE_SECRET_KEY, storage_key):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in repr(exc_info.value)
        assert sensitive not in caplog.text
        assert sensitive not in str(messages)
