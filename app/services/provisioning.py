from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.user import User, UserRole
from app.schemas.user import UserCreate


class ProvisioningError(Exception):
    """Base class for operator-safe account provisioning errors."""


class ProvisioningValidationError(ProvisioningError):
    """Raised when provisioning input is invalid before any writes."""


class ProvisioningConflictError(ProvisioningError):
    """Raised when existing accounts do not match the required pair."""


class ProvisioningDatabaseError(ProvisioningError):
    """Raised when the provisioning transaction cannot be committed."""


@dataclass(frozen=True)
class ProvisionedAccount:
    id: int
    full_name: str
    email: str
    role: str
    created: bool


@dataclass(frozen=True)
class ProvisioningResult:
    admin: ProvisionedAccount
    agent: ProvisionedAccount

    @property
    def admin_created(self) -> bool:
        return self.admin.created

    @property
    def agent_created(self) -> bool:
        return self.agent.created

    @property
    def changed(self) -> bool:
        return self.admin_created or self.agent_created


def _normalize_email(email: str) -> str:
    return str(email).strip().lower()


def validate_provisioning_inputs(
    admin: UserCreate,
    agent: UserCreate,
) -> tuple[str, str]:
    """Return normalized emails after enforcing cross-account rules."""
    if not isinstance(admin, UserCreate) or not isinstance(agent, UserCreate):
        raise ProvisioningValidationError(
            "Admin and Agent account details must be validated with UserCreate."
        )

    admin_email = _normalize_email(admin.email)
    agent_email = _normalize_email(agent.email)
    if admin_email == agent_email:
        raise ProvisioningValidationError("Admin and Agent email addresses must be different.")
    return admin_email, agent_email


def _account_snapshot(user: User, *, created: bool) -> ProvisionedAccount:
    return ProvisionedAccount(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=user.role,
        created=created,
    )


def provision_accounts(
    db: Session,
    admin: UserCreate,
    agent: UserCreate,
) -> ProvisioningResult:
    """Create one Admin and one Agent in a single transaction.

    Roles are fixed and cannot be supplied by the caller. Existing accounts
    under the requested emails are accepted only when both already exist as the
    exact Admin/Agent pair, in which case nothing is modified. Any partial,
    mismatched, or role-swapped existing state aborts without changes.
    """
    try:
        admin_email, agent_email = validate_provisioning_inputs(admin, agent)

        existing_users = list(
            db.scalars(select(User).where(User.email.in_((admin_email, agent_email)))).all()
        )
        existing_by_email = {user.email: user for user in existing_users}
        existing_admin = existing_by_email.get(admin_email)
        existing_agent = existing_by_email.get(agent_email)

        if existing_admin is not None or existing_agent is not None:
            if (
                existing_admin is not None
                and existing_agent is not None
                and existing_admin.role == UserRole.ADMIN.value
                and existing_agent.role == UserRole.AGENT.value
            ):
                return ProvisioningResult(
                    admin=_account_snapshot(existing_admin, created=False),
                    agent=_account_snapshot(existing_agent, created=False),
                )
            raise ProvisioningConflictError(
                "Existing accounts do not match the required Admin and Agent "
                "email/role pair; no changes were made."
            )

        admin_user = User(
            full_name=admin.full_name,
            email=admin_email,
            hashed_password=hash_password(admin.password),
            role=UserRole.ADMIN.value,
        )
        agent_user = User(
            full_name=agent.full_name,
            email=agent_email,
            hashed_password=hash_password(agent.password),
            role=UserRole.AGENT.value,
        )

        db.add_all([admin_user, agent_user])
        db.flush()
        admin_snapshot = _account_snapshot(admin_user, created=True)
        agent_snapshot = _account_snapshot(agent_user, created=True)
        db.commit()
        return ProvisioningResult(admin=admin_snapshot, agent=agent_snapshot)
    except ProvisioningError:
        db.rollback()
        raise
    except SQLAlchemyError:
        db.rollback()
        raise ProvisioningDatabaseError(
            "Database operation failed; no accounts were changed."
        ) from None
    except Exception:
        db.rollback()
        raise ProvisioningError("Provisioning failed; no accounts were changed.") from None


# Explicit descriptive alias for callers that prefer the operation name.
provision_admin_and_agent = provision_accounts
