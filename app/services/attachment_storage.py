import os
import re
import uuid
from pathlib import Path


class AttachmentStorageError(Exception):
    """Base class for attachment storage failures."""


class InvalidStorageKeyError(AttachmentStorageError):
    """Raised when a storage key is malformed or escapes the storage root."""


class AttachmentStorage:
    """Private local storage for attachment bytes.

    Attachment metadata lives in the database; this class only manages files.
    Keys are server-generated and deliberately independent of user filenames.
    """

    _KEY_PATTERN = re.compile(
        r"^(public|internal)/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32}$"
    )
    _SCOPES = frozenset({"public", "internal"})

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.temp_dir = self.root / ".tmp"

    def ensure_ready(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def new_key(self, scope: str) -> str:
        if scope not in self._SCOPES:
            raise ValueError(f"Unsupported attachment scope: {scope}")
        token = uuid.uuid4().hex
        return f"{scope}/{token[:2]}/{token[2:4]}/{token}"

    def temp_path(self) -> Path:
        self.ensure_ready()
        return self.temp_dir / f"{uuid.uuid4().hex}.part"

    def commit_temp(self, temp_path: Path, key: str) -> Path:
        self.ensure_ready()
        temp_path = Path(temp_path).resolve()
        if temp_path.parent != self.temp_dir.resolve() or temp_path.suffix != ".part":
            raise InvalidStorageKeyError("Invalid temporary attachment path")

        scope = key.split("/", 1)[0] if "/" in key else ""
        final_path = self.resolve_key(key, scope=scope, require_exists=False)
        if final_path.exists():
            raise AttachmentStorageError("Attachment storage key collision")

        final_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(temp_path, final_path)
        except OSError as exc:
            raise AttachmentStorageError("Unable to store attachment") from exc

        try:
            os.chmod(final_path, 0o600)
        except OSError:
            # Windows does not fully support POSIX permission bits. The file
            # is already outside any static/public directory.
            pass
        return final_path

    def discard_temp(self, temp_path: Path) -> None:
        try:
            path = Path(temp_path).resolve()
            if path.parent == self.temp_dir.resolve() and path.suffix == ".part":
                path.unlink(missing_ok=True)
        except OSError:
            # Cleanup is best effort and must not hide the original failure.
            pass

    def resolve_key(
        self, key: str, scope: str | None = None, require_exists: bool = True
    ) -> Path:
        if not self._KEY_PATTERN.fullmatch(key):
            raise InvalidStorageKeyError("Invalid attachment storage key")
        if scope is not None and not key.startswith(f"{scope}/"):
            raise InvalidStorageKeyError("Attachment storage scope mismatch")

        candidate = (self.root / key).resolve()
        if not candidate.is_relative_to(self.root):
            raise InvalidStorageKeyError("Attachment storage path escapes the root")
        if require_exists and not candidate.is_file():
            raise AttachmentStorageError("Stored attachment is unavailable")
        return candidate

    def delete_key(self, key: str, scope: str | None = None) -> bool:
        path = self.resolve_key(key, scope=scope, require_exists=False)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise AttachmentStorageError("Unable to delete attachment") from exc
        return True

    def exists(self, key: str, scope: str | None = None) -> bool:
        return self.resolve_key(key, scope=scope, require_exists=False).is_file()
