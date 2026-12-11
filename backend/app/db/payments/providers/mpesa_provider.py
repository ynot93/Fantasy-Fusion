# app/db/payments/providers/mpesa_provider.py
from __future__ import annotations
from typing import Any, Dict
import base64
import datetime
import logging
import time
from zoneinfo import ZoneInfo

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_BASE_URLS = {
    "sandbox": "https://sandbox.safaricom.co.ke",
    "live": "https://api.safaricom.co.ke",
}
# Daraja expects timestamps in Kenyan local time
_NAIROBI = ZoneInfo("Africa/Nairobi")

# Daraja access tokens last an hour; reuse one until shortly before it expires.
_token_cache: dict[str, Any] = {"token": None, "expires_at": 0.0}


def mpesa_base_url() -> str:
    return _BASE_URLS[settings.MPESA_ENV]


def callback_url(path: str) -> str:
    """Public callback URL carrying the shared secret as its last path segment.
    The secret is how the callback routes know the caller is Safaricom."""
    if not settings.MPESA_CALLBACK_SECRET:
        raise RuntimeError("MPESA_CALLBACK_SECRET is not configured")
    return f"{settings.BACKEND_URL.rstrip('/')}/mpesa/{path}/{settings.MPESA_CALLBACK_SECRET}"


async def get_mpesa_access_token() -> str:
    now = time.monotonic()
    if _token_cache["token"] and now < _token_cache["expires_at"]:
        return _token_cache["token"]
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            f"{mpesa_base_url()}/oauth/v1/generate?grant_type=client_credentials",
            auth=(settings.MPESA_CONSUMER_KEY, settings.MPESA_CONSUMER_SECRET),
        )
        response.raise_for_status()
        data = response.json()
    _token_cache["token"] = data["access_token"]
    _token_cache["expires_at"] = now + max(int(data.get("expires_in", 3600)) - 300, 60)
    return _token_cache["token"]


def _stk_password(timestamp: str) -> str:
    raw = f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}".encode()
    return base64.b64encode(raw).decode()


def _timestamp() -> str:
    return datetime.datetime.now(_NAIROBI).strftime("%Y%m%d%H%M%S")


class MpesaProvider:
    """
    M-Pesa via Safaricom Daraja.
    - create_deposit: STK Push (CustomerPayBillOnline) to the user's phone
    - capture_deposit: STK Push Query, to confirm what a callback claims
    - payout: B2C payment to the user's phone
    Amounts arrive in cents and must be whole shillings (the service enforces this).
    """

    async def _post(self, path: str, payload: dict) -> httpx.Response:
        token = await get_mpesa_access_token()
        async with httpx.AsyncClient(timeout=30) as client:
            return await client.post(
                f"{mpesa_base_url()}{path}",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )

    async def create_deposit(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> Dict[str, Any]:
        timestamp = _timestamp()
        resp = await self._post("/mpesa/stkpush/v1/processrequest", {
            "BusinessShortCode": settings.MPESA_SHORTCODE,
            "Password": _stk_password(timestamp),
            "Timestamp": timestamp,
            "TransactionType": "CustomerPayBillOnline",
            "Amount": amount_cents // 100,
            "PartyA": phone,
            "PartyB": settings.MPESA_SHORTCODE,
            "PhoneNumber": phone,
            "CallBackURL": callback_url("stk-callback"),
            "AccountReference": reference[:12],
            "TransactionDesc": "Wallet deposit",
        })
        resp.raise_for_status()
        data = resp.json()
        provider_ref = data.get("CheckoutRequestID")
        if not provider_ref:
            raise RuntimeError(f"STK push was not accepted: {data.get('errorMessage') or data.get('ResponseDescription')}")
        return {"provider_ref": provider_ref, "status": "PENDING"}

    async def capture_deposit(self, provider_ref: str) -> Dict[str, Any]:
        timestamp = _timestamp()
        resp = await self._post("/mpesa/stkpushquery/v1/query", {
            "BusinessShortCode": settings.MPESA_SHORTCODE,
            "Password": _stk_password(timestamp),
            "Timestamp": timestamp,
            "CheckoutRequestID": provider_ref,
        })
        if resp.status_code != 200:
            # Daraja answers with an error while the customer is still being prompted
            return {"status": "pending"}
        data = resp.json()
        result_code = data.get("ResultCode")
        if result_code is None:
            return {"status": "pending"}
        if str(result_code) == "0":
            return {"status": "succeeded"}
        return {"status": "failed", "error": data.get("ResultDesc")}

    async def payout(self, *, user_id: int, amount_cents: int, phone: str, reference: str) -> Dict[str, Any]:
        resp = await self._post("/mpesa/b2c/v1/paymentrequest", {
            "InitiatorName": settings.INITIATOR_NAME,
            "SecurityCredential": settings.SECURITY_CREDENTIAL,
            "CommandID": settings.COMMAND_ID,
            "Amount": amount_cents // 100,
            "PartyA": settings.MPESA_B2C_SHORTCODE or settings.MPESA_SHORTCODE,
            "PartyB": phone,
            "Remarks": f"Wallet withdrawal {reference}"[:100],
            "QueueTimeOutURL": callback_url("b2c/timeout"),
            "ResultURL": callback_url("b2c/result"),
        })
        resp.raise_for_status()
        data = resp.json()
        provider_ref = data.get("ConversationID")
        if not provider_ref:
            raise RuntimeError(f"B2C request was not accepted: {data.get('errorMessage') or data.get('ResponseDescription')}")
        # ConversationID comes back on the result callback; it is our provider_ref
        return {"provider_ref": provider_ref, "status": "PROCESSING"}
