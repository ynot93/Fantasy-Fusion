from app.db.database import AsyncSessionLocal
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from jose import JWTError
from app.db.auth import models
from app.db.admin.enums import UserStatus
from app.core.security import decode_token, ACCESS_TOKEN_TYPE

# Dependency to get a database session
async def get_db():
    async with AsyncSessionLocal() as session:
        yield session

# Dependency to get the current user
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def ensure_account_usable(user: models.User) -> None:
    """Suspended and locked accounts can't hold a session at all."""
    if user.status != UserStatus.active or user.is_locked:
        raise _unauthorized("This account has been suspended. Contact support.")


async def load_user_from_token(db: AsyncSession, token: str, expected_type: str) -> models.User:
    """Resolve a bearer token to a usable account, or raise 401.

    Rejects tokens of the wrong type (a refresh token is not an access token),
    tokens issued before the account's token_version was last bumped, and
    tokens for suspended or locked accounts.
    """
    try:
        payload = decode_token(token)
    except JWTError:
        raise _unauthorized("Token expired or invalid")
    if payload.get("type") != expected_type:
        raise _unauthorized("Invalid token")
    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        raise _unauthorized("Invalid token")
    user = await db.get(models.User, user_id)
    if not user:
        raise _unauthorized("User not found")
    if payload.get("ver", 0) != user.token_version:
        raise _unauthorized("Session expired. Please log in again.")
    ensure_account_usable(user)
    return user


async def get_current_user(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db)):
    return await load_user_from_token(db, token, ACCESS_TOKEN_TYPE)

async def get_current_linked_fpl_user(current_user: models.User = Depends(get_current_user)) -> models.User:
    """Ensures the user is logged in AND has linked an FPL team (verified or not)."""
    if current_user.fpl_manager_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Link your FPL team first.",
        )
    return current_user

async def get_current_verified_fpl_user(current_user: models.User = Depends(get_current_linked_fpl_user)) -> models.User:
    """Ensures the linked FPL team's ownership has been verified - required for anything involving money."""
    if not current_user.fpl_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verify your FPL team first.",
        )
    return current_user

async def get_current_email_verified_user(current_user: models.User = Depends(get_current_user)) -> models.User:
    """Ensures the account's email address has been confirmed - required before money comes in."""
    if not current_user.email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Confirm your email address first. Check your inbox for the link we sent.",
        )
    return current_user
