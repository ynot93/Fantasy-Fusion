"""Row-locking behaviour that SQLite cannot exercise.

Skipped unless TEST_POSTGRES_URL points at a migrated, disposable Postgres
database, e.g.

    TEST_POSTGRES_URL=postgresql+asyncpg://user@localhost:5432/ff_test pytest app/tests/test_postgres_concurrency.py

CI provides one (see .github/workflows/ci.yml).
"""
import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.security import get_password_hash
from app.db.admin.enums import Role, UserStatus
from app.db.auth.models import User
from app.db.payments import crud as pay_crud
from app.db.payments.interfaces import PaymentError
from app.db.payments.models import Transaction, TxStatus, TxType, Wallet
from app.db.payments.providers.fake import FakeProvider
from app.db.payments.service import PaymentsService

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL not set")


@pytest.fixture(autouse=True)
def prepare_database():
    """Override the SQLite create/drop fixture: this module uses its own migrated Postgres."""
    yield


@pytest_asyncio.fixture
async def Session():
    engine = create_async_engine(POSTGRES_URL, poolclass=NullPool)
    yield sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    await engine.dispose()


async def _new_user(Session, balance_cents: int) -> int:
    tag = uuid.uuid4().hex[:12]
    async with Session() as db:
        user = User(
            email=f"{tag}@pg.test", username=f"pg_{tag}", hashed_password=get_password_hash("correct-horse-1"),
            role=Role.user, status=UserStatus.active, email_verified=True,
        )
        db.add(user)
        await db.flush()
        db.add(Wallet(user_id=user.id, balance_cents=balance_cents))
        await db.commit()
        return user.id


async def _balance(Session, user_id: int) -> int:
    async with Session() as db:
        return (await db.get(Wallet, user_id)).balance_cents


@pytest.mark.asyncio
async def test_concurrent_debits_cannot_overdraw(Session):
    """20 simultaneous debits of 1,000 against a balance of 5,000: exactly 5 succeed."""
    user_id = await _new_user(Session, 5000)

    async def debit() -> bool:
        async with Session() as db:
            try:
                await pay_crud.adjust_wallet_balance(db, user_id, -1000)
                await db.commit()
                return True
            except PaymentError:
                await db.rollback()
                return False

    results = await asyncio.gather(*(debit() for _ in range(20)))
    assert sum(results) == 5
    assert await _balance(Session, user_id) == 0


@pytest.mark.asyncio
async def test_concurrent_failure_callbacks_refund_once(Session):
    """The replayed-refund attack, fired in parallel: one refund, not ten."""
    user_id = await _new_user(Session, 0)
    ref = f"conv-{uuid.uuid4().hex}"
    async with Session() as db:
        db.add(Transaction(
            user_id=user_id, type=TxType.WITHDRAW, provider="MPESA", amount_cents=4000, currency="KES",
            status=TxStatus.PENDING, provider_ref=ref, destination="254700000000",
        ))
        await db.commit()
    svc = PaymentsService({"MPESA": FakeProvider("MPESA")})

    async def fail():
        async with Session() as db:
            await svc.on_withdraw_failed(db, provider="MPESA", provider_ref=ref, error="x")

    await asyncio.gather(*(fail() for _ in range(10)))
    assert await _balance(Session, user_id) == 4000


@pytest.mark.asyncio
async def test_concurrent_success_callbacks_credit_once(Session):
    user_id = await _new_user(Session, 0)
    ref = f"ws_CO_{uuid.uuid4().hex}"
    async with Session() as db:
        db.add(Transaction(
            user_id=user_id, type=TxType.DEPOSIT, provider="MPESA", amount_cents=7000, currency="KES",
            status=TxStatus.PENDING, provider_ref=ref,
        ))
        await db.commit()
    svc = PaymentsService({"MPESA": FakeProvider("MPESA")})

    async def succeed():
        async with Session() as db:
            await svc.handle_deposit_callback(db, provider="MPESA", provider_ref=ref, succeeded=True, amount_cents=7000)

    await asyncio.gather(*(succeed() for _ in range(10)))
    assert await _balance(Session, user_id) == 7000


@pytest.mark.asyncio
async def test_concurrent_withdrawals_respect_the_balance(Session):
    """Through the full service: 10 simultaneous 3,000 withdrawals from 10,000 -> 3 go out."""
    user_id = await _new_user(Session, 10000)
    svc = PaymentsService({"MPESA": FakeProvider("MPESA")})

    async def withdraw() -> bool:
        async with Session() as db:
            try:
                await svc.withdraw(db, user_id=user_id, amount_cents=3000, phone="254700000000", idempotency_key=None)
                return True
            except PaymentError:
                return False

    results = await asyncio.gather(*(withdraw() for _ in range(10)))
    assert sum(results) == 3
    assert await _balance(Session, user_id) == 1000


@pytest.mark.asyncio
async def test_two_users_cannot_both_verify_the_same_fpl_team(Session):
    from sqlalchemy.exc import IntegrityError
    a, b = await _new_user(Session, 0), await _new_user(Session, 0)
    manager_id = uuid.uuid4().int % 2_000_000_000
    async with Session() as db:
        for uid in (a, b):  # both may *claim* it unverified
            (await db.get(User, uid)).fpl_manager_id = manager_id
        await db.commit()
    async with Session() as db:
        (await db.get(User, a)).fpl_verified = True
        await db.commit()
    async with Session() as db:
        (await db.get(User, b)).fpl_verified = True
        with pytest.raises(IntegrityError):
            await db.commit()
