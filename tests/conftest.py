# ruff: noqa: E402
import os

# Settings are constructed when application modules are imported, so configure
# the test environment before importing anything from app.
# The default keeps the suite on in-memory SQLite. Set TEST_DATABASE_URL to a
# PostgreSQL URL to exercise the same application tests against PostgreSQL.
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "sqlite://")
os.environ["ENVIRONMENT"] = "test"
os.environ["DEBUG"] = "False"
os.environ["SECRET_KEY"] = "test-only-0123456789abcdef0123456789abcdef"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_attachment_storage, get_db
from app.core import security
from app.db.base import Base
from app.db.session import create_db_engine
from app.main import app
from app.models import User  # noqa: F401
from app.services.attachment_storage import AttachmentStorage


def _test_engine_poolclass():
    url = make_url(TEST_DATABASE_URL)
    if url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
        return StaticPool
    return None


test_engine = create_db_engine(TEST_DATABASE_URL, poolclass=_test_engine_poolclass())
TestingSessionLocal = sessionmaker(
    bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
)

# Captured before the session fixture swaps in the low-cost test hasher so that
# security tests can still assert the real production Argon2 configuration.
PRODUCTION_PASSWORD_HASH = security.password_hash
TEST_PASSWORD_HASH = PasswordHash((Argon2Hasher(time_cost=1, memory_cost=1024, parallelism=1),))


@pytest.fixture(scope="session", autouse=True)
def fast_password_hashing():
    """Use a low-cost Argon2 hasher for the test session only.

    Production keeps ``PasswordHash.recommended()`` in ``app.core.security``;
    this fixture swaps the module attribute and restores it afterwards.
    """
    original = security.password_hash
    original_dummy_hash = security.DUMMY_PASSWORD_HASH
    security.password_hash = TEST_PASSWORD_HASH
    security.DUMMY_PASSWORD_HASH = TEST_PASSWORD_HASH.hash(security.DUMMY_PASSWORD)
    try:
        yield TEST_PASSWORD_HASH
    finally:
        security.password_hash = original
        security.DUMMY_PASSWORD_HASH = original_dummy_hash


@pytest.fixture(scope="session")
def production_password_hash():
    """Return the unmodified production hasher for explicit security checks."""
    return PRODUCTION_PASSWORD_HASH


@pytest.fixture(scope="session", autouse=True)
def dispose_test_engine():
    """Release pooled connections after the test session, including PostgreSQL."""
    yield
    test_engine.dispose()


@pytest.fixture()
def attachment_storage(tmp_path):
    return AttachmentStorage(tmp_path / "attachments")


def _reset_test_database() -> None:
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)


@pytest.fixture()
def client(attachment_storage):
    _reset_test_database()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_attachment_storage] = lambda: attachment_storage
    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture()
def session_factory(client):
    """Expose the test-database session factory for arranging API test data.

    Depends on the client fixture so the tables exist for the test's duration.
    """
    return TestingSessionLocal


@pytest.fixture()
def db_session():
    _reset_test_database()
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=test_engine)
