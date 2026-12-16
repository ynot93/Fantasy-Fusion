"""Account, session and data-exposure rules."""
import re
import pytest
from sqlalchemy import select

from app.api.routes import auth as auth_routes
from app.core import security
from app.core.config import Settings, settings
from app.db.admin.models import AuditLog

PASSWORD = "correct-horse-1"


async def _signup(client, email):
    resp = await client.post("/auth/signup", json={"email": email, "password": PASSWORD, "accept_terms": True})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sent_emails(monkeypatch):
    sent = []

    async def fake_send_email(to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(auth_routes, "send_email", fake_send_email)
    return sent


# ---------------------------------------------------------------- tokens
@pytest.mark.asyncio
async def test_refresh_token_is_not_accepted_as_an_access_token(client):
    tokens = await _signup(client, "tok@test.com")
    assert (await client.get("/auth/me", headers=_bearer(tokens["access_token"]))).status_code == 200
    assert (await client.get("/auth/me", headers=_bearer(tokens["refresh_token"]))).status_code == 401


@pytest.mark.asyncio
async def test_refresh_endpoint_issues_new_tokens_and_rejects_access_tokens(client):
    tokens = await _signup(client, "tok@test.com")
    ok = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert ok.status_code == 200
    assert (await client.get("/auth/me", headers=_bearer(ok.json()["access_token"]))).status_code == 200
    bad = await client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_token_without_a_type_claim_is_rejected(client):
    tokens = await _signup(client, "tok@test.com")
    legacy = security.create_token({"sub": str(tokens["user"]["id"])}, expires_delta=__import__("datetime").timedelta(minutes=5))
    assert (await client.get("/auth/me", headers=_bearer(legacy))).status_code == 401


@pytest.mark.asyncio
async def test_password_reset_ends_existing_sessions(client, sent_emails):
    tokens = await _signup(client, "reset@test.com")
    await client.post("/auth/password-reset/request", json={"email": "reset@test.com"})
    reset_token = re.search(r"/l/reset-password#token=(\S+)", sent_emails[-1]["body"]).group(1)
    r = await client.post("/auth/password-reset/confirm", json={"token": reset_token, "password": "a-new-password-9"})
    assert r.status_code == 200

    assert (await client.get("/auth/me", headers=_bearer(tokens["access_token"]))).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401
    login = await client.post("/auth/login", json={"email": "reset@test.com", "password": "a-new-password-9"})
    assert login.status_code == 200


# ---------------------------------------------------------------- suspension
@pytest.mark.asyncio
async def test_suspended_user_loses_session_and_cannot_log_in(client, admin_headers, db_session):
    tokens = await _signup(client, "bad@test.com")
    user_id = tokens["user"]["id"]
    headers = _bearer(tokens["access_token"])

    r = await client.patch(f"/admin/users/{user_id}/suspend", headers=admin_headers)
    assert r.status_code == 200
    assert (await client.get("/auth/me", headers=headers)).status_code == 401
    assert (await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401
    assert (await client.post("/auth/login", json={"email": "bad@test.com", "password": PASSWORD})).status_code == 401

    actions = [a.action for a in (await db_session.execute(select(AuditLog))).scalars().all()]
    assert "user.suspend" in actions

    await client.patch(f"/admin/users/{user_id}/suspend?suspend=false", headers=admin_headers)
    assert (await client.post("/auth/login", json={"email": "bad@test.com", "password": PASSWORD})).status_code == 200


@pytest.mark.asyncio
async def test_locked_user_cannot_use_the_api(client, admin_headers):
    tokens = await _signup(client, "locked@test.com")
    r = await client.patch(f"/admin/users/{tokens['user']['id']}", json={"is_locked": True}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert (await client.get("/auth/me", headers=_bearer(tokens["access_token"]))).status_code == 401
    assert (await client.post("/auth/login", json={"email": "locked@test.com", "password": PASSWORD})).status_code == 401


@pytest.mark.asyncio
async def test_admin_cannot_suspend_another_admin_or_themselves(client, admin_headers, super_admin_headers):
    admin = (await client.get("/auth/me", headers=admin_headers)).json()
    boss = (await client.get("/auth/me", headers=super_admin_headers)).json()
    assert (await client.patch(f"/admin/users/{boss['id']}/suspend", headers=admin_headers)).status_code == 403
    assert (await client.patch(f"/admin/users/{admin['id']}/suspend", headers=admin_headers)).status_code == 400
    assert (await client.patch(f"/admin/users/{admin['id']}/suspend", headers=super_admin_headers)).status_code == 200


# ---------------------------------------------------------------- email verification
@pytest.mark.asyncio
async def test_email_verification_flow(client, sent_emails):
    tokens = await _signup(client, "verify@test.com")
    assert tokens["user"]["email_verified"] is False
    assert sent_emails[-1]["to"] == "verify@test.com"
    token = re.search(r"/l/verify-email#token=(\S+)", sent_emails[-1]["body"]).group(1)

    # a verification token is not a login
    assert (await client.get("/auth/me", headers=_bearer(token))).status_code == 401
    assert (await client.post("/auth/verify-email", json={"token": token + "x"})).status_code == 400

    r = await client.post("/auth/verify-email", json={"token": token})
    assert r.status_code == 200
    assert r.json()["email_verified"] is True


@pytest.mark.asyncio
async def test_signup_is_rate_limited_per_address(client):
    for i in range(10):
        await _signup(client, f"bulk{i}@test.com")
    resp = await client.post("/auth/signup", json={"email": "bulk-last@test.com", "password": PASSWORD, "accept_terms": True})
    assert resp.status_code == 429


@pytest.mark.asyncio
async def test_login_limit_for_one_account_does_not_lock_out_others(client):
    await _signup(client, "a@test.com")
    await _signup(client, "b@test.com")
    for _ in range(5):
        await client.post("/auth/login", json={"email": "a@test.com", "password": "wrong-password"})
    assert (await client.post("/auth/login", json={"email": "a@test.com", "password": PASSWORD})).status_code == 429
    assert (await client.post("/auth/login", json={"email": "b@test.com", "password": PASSWORD})).status_code == 200


# ---------------------------------------------------------------- profile
@pytest.mark.asyncio
async def test_phone_number_must_be_a_kenyan_mobile(client):
    tokens = await _signup(client, "phone@test.com")
    headers = _bearer(tokens["access_token"])
    for bad in ("0712345678", "+254712345678", "254212345678", "25471234567"):
        assert (await client.patch("/auth/me", json={"phone_number": bad}, headers=headers)).status_code == 422
    ok = await client.patch("/auth/me", json={"phone_number": "254712345678"}, headers=headers)
    assert ok.status_code == 200
    assert ok.json()["phone_number"] == "254712345678"


# ---------------------------------------------------------------- data exposure
@pytest.mark.asyncio
async def test_league_responses_never_contain_member_emails(client, auth_headers, create_league, make_user):
    other = await make_user()
    await client.post("/leagues/join", json={"code": create_league["code"]}, headers=other["headers"])
    for path in (f"/leagues/{create_league['id']}", "/leagues/", "/leagues/mine"):
        body = (await client.get(path, headers=other["headers"])).text
        assert "@example.com" not in body, path
    detail = (await client.get(f"/leagues/{create_league['id']}", headers=other["headers"])).json()
    assert len(detail["members"]) == 2
    assert "email" not in detail["members"][0]


@pytest.mark.asyncio
async def test_private_league_is_invisible_to_non_members(client, auth_headers, make_user):
    created = await client.post("/leagues/", json={"name": "Secret", "is_private": True}, headers=auth_headers)
    assert created.status_code == 201, created.text
    league = created.json()
    assert league["code"]  # its creator can see the invite code

    outsider = await make_user()
    listed = (await client.get("/leagues/", headers=outsider["headers"])).json()
    assert all(l["id"] != league["id"] for l in listed)
    assert (await client.get(f"/leagues/{league['id']}", headers=outsider["headers"])).status_code == 404

    # with the code, they can join - and then they can see it
    assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=outsider["headers"])).status_code == 200
    assert (await client.get(f"/leagues/{league['id']}", headers=outsider["headers"])).status_code == 200


@pytest.mark.asyncio
async def test_admin_league_is_owned_by_the_admin_with_a_random_code(client, admin_headers):
    admin = (await client.get("/auth/me", headers=admin_headers)).json()
    a = await client.post("/admin/leagues", json={"name": "Official One"}, headers=admin_headers)
    assert a.status_code == 200, a.text
    assert a.json()["created_by_id"] == admin["id"]
    assert a.json()["code"] != "admin_official_one"


@pytest.mark.asyncio
async def test_admin_user_detail_works_for_a_user_who_has_logged_in(client, admin_headers):
    tokens = await _signup(client, "seen@test.com")
    await client.post("/auth/login", json={"email": "seen@test.com", "password": PASSWORD})
    r = await client.get(f"/admin/users/{tokens['user']['id']}", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["last_login_at"] is not None


# ---------------------------------------------------------------- platform
@pytest.mark.asyncio
async def test_security_headers_are_set(client):
    resp = await client.get("/fpl/bootstrap")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["cache-control"] == "no-store"


_SETTINGS_BASE = dict(
    DATABASE_URL="x", SYNC_DATABASE_URL="x", ALGORITHM="HS256",
    ACCESS_TOKEN_EXPIRE_MINUTES=15, REFRESH_TOKEN_EXPIRE_DAYS=7,
    MPESA_CONSUMER_KEY="k", MPESA_CONSUMER_SECRET="s", MPESA_SHORTCODE="1", MPESA_PASSKEY="p",
    INITIATOR_NAME="i", SECURITY_CREDENTIAL="c",
)
_GOOD_PRODUCTION = dict(
    _SETTINGS_BASE, ENVIRONMENT="production", JWT_SECRET_KEY="j" * 40, MPESA_CALLBACK_SECRET="c" * 32,
    ALLOWED_HOSTS=["api.example.com"], SMTP_HOST="smtp.example.com",
    BACKEND_URL="https://api.example.com", FRONTEND_URL="https://example.com", CORS_ORIGINS=["https://example.com"],
    MPESA_ENV="live", TRUSTED_PROXY_COUNT=1, FPL_VERIFICATION_LEAGUE_ID=123, FPL_VERIFICATION_LEAGUE_CODE="abc",
)


def test_production_accepts_a_complete_configuration():
    assert Settings(_env_file=None, **_GOOD_PRODUCTION).SQL_ECHO is False


@pytest.mark.parametrize("override, complaint", [
    ({"JWT_SECRET_KEY": "short"}, "JWT_SECRET_KEY"),
    ({"MPESA_CALLBACK_SECRET": None}, "MPESA_CALLBACK_SECRET"),
    ({"ALLOWED_HOSTS": ["*"]}, "ALLOWED_HOSTS"),
    ({"SMTP_HOST": None}, "SMTP_HOST"),
    ({"FRONTEND_URL": "http://localhost:3000"}, "FRONTEND_URL"),
    ({"BACKEND_URL": "http://127.0.0.1:8000"}, "BACKEND_URL"),
    ({"CORS_ORIGINS": ["https://example.com", "http://localhost:3000"]}, "CORS_ORIGINS"),
    ({"BACKEND_URL": "http://api.example.com"}, "BACKEND_URL must use https"),
    ({"MPESA_ENV": "sandbox"}, "MPESA_ENV"),
    ({"TRUSTED_PROXY_COUNT": 0}, "TRUSTED_PROXY_COUNT"),
    ({"FPL_VERIFICATION_LEAGUE_ID": None}, "FPL_VERIFICATION_LEAGUE_ID"),
])
def test_production_refuses_weak_configuration(override, complaint):
    with pytest.raises(ValueError, match=complaint):
        Settings(_env_file=None, **{**_GOOD_PRODUCTION, **override})


def test_staging_may_use_sandbox_mpesa_but_not_localhost():
    staging = {**_GOOD_PRODUCTION, "ENVIRONMENT": "staging", "MPESA_ENV": "sandbox", "TRUSTED_PROXY_COUNT": 0}
    assert Settings(_env_file=None, **staging).MPESA_ENV == "sandbox"
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        Settings(_env_file=None, **{**staging, "FRONTEND_URL": "http://localhost:3000"})


def test_development_allows_local_defaults():
    Settings(_env_file=None, **_SETTINGS_BASE, JWT_SECRET_KEY="dev", BACKEND_URL="http://localhost:8000")


# ---------------------------------------------------------------- mobile app config
@pytest.mark.asyncio
async def test_app_config_is_public_and_unrestricted_by_default(client):
    r = await client.get("/app/config")
    assert r.status_code == 200
    assert r.json() == {
        "min_version_ios": None,
        "min_version_android": None,
        "latest_version_android": None,
        "android_apk_url": None,
    }


@pytest.mark.asyncio
async def test_app_config_reports_the_configured_versions(client, monkeypatch):
    monkeypatch.setattr(settings, "APP_MIN_VERSION_ANDROID", "1.2.0")
    monkeypatch.setattr(settings, "APP_ANDROID_APK_URL", "https://example.com/app.apk")
    body = (await client.get("/app/config")).json()
    assert body["min_version_android"] == "1.2.0"
    assert body["android_apk_url"] == "https://example.com/app.apk"
    assert body["min_version_ios"] is None


def test_container_does_not_let_uvicorn_trust_forwarded_headers():
    """With --forwarded-allow-ips='*' uvicorn sets the client address to the
    leftmost X-Forwarded-For entry, which the caller writes - defeating the
    rate limits and the M-Pesa IP allow-list. client_ip() handles the header."""
    from pathlib import Path
    cmd = (Path(__file__).resolve().parents[2] / "Dockerfile").read_text()
    assert "--no-proxy-headers" in cmd
    assert "forwarded-allow-ips" not in cmd
