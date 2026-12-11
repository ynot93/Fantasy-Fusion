from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.api.deps import get_db, get_current_user, get_current_email_verified_user
from app.core.rate_limit import payment_rate_limiter
from app.db.payments.service import PaymentsService
from app.db.payments.interfaces import PaymentError, ProviderError
from app.db.payments import schemas as PaymentSchema
from app.db.payments import crud as pay_crud

router = APIRouter()

def get_payments_service() -> PaymentsService:
    from app.db.payments.providers.mpesa_provider import MpesaProvider

    return PaymentsService({"MPESA": MpesaProvider()})


def _require_phone(user) -> str:
    if not user.phone_number:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Add your M-Pesa phone number to your profile first.",
        )
    return user.phone_number


@router.get("/wallet", response_model=PaymentSchema.WalletResponse)
async def get_wallet(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    wallet = await pay_crud.get_or_create_wallet(db, user.id)
    await db.commit()
    return wallet

@router.get("/transactions", response_model=List[PaymentSchema.TransactionResponse])
async def list_transactions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    return await pay_crud.list_transactions_for_user(db, user.id, limit=limit, offset=offset)

@router.get("/transactions/{transaction_id}", response_model=PaymentSchema.TransactionResponse)
async def get_transaction(
    transaction_id: int,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    """One of the caller's own transactions - what a client polls after starting a
    deposit. Someone else's id answers 404, the same as an id that doesn't exist."""
    tx = await pay_crud.get_transaction_for_user(db, transaction_id, user.id)
    if tx is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    return tx

@router.post("/wallet/deposit", response_model=PaymentSchema.DepositInitResponse, status_code=201)
async def deposit(
    req: PaymentSchema.DepositRequest,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
    user=Depends(get_current_email_verified_user),
):
    """Starts an M-Pesa STK push to the phone number on the user's profile."""
    phone = _require_phone(user)
    payment_rate_limiter.check(f"user:{user.id}")
    try:
        tx = await svc.init_deposit(
            db, user_id=user.id, amount_cents=req.amount_cents, phone=phone, idempotency_key=req.idempotency_key,
        )
    except PaymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return PaymentSchema.DepositInitResponse(transaction_id=tx.id, status=tx.status.value)

@router.post("/wallet/withdraw", response_model=PaymentSchema.WithdrawResponse, status_code=201)
async def withdraw(
    req: PaymentSchema.WithdrawRequest,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
    user=Depends(get_current_user),
):
    """Sends money to the phone number on the user's own profile - never to a
    number supplied with the request."""
    phone = _require_phone(user)
    payment_rate_limiter.check(f"user:{user.id}")
    try:
        tx = await svc.withdraw(
            db, user_id=user.id, amount_cents=req.amount_cents, phone=phone, idempotency_key=req.idempotency_key,
        )
    except PaymentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    # provider_ref is deliberately not returned: it is what a callback is matched on.
    return PaymentSchema.WithdrawResponse(transaction_id=tx.id, status=tx.status.value)
