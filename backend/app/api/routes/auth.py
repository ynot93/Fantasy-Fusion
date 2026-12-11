from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.auth import schemas, models, crud
from app.core import security
from app.core.config import settings
from app.core.rate_limit import (
    client_ip,
    login_rate_limiter,
    login_ip_rate_limiter,
    signup_rate_limiter,
    password_reset_rate_limiter,
    email_verification_rate_limiter,
)
from app.services.email import send_email
from app.api.deps import get_db, get_current_user, load_user_from_token, ensure_account_usable

router = APIRouter()


def _issue_tokens(user: models.User) -> dict:
    claims = {"sub": str(user.id), "role": user.role, "ver": user.token_version}
    return {
        "access_token": security.create_access_token(data=claims),
        "refresh_token": security.create_refresh_token(data=claims),
        "token_type": "bearer",
        "user": user,
    }


def _frontend_link(path: str, token: str) -> str:
    """A link that opens the mobile app where it is installed and the SPA otherwise.

    iOS Universal Links and Android App Links match on the URL *path*, so the route
    is a real path under /l/ (the apps claim /l/*). The token rides in the fragment,
    which browsers never send to the server - it stays out of web-server logs. In a
    browser, frontend/index.tsx turns /l/<path>#token=… into the hash route
    /#/<path>?token=… that the SPA's HashRouter understands."""
    return f"{settings.FRONTEND_URL.rstrip('/')}/l/{path}#token={token}"


def _queue_verification_email(background_tasks: BackgroundTasks, user: models.User) -> None:
    token = security.create_email_verification_token(user.id, user.email)
    link = _frontend_link("verify-email", token)
    background_tasks.add_task(
        send_email,
        user.email,
        "Confirm your Fantasy Fusion email address",
        "Welcome to Fantasy Fusion.\n\n"
        f"Confirm this email address (the link expires in {settings.EMAIL_VERIFICATION_EXPIRE_HOURS} hours):\n{link}\n\n"
        "If you didn't create an account, ignore this email.",
    )


@router.post("/signup", response_model=schemas.Token, status_code=status.HTTP_201_CREATED)
async def signup(
    request: Request,
    user_in: schemas.UserCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    signup_rate_limiter.check(client_ip(request))

    if await crud.get_user_by_email(db, user_in.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")
    try:
        user = await crud.create_user(db, user_in)
    except IntegrityError:
        # Lost a race with a concurrent signup for the same email
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")
    _queue_verification_email(background_tasks, user)
    return _issue_tokens(user)


@router.post("/login", response_model=schemas.Token)
async def login(
    request: Request,
    credentials: schemas.UserLogin,
    db: AsyncSession = Depends(get_db),
):
    ip = client_ip(request)
    login_ip_rate_limiter.check(ip)
    login_rate_limiter.check(f"{ip}|{credentials.email.lower()}")

    user = await crud.get_user_by_email(db, credentials.email)
    if not user or not security.verify_password(credentials.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
    # Only after the password checks out, so this can't be used to probe which accounts exist
    ensure_account_usable(user)

    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)
    return _issue_tokens(user)


@router.post("/refresh", response_model=schemas.Token)
async def refresh(body: schemas.RefreshRequest, db: AsyncSession = Depends(get_db)):
    """Exchange a refresh token for a fresh access + refresh pair."""
    user = await load_user_from_token(db, body.refresh_token, security.REFRESH_TOKEN_TYPE)
    return _issue_tokens(user)


_RESET_REQUESTED = {"detail": "If an account exists for that email, we've sent a link to reset its password."}


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(
    request: Request,
    body: schemas.PasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    password_reset_rate_limiter.check(client_ip(request))

    user = await crud.get_user_by_email(db, body.email)
    # Same response whether or not the account exists, so this can't be used to
    # discover which emails are registered; sending happens in the background so
    # timing doesn't give it away either.
    if user:
        token = security.create_password_reset_token(user.id, user.hashed_password)
        link = _frontend_link("reset-password", token)
        background_tasks.add_task(
            send_email,
            user.email,
            "Reset your Fantasy Fusion password",
            "Someone asked to reset the password for your Fantasy Fusion account.\n\n"
            f"Reset it here (the link expires in {settings.PASSWORD_RESET_EXPIRE_MINUTES} minutes):\n{link}\n\n"
            "If this wasn't you, ignore this email - your password won't change.",
        )
    return _RESET_REQUESTED


@router.post("/password-reset/confirm")
async def confirm_password_reset(body: schemas.PasswordResetConfirm, db: AsyncSession = Depends(get_db)):
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This reset link is invalid or has expired. Request a new one.",
    )
    claims = security.read_password_reset_token(body.token)
    if claims is None:
        raise invalid
    user_id, fingerprint = claims
    user = await db.get(models.User, user_id)
    # Fingerprint mismatch means the password already changed since the link was issued
    if not user or not security.password_fingerprint_matches(user.hashed_password, fingerprint):
        raise invalid

    user.hashed_password = security.get_password_hash(body.password)
    # Whoever held a session under the old password loses it
    user.token_version += 1
    # The link went to the account's inbox, so using it also proves the address
    user.email_verified = True
    await db.commit()
    return {"detail": "Your password has been reset. You can now log in."}


@router.post("/verify-email", response_model=schemas.UserResponse)
async def verify_email(body: schemas.EmailVerificationConfirm, db: AsyncSession = Depends(get_db)):
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This confirmation link is invalid or has expired. Request a new one.",
    )
    claims = security.read_email_verification_token(body.token)
    if claims is None:
        raise invalid
    user_id, email = claims
    user = await db.get(models.User, user_id)
    if not user or user.email != email:
        raise invalid
    if not user.email_verified:
        user.email_verified = True
        await db.commit()
        await db.refresh(user)
    return user


@router.post("/verify-email/resend", status_code=status.HTTP_202_ACCEPTED)
async def resend_verification_email(
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(get_current_user),
):
    if current_user.email_verified:
        return {"detail": "Your email address is already confirmed."}
    email_verification_rate_limiter.check(f"user:{current_user.id}")
    _queue_verification_email(background_tasks, current_user)
    return {"detail": "We've sent a new confirmation link."}


@router.get("/me", response_model=schemas.UserResponse)
async def me(current_user: models.User = Depends(get_current_user)):
    return current_user


@router.patch("/me", response_model=schemas.UserResponse)
async def update_me(
    body: schemas.ProfileUpdate,
    current_user: models.User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Set the M-Pesa number deposits are requested from and withdrawals are sent to."""
    current_user.phone_number = body.phone_number
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That phone number is already used by another account.")
    await db.refresh(current_user)
    return current_user
