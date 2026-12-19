import hashlib
import io
import logging
import os
import re
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError
from pydantic import SecretStr

from app.services.attachment_storage import (
    AttachmentDownload,
    AttachmentStorageBackend,
    AttachmentStorageError,
    InvalidStorageKeyError,
)
from app.services.attachment_validation import AttachmentContentMismatchError, store_upload
from app.services.supabase_attachment_storage import SupabaseAttachmentStorage

BUCKET = "resolvex-test-attachments"
ACCESS_KEY = "test-access-key-id"
SECRET_KEY = "test-secret-access-key-value"
ENDPOINT = "https://test-project-ref.storage.supabase.co/storage/v1/s3"
REGION = "ap-northeast-1"
SENSITIVE_ERROR_TEXT = "sensitive-sdk-message access-secret-value"


class TrackingStream(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        super().close()


class CloseFailingStream:
    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        raise RuntimeError(SENSITIVE_ERROR_TEXT)


def _client_error(
    code: str = "AccessDenied",
    *,
    status: int = 403,
    message: str = SENSITIVE_ERROR_TEXT,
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
        self.head_calls: list[dict[str, Any]] = []
        self.get_response: Any = None

    def _raise_if_failed(self, operation: str) -> None:
        failure = self.failures.get(operation)
        if failure is not None:
            raise failure

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.put_calls.append(kwargs)
        self._raise_if_failed("put_object")
        body = kwargs["Body"]
        self.put_bodies.append(body)
        payload = body.read()
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = payload
        return {}

    def get_object(self, **kwargs: Any) -> Any:
        self.get_calls.append(kwargs)
        self._raise_if_failed("get_object")
        if self.get_response is not None:
            return self.get_response
        key = (kwargs["Bucket"], kwargs["Key"])
        payload = self.objects.get(key)
        if payload is None:
            raise _client_error("NoSuchKey", status=404, operation="GetObject")
        return {
            "Body": TrackingStream(payload),
            "ContentLength": len(payload),
        }

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.delete_calls.append(kwargs)
        self._raise_if_failed("delete_object")
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)
        return {}

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self.head_calls.append(kwargs)
        self._raise_if_failed("head_object")
        key = (kwargs["Bucket"], kwargs["Key"])
        payload = self.objects.get(key)
        if payload is None:
            raise _client_error("404", status=404, operation="HeadObject")
        return {"ContentLength": len(payload)}


@pytest.fixture
def fake_client() -> FakeSupabaseClient:
    return FakeSupabaseClient()


@pytest.fixture
def storage(fake_client: FakeSupabaseClient):
    instance = SupabaseAttachmentStorage(
        bucket_name=BUCKET,
        access_key_id=ACCESS_KEY,
        secret_access_key=SECRET_KEY,
        endpoint_url=ENDPOINT,
        region=REGION,
        client=fake_client,
    )
    try:
        yield instance
    finally:
        instance.close()


def _stage_upload(
    storage: SupabaseAttachmentStorage,
    payload: bytes,
    scope: str = "public",
) -> tuple[Path, str]:
    key = storage.new_key(scope)
    temp_path = storage.temp_path()
    temp_path.write_bytes(payload)
    return temp_path, key


def test_supabase_storage_satisfies_backend_protocol(storage: SupabaseAttachmentStorage):
    assert isinstance(storage, AttachmentStorageBackend)


def test_supabase_construction_uses_settings_and_sets_bounded_client_config(monkeypatch):
    created_client = FakeSupabaseClient()
    captured: dict[str, Any] = {}

    def fake_boto3_client(service_name: str, **kwargs: Any) -> FakeSupabaseClient:
        captured["service_name"] = service_name
        captured.update(kwargs)
        return created_client

    monkeypatch.setattr(
        "app.services.supabase_attachment_storage.boto3.client",
        fake_boto3_client,
    )
    settings = SimpleNamespace(
        supabase_storage_bucket_name=BUCKET,
        supabase_storage_access_key_id=SecretStr(ACCESS_KEY),
        supabase_storage_secret_access_key=SecretStr(SECRET_KEY),
        supabase_storage_endpoint_url=ENDPOINT,
        supabase_storage_region=REGION,
    )
    storage = SupabaseAttachmentStorage(settings=settings)
    try:
        assert captured["service_name"] == "s3"
        assert captured["endpoint_url"] == ENDPOINT
        assert captured["region_name"] == REGION
        assert captured["aws_access_key_id"] == ACCESS_KEY
        assert captured["aws_secret_access_key"] == SECRET_KEY
        config = captured["config"]
        assert isinstance(config, Config)
        assert 0 < config.connect_timeout <= 30
        assert 0 < config.read_timeout <= 60
        assert 1 <= config.retries["max_attempts"] <= 5
        assert config.signature_version == "s3v4"
        assert config.s3 == {"addressing_style": "path"}
        assert config.request_checksum_calculation == "when_required"
        assert config.response_checksum_validation == "when_required"
        assert storage.bucket_name == BUCKET
        assert storage.endpoint_url == ENDPOINT
        assert storage.region == REGION
    finally:
        storage.close()


def test_supabase_construction_normalizes_configured_https_endpoint(monkeypatch):
    created_client = FakeSupabaseClient()
    captured: dict[str, Any] = {}

    def fake_boto3_client(service_name: str, **kwargs: Any) -> FakeSupabaseClient:
        captured["service_name"] = service_name
        captured.update(kwargs)
        return created_client

    monkeypatch.setattr(
        "app.services.supabase_attachment_storage.boto3.client",
        fake_boto3_client,
    )
    storage = SupabaseAttachmentStorage.from_settings(
        SimpleNamespace(
            supabase_storage_bucket_name=BUCKET,
            supabase_storage_access_key_id=ACCESS_KEY,
            supabase_storage_secret_access_key=SECRET_KEY,
            supabase_storage_endpoint_url=f"{ENDPOINT}/",
            supabase_storage_region=f"  {REGION}  ",
        )
    )
    try:
        assert captured["endpoint_url"] == ENDPOINT
        assert captured["region_name"] == REGION
        assert storage.endpoint_url == ENDPOINT
        assert storage.region == REGION
    finally:
        storage.close()


@pytest.mark.parametrize(
    "endpoint",
    [
        f"http://user:{SECRET_KEY}@attachments.example.test/storage/v1/s3",
        f"https://user:{SECRET_KEY}@attachments.example.test/storage/v1/s3",
        f"https://attachments.example.test/wrong/{SECRET_KEY}",
        f"https://bad_host.example.com/storage/v1/s3?token={SECRET_KEY}",
        f"https://-bad.example.com/storage/v1/s3?token={SECRET_KEY}",
        f"https://attachments.example.test/storage/v1/s3?token={SECRET_KEY}",
        f"https://attachments.example.test/storage/v1/s3#token={SECRET_KEY}",
    ],
)
def test_supabase_construction_rejects_invalid_endpoint_without_credentials(endpoint: str):
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_ENDPOINT_URL") as exc_info:
        SupabaseAttachmentStorage(
            bucket_name=BUCKET,
            access_key_id=ACCESS_KEY,
            secret_access_key=SECRET_KEY,
            endpoint_url=endpoint,
            region=REGION,
        )
    assert SECRET_KEY not in str(exc_info.value)


def test_supabase_construction_requires_bucket_endpoint_region_and_credentials():
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_BUCKET_NAME"):
        SupabaseAttachmentStorage(
            endpoint_url=ENDPOINT,
            region=REGION,
            access_key_id=ACCESS_KEY,
            secret_access_key=SECRET_KEY,
        )
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_ENDPOINT_URL"):
        SupabaseAttachmentStorage(
            bucket_name=BUCKET,
            region=REGION,
            access_key_id=ACCESS_KEY,
            secret_access_key=SECRET_KEY,
        )
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_REGION"):
        SupabaseAttachmentStorage(
            bucket_name=BUCKET,
            endpoint_url=ENDPOINT,
            access_key_id=ACCESS_KEY,
            secret_access_key=SECRET_KEY,
        )
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_ACCESS_KEY_ID"):
        SupabaseAttachmentStorage(
            bucket_name=BUCKET,
            endpoint_url=ENDPOINT,
            region=REGION,
            secret_access_key=SECRET_KEY,
        )
    with pytest.raises(ValueError, match="SUPABASE_STORAGE_SECRET_ACCESS_KEY") as exc_info:
        SupabaseAttachmentStorage(
            bucket_name=BUCKET,
            endpoint_url=ENDPOINT,
            region=REGION,
            access_key_id=ACCESS_KEY,
        )
    assert SECRET_KEY not in str(exc_info.value)


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_new_key_preserves_local_key_format(storage: SupabaseAttachmentStorage, scope: str):
    keys = {storage.new_key(scope) for _ in range(5)}
    assert len(keys) == 5
    for key in keys:
        assert re.fullmatch(
            rf"{scope}/[0-9a-f]{{2}}/[0-9a-f]{{2}}/[0-9a-f]{{32}}",
            key,
        )


@pytest.mark.parametrize("scope", ["other", "PUBLIC", "", "public/internal"])
def test_new_key_rejects_unsupported_scope(storage: SupabaseAttachmentStorage, scope: str):
    with pytest.raises(ValueError, match="Unsupported attachment scope"):
        storage.new_key(scope)


INVALID_KEYS = [
    "../escape.pdf",
    "public/aa/../bb/" + "a" * 32,
    "/public/aa/bb/" + "a" * 32,
    "public/aa/bb/" + "a" * 31,
    "public/aa/bb/" + "g" * 32,
    "other/aa/bb/" + "a" * 32,
    "public/aa/bb/" + "a" * 32 + "/extra",
]


@pytest.mark.parametrize("operation", ["open_download", "delete_key", "exists"])
@pytest.mark.parametrize("key", INVALID_KEYS)
def test_invalid_keys_are_rejected_before_sdk_calls(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    operation: str,
    key: str,
):
    method = getattr(storage, operation)

    with pytest.raises(InvalidStorageKeyError, match="Invalid attachment storage key"):
        method(key, scope="public")

    assert fake_client.get_calls == []
    assert fake_client.delete_calls == []
    assert fake_client.head_calls == []


@pytest.mark.parametrize("key_scope", ["public", "internal"])
@pytest.mark.parametrize("requested_scope", ["public", "internal"])
@pytest.mark.parametrize("operation", ["open_download", "delete_key", "exists"])
def test_scope_mismatch_is_rejected_before_sdk_calls(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    operation: str,
    key_scope: str,
    requested_scope: str,
):
    if key_scope == requested_scope:
        return
    key = storage.new_key(key_scope)
    method = getattr(storage, operation)

    with pytest.raises(InvalidStorageKeyError, match="Attachment storage scope mismatch"):
        method(key, scope=requested_scope)

    assert fake_client.get_calls == []
    assert fake_client.delete_calls == []
    assert fake_client.head_calls == []


def test_commit_temp_rejects_invalid_key_and_cleans_temp(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    temp_path, _ = _stage_upload(storage, b"%PDF-1.4\nstaged\n")
    invalid_key = "public/aa/../bb/" + "a" * 32

    with pytest.raises(InvalidStorageKeyError, match="Invalid attachment storage key"):
        storage.commit_temp(temp_path, invalid_key)

    assert not temp_path.exists()
    assert fake_client.put_calls == []


def test_commit_temp_rejects_temp_path_outside_private_directory(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    tmp_path: Path,
):
    key = storage.new_key("public")
    outside = tmp_path / "outside.part"
    outside.write_bytes(b"%PDF-1.4\noutside\n")

    with pytest.raises(InvalidStorageKeyError, match="Invalid temporary attachment path"):
        storage.commit_temp(outside, key)

    assert outside.exists()
    assert fake_client.put_calls == []


def test_temp_path_is_in_private_system_temp_directory(storage: SupabaseAttachmentStorage):
    temp_path = storage.temp_path()
    other_path = storage.temp_path()
    temp_root = Path(tempfile.gettempdir()).resolve()

    assert temp_path != other_path
    assert temp_path.suffix == ".part"
    assert temp_path.resolve().is_relative_to(temp_root)
    assert temp_path.parent.resolve().is_relative_to(temp_root)
    assert temp_path.parent.exists()
    if os.name == "posix":
        assert stat.S_IMODE(temp_path.parent.stat().st_mode) == 0o700


def test_temp_path_is_not_inside_project_application_data():
    storage = SupabaseAttachmentStorage(
        bucket_name=BUCKET,
        client=FakeSupabaseClient(),
    )
    try:
        temp_dir = storage.temp_path().parent.resolve()
        project_root = Path(__file__).resolve().parents[1]
        assert not temp_dir.is_relative_to(project_root)
    finally:
        storage.close()


def test_discard_temp_removes_only_owned_part_files(
    storage: SupabaseAttachmentStorage,
    tmp_path: Path,
):
    temp_path = storage.temp_path()
    temp_path.write_bytes(b"staged")
    wrong_suffix = storage.temp_path().with_suffix(".txt")
    wrong_suffix.write_bytes(b"keep")
    outside = tmp_path / "outside.part"
    outside.write_bytes(b"keep")

    storage.discard_temp(temp_path)
    storage.discard_temp(wrong_suffix)
    storage.discard_temp(outside)
    storage.discard_temp(temp_path)

    assert not temp_path.exists()
    assert wrong_suffix.exists()
    assert outside.exists()


def test_commit_temp_uploads_expected_bucket_key_and_content_length(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    payload = b"%PDF-1.4\nstaged upload\n"
    temp_path, key = _stage_upload(storage, payload)

    result = storage.commit_temp(temp_path, key)

    assert result is None
    assert not temp_path.exists()
    assert len(fake_client.put_calls) == 1
    call = fake_client.put_calls[0]
    assert call["Bucket"] == BUCKET
    assert call["Key"] == key
    assert call["ContentLength"] == len(payload)
    assert "ACL" not in call
    assert "public-read" not in call.values()
    assert fake_client.objects[(BUCKET, key)] == payload
    assert fake_client.put_bodies[0].closed


@pytest.mark.parametrize(
    "failure",
    [
        _client_error("AccessDenied", status=403, message=SENSITIVE_ERROR_TEXT),
        EndpointConnectionError(endpoint_url=f"{ENDPOINT}?token=secret-token"),
        RuntimeError(SENSITIVE_ERROR_TEXT),
    ],
)
def test_commit_temp_translates_upload_failures_and_cleans_temp(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
    failure: BaseException,
):
    temp_path, key = _stage_upload(storage, b"%PDF-1.4\nstaged\n")
    fake_client.failures["put_object"] = failure

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(AttachmentStorageError) as exc_info:
            storage.commit_temp(temp_path, key)

    assert type(exc_info.value) is AttachmentStorageError
    assert str(exc_info.value) == "Unable to store attachment"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert not temp_path.exists()
    assert "put_object" in caplog.text
    for sensitive in (
        SECRET_KEY,
        ACCESS_KEY,
        SENSITIVE_ERROR_TEXT,
        "secret-token",
        ENDPOINT,
    ):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in repr(exc_info.value)
        assert sensitive not in caplog.text


def test_store_upload_validates_then_uploads_to_supabase_and_cleans_temp(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    payload = b"%PDF-1.4\nvalidated upload\n"
    upload = SimpleNamespace(filename="report.pdf", file=io.BytesIO(payload))

    key, validated = store_upload(upload, storage, "public")

    assert validated.original_filename == "report.pdf"
    assert validated.content_type == "application/pdf"
    assert validated.size_bytes == len(payload)
    assert validated.checksum_sha256 == hashlib.sha256(payload).hexdigest()
    assert key.startswith("public/")
    assert fake_client.objects[(BUCKET, key)] == payload
    assert list(storage.temp_dir.iterdir()) == []


def test_store_upload_rejects_invalid_content_before_supabase_upload(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    upload = SimpleNamespace(filename="report.pdf", file=io.BytesIO(b"not a pdf"))

    with pytest.raises(AttachmentContentMismatchError):
        store_upload(upload, storage, "public")

    assert fake_client.put_calls == []
    assert list(storage.temp_dir.iterdir()) == []


def test_store_upload_cleans_temp_when_supabase_upload_fails(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    upload = SimpleNamespace(filename="report.pdf", file=io.BytesIO(b"%PDF-1.4\nbody\n"))
    fake_client.failures["put_object"] = _client_error("AccessDenied")

    with pytest.raises(AttachmentStorageError, match="Unable to store attachment"):
        store_upload(upload, storage, "public")

    assert list(storage.temp_dir.iterdir()) == []


@pytest.mark.parametrize("scope", ["public", "internal"])
def test_open_download_returns_readable_stream_length_and_reliable_close(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    scope: str,
):
    payload = b"%PDF-1.4\ndownloaded bytes\n"
    temp_path, key = _stage_upload(storage, payload, scope=scope)
    storage.commit_temp(temp_path, key)
    fake_client.get_calls.clear()

    download = storage.open_download(key, scope=scope)

    assert isinstance(download, AttachmentDownload)
    assert download.path is None
    assert download.stream is not None
    assert download.content_length == len(payload)
    assert download.stream.read() == payload
    stream = download.stream
    assert isinstance(stream, TrackingStream)
    download.close()
    download.close()
    assert stream.closed
    assert stream.close_calls == 1
    assert fake_client.get_calls == [{"Bucket": BUCKET, "Key": key}]


def test_open_download_context_manager_closes_stream_on_error(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    key = storage.new_key("public")
    stream = TrackingStream(b"payload")
    fake_client.get_response = {
        "Body": stream,
        "ContentLength": len(b"payload"),
    }

    with pytest.raises(RuntimeError, match="stream failure"):
        with storage.open_download(key, scope="public") as download:
            assert download.stream is stream
            raise RuntimeError("stream failure")

    assert stream.closed
    assert stream.close_calls == 1


@pytest.mark.parametrize(
    "failure",
    [
        _client_error("NoSuchKey", status=404, operation="GetObject"),
        _client_error("AccessDenied", status=403, operation="GetObject"),
        EndpointConnectionError(endpoint_url="https://attachments.example.test/secret-token"),
    ],
)
def test_open_download_translates_failures_generically(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
    failure: BaseException,
):
    key = storage.new_key("public")
    fake_client.failures["get_object"] = failure

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(
            AttachmentStorageError,
            match="Stored attachment is unavailable",
        ) as exc_info:
            storage.open_download(key, scope="public")

    assert type(exc_info.value) is AttachmentStorageError
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert "get_object" in caplog.text
    for sensitive in (
        SECRET_KEY,
        ACCESS_KEY,
        SENSITIVE_ERROR_TEXT,
        "secret-token",
        "attachments.example.test",
    ):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in caplog.text


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"Body": TrackingStream(b"payload")},
        {"Body": TrackingStream(b"payload"), "ContentLength": -1},
        {"Body": object(), "ContentLength": 1},
        {"ContentLength": 1},
    ],
)
def test_open_download_rejects_invalid_response_and_closes_stream_if_present(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    response: dict[str, Any],
):
    key = storage.new_key("public")
    fake_client.get_response = response
    body = response.get("Body")

    with pytest.raises(AttachmentStorageError, match="Stored attachment is unavailable"):
        storage.open_download(key, scope="public")

    if isinstance(body, TrackingStream):
        assert body.closed
        assert body.close_calls == 1


def test_open_download_invalid_response_logs_close_failure_generically(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
):
    key = storage.new_key("public")
    stream = CloseFailingStream()
    fake_client.get_response = {"Body": stream, "ContentLength": -1}

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(
            AttachmentStorageError,
            match="Stored attachment is unavailable",
        ) as exc_info:
            storage.open_download(key, scope="public")

    assert type(exc_info.value) is AttachmentStorageError
    assert stream.close_calls == 1
    assert "RuntimeError" in caplog.text
    assert SENSITIVE_ERROR_TEXT not in caplog.text
    assert SENSITIVE_ERROR_TEXT not in str(exc_info.value)


def test_delete_key_is_idempotent(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    temp_path, key = _stage_upload(storage, b"%PDF-1.4\ndelete me\n")
    storage.commit_temp(temp_path, key)

    assert storage.delete_key(key, scope="public") is True
    assert (BUCKET, key) not in fake_client.objects
    assert storage.delete_key(key, scope="public") is True
    assert len(fake_client.delete_calls) == 2
    assert fake_client.delete_calls[0] == {"Bucket": BUCKET, "Key": key}
    assert fake_client.delete_calls[1] == {"Bucket": BUCKET, "Key": key}


@pytest.mark.parametrize("code", ["404", "NoSuchKey", "NotFound"])
def test_delete_key_treats_not_found_as_idempotent_success(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    code: str,
):
    key = storage.new_key("public")
    fake_client.failures["delete_object"] = _client_error(
        code,
        status=404,
        message=SENSITIVE_ERROR_TEXT,
        operation="DeleteObject",
    )

    assert storage.delete_key(key, scope="public") is True


def test_delete_key_translates_failures_generically(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
):
    key = storage.new_key("public")
    fake_client.failures["delete_object"] = _client_error(
        "AccessDenied",
        status=403,
        message=SENSITIVE_ERROR_TEXT,
        operation="DeleteObject",
    )

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(AttachmentStorageError, match="Unable to delete attachment") as exc_info:
            storage.delete_key(key, scope="public")

    assert type(exc_info.value) is AttachmentStorageError
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert "delete_object" in caplog.text
    for sensitive in (SECRET_KEY, ACCESS_KEY, SENSITIVE_ERROR_TEXT, ENDPOINT):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in caplog.text


def test_exists_uses_head_object_and_returns_true(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
):
    key = storage.new_key("public")
    fake_client.objects[(BUCKET, key)] = b"present"

    assert storage.exists(key, scope="public") is True
    assert fake_client.head_calls == [{"Bucket": BUCKET, "Key": key}]
    assert fake_client.get_calls == []


@pytest.mark.parametrize("code", ["404", "NoSuchKey", "NotFound", None])
def test_exists_treats_only_not_found_responses_as_false(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    code: str | None,
):
    key = storage.new_key("public")
    error = {} if code is None else {"Code": code, "Message": "missing"}
    fake_client.failures["head_object"] = ClientError(
        {
            "Error": error,
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        "HeadObject",
    )

    assert storage.exists(key, scope="public") is False


@pytest.mark.parametrize(
    ("code", "status", "operation"),
    [
        ("AccessDenied", 403, "head_object"),
        ("NoSuchBucket", 404, "head_object"),
        ("InternalError", 500, "head_object"),
    ],
)
def test_exists_raises_generic_error_for_non_missing_responses(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
    code: str,
    status: int,
    operation: str,
):
    key = storage.new_key("public")
    fake_client.failures[operation] = _client_error(
        code,
        status=status,
        message=SENSITIVE_ERROR_TEXT,
        operation="HeadObject",
    )

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(
            AttachmentStorageError,
            match="Unable to check attachment availability",
        ) as exc_info:
            storage.exists(key, scope="public")

    assert type(exc_info.value) is AttachmentStorageError
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert "head_object" in caplog.text
    for sensitive in (SECRET_KEY, ACCESS_KEY, SENSITIVE_ERROR_TEXT, ENDPOINT):
        assert sensitive not in str(exc_info.value)
        assert sensitive not in caplog.text


def test_exists_translates_network_failure_generically(
    storage: SupabaseAttachmentStorage,
    fake_client: FakeSupabaseClient,
    caplog: pytest.LogCaptureFixture,
):
    key = storage.new_key("public")
    fake_client.failures["head_object"] = EndpointConnectionError(
        endpoint_url="https://attachments.example.test/secret-token"
    )

    with caplog.at_level(logging.WARNING, logger="app.services.supabase_attachment_storage"):
        with pytest.raises(
            AttachmentStorageError,
            match="Unable to check attachment availability",
        ) as exc_info:
            storage.exists(key, scope="public")

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert "head_object" in caplog.text
    assert "secret-token" not in caplog.text
    assert "attachments.example.test" not in caplog.text
    assert SECRET_KEY not in caplog.text
