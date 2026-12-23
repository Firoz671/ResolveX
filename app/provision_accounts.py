import getpass as getpass_module
import ipaddress
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath

from pydantic import ValidationError
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from app.core.config import settings
from app.db.session import SessionLocal
from app.schemas.user import UserCreate
from app.services.provisioning import (
    ProvisioningConflictError,
    ProvisioningError,
    ProvisioningResult,
    ProvisioningValidationError,
    provision_accounts,
    validate_provisioning_inputs,
)

GUARDED_CONFIRMATION = "PROVISION"
STRICT_ENVIRONMENTS = frozenset({"staging", "production"})
LOCAL_ENVIRONMENTS = frozenset({"development", "test"})


class ProvisioningInputError(Exception):
    """Raised when interactive input is invalid or cancelled."""


@dataclass(frozen=True)
class DatabaseTarget:
    backend: str
    host: str | None
    port: int | None
    database: str | None
    is_local: bool


def _sanitize_component(value: str | None, *, limit: int = 128) -> str | None:
    if value is None:
        return None
    cleaned = "".join(character if character.isprintable() else "?" for character in value)
    cleaned = cleaned.strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def _sqlite_database_name(database: str | None) -> str | None:
    if not database or database == ":memory:":
        return None
    normalized = database.replace("\\", "/")
    name = PurePosixPath(normalized).name
    return _sanitize_component(name)


def _is_local_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.strip().lower().rstrip(".")
    if not normalized:
        return False
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(normalized.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback


def _parse_database_target(database_url: str) -> DatabaseTarget | None:
    try:
        url: URL = make_url(database_url)
        port = url.port
        backend = (url.get_backend_name() or "").strip().lower()
    except ArgumentError, ValueError:
        return None
    if not backend:
        return None
    if url.host and ("[" in url.host or "]" in url.host):
        return None

    host = _sanitize_component(url.host)
    database = _sanitize_component(url.database)
    is_local = backend == "sqlite" or _is_local_host(url.host)
    return DatabaseTarget(
        backend=backend,
        host=host,
        port=port,
        database=database,
        is_local=is_local,
    )


def sanitize_database_target(database_url: str) -> str:
    """Return a credential-free description suitable for terminal output."""
    target = _parse_database_target(database_url)
    if target is None:
        return "unrecognized database target"

    location = "local" if target.is_local else "non-local"
    if target.backend == "sqlite":
        name = _sqlite_database_name(target.database)
        details = f"database={name}, {location}" if name else location
        return f"sqlite ({details})"

    host = target.host or "unknown-host"
    if target.port is not None:
        host = f"{host}:{target.port}"
    database = target.database or "unknown-database"
    return f"{target.backend} ({location}, host={host}, database={database})"


def is_local_database_target(database_url: str) -> bool:
    target = _parse_database_target(database_url)
    return bool(target is not None and target.is_local)


def requires_guarded_confirmation(environment: str, database_url: str) -> bool:
    """Return whether TTY and exact confirmation are required.

    Production, staging, unrecognized environments, and any non-local database
    target are guarded. Only development/test on a local target is unguarded.
    """
    normalized_environment = str(environment).strip().lower()
    if normalized_environment in STRICT_ENVIRONMENTS:
        return True
    if normalized_environment not in LOCAL_ENVIRONMENTS:
        return True
    return not is_local_database_target(database_url)


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except AttributeError, ValueError:
        return False


def _format_validation_error(label: str, exc: ValidationError) -> str:
    details: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error.get("loc", ())) or "value"
        message = str(error.get("msg", "invalid value"))
        details.append(f"{location}: {message}")
    if not details:
        details.append("invalid value")
    return f"Invalid {label.lower()} account details: {'; '.join(details)}"


def getpass(prompt: str = "") -> str:
    """Read a password without echo through the standard getpass implementation."""
    return getpass_module.getpass(prompt)


def _prompt_account(label: str) -> UserCreate:
    full_name = input(f"{label} full name: ").strip()
    email = input(f"{label} email: ").strip().lower()
    password = getpass(f"{label} password (minimum 8 characters): ")
    confirmation = getpass(f"Confirm {label.lower()} password: ")
    if password != confirmation:
        raise ProvisioningInputError(f"{label} password confirmation does not match.")

    try:
        return UserCreate(full_name=full_name, email=email, password=password)
    except ValidationError as exc:
        raise ProvisioningInputError(_format_validation_error(label, exc)) from None


def _print_result(result: ProvisioningResult) -> None:
    for label, account in (("Admin", result.admin), ("Agent", result.agent)):
        if account.created:
            state = "created"
        else:
            state = "already exists with the required role (unchanged)"
        print(f"{label}: {account.email} [{account.role}] - {state}")
    if not result.changed:
        print("No changes were made.")


def main() -> int:
    environment = _sanitize_component(settings.environment) or "unknown"
    database_url = settings.database_url
    target_description = sanitize_database_target(database_url)
    guarded = requires_guarded_confirmation(settings.environment, database_url)

    print("ResolveX account provisioning")
    print(f"Environment: {environment}")
    print(f"Database target: {target_description}")

    try:
        if guarded:
            if not _stdin_is_tty():
                print(
                    "Error: production, staging, and non-local database targets require "
                    "an interactive TTY.",
                    file=sys.stderr,
                )
                return 2
            confirmation = input(f"Type {GUARDED_CONFIRMATION} exactly to confirm this target: ")
            if confirmation != GUARDED_CONFIRMATION:
                print(
                    "Aborted: exact confirmation was not provided. "
                    "No database connection was made and no accounts were changed.",
                    file=sys.stderr,
                )
                return 2

        admin = _prompt_account("Admin")
        agent = _prompt_account("Agent")
        validate_provisioning_inputs(admin, agent)
    except ProvisioningInputError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except ProvisioningValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except EOFError, KeyboardInterrupt:
        print(
            "Provisioning cancelled. No database connection was made and no accounts were changed.",
            file=sys.stderr,
        )
        return 130

    try:
        with SessionLocal() as db:
            result = provision_accounts(db, admin, agent)
    except (ProvisioningConflictError, ProvisioningValidationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except ProvisioningError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print(
            "Error: Database operation failed; no accounts were changed.",
            file=sys.stderr,
        )
        return 1
    except Exception:
        print(
            "Error: Provisioning failed; no accounts were changed.",
            file=sys.stderr,
        )
        return 1

    _print_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
