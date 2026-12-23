import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

import app.provision_accounts as cli
from app.core.security import verify_password
from app.models.user import User, UserRole
from app.schemas.user import UserCreate
from app.services import provisioning
from app.services.provisioning import (
    ProvisioningConflictError,
    ProvisioningDatabaseError,
    ProvisioningError,
    ProvisioningValidationError,
    provision_accounts,
)

ADMIN_PASSWORD = "AdminStrongPass123!"
AGENT_PASSWORD = "AgentStrongPass123!"
HASHED_PASSWORD = "$argon2id$v=19$m=65536,t=3,p=4$sentinel-hash-value"


def _account(
    *,
    full_name: str = "Admin User",
    email: str = "admin@example.com",
    password: str = ADMIN_PASSWORD,
) -> UserCreate:
    return UserCreate(full_name=full_name, email=email, password=password)


def _new_user(
    *,
    full_name: str,
    email: str,
    role: str,
    hashed_password: str = HASHED_PASSWORD,
) -> User:
    return User(
        full_name=full_name,
        email=email,
        hashed_password=hashed_password,
        role=role,
    )


def _seed(db_session, *users: User) -> None:
    db_session.add_all(users)
    db_session.commit()


def _all_users(db_session) -> dict[str, User]:
    db_session.expire_all()
    return {user.email: user for user in db_session.scalars(select(User)).all()}


def _track_rollbacks(db_session, monkeypatch) -> list[bool]:
    calls: list[bool] = []
    original_rollback = db_session.rollback

    def tracking_rollback() -> None:
        calls.append(True)
        original_rollback()

    monkeypatch.setattr(db_session, "rollback", tracking_rollback)
    return calls


class _Stdin:
    def __init__(self, is_tty: bool) -> None:
        self._is_tty = is_tty

    def isatty(self) -> bool:
        return self._is_tty


def _patch_prompts(monkeypatch, *, text_answers: list[str], secret_answers: list[str]):
    text_iter = iter(text_answers)
    secret_iter = iter(secret_answers)
    input_prompts: list[str] = []
    secret_prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        input_prompts.append(prompt)
        return next(text_iter)

    def fake_getpass(prompt: str = "") -> str:
        secret_prompts.append(prompt)
        return next(secret_iter)

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "getpass", fake_getpass)
    return input_prompts, secret_prompts


def _forbid_session(monkeypatch) -> list[bool]:
    opened: list[bool] = []

    def forbidden_session():
        opened.append(True)
        raise AssertionError("database session must not be opened")

    monkeypatch.setattr(cli, "SessionLocal", forbidden_session)
    return opened


def _configure_cli(
    monkeypatch,
    *,
    environment: str,
    database_url: str,
    is_tty: bool = False,
) -> None:
    monkeypatch.setattr(
        cli,
        "settings",
        SimpleNamespace(environment=environment, database_url=database_url),
    )
    monkeypatch.setattr(cli.sys, "stdin", _Stdin(is_tty))


# ---------------------------------------------------------------------------
# Service: transaction, roles, idempotency, conflicts, rollback
# ---------------------------------------------------------------------------


def test_provision_creates_one_admin_and_one_agent_in_one_commit(db_session, monkeypatch):
    commits = 0
    original_commit = db_session.commit

    def counting_commit() -> None:
        nonlocal commits
        commits += 1
        original_commit()

    monkeypatch.setattr(db_session, "commit", counting_commit)
    hashed_passwords: list[str] = []
    original_hash = provisioning.hash_password

    def recording_hash(password: str) -> str:
        hashed = original_hash(password)
        hashed_passwords.append(hashed)
        return hashed

    monkeypatch.setattr(provisioning, "hash_password", recording_hash)

    result = provision_accounts(
        db_session,
        _account(full_name="Admin Person", email="Admin@Example.com"),
        _account(
            full_name="Agent Person",
            email="Agent@Example.com",
            password=AGENT_PASSWORD,
        ),
    )

    assert commits == 1
    assert len(hashed_passwords) == 2
    assert result.changed is True
    assert result.admin_created is True
    assert result.agent_created is True
    assert result.admin.email == "admin@example.com"
    assert result.admin.role == "admin"
    assert result.admin.created is True
    assert result.agent.email == "agent@example.com"
    assert result.agent.role == "agent"
    assert result.agent.created is True

    users = _all_users(db_session)
    assert set(users) == {"admin@example.com", "agent@example.com"}
    admin = users["admin@example.com"]
    agent = users["agent@example.com"]
    assert admin.id == result.admin.id
    assert agent.id == result.agent.id
    assert admin.full_name == "Admin Person"
    assert agent.full_name == "Agent Person"
    assert admin.role == UserRole.ADMIN.value
    assert agent.role == UserRole.AGENT.value
    assert admin.is_active is True
    assert agent.is_active is True
    assert admin.hashed_password != ADMIN_PASSWORD
    assert agent.hashed_password != AGENT_PASSWORD
    assert admin.hashed_password == hashed_passwords[0]
    assert agent.hashed_password == hashed_passwords[1]
    assert verify_password(ADMIN_PASSWORD, admin.hashed_password)
    assert verify_password(AGENT_PASSWORD, agent.hashed_password)


def test_provision_has_no_arbitrary_role_argument():
    parameters = inspect.signature(provision_accounts).parameters
    assert "role" not in parameters
    assert {"db", "admin", "agent"}.issubset(parameters)


def test_exact_existing_admin_agent_pair_is_an_idempotent_noop(db_session, monkeypatch):
    _seed(
        db_session,
        _new_user(
            full_name="Existing Admin",
            email="admin@example.com",
            role=UserRole.ADMIN.value,
            hashed_password="existing-admin-hash",
        ),
        _new_user(
            full_name="Existing Agent",
            email="agent@example.com",
            role=UserRole.AGENT.value,
            hashed_password="existing-agent-hash",
        ),
        _new_user(
            full_name="Unrelated Customer",
            email="customer@example.com",
            role=UserRole.CUSTOMER.value,
            hashed_password="customer-hash",
        ),
    )
    before = {
        email: (user.id, user.full_name, user.role, user.hashed_password, user.is_active)
        for email, user in _all_users(db_session).items()
    }
    commits = 0

    def forbidden_commit() -> None:
        nonlocal commits
        commits += 1
        raise AssertionError("no-op must not commit")

    monkeypatch.setattr(db_session, "commit", forbidden_commit)

    result = provision_accounts(
        db_session,
        _account(full_name="Changed Admin Name", email="ADMIN@example.com"),
        _account(
            full_name="Changed Agent Name",
            email="Agent@Example.com",
            password=AGENT_PASSWORD,
        ),
    )

    assert commits == 0
    assert result.changed is False
    assert result.admin_created is False
    assert result.agent_created is False
    assert result.admin.email == "admin@example.com"
    assert result.admin.role == "admin"
    assert result.agent.email == "agent@example.com"
    assert result.agent.role == "agent"

    after = {
        email: (user.id, user.full_name, user.role, user.hashed_password, user.is_active)
        for email, user in _all_users(db_session).items()
    }
    assert after == before


@pytest.mark.parametrize(
    "existing",
    [
        [{"email": "admin@example.com", "role": "admin"}],
        [{"email": "agent@example.com", "role": "agent"}],
        [{"email": "admin@example.com", "role": "agent"}],
        [{"email": "admin@example.com", "role": "customer"}],
        [
            {"email": "admin@example.com", "role": "agent"},
            {"email": "agent@example.com", "role": "admin"},
        ],
        [
            {"email": "admin@example.com", "role": "admin"},
            {"email": "agent@example.com", "role": "admin"},
        ],
        [
            {"email": "admin@example.com", "role": "admin"},
            {"email": "agent@example.com", "role": "customer"},
        ],
    ],
)
def test_partial_mismatched_or_role_swapped_accounts_abort_without_changes(
    db_session,
    monkeypatch,
    existing,
):
    seed_users = [
        _new_user(
            full_name=f"Existing {item['role']}",
            email=item["email"],
            role=item["role"],
            hashed_password=f"hash-{item['role']}-{item['email']}",
        )
        for item in existing
    ]
    _seed(db_session, *seed_users)
    before = {
        email: (user.id, user.full_name, user.role, user.hashed_password, user.is_active)
        for email, user in _all_users(db_session).items()
    }
    rollbacks = _track_rollbacks(db_session, monkeypatch)
    commits = 0

    def forbidden_commit() -> None:
        nonlocal commits
        commits += 1
        raise AssertionError("conflict must not commit")

    monkeypatch.setattr(db_session, "commit", forbidden_commit)

    with pytest.raises(ProvisioningConflictError) as exc_info:
        provision_accounts(
            db_session,
            _account(),
            _account(
                full_name="Agent User",
                email="agent@example.com",
                password=AGENT_PASSWORD,
            ),
        )

    assert commits == 0
    assert rollbacks
    message = str(exc_info.value)
    assert "no changes were made" in message.lower()
    assert ADMIN_PASSWORD not in message
    assert AGENT_PASSWORD not in message
    assert "hash-" not in message
    after = {
        email: (user.id, user.full_name, user.role, user.hashed_password, user.is_active)
        for email, user in _all_users(db_session).items()
    }
    assert after == before


def test_unrelated_accounts_remain_untouched_when_creating_pair(db_session):
    _seed(
        db_session,
        _new_user(
            full_name="Existing Customer",
            email="customer@example.com",
            role=UserRole.CUSTOMER.value,
            hashed_password="customer-hash",
        ),
        _new_user(
            full_name="Existing Admin",
            email="other-admin@example.com",
            role=UserRole.ADMIN.value,
            hashed_password="other-admin-hash",
        ),
    )
    before = {
        email: (user.id, user.full_name, user.role, user.hashed_password, user.is_active)
        for email, user in _all_users(db_session).items()
    }

    provision_accounts(
        db_session,
        _account(),
        _account(
            full_name="Agent User",
            email="agent@example.com",
            password=AGENT_PASSWORD,
        ),
    )

    after = _all_users(db_session)
    assert set(after) == {
        "customer@example.com",
        "other-admin@example.com",
        "admin@example.com",
        "agent@example.com",
    }
    for email, snapshot in before.items():
        user = after[email]
        assert (
            user.id,
            user.full_name,
            user.role,
            user.hashed_password,
            user.is_active,
        ) == snapshot


def test_validation_rejects_duplicate_target_email_without_commit(db_session, monkeypatch):
    rollbacks = _track_rollbacks(db_session, monkeypatch)

    with pytest.raises(ProvisioningValidationError):
        provision_accounts(
            db_session,
            _account(email="same@example.com"),
            _account(
                full_name="Agent User",
                email="SAME@example.com",
                password=AGENT_PASSWORD,
            ),
        )

    assert rollbacks
    assert _all_users(db_session) == {}


def test_commit_failure_rolls_back_both_accounts_and_hides_database_details(
    db_session,
    monkeypatch,
):
    rollbacks = _track_rollbacks(db_session, monkeypatch)
    monkeypatch.setattr(provisioning, "hash_password", lambda _password: HASHED_PASSWORD)

    def failing_commit() -> None:
        raise SQLAlchemyError(
            "INSERT INTO users ... VALUES ('admin@example.com', '"
            + HASHED_PASSWORD
            + "') // RAW_SQL_SENTINEL"
        )

    monkeypatch.setattr(db_session, "commit", failing_commit)

    with pytest.raises(ProvisioningDatabaseError) as exc_info:
        provision_accounts(
            db_session,
            _account(),
            _account(
                full_name="Agent User",
                email="agent@example.com",
                password=AGENT_PASSWORD,
            ),
        )

    assert rollbacks
    assert exc_info.value.__cause__ is None
    message = str(exc_info.value)
    assert "no accounts were changed" in message.lower()
    assert "RAW_SQL_SENTINEL" not in message
    assert HASHED_PASSWORD not in message
    assert ADMIN_PASSWORD not in message
    assert AGENT_PASSWORD not in message
    assert _all_users(db_session) == {}


def test_unexpected_failure_during_hashing_rolls_back_and_hides_details(
    db_session,
    monkeypatch,
):
    rollbacks = _track_rollbacks(db_session, monkeypatch)
    calls = 0

    def failing_hash(password: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("INTERNAL_SECRET_DETAIL")
        return HASHED_PASSWORD

    monkeypatch.setattr(provisioning, "hash_password", failing_hash)

    with pytest.raises(ProvisioningError) as exc_info:
        provision_accounts(
            db_session,
            _account(),
            _account(
                full_name="Agent User",
                email="agent@example.com",
                password=AGENT_PASSWORD,
            ),
        )

    assert calls == 2
    assert rollbacks
    assert exc_info.value.__cause__ is None
    assert "INTERNAL_SECRET_DETAIL" not in str(exc_info.value)
    assert _all_users(db_session) == {}


# ---------------------------------------------------------------------------
# Target detection and sanitization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("database_url", "expected_local"),
    [
        ("sqlite://", True),
        ("sqlite:///./resolvex.db", True),
        ("sqlite:///:memory:", True),
        ("postgresql+psycopg://user:pass@localhost/resolvex", True),
        ("postgresql+psycopg://user:pass@LOCALHOST.:5432/resolvex", True),
        ("postgresql+psycopg://user:pass@app.localhost:5432/resolvex", True),
        ("postgresql+psycopg://user:pass@127.0.0.1:5432/resolvex", True),
        ("postgresql+psycopg://user:pass@127.5.5.5:5432/resolvex", True),
        ("postgresql+psycopg://user:pass@[::1]:5432/resolvex", True),
        ("postgresql+psycopg://user:pass@db.example.com:5432/resolvex", False),
        ("postgresql+psycopg://user:pass@10.0.0.5:5432/resolvex", False),
        ("postgresql+psycopg://user:pass@0.0.0.0:5432/resolvex", False),
        ("postgresql+psycopg:///resolvex", False),
        ("not-a-database-url", False),
    ],
)
def test_database_target_locality(database_url, expected_local):
    assert cli.is_local_database_target(database_url) is expected_local


@pytest.mark.parametrize(
    ("environment", "database_url", "expected"),
    [
        ("development", "sqlite:///./resolvex.db", False),
        ("test", "sqlite://", False),
        ("development", "postgresql+psycopg://u:p@localhost:5432/resolvex", False),
        ("test", "postgresql+psycopg://u:p@127.0.0.1:5432/resolvex", False),
        ("production", "sqlite:///./resolvex.db", True),
        ("production", "postgresql+psycopg://u:p@localhost:5432/resolvex", True),
        ("staging", "sqlite:///./resolvex.db", True),
        ("staging", "postgresql+psycopg://u:p@localhost:5432/resolvex", True),
        ("development", "postgresql+psycopg://u:p@db.example.com:5432/resolvex", True),
        ("test", "postgresql+psycopg://u:p@203.0.113.10:5432/resolvex", True),
        ("production", "postgresql+psycopg://u:p@db.example.com:5432/resolvex", True),
        ("custom", "sqlite://", True),
    ],
)
def test_guarded_confirmation_requirements(environment, database_url, expected):
    assert cli.requires_guarded_confirmation(environment, database_url) is expected


def test_sanitize_database_target_removes_credentials_query_and_fragment():
    description = cli.sanitize_database_target(
        "postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5433/"
        "resolvex?sslmode=require&password=QuerySecret#fragment-secret"
    )

    assert "postgresql" in description
    assert "db.example.com" in description
    assert "5433" in description
    assert "resolvex" in description
    for forbidden in (
        "alice",
        "SuperSecretDbPass",
        "QuerySecret",
        "sslmode",
        "fragment-secret",
    ):
        assert forbidden not in description


def test_sanitize_sqlite_target_does_not_expose_full_path():
    description = cli.sanitize_database_target("sqlite:///C:/Users/private/resolvex.db")

    assert "sqlite" in description
    assert "resolvex.db" in description
    assert "local" in description
    assert "Users" not in description
    assert "private" not in description


def test_sanitize_invalid_database_target_does_not_echo_raw_url():
    description = cli.sanitize_database_target(
        "postgresql+psycopg://alice:SuperSecretDbPass@[broken"
    )

    assert description == "unrecognized database target"
    assert "alice" not in description
    assert "SuperSecretDbPass" not in description


# ---------------------------------------------------------------------------
# CLI: local flow, interactive getpass, confirmation, no DB before confirmation
# ---------------------------------------------------------------------------


def test_cli_local_target_provisions_with_getpass_and_confirmation(
    monkeypatch,
    session_factory,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite:///./resolvex.db",
        is_tty=False,
    )
    input_prompts, secret_prompts = _patch_prompts(
        monkeypatch,
        text_answers=[
            "Admin Person",
            "Admin@Example.com",
            "Agent Person",
            "Agent@Example.com",
        ],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )
    monkeypatch.setattr(cli, "SessionLocal", session_factory)

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 0
    assert len(input_prompts) == 4
    assert len(secret_prompts) == 4
    assert all("password" in prompt.lower() for prompt in secret_prompts)
    assert "Type PROVISION" not in captured.out

    with session_factory() as db:
        users = {user.email: user for user in db.scalars(select(User)).all()}
    assert set(users) == {"admin@example.com", "agent@example.com"}
    assert users["admin@example.com"].role == UserRole.ADMIN.value
    assert users["agent@example.com"].role == UserRole.AGENT.value
    assert verify_password(ADMIN_PASSWORD, users["admin@example.com"].hashed_password)
    assert verify_password(AGENT_PASSWORD, users["agent@example.com"].hashed_password)

    output = captured.out + captured.err
    assert "created" in captured.out.lower()
    for forbidden in (
        ADMIN_PASSWORD,
        AGENT_PASSWORD,
        users["admin@example.com"].hashed_password,
        users["agent@example.com"].hashed_password,
        "$argon2",
        "Traceback",
    ):
        assert forbidden not in output


def test_cli_local_target_second_run_is_idempotent_noop(
    monkeypatch,
    session_factory,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite:///./resolvex.db",
    )
    monkeypatch.setattr(cli, "SessionLocal", session_factory)
    _patch_prompts(
        monkeypatch,
        text_answers=["Admin", "admin@example.com", "Agent", "agent@example.com"],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )
    assert cli.main() == 0
    capsys.readouterr()
    with session_factory() as db:
        before = {
            user.email: (user.id, user.full_name, user.role, user.hashed_password)
            for user in db.scalars(select(User)).all()
        }

    _patch_prompts(
        monkeypatch,
        text_answers=[
            "Different Admin",
            "ADMIN@example.com",
            "Different Agent",
            "AGENT@example.com",
        ],
        secret_answers=[
            "DifferentPass123!",
            "DifferentPass123!",
            "OtherAgentPass123!",
            "OtherAgentPass123!",
        ],
    )
    assert cli.main() == 0

    captured = capsys.readouterr()
    assert "already exists" in captured.out.lower()
    assert "no changes were made" in captured.out.lower()
    with session_factory() as db:
        after = {
            user.email: (user.id, user.full_name, user.role, user.hashed_password)
            for user in db.scalars(select(User)).all()
        }
    assert after == before


@pytest.mark.parametrize(
    ("environment", "database_url"),
    [
        (
            "production",
            "postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5432/resolvex",
        ),
        (
            "staging",
            "postgresql+psycopg://alice:SuperSecretDbPass@localhost:5432/resolvex",
        ),
        (
            "development",
            "postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5432/resolvex",
        ),
        (
            "test",
            "postgresql+psycopg://alice:SuperSecretDbPass@203.0.113.10:5432/resolvex",
        ),
    ],
)
def test_cli_requires_tty_for_guarded_targets_before_any_database_access(
    monkeypatch,
    capsys,
    environment,
    database_url,
):
    _configure_cli(
        monkeypatch,
        environment=environment,
        database_url=database_url,
        is_tty=False,
    )
    opened = _forbid_session(monkeypatch)

    def forbidden_prompt(*_args, **_kwargs):
        raise AssertionError("prompts must not run without a TTY on a guarded target")

    monkeypatch.setattr("builtins.input", forbidden_prompt)
    monkeypatch.setattr(cli, "getpass", forbidden_prompt)

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 2
    assert opened == []
    assert "TTY" in captured.err
    output = captured.out + captured.err
    assert "SuperSecretDbPass" not in output
    assert "alice" not in output
    assert "database" in captured.out.lower()


@pytest.mark.parametrize(
    "confirmation",
    ["", "yes", "provision", "PROVISION ", " PROVISION", "PROVISION\n"],
)
def test_cli_requires_exact_confirmation_for_guarded_target_without_database_access(
    monkeypatch,
    capsys,
    confirmation,
):
    _configure_cli(
        monkeypatch,
        environment="production",
        database_url=("postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5432/resolvex"),
        is_tty=True,
    )
    opened = _forbid_session(monkeypatch)
    prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return confirmation

    def forbidden_getpass(*_args, **_kwargs):
        raise AssertionError("password prompts must not run before confirmation")

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "getpass", forbidden_getpass)

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 2
    assert opened == []
    assert len(prompts) == 1
    assert "Aborted" in captured.err
    assert "Traceback" not in captured.out + captured.err
    assert "SuperSecretDbPass" not in captured.out + captured.err


@pytest.mark.parametrize(
    ("environment", "database_url"),
    [
        (
            "production",
            "postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5432/resolvex",
        ),
        (
            "staging",
            "postgresql+psycopg://alice:SuperSecretDbPass@localhost:5432/resolvex",
        ),
        (
            "development",
            "postgresql+psycopg://alice:SuperSecretDbPass@db.example.com:5432/resolvex",
        ),
    ],
)
def test_cli_guarded_target_provisions_only_after_exact_confirmation(
    monkeypatch,
    session_factory,
    capsys,
    environment,
    database_url,
):
    _configure_cli(
        monkeypatch,
        environment=environment,
        database_url=database_url,
        is_tty=True,
    )
    input_prompts, _ = _patch_prompts(
        monkeypatch,
        text_answers=[
            "PROVISION",
            "Admin Person",
            "admin@example.com",
            "Agent Person",
            "agent@example.com",
        ],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )
    monkeypatch.setattr(cli, "SessionLocal", session_factory)

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Type PROVISION" in input_prompts[0]
    output = captured.out + captured.err
    assert "db.example.com" in captured.out or "localhost" in captured.out
    for forbidden in (
        "alice",
        "SuperSecretDbPass",
        ADMIN_PASSWORD,
        AGENT_PASSWORD,
        "$argon2",
    ):
        assert forbidden not in output
    with session_factory() as db:
        users = {user.email: user for user in db.scalars(select(User)).all()}
    assert set(users) == {"admin@example.com", "agent@example.com"}
    assert users["admin@example.com"].role == UserRole.ADMIN.value
    assert users["agent@example.com"].role == UserRole.AGENT.value


def test_cli_password_confirmation_mismatch_aborts_before_database(
    monkeypatch,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite://",
    )
    opened = _forbid_session(monkeypatch)
    _patch_prompts(
        monkeypatch,
        text_answers=["Admin Person", "admin@example.com"],
        secret_answers=["FirstSecret123!", "DifferentSecret123!"],
    )

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 2
    assert opened == []
    assert "does not match" in captured.err
    output = captured.out + captured.err
    assert "FirstSecret123!" not in output
    assert "DifferentSecret123!" not in output
    assert "Traceback" not in output


@pytest.mark.parametrize(
    ("full_name", "email", "password"),
    [
        ("A", "admin@example.com", "ValidPass123!"),
        ("Admin Person", "not-an-email", "ValidPass123!"),
        ("Admin Person", "admin@example.com", "Short1!"),
        ("Admin Person", "admin@example.com", "x" * 129),
    ],
)
def test_cli_uses_user_create_validation_without_echoing_secrets(
    monkeypatch,
    capsys,
    full_name,
    email,
    password,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite://",
    )
    opened = _forbid_session(monkeypatch)
    _patch_prompts(
        monkeypatch,
        text_answers=[full_name, email],
        secret_answers=[password, password],
    )

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 2
    assert opened == []
    output = captured.out + captured.err
    assert password not in output
    assert "Traceback" not in output
    assert "Invalid admin account details" in captured.err


def test_cli_rejects_identical_admin_and_agent_emails_before_database(
    monkeypatch,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite://",
    )
    opened = _forbid_session(monkeypatch)
    _patch_prompts(
        monkeypatch,
        text_answers=[
            "Admin Person",
            "same@example.com",
            "Agent Person",
            "SAME@example.com",
        ],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 2
    assert opened == []
    assert "must be different" in captured.err
    output = captured.out + captured.err
    assert ADMIN_PASSWORD not in output
    assert AGENT_PASSWORD not in output


def test_cli_conflict_with_existing_account_leaves_database_unchanged(
    monkeypatch,
    session_factory,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite://",
    )
    with session_factory() as db:
        db.add(
            _new_user(
                full_name="Existing Customer",
                email="admin@example.com",
                role=UserRole.CUSTOMER.value,
                hashed_password="existing-customer-hash",
            )
        )
        db.commit()
    _patch_prompts(
        monkeypatch,
        text_answers=["Admin Person", "admin@example.com", "Agent", "agent@example.com"],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )
    monkeypatch.setattr(cli, "SessionLocal", session_factory)

    exit_code = cli.main()

    captured = capsys.readouterr()
    assert exit_code == 1
    output = captured.out + captured.err
    assert "do not match" in captured.err.lower()
    assert "Traceback" not in output
    for forbidden in (
        ADMIN_PASSWORD,
        AGENT_PASSWORD,
        "existing-customer-hash",
        "$argon2",
    ):
        assert forbidden not in output
    with session_factory() as db:
        users = {user.email: user for user in db.scalars(select(User)).all()}
    assert set(users) == {"admin@example.com"}
    assert users["admin@example.com"].role == UserRole.CUSTOMER.value
    assert users["admin@example.com"].hashed_password == "existing-customer-hash"


def test_cli_unexpected_failure_and_sql_errors_are_reported_without_details(
    monkeypatch,
    capsys,
):
    _configure_cli(
        monkeypatch,
        environment="development",
        database_url="sqlite://",
    )
    _patch_prompts(
        monkeypatch,
        text_answers=["Admin Person", "admin@example.com", "Agent", "agent@example.com"],
        secret_answers=[
            ADMIN_PASSWORD,
            ADMIN_PASSWORD,
            AGENT_PASSWORD,
            AGENT_PASSWORD,
        ],
    )

    class BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    def unexpected_failure(*_args, **_kwargs):
        raise RuntimeError("RAW_SQL_AND_SECRET_DETAIL")

    monkeypatch.setattr(cli, "SessionLocal", BrokenSession)
    monkeypatch.setattr(cli, "provision_accounts", unexpected_failure)

    exit_code = cli.main()

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert exit_code == 1
    assert "RAW_SQL_AND_SECRET_DETAIL" not in output
    assert ADMIN_PASSWORD not in output
    assert AGENT_PASSWORD not in output
    assert "Traceback" not in output
    assert "no accounts were changed" in captured.err.lower()


def test_provisioning_code_does_not_create_schema():
    project_root = Path(__file__).resolve().parents[1]
    for relative_path in (
        "app/services/provisioning.py",
        "app/provision_accounts.py",
    ):
        source = (project_root / relative_path).read_text(encoding="utf-8")
        assert "create_all" not in source
