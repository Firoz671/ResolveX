import logging
import threading
from collections.abc import Generator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import InvalidTokenError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.rate_limit import RateLimiter, get_active_rate_limiter
from app.core.security import decode_access_token
from app.db.session import SessionLocal
from app.models.user import User, UserRole
from app.services.attachment_storage import AttachmentStorage, AttachmentStorageBackend
from app.services.supabase_attachment_storage import SupabaseAttachmentStorage

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
logger = logging.getLogger(__name__)

_supabase_storage_lock = threading.Lock()
_supabase_storage: SupabaseAttachmentStorage | None = None
_supabase_storage_key: tuple[object, ...] | None = None


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _supabase_storage_settings_key() -> tuple[object, ...]:
    return (
        id(settings),
        getattr(settings, "supabase_storage_bucket_name", None),
        getattr(settings, "supabase_storage_endpoint_url", None),
        getattr(settings, "supabase_storage_region", None),
        id(getattr(settings, "supabase_storage_access_key_id", None)),
        id(getattr(settings, "supabase_storage_secret_access_key", None)),
    )


def _close_supabase_storage(storage: SupabaseAttachmentStorage) -> None:
    try:
        storage.close()
    except Exception:
        logger.warning("Failed to close Supabase attachment storage")


def _get_supabase_storage() -> SupabaseAttachmentStorage:
    global _supabase_storage, _supabase_storage_key
    key = _supabase_storage_settings_key()
    with _supabase_storage_lock:
        if _supabase_storage is None or _supabase_storage_key != key:
            previous = _supabase_storage
            _supabase_storage = None
            _supabase_storage_key = None
            if previous is not None:
                _close_supabase_storage(previous)
            try:
                storage = SupabaseAttachmentStorage.from_settings(settings)
            except Exception as exc:
                logger.error(
                    "Failed to initialize Supabase attachment storage (%s)",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Attachment storage is unavailable",
                ) from None
            _supabase_storage = storage
            _supabase_storage_key = key
        return _supabase_storage


def close_attachment_storage() -> None:
    global _supabase_storage, _supabase_storage_key
    with _supabase_storage_lock:
        storage = _supabase_storage
        _supabase_storage = None
        _supabase_storage_key = None
    if storage is not None:
        _close_supabase_storage(storage)


def get_attachment_storage() -> AttachmentStorageBackend:
    if settings.attachment_storage_backend == "supabase":
        return _get_supabase_storage()
    return AttachmentStorage(settings.attachment_storage_dir)


def get_client_ip(request: Request) -> str:
    if request.client is None or not request.client.host:
        return "unknown"
    return request.client.host


def get_rate_limiter() -> RateLimiter:
    return get_active_rate_limiter()


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_access_token(token)
        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject:
            raise credentials_exception
        user_id = int(subject)
    except InvalidTokenError, ValueError, TypeError:
        raise credentials_exception

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise credentials_exception
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != UserRole.ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required",
        )
    return current_user


def require_customer(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != UserRole.CUSTOMER.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Customer access required",
        )
    return current_user


def require_agent(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != UserRole.AGENT.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent access required",
        )
    return current_user


def require_staff(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role not in (UserRole.ADMIN.value, UserRole.AGENT.value):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Staff access required",
        )
    return current_user
