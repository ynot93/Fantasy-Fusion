from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.db.payments.interfaces import PaymentError
from app.db.payments.models import Wallet, Transaction, LeaguePot, TxType, TxStatus

# None of the functions here commit. Each one changes rows inside the caller's
# transaction, and the caller commits once when the whole operation (debit +
# credit + ledger row) is complete - so a failure part-way rolls all of it back.


async def get_or_create_wallet(db: AsyncSession, user_id: int) -> Wallet:
    wallet = await db.get(Wallet, user_id)
    if wallet:
        return wallet
    wallet = Wallet(user_id=user_id, balance_cents=0)
    db.add(wallet)
    await db.flush()
    return wallet

async def create_tx(db: AsyncSession, **kwargs) -> Transaction:
    tx = Transaction(**kwargs)
    db.add(tx)
    await db.flush()
    return tx

async def set_tx_status(db: AsyncSession, tx: Transaction, status: TxStatus, error: str | None = None):
    tx.status = status
    if error is not None:
        tx.error = error[:255]
    await db.flush()
    return tx

async def get_tx_by_provider_ref(db: AsyncSession, provider: str, provider_ref: str, *, for_update: bool = False) -> Transaction | None:
    q = select(Transaction).where(Transaction.provider == provider, Transaction.provider_ref == provider_ref)
    if for_update:
        # Serialises concurrent callbacks for the same transaction
        q = q.with_for_update()
    result = await db.execute(q.execution_options(populate_existing=True))
    return result.scalars().first()

async def get_tx_for_update(db: AsyncSession, tx_id: int) -> Transaction | None:
    result = await db.execute(
        select(Transaction).where(Transaction.id == tx_id).with_for_update().execution_options(populate_existing=True)
    )
    return result.scalars().first()

async def get_tx_by_idempotency_key(db: AsyncSession, key: str) -> Transaction | None:
    result = await db.execute(select(Transaction).where(Transaction.idempotency_key == key))
    return result.scalars().first()

async def list_transactions_for_user(db: AsyncSession, user_id: int, *, limit: int = 50, offset: int = 0) -> list[Transaction]:
    q = (
        select(Transaction)
        .where(Transaction.user_id == user_id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(q)
    return result.scalars().all()

async def get_transaction_for_user(db: AsyncSession, tx_id: int, user_id: int) -> Transaction | None:
    """One transaction, only if it belongs to this user. Always re-read from the
    database: clients poll this to see a status a callback changed."""
    q = (
        select(Transaction)
        .where(Transaction.id == tx_id, Transaction.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return (await db.execute(q)).scalars().first()

async def withdrawn_cents_since(db: AsyncSession, user_id: int, since: datetime) -> int:
    """Total of this user's withdrawals since `since` that weren't refunded."""
    q = select(func.coalesce(func.sum(Transaction.amount_cents), 0)).where(
        Transaction.user_id == user_id,
        Transaction.type == TxType.WITHDRAW,
        Transaction.status != TxStatus.FAILED,
        Transaction.created_at >= since,
    )
    return int((await db.execute(q)).scalar_one())

async def adjust_wallet_balance(db: AsyncSession, user_id: int, delta_cents: int) -> Wallet:
    """Add delta_cents (may be negative) to a wallet under a row lock.
    Raises PaymentError rather than let the balance go below zero."""
    wallet = await db.get(Wallet, user_id, with_for_update=True, populate_existing=True)
    if wallet is None:
        wallet = Wallet(user_id=user_id, balance_cents=0)
        db.add(wallet)
        await db.flush()
    new_bal = wallet.balance_cents + delta_cents
    if new_bal < 0:
        raise PaymentError("Insufficient funds")
    wallet.balance_cents = new_bal
    await db.flush()
    return wallet

async def get_league_pot_for_update(db: AsyncSession, league_id: int) -> LeaguePot:
    pot = await db.get(LeaguePot, league_id, with_for_update=True, populate_existing=True)
    if pot is None:
        pot = LeaguePot(league_id=league_id, pot_cents=0, house_cents=0)
        db.add(pot)
        await db.flush()
    return pot

async def credit_league_pot(db: AsyncSession, league_id: int, amount_cents: int, house_cut_bps: int) -> tuple[int, int]:
    """Split an entry fee between the prize pot and the house. Returns (pot_share, house_share)."""
    pot = await get_league_pot_for_update(db, league_id)
    house = (amount_cents * house_cut_bps) // 10000
    pot_share = amount_cents - house
    pot.pot_cents += pot_share
    pot.house_cents += house
    await db.flush()
    return pot_share, house
