from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, get_db, get_rate_limiter
from app.core import security
from app.core.config import settings
from app.core.rate_limit import (
    RateLimitDecision,
    RateLimiter,
    RateLimiterUnavailableError,
    login_account_key,
    login_ip_key,
    normalize_account_identifier,
    registration_ip_key,
)
from app.models.user import User, UserRole
from app.schemas.token import Token
from app.schemas.user import UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["Authentication"])

RATE_LIMIT_DETAIL = "Too many attempts. Please try again later."
RATE_LIMIT_UNAVAILABLE_DETAIL = "Authentication service temporarily unavailable."


def _enforce_rate_limit_decision(decision: RateLimitDecision) -> None:
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(max(1, decision.retry_after_seconds))},
        )


def _consume_rate_limit(
    limiter: RateLimiter,
    key: str,
    *,
    limit: int,
    window_seconds: int,
) -> None:
    try:
        decision = limiter.hit(key, limit=limit, window_seconds=window_seconds)
    except RateLimiterUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=RATE_LIMIT_UNAVAILABLE_DETAIL,
        ) from None
    _enforce_rate_limit_decision(decision)


def _reserve_account_attempt(
    limiter: RateLimiter,
    key: str,
    *,
    limit: int,
    window_seconds: int,
) -> str:
    try:
        reservation = limiter.reserve_attempt(
            key,
            limit=limit,
            window_seconds=window_seconds,
        )
    except RateLimiterUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=RATE_LIMIT_UNAVAILABLE_DETAIL,
        ) from None
    if not reservation.allowed:
        _enforce_rate_limit_decision(RateLimitDecision(False, reservation.retry_after_seconds))
    if reservation.token is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=RATE_LIMIT_UNAVAILABLE_DETAIL,
        )
    return reservation.token


def _commit_account_failure(
    limiter: RateLimiter,
    key: str,
    token: str,
    *,
    window_seconds: int,
) -> bool:
    try:
        return limiter.commit_failure(key, token, window_seconds=window_seconds)
    except RateLimiterUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=RATE_LIMIT_UNAVAILABLE_DETAIL,
        ) from None


def _release_account_attempt(
    limiter: RateLimiter,
    key: str,
    token: str,
) -> None:
    try:
        limiter.release_attempt(key, token)
    except RateLimiterUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=RATE_LIMIT_UNAVAILABLE_DETAIL,
        ) from None


def _release_account_attempt_best_effort(
    limiter: RateLimiter,
    key: str,
    token: str,
) -> None:
    try:
        limiter.release_attempt(key, token)
    except RateLimiterUnavailableError:
        return None


def _invalid_credentials() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect email or password",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def register(
    payload: UserCreate,
    db: Session = Depends(get_db),
    client_ip: str = Depends(get_client_ip),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> User:
    _consume_rate_limit(
        limiter,
        registration_ip_key(client_ip),
        limit=settings.register_rate_limit_ip_attempts,
        window_seconds=settings.register_rate_limit_ip_window_seconds,
    )
    email = str(payload.email).strip().lower()
    existing_user = db.scalar(select(User).where(User.email == email))
    if existing_user:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    user = User(
        full_name=payload.full_name,
        email=email,
        hashed_password=security.hash_password(payload.password),
        role=UserRole.CUSTOMER.value,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="An account with this email already exists"
        ) from exc
    db.refresh(user)
    return user


@router.post("/login", response_model=Token)
def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
    client_ip: str = Depends(get_client_ip),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> Token:
    email = normalize_account_identifier(form_data.username)
    _consume_rate_limit(
        limiter,
        login_ip_key(client_ip),
        limit=settings.login_rate_limit_ip_attempts,
        window_seconds=settings.login_rate_limit_ip_window_seconds,
    )
    account_key = login_account_key(email)
    account_window_seconds = settings.login_rate_limit_account_window_seconds
    reservation_token = _reserve_account_attempt(
        limiter,
        account_key,
        limit=settings.login_rate_limit_account_attempts,
        window_seconds=account_window_seconds,
    )
    reservation_resolved = False
    try:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            security.verify_password(form_data.password, security.DUMMY_PASSWORD_HASH)
            _commit_account_failure(
                limiter,
                account_key,
                reservation_token,
                window_seconds=account_window_seconds,
            )
            reservation_resolved = True
            raise _invalid_credentials()

        if not security.verify_password(form_data.password, user.hashed_password):
            _commit_account_failure(
                limiter,
                account_key,
                reservation_token,
                window_seconds=account_window_seconds,
            )
            reservation_resolved = True
            raise _invalid_credentials()

        if not user.is_active:
            _release_account_attempt(limiter, account_key, reservation_token)
            reservation_resolved = True
            raise HTTPException(status_code=403, detail="This account is inactive")

        access_token = security.create_access_token(subject=str(user.id))
        token_response = Token(access_token=access_token)
        _release_account_attempt(limiter, account_key, reservation_token)
        reservation_resolved = True
        return token_response
    except Exception:
        if not reservation_resolved:
            _release_account_attempt_best_effort(limiter, account_key, reservation_token)
        raise


@router.get("/me", response_model=UserRead)
def read_current_user(current_user: User = Depends(get_current_user)) -> User:
    return current_user
