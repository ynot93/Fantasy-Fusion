import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.api.routes.payments import get_payments_service
from app.core.config import settings
from app.core.rate_limit import client_ip
from app.core.security import constant_time_equals
from app.db.payments.service import PaymentsService

router = APIRouter()
logger = logging.getLogger(__name__)

# These routes are called by Safaricom, not by users, so there is no bearer
# token. The caller proves itself with the secret in the URL (we hand Daraja
# that URL on every request) and, if configured, its source IP. A success
# report is additionally confirmed with Daraja before any wallet is credited.


def verify_mpesa_caller(token: str, request: Request) -> None:
    secret = settings.MPESA_CALLBACK_SECRET
    # 404, not 401/403: don't confirm to a prober that the route exists
    if not secret or not constant_time_equals(token, secret):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    allowed = settings.MPESA_CALLBACK_ALLOWED_IPS
    if allowed and client_ip(request) not in allowed:
        logger.warning("M-Pesa callback from unexpected address %s rejected", client_ip(request))
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid body")
    return body


def _stk_amount_cents(stk: dict) -> int | None:
    items = (stk.get("CallbackMetadata") or {}).get("Item") or []
    for item in items:
        if isinstance(item, dict) and item.get("Name") == "Amount":
            try:
                return round(float(item.get("Value")) * 100)
            except (TypeError, ValueError):
                return None
    return None


_ACK = {"ResultCode": 0, "ResultDesc": "Accepted"}


@router.post("/stk-callback/{token}")
async def mpesa_stk_callback(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
):
    """Deposit (STK push) result."""
    verify_mpesa_caller(token, request)
    body = await _json_body(request)
    stk = (body.get("Body") or {}).get("stkCallback") or {}
    provider_ref = stk.get("CheckoutRequestID")
    if not provider_ref:
        raise HTTPException(status_code=400, detail="No provider_ref")

    await svc.handle_deposit_callback(
        db,
        provider="MPESA",
        provider_ref=str(provider_ref),
        succeeded=stk.get("ResultCode") == 0,
        amount_cents=_stk_amount_cents(stk),
        error=stk.get("ResultDesc"),
    )
    return _ACK


@router.post("/b2c/result/{token}")
async def mpesa_b2c_result(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
):
    """Withdrawal (B2C) result. ConversationID is the withdrawal's provider_ref."""
    verify_mpesa_caller(token, request)
    body = await _json_body(request)
    result = body.get("Result") or {}
    provider_ref = result.get("ConversationID")
    if not provider_ref:
        raise HTTPException(status_code=400, detail="No provider_ref")

    if result.get("ResultCode") == 0:
        await svc.on_withdraw_succeeded(db, provider="MPESA", provider_ref=str(provider_ref))
    else:
        await svc.on_withdraw_failed(db, provider="MPESA", provider_ref=str(provider_ref), error=result.get("ResultDesc"))
    return _ACK


@router.post("/b2c/timeout/{token}")
async def mpesa_b2c_timeout(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    svc: PaymentsService = Depends(get_payments_service),
):
    """Daraja gave up queueing a withdrawal. Whether money moved is unknown."""
    verify_mpesa_caller(token, request)
    body = await _json_body(request)
    result = body.get("Result") or body
    provider_ref = result.get("ConversationID")
    if provider_ref:
        await svc.flag_withdraw_timeout(db, provider="MPESA", provider_ref=str(provider_ref))
    return _ACK
