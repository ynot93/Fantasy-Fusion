from __future__ import annotations
import time
from fastapi import HTTPException, Request, status

from app.core.config import settings


def client_ip(request: Request) -> str:
    """The caller's IP address.

    X-Forwarded-For is only believed when TRUSTED_PROXY_COUNT says how many
    proxies of ours sit in front of the API; each appends one address, so the
    real client is that many entries from the right. Without that setting the
    header is attacker-controlled and ignored.
    """
    hops = settings.TRUSTED_PROXY_COUNT
    if hops > 0:
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"


class FixedWindowRateLimiter:
    """
    In-process, per-key sliding-window rate limiter.

    Not shared across multiple backend workers/processes - fine for a single
    uvicorn process, but a Redis-backed limiter would be needed if this
    backend ever scales out to multiple instances.
    """

    # Above this many tracked keys, expired ones are swept so the dict can't grow without bound.
    _SWEEP_THRESHOLD = 10_000

    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._hits: dict[str, list[float]] = {}

    def check(self, key: str) -> None:
        now = time.monotonic()
        window_start = now - self.window_seconds
        if len(self._hits) > self._SWEEP_THRESHOLD:
            self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > window_start}
        hits = [t for t in self._hits.get(key, []) if t > window_start]
        if len(hits) >= self.max_attempts:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Please try again later.",
            )
        hits.append(now)
        self._hits[key] = hits

    def reset(self) -> None:
        self._hits.clear()


# Keyed per IP + email: guessing one account's password is limited without one
# busy address (an office, a mobile carrier) locking everybody out.
login_rate_limiter = FixedWindowRateLimiter(max_attempts=5, window_seconds=15 * 60)
# Keyed per IP: a wider net for one address trying many different accounts.
login_ip_rate_limiter = FixedWindowRateLimiter(max_attempts=50, window_seconds=15 * 60)
# Keyed per IP: each signup creates an account and sends an email.
signup_rate_limiter = FixedWindowRateLimiter(max_attempts=10, window_seconds=60 * 60)
# Keyed per IP: each request can send an email.
password_reset_rate_limiter = FixedWindowRateLimiter(max_attempts=5, window_seconds=15 * 60)
# Keyed per user: each request sends an email.
email_verification_rate_limiter = FixedWindowRateLimiter(max_attempts=5, window_seconds=60 * 60)
# Keyed per user: each verify attempt is a live (uncached) call to FPL.
fpl_verify_rate_limiter = FixedWindowRateLimiter(max_attempts=10, window_seconds=15 * 60)
# Keyed per user: each deposit or withdrawal is a live call to the payment provider.
payment_rate_limiter = FixedWindowRateLimiter(max_attempts=10, window_seconds=10 * 60)

ALL_LIMITERS = (
    login_rate_limiter,
    login_ip_rate_limiter,
    signup_rate_limiter,
    password_reset_rate_limiter,
    email_verification_rate_limiter,
    fpl_verify_rate_limiter,
    payment_rate_limiter,
)
