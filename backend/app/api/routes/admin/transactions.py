# app/api/routes/admin/transactions.py
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_db
from app.api.routes.payments import get_payments_service
from app.core.rbac import require_role
from app.db.admin.audit import record_audit
from app.db.admin.enums import Role
from app.db.admin.schemas import AdminTransaction, AdminTransactionUser, AdminRejectWithdrawal, AdminSettleWithdrawal, AdminFinanceSummary
from app.db.auth.models import User
from app.db.payments.interfaces import PaymentError, ProviderError
from app.db.payments.models import Transaction, TxStatus, TxType, Wallet, LeaguePot
from app.db.payments.service import PaymentsService

router = APIRouter(prefix="/admin/transactions", tags=["admin:transactions"])


def _to_admin_tx(tx: Transaction, user: User) -> AdminTransaction:
    return AdminTransaction(
        id=tx.id,
        user=AdminTransactionUser.model_validate(user),
        league_id=tx.league_id,
        type=tx.type.value,
        provider=tx.provider.value if tx.provider else None,
        amount_cents=tx.amount_cents,
        currency=tx.currency,
        status=tx.status.value,
        destination=tx.destination,
        note=tx.error,
        created_at=tx.created_at,
    )


@router.get("", response_model=list[AdminTransaction])
async def list_transactions(
    status: TxStatus | None = Query(default=None),
    type: TxType | None = Query(default=None),
    user_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin)),
):
    q = select(Transaction, User).join(User, User.id == Transaction.user_id)
    if status:
        q = q.where(Transaction.status == status)
    if type:
        q = q.where(Transaction.type == type)
    if user_id:
        q = q.where(Transaction.user_id == user_id)
    q = q.order_by(Transaction.created_at.desc(), Transaction.id.desc()).limit(limit).offset(offset)
    return [_to_admin_tx(tx, user) for tx, user in (await db.execute(q)).all()]


@router.get("/summary", response_model=AdminFinanceSummary)
async def finance_summary(
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin)),
):
    """Platform totals. wallets + pots + house is what the platform owes or
    holds; deposits - withdrawals is what actually came in. The two should agree
    (give or take admin adjustments) - a gap is the thing to investigate."""
    async def total(tx_type: TxType) -> int:
        q = select(func.coalesce(func.sum(Transaction.amount_cents), 0)).where(
            Transaction.type == tx_type, Transaction.status == TxStatus.SUCCEEDED)
        return int((await db.execute(q)).scalar_one())

    async def count(tx_status: TxStatus) -> int:
        q = select(func.count(Transaction.id)).where(Transaction.type == TxType.WITHDRAW, Transaction.status == tx_status)
        return int((await db.execute(q)).scalar_one())

    wallets = int((await db.execute(select(func.coalesce(func.sum(Wallet.balance_cents), 0)))).scalar_one())
    pots, house = (await db.execute(
        select(func.coalesce(func.sum(LeaguePot.pot_cents), 0), func.coalesce(func.sum(LeaguePot.house_cents), 0))
    )).one()
    return AdminFinanceSummary(
        deposits_cents=await total(TxType.DEPOSIT),
        withdrawals_cents=await total(TxType.WITHDRAW),
        entry_fees_cents=await total(TxType.LEAGUE_CONTRIBUTION),
        payouts_cents=await total(TxType.PAYOUT),
        house_cents=int(house),
        wallets_cents=wallets,
        pots_cents=int(pots),
        pending_withdrawals=await count(TxStatus.PENDING),
        awaiting_approval=await count(TxStatus.AWAITING_APPROVAL),
    )


@router.post("/withdrawals/{tx_id}/approve", response_model=AdminTransaction)
async def approve_withdrawal(
    tx_id: int,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    """Release a held withdrawal to M-Pesa."""
    held = await db.get(Transaction, tx_id)
    if held and held.user_id == admin.id:
        raise HTTPException(400, "You can't approve your own withdrawal.")
    try:
        tx = await svc.approve_withdrawal(db, tx_id)
    except PaymentError as exc:
        raise HTTPException(400, str(exc))
    except ProviderError as exc:
        record_audit(db, actor_user_id=admin.id, action="withdrawal.approve_failed", target_type="tx", target_id=tx_id)
        await db.commit()
        raise HTTPException(502, str(exc))
    record_audit(db, actor_user_id=admin.id, action="withdrawal.approve", target_type="tx", target_id=tx.id,
                 meta={"amount_cents": tx.amount_cents, "user_id": tx.user_id})
    await db.commit()
    await db.refresh(tx)
    return _to_admin_tx(tx, await db.get(User, tx.user_id))


@router.post("/withdrawals/{tx_id}/reject", response_model=AdminTransaction)
async def reject_withdrawal(
    tx_id: int,
    payload: AdminRejectWithdrawal,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    """Refuse a held withdrawal and return the funds to the user's wallet."""
    try:
        tx = await svc.reject_withdrawal(db, tx_id, reason=payload.reason)
    except PaymentError as exc:
        raise HTTPException(400, str(exc))
    record_audit(db, actor_user_id=admin.id, action="withdrawal.reject", target_type="tx", target_id=tx.id,
                 meta={"amount_cents": tx.amount_cents, "user_id": tx.user_id, "reason": payload.reason})
    await db.commit()
    await db.refresh(tx)
    return _to_admin_tx(tx, await db.get(User, tx.user_id))


@router.post("/withdrawals/{tx_id}/settle", response_model=AdminTransaction)
async def settle_withdrawal(
    tx_id: int,
    payload: AdminSettleWithdrawal,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
    admin: User = Depends(require_role(Role.super_admin)),
):
    """Close a withdrawal stuck in PENDING (timed out, or its result callback
    never came). Check the M-Pesa portal first: settling as refunded when the
    money did go out pays the user twice."""
    admin_id = admin.id
    held = await db.get(Transaction, tx_id)
    if held and held.user_id == admin_id:
        raise HTTPException(400, "You can't settle your own withdrawal.")
    try:
        tx = await svc.settle_stuck_withdrawal(db, tx_id, paid=payload.outcome == "paid", note=payload.note)
    except PaymentError as exc:
        await db.rollback()
        raise HTTPException(400, str(exc))
    record_audit(db, actor_user_id=admin_id, action=f"withdrawal.settle_{payload.outcome}", target_type="tx",
                 target_id=tx.id, meta={"amount_cents": tx.amount_cents, "user_id": tx.user_id, "note": payload.note})
    await db.commit()
    await db.refresh(tx)
    return _to_admin_tx(tx, await db.get(User, tx.user_id))
