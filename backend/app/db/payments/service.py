from __future__ import annotations
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.payments import crud as pay_crud
from app.db.payments.interfaces import PaymentProvider, PaymentError, ProviderError
from app.db.payments.models import Transaction, TxType, TxStatus

logger = logging.getLogger(__name__)

_PROVIDER = "MPESA"
_CURRENCY = "KES"
# Note put on a withdrawal whose B2C request timed out at Safaricom
WITHDRAW_TIMEOUT_NOTE = "Provider timed out - check M-Pesa before settling"
# A PENDING withdrawal untouched this long has lost its result callback; B2C
# normally answers within seconds.
WITHDRAW_STUCK_AFTER = timedelta(minutes=30)


def _scoped_key(user_id: int, idempotency_key: str | None) -> str | None:
    """Idempotency keys are chosen by the client, so scope them to the user:
    one user's key can never collide with (or reveal) another's."""
    return f"u{user_id}:{idempotency_key}" if idempotency_key else None


def _require_whole_shillings(amount_cents: int) -> None:
    if amount_cents % 100 != 0:
        raise PaymentError("Amount must be in whole shillings.")


class PaymentsService:
    """All wallet money movement. Every method commits exactly once per state
    change, after the balance update and its ledger row are both written."""

    def __init__(self, provider_map: dict[str, PaymentProvider]):
        self.providers = provider_map

    @property
    def provider(self) -> PaymentProvider:
        return self.providers[_PROVIDER]

    # ------------------------------------------------------------------
    # Deposits
    # ------------------------------------------------------------------
    async def init_deposit(self, db: AsyncSession, *, user_id: int, amount_cents: int, phone: str, idempotency_key: str | None):
        _require_whole_shillings(amount_cents)
        if amount_cents < settings.MIN_DEPOSIT_CENTS:
            raise PaymentError(f"The minimum deposit is KES {settings.MIN_DEPOSIT_CENTS // 100:,}.")
        if amount_cents > settings.MAX_DEPOSIT_CENTS:
            raise PaymentError(f"The maximum deposit is KES {settings.MAX_DEPOSIT_CENTS // 100:,}.")

        key = _scoped_key(user_id, idempotency_key)
        if key and (existing := await pay_crud.get_tx_by_idempotency_key(db, key)):
            return existing

        tx = await pay_crud.create_tx(
            db,
            user_id=user_id,
            type=TxType.DEPOSIT,
            provider=_PROVIDER,
            amount_cents=amount_cents,
            currency=_CURRENCY,
            status=TxStatus.PENDING,
            idempotency_key=key,
        )
        await db.commit()
        try:
            meta = await self.provider.create_deposit(
                user_id=user_id, amount_cents=amount_cents, phone=phone, reference=f"FF{tx.id}",
            )
        except Exception as exc:
            logger.error("Deposit %s could not be started: %s", tx.id, exc)
            await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error=str(exc))
            await db.commit()
            raise ProviderError("M-Pesa could not start the deposit. Please try again.") from exc
        tx.provider_ref = meta.get("provider_ref")
        await db.commit()
        await db.refresh(tx)
        return tx

    async def on_deposit_succeeded(self, db: AsyncSession, *, provider: str, provider_ref: str):
        """Credit the wallet for a deposit. Safe to call any number of times:
        only a PENDING deposit is ever credited."""
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref, for_update=True)
        if not tx or tx.type != TxType.DEPOSIT:
            return None
        if tx.status != TxStatus.PENDING:
            return tx
        await pay_crud.adjust_wallet_balance(db, tx.user_id, tx.amount_cents)
        await pay_crud.set_tx_status(db, tx, TxStatus.SUCCEEDED)
        await db.commit()
        await db.refresh(tx)
        return tx

    async def on_deposit_failed(self, db: AsyncSession, *, provider: str, provider_ref: str, error: str | None = None):
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref, for_update=True)
        if not tx or tx.type != TxType.DEPOSIT:
            return None
        if tx.status != TxStatus.PENDING:
            return tx
        await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error=error or "Payment was not completed")
        await db.commit()
        await db.refresh(tx)
        return tx

    async def confirm_deposit(self, db: AsyncSession, *, provider: str, provider_ref: str):
        """Settle a deposit from what the provider itself reports, not from what
        a callback claims. Leaves the deposit PENDING if the provider can't say yet."""
        try:
            result = await self.providers[provider].capture_deposit(provider_ref)
        except Exception as exc:
            logger.warning("Could not query deposit %s: %s", provider_ref, exc)
            return await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref)
        status = result.get("status")
        if status == "succeeded":
            return await self.on_deposit_succeeded(db, provider=provider, provider_ref=provider_ref)
        if status == "failed":
            return await self.on_deposit_failed(db, provider=provider, provider_ref=provider_ref, error=result.get("error"))
        return await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref)

    async def handle_deposit_callback(
        self, db: AsyncSession, *, provider: str, provider_ref: str, succeeded: bool,
        amount_cents: int | None = None, error: str | None = None,
    ):
        """Act on a provider's deposit callback.

        A reported failure is taken at face value (it only ever costs the
        attacker their own deposit). A reported success is never trusted on its
        own: the amount must match and the provider must confirm it when asked.
        """
        if not succeeded:
            return await self.on_deposit_failed(db, provider=provider, provider_ref=provider_ref, error=error)
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref)
        if not tx or tx.type != TxType.DEPOSIT or tx.status != TxStatus.PENDING:
            return tx
        if amount_cents is not None and amount_cents != tx.amount_cents:
            logger.error(
                "Deposit %s: callback amount %s does not match requested %s - left pending for review",
                tx.id, amount_cents, tx.amount_cents,
            )
            tx.error = "Callback amount mismatch - needs review"
            await db.commit()
            return tx
        return await self.confirm_deposit(db, provider=provider, provider_ref=provider_ref)

    # ------------------------------------------------------------------
    # Withdrawals
    # ------------------------------------------------------------------
    async def withdraw(self, db: AsyncSession, *, user_id: int, amount_cents: int, phone: str, idempotency_key: str | None):
        _require_whole_shillings(amount_cents)
        if amount_cents < settings.MIN_WITHDRAW_CENTS:
            raise PaymentError(f"The minimum withdrawal is KES {settings.MIN_WITHDRAW_CENTS // 100:,}.")

        key = _scoped_key(user_id, idempotency_key)
        if key and (existing := await pay_crud.get_tx_by_idempotency_key(db, key)):
            return existing

        # Hold the funds first. The wallet row lock taken here also serialises
        # the daily-limit check against this user's other withdrawals.
        await pay_crud.adjust_wallet_balance(db, user_id, -amount_cents)
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        already = await pay_crud.withdrawn_cents_since(db, user_id, since)
        if already + amount_cents > settings.WITHDRAW_DAILY_LIMIT_CENTS:
            await db.rollback()
            raise PaymentError(
                f"That would exceed the daily withdrawal limit of KES {settings.WITHDRAW_DAILY_LIMIT_CENTS // 100:,}."
            )

        needs_approval = amount_cents > settings.WITHDRAW_APPROVAL_THRESHOLD_CENTS
        tx = await pay_crud.create_tx(
            db,
            user_id=user_id,
            type=TxType.WITHDRAW,
            provider=_PROVIDER,
            amount_cents=amount_cents,
            currency=_CURRENCY,
            status=TxStatus.AWAITING_APPROVAL if needs_approval else TxStatus.PENDING,
            idempotency_key=key,
            # Where the money goes is fixed when the request is made
            destination=phone,
        )
        # The debit is committed before any money leaves: a crash after this
        # point can strand a held withdrawal (recoverable), never pay one out twice.
        await db.commit()
        if needs_approval:
            await db.refresh(tx)
            return tx
        return await self._send_payout(db, tx)

    async def _send_payout(self, db: AsyncSession, tx: Transaction):
        try:
            meta = await self.provider.payout(
                user_id=tx.user_id, amount_cents=tx.amount_cents, phone=tx.destination, reference=f"FF{tx.id}",
            )
        except Exception as exc:
            logger.error("Withdrawal %s could not be sent: %s", tx.id, exc)
            await self._refund_withdrawal(db, tx.id, error=str(exc))
            raise ProviderError("M-Pesa could not process the withdrawal. Your funds have been returned.") from exc
        tx.provider_ref = meta.get("provider_ref")
        # stays PENDING; the provider's result callback finalises it
        await db.commit()
        await db.refresh(tx)
        return tx

    async def _refund_withdrawal(self, db: AsyncSession, tx_id: int, *, error: str | None):
        """Return a withdrawal's held funds. Only an unsettled withdrawal can be
        refunded, and only once - the status check runs under a row lock."""
        tx = await pay_crud.get_tx_for_update(db, tx_id)
        if not tx or tx.type != TxType.WITHDRAW or tx.status not in (TxStatus.PENDING, TxStatus.AWAITING_APPROVAL):
            return tx
        await pay_crud.adjust_wallet_balance(db, tx.user_id, tx.amount_cents)
        await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error=error or "Withdrawal failed")
        await db.commit()
        await db.refresh(tx)
        return tx

    async def on_withdraw_succeeded(self, db: AsyncSession, *, provider: str, provider_ref: str):
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref, for_update=True)
        if not tx or tx.type != TxType.WITHDRAW:
            return None
        if tx.status != TxStatus.PENDING:
            if tx.status == TxStatus.FAILED:
                # Refunded already (failure, rejection or an admin settlement), yet
                # M-Pesa says the money went out: the user has been paid twice.
                logger.error("Withdrawal %s reported paid by M-Pesa after it was refunded - recover the funds", tx.id)
            return tx
        await pay_crud.set_tx_status(db, tx, TxStatus.SUCCEEDED)
        await db.commit()
        await db.refresh(tx)
        return tx

    async def on_withdraw_failed(self, db: AsyncSession, *, provider: str, provider_ref: str, error: Optional[str] = None):
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref)
        if not tx or tx.type != TxType.WITHDRAW:
            return None
        return await self._refund_withdrawal(db, tx.id, error=error)

    async def flag_withdraw_timeout(self, db: AsyncSession, *, provider: str, provider_ref: str):
        """A queue timeout doesn't say whether the money moved, so nothing is
        refunded: the withdrawal stays PENDING and is flagged for an admin."""
        tx = await pay_crud.get_tx_by_provider_ref(db, provider, provider_ref, for_update=True)
        if not tx or tx.type != TxType.WITHDRAW or tx.status != TxStatus.PENDING:
            return tx
        tx.error = WITHDRAW_TIMEOUT_NOTE
        await db.commit()
        logger.error("Withdrawal %s timed out at the provider and needs manual reconciliation", tx.id)
        return tx

    async def settle_stuck_withdrawal(self, db: AsyncSession, tx_id: int, *, paid: bool, note: str) -> Transaction:
        """Close a withdrawal whose result never arrived, once an admin has
        checked M-Pesa: `paid` marks it succeeded (the funds were already
        debited), otherwise the funds go back to the wallet. Only a PENDING
        withdrawal that timed out or has sat untouched past WITHDRAW_STUCK_AFTER
        qualifies, so one still in flight can't be settled from under its
        callback. Does NOT commit: the route audits it in the same commit."""
        tx = await pay_crud.get_tx_for_update(db, tx_id)
        if not tx or tx.type != TxType.WITHDRAW:
            raise PaymentError("Withdrawal not found")
        if tx.status != TxStatus.PENDING:
            raise PaymentError("Only a pending withdrawal can be settled")
        updated = tx.updated_at or tx.created_at
        if updated.tzinfo is None:  # SQLite returns naive UTC
            updated = updated.replace(tzinfo=timezone.utc)
        timed_out = tx.error == WITHDRAW_TIMEOUT_NOTE
        if not timed_out and datetime.now(timezone.utc) - updated < WITHDRAW_STUCK_AFTER:
            raise PaymentError("This withdrawal may still be in progress. Wait for M-Pesa's result before settling it.")
        if paid:
            await pay_crud.set_tx_status(db, tx, TxStatus.SUCCEEDED, error=f"Settled as paid: {note}")
        else:
            await pay_crud.adjust_wallet_balance(db, tx.user_id, tx.amount_cents)
            await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error=f"Settled as refunded: {note}")
        return tx

    async def approve_withdrawal(self, db: AsyncSession, tx_id: int):
        tx = await pay_crud.get_tx_for_update(db, tx_id)
        if not tx or tx.type != TxType.WITHDRAW:
            await db.rollback()
            raise PaymentError("Withdrawal not found")
        if tx.status != TxStatus.AWAITING_APPROVAL:
            await db.rollback()
            raise PaymentError("This withdrawal is not awaiting approval")
        # Leave AWAITING_APPROVAL before calling the provider, so a second
        # approval of the same withdrawal can't send it twice.
        await pay_crud.set_tx_status(db, tx, TxStatus.PENDING)
        await db.commit()
        return await self._send_payout(db, tx)

    async def reject_withdrawal(self, db: AsyncSession, tx_id: int, *, reason: str):
        tx = await pay_crud.get_tx_for_update(db, tx_id)
        if not tx or tx.type != TxType.WITHDRAW:
            await db.rollback()
            raise PaymentError("Withdrawal not found")
        if tx.status != TxStatus.AWAITING_APPROVAL:
            await db.rollback()
            raise PaymentError("This withdrawal is not awaiting approval")
        # Still holding the row lock taken above, so this refund can only happen once
        await pay_crud.adjust_wallet_balance(db, tx.user_id, tx.amount_cents)
        await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error=f"Rejected: {reason}")
        await db.commit()
        await db.refresh(tx)
        return tx

    # ------------------------------------------------------------------
    # Leagues
    # ------------------------------------------------------------------
    async def charge_entry_fee(self, db: AsyncSession, *, user_id: int, league_id: int, amount_cents: int) -> Transaction | None:
        """Move a league's entry fee from the user's wallet into its pot.
        Does NOT commit: the caller adds the membership in the same transaction,
        so nobody can end up a member without paying or pay without joining."""
        if amount_cents <= 0:
            return None
        try:
            await pay_crud.adjust_wallet_balance(db, user_id, -amount_cents)
        except PaymentError:
            raise PaymentError(
                f"You need KES {amount_cents // 100:,} in your wallet to pay this league's entry fee."
            )
        _, house = await pay_crud.credit_league_pot(db, league_id, amount_cents, settings.HOUSE_CUT_BPS)
        tx = await pay_crud.create_tx(
            db,
            user_id=user_id,
            league_id=league_id,
            type=TxType.LEAGUE_CONTRIBUTION,
            provider=None,
            amount_cents=amount_cents,
            currency=_CURRENCY,
            status=TxStatus.SUCCEEDED,
        )
        return tx

    # ------------------------------------------------------------------
    # Reconciliation
    # ------------------------------------------------------------------
    async def reconcile_pending_deposits(self, db: AsyncSession, *, older_than_seconds: int = 120, expire_after_hours: int = 24) -> int:
        """Ask the provider about deposits whose callback never arrived (or
        couldn't be confirmed), and expire ones nobody completed. Returns how
        many were settled."""
        now = datetime.now(timezone.utc)
        rows = (await db.execute(
            select(Transaction.id, Transaction.provider_ref, Transaction.created_at).where(
                Transaction.type == TxType.DEPOSIT,
                Transaction.status == TxStatus.PENDING,
                Transaction.created_at <= now - timedelta(seconds=older_than_seconds),
            )
        )).all()
        settled = 0
        for tx_id, provider_ref, created_at in rows:
            if provider_ref:
                tx = await self.confirm_deposit(db, provider=_PROVIDER, provider_ref=provider_ref)
                if tx and tx.status != TxStatus.PENDING:
                    settled += 1
                    continue
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at <= now - timedelta(hours=expire_after_hours):
                tx = await pay_crud.get_tx_for_update(db, tx_id)
                if tx and tx.status == TxStatus.PENDING:
                    await pay_crud.set_tx_status(db, tx, TxStatus.FAILED, error="Expired - never completed")
                    await db.commit()
                    settled += 1
                else:
                    await db.rollback()
        return settled
