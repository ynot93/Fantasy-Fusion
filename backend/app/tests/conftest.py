import asyncio
import pytest
import pytest_asyncio
from unittest.mock import MagicMock, AsyncMock
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker
from sqlalchemy import select
from app.main import app
from app.db.database import Base
from app.api.deps import get_db
from app.api.deps_fpl import get_fpl_adapter
from app.services.fpl_adapter import FPLAdapter
from app.core.rate_limit import ALL_LIMITERS
from app.core.config import settings
from app.db.payments.crud import adjust_wallet_balance
from app.db.payments.service import PaymentsService
from app.db.payments.providers.fake import FakeProvider
from app.core.security import create_access_token, get_password_hash

import app.db.auth.models as auth_models

from app.db.admin.enums import Role

# Use a separate test DB (here SQLite in-memory for speed)
DATABASE_URL = "sqlite+aiosqlite:///:memory:"

engine = create_async_engine(DATABASE_URL, future=True, echo=False)
TestingSessionLocal = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

# Override get_db dependency for tests
async def get_test_db():
    async with TestingSessionLocal() as session:
        yield session

app.dependency_overrides[get_db] = get_test_db


# override payments service to use fakes
# One shared fake so a test can change how "M-Pesa" behaves (see fake_provider fixture)
_fake_mpesa = FakeProvider("MPESA")

def _svc():
    return PaymentsService({"MPESA": _fake_mpesa})
from app.api.routes.payments import get_payments_service
app.dependency_overrides[get_payments_service] = _svc


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.get_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="function", autouse=True)
async def prepare_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """The limiters are module-level singletons; don't let tests bleed into each other."""
    for limiter in ALL_LIMITERS:
        limiter.reset()
    yield
    for limiter in ALL_LIMITERS:
        limiter.reset()


TEST_CALLBACK_SECRET = "test-callback-secret-0123456789"


@pytest.fixture(autouse=True)
def mpesa_callback_secret(monkeypatch):
    monkeypatch.setattr(settings, "MPESA_CALLBACK_SECRET", TEST_CALLBACK_SECRET)
    return TEST_CALLBACK_SECRET


@pytest.fixture(autouse=True)
def fake_provider():
    """The fake M-Pesa every request in a test talks to, reset to its defaults."""
    _fake_mpesa.deposit_status = "succeeded"
    _fake_mpesa.fail_payout = False
    return _fake_mpesa


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


# -----------------------------------------------------------------------------
# Shared FPL adapter mock - every FPL call in the app goes through FPLAdapter,
# so tests control FPL's responses here.
# -----------------------------------------------------------------------------
@pytest.fixture
def mock_fpl_adapter():
    """Mock the FPL Adapter to control external API responses."""
    mock = MagicMock(spec=FPLAdapter)
    mock.bootstrap_static = AsyncMock(return_value={"teams": [{"name": "Arsenal"}], "events": make_events()})
    mock.get_entry = AsyncMock(return_value={"entry": {"name": "Public User"}})
    mock.get_entry_picks = AsyncMock(return_value={"picks": [1, 2, 3]})
    mock.get_entry_history = AsyncMock(return_value={"current": []})
    return mock


def make_events(locked_through: int = 0, final_through: int = 0, total: int = 38):
    """A season calendar: gameweeks up to `locked_through` have passed their
    deadline, and those up to `final_through` have final points."""
    events = []
    for gw in range(1, total + 1):
        deadline = "2020-01-01T10:00:00Z" if gw <= locked_through else "2099-01-01T10:00:00Z"
        final = gw <= final_through
        events.append({"id": gw, "deadline_time": deadline, "finished": final, "data_checked": final})
    return events


@pytest.fixture(autouse=True)
def override_get_adapter(mock_fpl_adapter):
    """Override the FastAPI adapter dependency."""
    app.dependency_overrides[get_fpl_adapter] = lambda: mock_fpl_adapter
    yield
    del app.dependency_overrides[get_fpl_adapter]

# -----------------------------------------------------------------------------
# REAL db_session FIXTURE (for tests that request it)
# -----------------------------------------------------------------------------
@pytest_asyncio.fixture(name="db_session")
async def db_session_fixture():
    async with TestingSessionLocal() as session:
        yield session


async def _signup_linked_verified(client, db_session, email, manager_id, role=Role.user):
    """Sign up through the real endpoint, then link + verify an FPL team directly
    in the DB, so tests outside test_fpl.py start from a fully onboarded user."""
    resp = await client.post("/auth/signup", json={"email": email, "password": "correct-horse-1", "accept_terms": True})
    assert resp.status_code == 201, resp.text
    user = (
        await db_session.execute(select(auth_models.User).where(auth_models.User.email == email))
    ).scalars().one()
    user.fpl_manager_id = manager_id
    user.fpl_verified = True
    user.email_verified = True
    user.phone_number = f"2547{manager_id:08d}"
    user.role = role
    await db_session.commit()
    # Fresh token so the role claim matches
    token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def admin_headers(client, db_session, override_get_adapter):
    return await _signup_linked_verified(client, db_session, "adminuser@example.com", 900001, role=Role.admin)

@pytest_asyncio.fixture
async def super_admin_headers(client, db_session, override_get_adapter):
    return await _signup_linked_verified(client, db_session, "superadmin@example.com", 900003, role=Role.super_admin)

@pytest_asyncio.fixture
async def auth_headers(client, db_session, override_get_adapter):
    return await _signup_linked_verified(client, db_session, "nouser@example.com", 900002)

@pytest_asyncio.fixture
async def fund(db_session):
    """await fund(user_id, cents) puts money in a wallet without going through a provider."""
    async def _fund(user_id: int, cents: int):
        await adjust_wallet_balance(db_session, user_id, cents)
        await db_session.commit()
    return _fund

@pytest_asyncio.fixture
async def make_user(db_session):
    """Factory fixture: await make_user() to create a distinct user + valid auth headers on demand.
    Pass linked/verified=False to get a user at an earlier onboarding stage."""
    created = {"n": 0}

    async def _make_user(linked: bool = True, verified: bool = True):
        created["n"] += 1
        n = created["n"]
        user = auth_models.User(
            email=f"made-user-{n}@example.com",
            username=f"made_user_{n}",
            hashed_password=get_password_hash("correct-horse-1"),
            fpl_manager_id=800000 + n if linked else None,
            fpl_verified=linked and verified,
            email_verified=True,
            phone_number=f"2541{n:08d}",
            role=Role.user,
            status=auth_models.UserStatus.active,
        )
        db_session.add(user)
        await db_session.commit()
        await db_session.refresh(user)
        token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
        return {"id": user.id, "headers": {"Authorization": f"Bearer {token}"}}

    return _make_user


@pytest_asyncio.fixture
async def create_league(client, auth_headers):
    payload = {"name": "Test League"}
    response = await client.post("/leagues/", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()
