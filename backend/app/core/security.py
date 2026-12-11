from jose import JWTError, jwt
from datetime import datetime, timedelta, timezone
from typing import Optional
from app.core.config import settings
import hashlib, hmac
import bcrypt

# Passwords are hashed with bcrypt directly (passlib, used previously, is
# unmaintained). The stored format is unchanged ($2b$...), so existing hashes
# keep verifying.

def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("ascii"))
    except ValueError:
        # Malformed stored hash, or a password longer than bcrypt's 72-byte limit
        return False

def create_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    to_encode["exp"] = datetime.now(timezone.utc) + expires_delta
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.ALGORITHM)

# Every bearer token carries a `type`. Only "access" tokens authenticate API
# calls; a "refresh" token can only be exchanged at POST /auth/refresh.
ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"

def create_access_token(data: dict):
    return create_token({**data, "type": ACCESS_TOKEN_TYPE}, timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))

def create_refresh_token(data: dict):
    return create_token({**data, "type": REFRESH_TOKEN_TYPE}, timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))

def decode_token(token: str):
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.ALGORITHM])

# --- Password reset tokens ---
# Signed with a separate derived key so a reset token can never be used as a
# bearer token (decode_token rejects it) and an access token can never reset a
# password. The token also carries a fingerprint of the current password hash,
# so it stops working as soon as the password changes - i.e. it is single-use,
# without needing a tokens table.
_RESET_PURPOSE = "password_reset"


def _reset_signing_key() -> str:
    return f"{settings.JWT_SECRET_KEY}:{_RESET_PURPOSE}"


def _password_fingerprint(hashed_password: str) -> str:
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:32]


def create_password_reset_token(user_id: int, hashed_password: str) -> str:
    claims = {
        "sub": str(user_id),
        "purpose": _RESET_PURPOSE,
        "pwd": _password_fingerprint(hashed_password),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
    }
    return jwt.encode(claims, _reset_signing_key(), algorithm=settings.ALGORITHM)


def read_password_reset_token(token: str) -> tuple[int, str] | None:
    """Returns (user_id, password_fingerprint) for a valid, unexpired reset token, else None.
    The caller must still check the fingerprint against the user's current hash."""
    try:
        payload = jwt.decode(token, _reset_signing_key(), algorithms=[settings.ALGORITHM])
        if payload.get("purpose") != _RESET_PURPOSE:
            return None
        return int(payload["sub"]), payload["pwd"]
    except (JWTError, KeyError, TypeError, ValueError):
        return None


def password_fingerprint_matches(hashed_password: str, fingerprint: str) -> bool:
    return hmac.compare_digest(_password_fingerprint(hashed_password), fingerprint)


# --- Email verification tokens ---
# Same idea as reset tokens: a separate derived key, so these can never be used
# as bearer tokens. The token is bound to the address it was sent to, so it
# stops working if the account's email changes.
_VERIFY_PURPOSE = "email_verify"


def _verify_signing_key() -> str:
    return f"{settings.JWT_SECRET_KEY}:{_VERIFY_PURPOSE}"


def create_email_verification_token(user_id: int, email: str) -> str:
    claims = {
        "sub": str(user_id),
        "purpose": _VERIFY_PURPOSE,
        "email": email,
        "exp": datetime.now(timezone.utc) + timedelta(hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS),
    }
    return jwt.encode(claims, _verify_signing_key(), algorithm=settings.ALGORITHM)


def read_email_verification_token(token: str) -> tuple[int, str] | None:
    """Returns (user_id, email) for a valid, unexpired verification token, else None."""
    try:
        payload = jwt.decode(token, _verify_signing_key(), algorithms=[settings.ALGORITHM])
        if payload.get("purpose") != _VERIFY_PURPOSE:
            return None
        return int(payload["sub"]), payload["email"]
    except (JWTError, KeyError, TypeError, ValueError):
        return None


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
