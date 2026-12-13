import codecs
import hashlib
import os
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import UploadFile

    from app.services.attachment_storage import AttachmentStorage


MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED_SIZE = 50 * 1024 * 1024

PDF_CONTENT_TYPE = "application/pdf"
PNG_CONTENT_TYPE = "image/png"
JPEG_CONTENT_TYPE = "image/jpeg"
GIF_CONTENT_TYPE = "image/gif"
WEBP_CONTENT_TYPE = "image/webp"
TEXT_CONTENT_TYPE = "text/plain"
CSV_CONTENT_TYPE = "text/csv"
DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)

EXTENSION_CONTENT_TYPES = {
    ".pdf": PDF_CONTENT_TYPE,
    ".png": PNG_CONTENT_TYPE,
    ".jpg": JPEG_CONTENT_TYPE,
    ".jpeg": JPEG_CONTENT_TYPE,
    ".gif": GIF_CONTENT_TYPE,
    ".webp": WEBP_CONTENT_TYPE,
    ".txt": TEXT_CONTENT_TYPE,
    ".csv": CSV_CONTENT_TYPE,
    ".docx": DOCX_CONTENT_TYPE,
    ".xlsx": XLSX_CONTENT_TYPE,
}
ALLOWED_EXTENSIONS = frozenset(EXTENSION_CONTENT_TYPES)

_BLOCKED_ARCHIVE_EXTENSIONS = frozenset(
    {".zip", ".rar", ".7z", ".gz", ".tgz", ".bz2", ".xz", ".tar", ".iso"}
)
_BLOCKED_MACRO_EXTENSIONS = frozenset(
    {".docm", ".dotm", ".xlsm", ".xltm", ".pptm", ".potm"}
)
_BLOCKED_ACTIVE_EXTENSIONS = frozenset(
    {".svg", ".html", ".htm", ".xml", ".js", ".mjs", ".php", ".sh", ".ps1", ".bat", ".cmd"}
)

_REMOVED_FILENAME_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_INVALID_DISPLAY_CHARACTERS = frozenset('"<>:|?*/\\')
_ALLOWED_TEXT_CONTROLS = frozenset({"\t", "\n", "\r", "\f"})


class AttachmentValidationError(ValueError):
    """Base class for attachment validation failures."""


class AttachmentTooLargeError(AttachmentValidationError):
    """Raised when an upload exceeds the configured size limit."""


class EmptyAttachmentError(AttachmentValidationError):
    """Raised when an upload contains no bytes."""


class UnsupportedAttachmentError(AttachmentValidationError):
    """Raised when a file type or file content is not allowed."""


class AttachmentContentMismatchError(UnsupportedAttachmentError):
    """Raised when the file signature does not match the extension."""


@dataclass(frozen=True)
class ValidatedAttachment:
    original_filename: str
    content_type: str
    size_bytes: int
    checksum_sha256: str


def _basename(filename: str | None) -> str:
    return (filename or "").replace("\\", "/").rsplit("/", 1)[-1]


def filename_extension(filename: str | None) -> str:
    """Return the lower-case final suffix of a client filename."""
    return PurePosixPath(_basename(filename)).suffix.lower()


def sanitize_filename(filename: str | None) -> str:
    """Create a safe display filename without trusting the original value.

    The result is only used for display and Content-Disposition. Stored files
    always use server-generated UUID keys.
    """
    # Normalize before taking the basename so compatibility characters such
    # as the fullwidth solidus cannot be used to smuggle path separators into
    # the display filename.
    name = _basename(unicodedata.normalize("NFKC", filename or ""))
    cleaned: list[str] = []
    for character in name:
        if unicodedata.category(character) in _REMOVED_FILENAME_CATEGORIES:
            continue
        if character in _INVALID_DISPLAY_CHARACTERS:
            character = "_"
        cleaned.append(character)

    name = re.sub(r"\s+", " ", "".join(cleaned)).strip(" .")
    if not name:
        return "attachment"

    suffix = PurePosixPath(name).suffix
    if len(suffix) > 20:
        suffix = ""
    if len(name) > 255:
        stem = name[: -len(suffix)] if suffix else name
        name = stem[: 255 - len(suffix)] + suffix

    return name or "attachment"


def _read_head(path: Path, size: int = 1024) -> bytes:
    with path.open("rb") as handle:
        return handle.read(size)


def _looks_like_executable(header: bytes) -> bool:
    executable_signatures = (
        b"MZ",
        b"\x7fELF",
        b"\xca\xfe\xba\xbe",
        b"#!",
        b"\xfe\xed\xfa\xce",
        b"\xce\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xcf\xfa\xed\xfe",
        b"\x00asm",
        b"!<arch>",
    )
    return header.startswith(executable_signatures)


def _looks_like_active_markup(header: bytes) -> bool:
    probe = header.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return probe.startswith(
        (b"<!doctype html", b"<html", b"<svg", b"<?xml")
    )


def _validate_text_file(path: Path) -> None:
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="strict")
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                _validate_text_characters(text)
        _validate_text_characters(decoder.decode(b"", final=True))
    except UnicodeDecodeError as exc:
        raise UnsupportedAttachmentError(
            "Text attachments must be valid UTF-8"
        ) from exc
    except OSError as exc:
        raise UnsupportedAttachmentError("Unable to read attachment content") from exc


def _validate_text_characters(text: str) -> None:
    for character in text:
        if character in _ALLOWED_TEXT_CONTROLS:
            continue
        code = ord(character)
        if code < 32 or code == 127:
            raise UnsupportedAttachmentError(
                "Text attachments contain unsupported control characters"
            )


def _validate_office_container(path: Path, extension: str) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise UnsupportedAttachmentError(
                    "Office documents contain too many archive entries"
                )

            total_uncompressed = 0
            names: set[str] = set()
            for info in infos:
                if info.flag_bits & 0x1:
                    raise UnsupportedAttachmentError(
                        "Encrypted Office documents are not allowed"
                    )
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or "\x00" in name:
                    raise UnsupportedAttachmentError(
                        "Office documents contain unsafe archive paths"
                    )
                if any(part == ".." for part in PurePosixPath(name).parts):
                    raise UnsupportedAttachmentError(
                        "Office documents contain unsafe archive paths"
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_ZIP_UNCOMPRESSED_SIZE:
                    raise UnsupportedAttachmentError(
                        "Office document contents are too large"
                    )
                names.add(name)

            if "[Content_Types].xml" not in names:
                raise UnsupportedAttachmentError(
                    "File is not a valid Office document"
                )

            if extension == ".docx":
                if "word/document.xml" not in names:
                    raise UnsupportedAttachmentError(
                        "File is not a valid DOCX document"
                    )
                if any(name.lower().endswith("vbaproject.bin") for name in names):
                    raise UnsupportedAttachmentError(
                        "Macro-enabled Office documents are not allowed"
                    )
                return DOCX_CONTENT_TYPE

            if "xl/workbook.xml" not in names:
                raise UnsupportedAttachmentError("File is not a valid XLSX document")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise UnsupportedAttachmentError(
                    "Macro-enabled Office documents are not allowed"
                )
            return XLSX_CONTENT_TYPE
    except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise UnsupportedAttachmentError(
            "File is not a valid Office document"
        ) from exc
    except OSError as exc:
        raise UnsupportedAttachmentError("Unable to read attachment content") from exc


def detect_content_type(path: Path, extension: str) -> str:
    """Detect an allowed content type from file signatures and structure."""
    header = _read_head(path)

    if _looks_like_executable(header):
        raise UnsupportedAttachmentError(
            "Executable files and executable content are not allowed"
        )
    if _looks_like_active_markup(header):
        raise UnsupportedAttachmentError(
            "HTML, SVG and XML content is not allowed"
        )

    if header.startswith(b"%PDF-"):
        return PDF_CONTENT_TYPE
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG_CONTENT_TYPE
    if header.startswith(b"\xff\xd8\xff"):
        return JPEG_CONTENT_TYPE
    if header.startswith((b"GIF87a", b"GIF89a")):
        return GIF_CONTENT_TYPE
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return WEBP_CONTENT_TYPE
    if header.startswith(b"PK\x03\x04"):
        if extension in {".docx", ".xlsx"}:
            return _validate_office_container(path, extension)
        raise UnsupportedAttachmentError(
            "Archives and compressed files are not allowed"
        )

    if extension in {".txt", ".csv"}:
        _validate_text_file(path)
        return EXTENSION_CONTENT_TYPES[extension]

    raise AttachmentContentMismatchError(
        "File content does not match the declared file type"
    )


def _write_upload_to_temp(
    upload: "UploadFile", temp_path: Path, max_size: int
) -> tuple[int, str]:
    hasher = hashlib.sha256()
    size = 0

    try:
        with temp_path.open("xb") as output:
            while True:
                chunk = upload.file.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_size:
                    raise AttachmentTooLargeError(
                        f"Attachment exceeds the {max_size}-byte limit"
                    )
                output.write(chunk)
                hasher.update(chunk)
            output.flush()
            os.fsync(output.fileno())
    except OSError as exc:
        raise UnsupportedAttachmentError("Unable to read uploaded file") from exc

    if size == 0:
        raise EmptyAttachmentError("Attachment must not be empty")

    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass

    return size, hasher.hexdigest()


def validate_attachment(
    path: Path,
    raw_filename: str | None,
    size: int,
    checksum: str,
) -> ValidatedAttachment:
    extension = filename_extension(raw_filename)
    if not extension:
        raise UnsupportedAttachmentError(
            "Attachment must have a supported file extension"
        )
    if extension in _BLOCKED_ARCHIVE_EXTENSIONS:
        raise UnsupportedAttachmentError(
            "Archives and compressed files are not allowed"
        )
    if extension in _BLOCKED_MACRO_EXTENSIONS:
        raise UnsupportedAttachmentError(
            "Macro-enabled Office documents are not allowed"
        )
    if extension in _BLOCKED_ACTIVE_EXTENSIONS:
        raise UnsupportedAttachmentError(
            "HTML, SVG, XML and active content are not allowed"
        )
    if extension not in ALLOWED_EXTENSIONS:
        raise UnsupportedAttachmentError(
            f"Unsupported attachment type: {extension}"
        )

    detected = detect_content_type(path, extension)
    expected = EXTENSION_CONTENT_TYPES[extension]
    if detected != expected:
        raise AttachmentContentMismatchError(
            "File content does not match the declared file extension"
        )

    return ValidatedAttachment(
        original_filename=sanitize_filename(raw_filename),
        content_type=expected,
        size_bytes=size,
        checksum_sha256=checksum,
    )


def store_upload(
    upload: "UploadFile",
    storage: "AttachmentStorage",
    scope: str,
    max_size: int = MAX_ATTACHMENT_SIZE,
) -> tuple[str, ValidatedAttachment]:
    """Stream an upload to a temporary file, validate it, then commit it."""
    if max_size <= 0:
        raise ValueError("Attachment size limit must be positive")

    key = storage.new_key(scope)
    temp_path = storage.temp_path()
    try:
        size, checksum = _write_upload_to_temp(upload, temp_path, max_size)
        validated = validate_attachment(temp_path, upload.filename, size, checksum)
        storage.commit_temp(temp_path, key)
    except Exception:
        storage.discard_temp(temp_path)
        raise

    return key, validated
