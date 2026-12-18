import io

import pytest

from app.services.attachment_storage import (
    AttachmentDownload,
    AttachmentStorage,
    AttachmentStorageBackend,
    AttachmentStorageError,
    InvalidStorageKeyError,
)


def _commit_bytes(storage: AttachmentStorage, scope: str, payload: bytes) -> str:
    key = storage.new_key(scope)
    temp_path = storage.temp_path()
    temp_path.write_bytes(payload)
    storage.commit_temp(temp_path, key)
    return key


def test_local_storage_satisfies_shared_backend_protocol(tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")

    assert isinstance(storage, AttachmentStorageBackend)


@pytest.mark.parametrize("scope", ["public", "internal"])
@pytest.mark.parametrize("payload", [b"", b"%PDF-1.4\nattachment bytes\n"])
def test_local_open_download_returns_path_content_length_and_bytes(
    tmp_path, scope: str, payload: bytes
):
    storage = AttachmentStorage(tmp_path / "attachments")
    key = _commit_bytes(storage, scope, payload)

    download = storage.open_download(key, scope=scope)

    assert download.stream is None
    assert download.path is not None
    assert download.path == storage.resolve_key(key, scope=scope)
    assert download.content_length == len(payload)
    assert download.path.read_bytes() == payload

    download.close()
    download.close()
    assert download.path.read_bytes() == payload


def test_local_open_download_path_context_manager_keeps_file_available(tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    key = _commit_bytes(storage, "public", b"context managed")

    with storage.open_download(key, scope="public") as download:
        assert download.path is not None
        assert download.content_length == len(b"context managed")
        assert download.path.read_bytes() == b"context managed"

    assert download.path is not None
    assert download.path.read_bytes() == b"context managed"


def test_local_open_download_missing_file_raises_storage_error(tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    missing_key = storage.new_key("public")

    with pytest.raises(
        AttachmentStorageError, match="Stored attachment is unavailable"
    ) as exc_info:
        storage.open_download(missing_key, scope="public")
    assert type(exc_info.value) is AttachmentStorageError

    deleted_key = _commit_bytes(storage, "public", b"soon deleted")
    assert storage.delete_key(deleted_key, scope="public")

    with pytest.raises(
        AttachmentStorageError, match="Stored attachment is unavailable"
    ) as exc_info:
        storage.open_download(deleted_key, scope="public")
    assert type(exc_info.value) is AttachmentStorageError


@pytest.mark.parametrize(
    "key",
    [
        "../escape.pdf",
        "public/aa/../bb/" + "a" * 32,
        "/public/aa/bb/" + "a" * 32,
        "public/aa/bb/" + "a" * 31,
        "public/aa/bb/" + "g" * 32,
        "other/aa/bb/" + "a" * 32,
    ],
)
def test_local_open_download_rejects_invalid_keys(tmp_path, key: str):
    storage = AttachmentStorage(tmp_path / "attachments")

    with pytest.raises(InvalidStorageKeyError, match="Invalid attachment storage key"):
        storage.open_download(key, scope="public")


@pytest.mark.parametrize("scope", ["internal", "other"])
def test_local_open_download_rejects_scope_mismatch(tmp_path, scope: str):
    storage = AttachmentStorage(tmp_path / "attachments")
    public_key = storage.new_key("public")

    with pytest.raises(InvalidStorageKeyError, match="Attachment storage scope mismatch"):
        storage.open_download(public_key, scope=scope)


def test_attachment_download_requires_exactly_one_source(tmp_path):
    with pytest.raises(ValueError, match="exactly one of path or stream"):
        AttachmentDownload()

    with pytest.raises(ValueError, match="exactly one of path or stream"):
        AttachmentDownload(
            path=tmp_path / "file.bin",
            stream=io.BytesIO(b"data"),
        )


def test_attachment_download_rejects_negative_content_length():
    with pytest.raises(ValueError, match="content length must not be negative"):
        AttachmentDownload(stream=io.BytesIO(b"data"), content_length=-1)


class _TrackingStream(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        super().close()


def test_attachment_download_stream_reads_content_and_closes_once():
    payload = b"streamed attachment bytes"
    stream = _TrackingStream(payload)
    download = AttachmentDownload(stream=stream, content_length=len(payload))

    assert download.path is None
    assert download.stream is stream
    assert download.content_length == len(payload)
    assert download.stream.read() == payload

    download.close()
    download.close()

    assert stream.closed
    assert stream.close_calls == 1


def test_attachment_download_context_manager_closes_stream_on_error():
    stream = _TrackingStream(b"streamed attachment bytes")

    with pytest.raises(RuntimeError, match="stream failure"):
        with AttachmentDownload(stream=stream) as download:
            assert download.stream is stream
            raise RuntimeError("stream failure")

    assert stream.closed
    assert stream.close_calls == 1
