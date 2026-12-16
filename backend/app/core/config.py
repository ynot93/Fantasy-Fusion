from typing import Literal
from urllib.parse import urlparse
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    SYNC_DATABASE_URL: str
    JWT_SECRET_KEY: str
    ALGORITHM: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int
    REFRESH_TOKEN_EXPIRE_DAYS: int

    # --- M-Pesa (Daraja) ---
    # "sandbox" talks to sandbox.safaricom.co.ke, "live" to api.safaricom.co.ke.
    MPESA_ENV: Literal["sandbox", "live"] = "sandbox"
    MPESA_CONSUMER_KEY: str
    MPESA_CONSUMER_SECRET: str
    # Paybill/till that receives STK deposits, and its Lipa na M-Pesa passkey
    MPESA_SHORTCODE: str
    MPESA_PASSKEY: str
    # B2C (withdrawals): shortcode that pays out (defaults to MPESA_SHORTCODE),
    # the API initiator and its encrypted security credential.
    MPESA_B2C_SHORTCODE: str | None = None
    INITIATOR_NAME: str
    SECURITY_CREDENTIAL: str
    COMMAND_ID: str = "BusinessPayment"

    # --- Wallet limits (cents; M-Pesa moves whole shillings only) ---
    MIN_DEPOSIT_CENTS: int = 1_000
    MAX_DEPOSIT_CENTS: int = 15_000_000
    MIN_WITHDRAW_CENTS: int = 1_000
    # Total a user can request to withdraw per rolling 24 hours
    WITHDRAW_DAILY_LIMIT_CENTS: int = 7_000_000
    # A single withdrawal above this is held until an admin approves it
    WITHDRAW_APPROVAL_THRESHOLD_CENTS: int = 2_000_000
    # Share of every league entry fee kept by the platform, in basis points (1000 = 10%)
    HOUSE_CUT_BPS: int = 1000

    # Public base URL of this API. M-Pesa callback URLs are built from it, so in
    # any environment that talks to Daraja it must be reachable from the internet.
    BACKEND_URL: str
    # Secret path segment appended to every M-Pesa callback URL. Callbacks that
    # don't carry it are rejected; with it unset, all callbacks are rejected.
    MPESA_CALLBACK_SECRET: str | None = None
    # Optional: only accept callbacks from these source IPs (Safaricom's ranges).
    MPESA_CALLBACK_ALLOWED_IPS: list[str] = []

    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    # Logs every SQL statement with its parameters (emails, password hashes). Dev only.
    SQL_ECHO: bool = False
    # Host headers the API answers to. ["*"] disables the check.
    ALLOWED_HOSTS: list[str] = ["*"]
    # Number of reverse proxies in front of the API. 0 = clients connect directly,
    # so X-Forwarded-For is ignored (it would be attacker-controlled).
    TRUSTED_PROXY_COUNT: int = 0
    EMAIL_VERIFICATION_EXPIRE_HOURS: int = 48
    # Background loop that locks/scores/completes leagues and settles stuck deposits
    ENABLE_SCHEDULER: bool = True
    # FPL classic league users join to prove they own the team they linked.
    # Create it from your own FPL account; id is in its standings URL, code is its invite code.
    FPL_VERIFICATION_LEAGUE_ID: int | None = None
    FPL_VERIFICATION_LEAGUE_CODE: str | None = None
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    # Where the SPA lives - used to build links in emails (e.g. password reset).
    # The mobile apps claim this host's /l/ paths, so the same links open the app.
    FRONTEND_URL: str = "http://localhost:3000"
    # --- Mobile apps (served by GET /app/config) ---
    # Oldest app version (e.g. "1.2.0") still allowed to run; older builds show an
    # "update required" screen. Unset = no restriction.
    APP_MIN_VERSION_IOS: str | None = None
    APP_MIN_VERSION_ANDROID: str | None = None
    # Newest Android build and where its APK is downloaded from
    APP_LATEST_VERSION_ANDROID: str | None = None
    APP_ANDROID_APK_URL: str | None = None
    PASSWORD_RESET_EXPIRE_MINUTES: int = 30
    # Outgoing email. If SMTP_HOST is unset, emails are written to the log instead
    # (dev only - a logged reset link is a usable credential).
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM: str = "Fantasy Fusion <no-reply@localhost>"
    SMTP_STARTTLS: bool = True

    @model_validator(mode="after")
    def _require_hardened_config_outside_dev(self):
        if self.ENVIRONMENT == "development":
            return self
        problems = []
        if len(self.JWT_SECRET_KEY) < 32:
            problems.append("JWT_SECRET_KEY must be at least 32 characters")
        if not self.MPESA_CALLBACK_SECRET or len(self.MPESA_CALLBACK_SECRET) < 24:
            problems.append("MPESA_CALLBACK_SECRET must be set (at least 24 characters)")
        if self.SQL_ECHO:
            problems.append("SQL_ECHO must be off")
        if self.ALLOWED_HOSTS == ["*"]:
            problems.append("ALLOWED_HOSTS must list the real hostnames")
        if not self.SMTP_HOST:
            problems.append("SMTP_HOST must be set (reset and verification links would only be logged)")
        # Defaults that only make sense on a laptop: emailed links and M-Pesa
        # callbacks would point at localhost, and the browser app couldn't call the API.
        for name, url in (("BACKEND_URL", self.BACKEND_URL), ("FRONTEND_URL", self.FRONTEND_URL)):
            if _is_local(url):
                problems.append(f"{name} must be the public URL, not {url}")
        local_origins = [o for o in self.CORS_ORIGINS if _is_local(o)]
        if local_origins:
            problems.append(f"CORS_ORIGINS must not include local origins {local_origins}")
        if self.ENVIRONMENT == "production":
            for name, url in (("BACKEND_URL", self.BACKEND_URL), ("FRONTEND_URL", self.FRONTEND_URL)):
                if urlparse(url).scheme != "https":
                    problems.append(f"{name} must use https")
            if self.MPESA_ENV != "live":
                problems.append("MPESA_ENV must be live")
            if self.TRUSTED_PROXY_COUNT < 1:
                problems.append(
                    "TRUSTED_PROXY_COUNT must match the proxies in front of the API "
                    "(at 0 every user shares one rate-limit bucket)"
                )
            if self.FPL_VERIFICATION_LEAGUE_ID is None or not self.FPL_VERIFICATION_LEAGUE_CODE:
                problems.append("FPL_VERIFICATION_LEAGUE_ID and _CODE must be set (no one could join a paid league)")
        if problems:
            raise ValueError(f"Unsafe configuration for ENVIRONMENT={self.ENVIRONMENT}: " + "; ".join(problems))
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding='utf-8',
        extra='ignore'
    )

settings = Settings()


def _is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".localhost")
