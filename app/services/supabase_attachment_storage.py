from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import urlsplit

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from pydantic import SecretStr

from app.services.attachment_storage import (
    AttachmentDownload,
    AttachmentStorageError,
    InvalidStorageKeyError,
)

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger(__name__)

SUPABASE_CONNECT_TIMEOUT_SECONDS = 5
SUPABASE_READ_TIMEOUT_SECONDS = 30
SUPABASE_MAX_ATTEMPTS = 3
SUPABASE_SIGNATURE_VERSION = "s3v4"
_SUPABASE_ENDPOINT_PATH = "/storage/v1/s3"
_HOSTNAME_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_NOT_FOUND_ERROR_CODES = frozenset({"404", "NoSuchKey", "NotFound", "NoSuchObject"})


class _S3Client(Protocol):
    def put_object(self, **kwargs: Any) -> Any: ...

    def get_object(self, **kwargs: Any) -> Any: ...

    def delete_object(self, **kwargs: Any) -> Any: ...

    def head_object(self, **kwargs: Any) -> Any: ...


def _normalize_required(value: str | None, name: str) -> str:
    if value is None:
        raise ValueError(f"{name} must be configured")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must not be empty")
    return normalized


def _normalize_credential(value: SecretStr | str | None, name: str) -> str:
    if value is None:
        raise ValueError(f"{name} must be configured")
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    normalized = raw.strip()
    if not normalized:
        raise ValueError(f"{name} must not be empty")
    return normalized


def _is_valid_hostname(hostname: str) -> bool:
    normalized = hostname[:-1] if hostname.endswith(".") else hostname
    if not normalized or len(normalized) > 253:
        return False
    return all(_HOSTNAME_LABEL.fullmatch(label) for label in normalized.split("."))


def _normalize_endpoint(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not be empty")
    try:
        parsed = urlsplit(normalized)
        _ = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must be a valid HTTPS URL") from None
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must use https:// with a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include credentials")
    if parsed.path.rstrip("/") != _SUPABASE_ENDPOINT_PATH:
        raise ValueError(
            "SUPABASE_STORAGE_ENDPOINT_URL must point at the S3 endpoint (/storage/v1/s3)"
        )
    if parsed.query:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include a query string")
    if parsed.fragment:
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must not include a fragment")
    if not _is_valid_hostname(parsed.hostname):
        raise ValueError("SUPABASE_STORAGE_ENDPOINT_URL must use a valid hostname")
    return normalized.rstrip("/")


def _is_not_found_error(exc: ClientError) -> bool:
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return False

    code: str | None = None
    error = response.get("Error")
    if isinstance(error, Mapping):
        raw_code = error.get("Code")
        if isinstance(raw_code, str):
            code = raw_code
    if code in _NOT_FOUND_ERROR_CODES:
        return True

    metadata = response.get("ResponseMetadata")
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, Mapping) else None
    return status == 404 and code is None


def _safe_http_status(exc: BaseException) -> int | None:
    if not isinstance(exc, ClientError):
        return None
    response = getattr(exc, "response", None)
    if not isinstance(response, Mapping):
        return None
    metadata = response.get("ResponseMetadata")
    if not isinstance(metadata, Mapping):
        return None
    status = metadata.get("HTTPStatusCode")
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None


def _log_operation_failure(operation: str, exc: BaseException) -> None:
    details = type(exc).__name__
    status = _safe_http_status(exc)
    if status is not None:
        details = f"{details} status={status}"
    logger.warning("Supabase attachment storage %s failed (%s)", operation, details)


def _close_quietly(stream: Any) -> None:
    close = getattr(stream, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception as exc:
        logger.warning(
            "Supabase attachment storage could not close a response stream (%s)",
            type(exc).__name__,
        )


class SupabaseAttachmentStorage:
    """Private Supabase Storage object storage for attachment bytes.

    Keys are server-generated and match the local backend format:
    ``public/xx/yy/<uuid>`` or ``internal/xx/yy/<uuid>``. Objects are written
    without public ACLs and staged uploads live in a private temporary
    directory under the system temporary location.
    """

    _KEY_PATTERN = re.compile(r"^(public|internal)/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32}$")
    _SCOPES = frozenset({"public", "internal"})

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bucket_name: str | None = None,
        access_key_id: SecretStr | str | None = None,
        secret_access_key: SecretStr | str | None = None,
        endpoint_url: str | None = None,
        region: str | None = None,
        client: _S3Client | None = None,
    ) -> None:
        if settings is not None:
            if bucket_name is None:
                bucket_name = settings.supabase_storage_bucket_name
            if access_key_id is None:
                access_key_id = settings.supabase_storage_access_key_id
            if secret_access_key is None:
                secret_access_key = settings.supabase_storage_secret_access_key
            if endpoint_url is None:
                endpoint_url = settings.supabase_storage_endpoint_url
            if region is None:
                region = settings.supabase_storage_region

        self.bucket_name = _normalize_required(bucket_name, "SUPABASE_STORAGE_BUCKET_NAME")
        self._temp_directory: tempfile.TemporaryDirectory[str] | None = None
        self._temp_dir: Path | None = None
        self._temp_lock = threading.Lock()
        self._client_closed = False

        if client is not None:
            self._client = client
            self.endpoint_url = endpoint_url.strip() if endpoint_url else None
            self.region = region.strip() if region else None
            return

        normalized_access_key = _normalize_credential(
            access_key_id, "SUPABASE_STORAGE_ACCESS_KEY_ID"
        )
        normalized_secret_key = _normalize_credential(
            secret_access_key, "SUPABASE_STORAGE_SECRET_ACCESS_KEY"
        )
        normalized_endpoint = _normalize_endpoint(
            _normalize_required(endpoint_url, "SUPABASE_STORAGE_ENDPOINT_URL")
        )
        normalized_region = _normalize_required(region, "SUPABASE_STORAGE_REGION")

        config = Config(
            connect_timeout=SUPABASE_CONNECT_TIMEOUT_SECONDS,
            read_timeout=SUPABASE_READ_TIMEOUT_SECONDS,
            retries={"max_attempts": SUPABASE_MAX_ATTEMPTS, "mode": "standard"},
            signature_version=SUPABASE_SIGNATURE_VERSION,
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        self._client = cast(
            _S3Client,
            boto3.client(
                "s3",
                endpoint_url=normalized_endpoint,
                region_name=normalized_region,
                aws_access_key_id=normalized_access_key,
                aws_secret_access_key=normalized_secret_key,
                config=config,
            ),
        )
        self.endpoint_url = normalized_endpoint
        self.region = normalized_region

    @classmethod
    def from_settings(
        cls, settings: Settings, *, client: _S3Client | None = None
    ) -> SupabaseAttachmentStorage:
        return cls(settings, client=client)

    @property
    def temp_dir(self) -> Path:
        return self._ensure_temp_dir()

    def close(self) -> None:
        with self._temp_lock:
            directory = self._temp_directory
            self._temp_directory = None
            self._temp_dir = None
            close_client = not self._client_closed
            self._client_closed = True
        if directory is not None:
            try:
                directory.cleanup()
            except OSError:
                pass
        if not close_client:
            return
        close = getattr(self._client, "close", None)
        if not callable(close):
            return
        try:
            close()
        except Exception as exc:
            _log_operation_failure("close", exc)

    def _ensure_temp_dir(self) -> Path:
        if self._temp_dir is not None:
            return self._temp_dir
        with self._temp_lock:
            if self._temp_dir is None:
                directory = tempfile.TemporaryDirectory(
                    prefix="resolvex-supabase-",
                    dir=tempfile.gettempdir(),
                )
                path = Path(directory.name)
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    # Windows does not fully support POSIX permission bits.
                    pass
                self._temp_directory = directory
                self._temp_dir = path
            return self._temp_dir

    def new_key(self, scope: str) -> str:
        if scope not in self._SCOPES:
            raise ValueError(f"Unsupported attachment scope: {scope}")
        token = uuid.uuid4().hex
        return f"{scope}/{token[:2]}/{token[2:4]}/{token}"

    def temp_path(self) -> Path:
        return self._ensure_temp_dir() / f"{uuid.uuid4().hex}.part"

    def _validate_key(self, key: str, scope: str | None = None) -> None:
        if not isinstance(key, str) or not self._KEY_PATTERN.fullmatch(key):
            raise InvalidStorageKeyError("Invalid attachment storage key")
        if scope is not None and not key.startswith(f"{scope}/"):
            raise InvalidStorageKeyError("Attachment storage scope mismatch")

    def _validate_temp_path(self, temp_path: Path) -> Path:
        temp_dir = self._ensure_temp_dir()
        try:
            resolved = Path(temp_path).resolve()
            resolved_temp_dir = temp_dir.resolve()
        except OSError, RuntimeError:
            raise InvalidStorageKeyError("Invalid temporary attachment path") from None
        if resolved.parent != resolved_temp_dir or resolved.suffix != ".part":
            raise InvalidStorageKeyError("Invalid temporary attachment path")
        return resolved

    def _remove_temp_file(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Supabase attachment storage could not remove a temporary upload file")

    def commit_temp(self, temp_path: Path, key: str) -> Path | None:
        resolved_path = self._validate_temp_path(temp_path)
        scope = key.split("/", 1)[0] if "/" in key else ""
        try:
            self._validate_key(key, scope=scope)
        except InvalidStorageKeyError:
            self._remove_temp_file(resolved_path)
            raise

        failure: BaseException | None = None
        try:
            if not resolved_path.is_file():
                raise FileNotFoundError
            with resolved_path.open("rb") as body:
                content_length = os.fstat(body.fileno()).st_size
                self._client.put_object(
                    Bucket=self.bucket_name,
                    Key=key,
                    Body=body,
                    ContentLength=content_length,
                )
        except Exception as exc:
            failure = exc
        finally:
            self._remove_temp_file(resolved_path)

        if failure is not None:
            _log_operation_failure("put_object", failure)
            raise AttachmentStorageError("Unable to store attachment") from None
        return None

    def discard_temp(self, temp_path: Path) -> None:
        if self._temp_dir is None:
            return
        try:
            resolved = Path(temp_path).resolve()
            if resolved.parent == self._temp_dir.resolve() and resolved.suffix == ".part":
                resolved.unlink(missing_ok=True)
        except OSError, RuntimeError:
            # Cleanup is best effort and must not hide the original failure.
            pass

    def open_download(self, key: str, scope: str | None = None) -> AttachmentDownload:
        self._validate_key(key, scope=scope)

        failure: BaseException | None = None
        response: Any = None
        try:
            response = self._client.get_object(Bucket=self.bucket_name, Key=key)
        except Exception as exc:
            failure = exc
        if failure is not None:
            _log_operation_failure("get_object", failure)
            raise AttachmentStorageError("Stored attachment is unavailable") from None

        body: Any = None
        try:
            if not isinstance(response, Mapping):
                raise ValueError
            body = response.get("Body")
            content_length = response.get("ContentLength")
            if body is None:
                raise ValueError
            if not callable(getattr(body, "read", None)) or not callable(
                getattr(body, "close", None)
            ):
                raise ValueError
            if isinstance(content_length, bool) or not isinstance(content_length, int):
                raise ValueError
            if content_length < 0:
                raise ValueError
            return AttachmentDownload(stream=body, content_length=content_length)
        except Exception:
            if body is not None:
                _close_quietly(body)
            logger.warning("Supabase attachment storage get_object returned an invalid response")
            raise AttachmentStorageError("Stored attachment is unavailable") from None

    def delete_key(self, key: str, scope: str | None = None) -> bool:
        self._validate_key(key, scope=scope)

        failure: BaseException | None = None
        try:
            self._client.delete_object(Bucket=self.bucket_name, Key=key)
        except ClientError as exc:
            if _is_not_found_error(exc):
                return True
            failure = exc
        except Exception as exc:
            failure = exc
        if failure is not None:
            _log_operation_failure("delete_object", failure)
            raise AttachmentStorageError("Unable to delete attachment") from None
        return True

    def exists(self, key: str, scope: str | None = None) -> bool:
        self._validate_key(key, scope=scope)

        failure: BaseException | None = None
        try:
            self._client.head_object(Bucket=self.bucket_name, Key=key)
        except ClientError as exc:
            if _is_not_found_error(exc):
                return False
            failure = exc
        except Exception as exc:
            failure = exc
        if failure is not None:
            _log_operation_failure("head_object", failure)
            raise AttachmentStorageError("Unable to check attachment availability") from None
        return True
