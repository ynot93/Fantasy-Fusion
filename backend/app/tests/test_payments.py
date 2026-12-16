# app/tests/test_payments.py
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.db.admin.models import AuditLog
from app.db.auth.models import User
from app.db.payments.models import Transaction, Wallet
from app.db.payments import crud as pay_crud
from app.db.payments.interfaces import PaymentError
from app.tests.conftest import TEST_CALLBACK_SECRET, _svc


async def _get_user_id(db_session, email="nouser@example.com") -> int:
    return (await db_session.execute(select(User).where(User.email == email))).scalars().one().id


async def _tx(db_session, tx_id: int) -> Transaction:
    return (await db_session.execute(
        select(Transaction).where(Transaction.id == tx_id).execution_options(populate_existing=True)
    )).scalars().one()


async def _balance(client, headers) -> int:
    return (await client.get("/payments/wallet", headers=headers)).json()["balance_cents"]


def _stk_body(provider_ref: str, *, result_code: int = 0, amount_ksh: float | None = None) -> dict:
    stk = {"CheckoutRequestID": provider_ref, "ResultCode": result_code, "ResultDesc": "x"}
    if amount_ksh is not None:
        stk["CallbackMetadata"] = {"Item": [{"Name": "Amount", "Value": amount_ksh}]}
    return {"Body": {"stkCallback": stk}}


def _b2c_body(provider_ref: str, *, result_code: int = 0) -> dict:
    return {"Result": {"ConversationID": provider_ref, "ResultCode": result_code, "ResultDesc": "x"}}


STK_URL = f"/mpesa/stk-callback/{TEST_CALLBACK_SECRET}"
B2C_URL = f"/mpesa/b2c/result/{TEST_CALLBACK_SECRET}"


# ---------------------------------------------------------------- wallet
@pytest.mark.asyncio
async def test_wallet_initial_balance(client, auth_headers):
    r = await client.get("/payments/wallet", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["balance_cents"] == 0


# ---------------------------------------------------------------- deposits
@pytest.mark.asyncio
async def test_deposit_is_credited_by_the_callback_exactly_once(client, auth_headers, db_session):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000, "idempotency_key": "dep-12345"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "PENDING"
    assert await _balance(client, auth_headers) == 0  # nothing until M-Pesa confirms

    tx = await _tx(db_session, r.json()["transaction_id"])
    for _ in range(3):  # Safaricom may deliver the same callback more than once
        cb = await client.post(STK_URL, json=_stk_body(tx.provider_ref, amount_ksh=500.0))
        assert cb.status_code == 200
    assert await _balance(client, auth_headers) == 50000
    assert (await _tx(db_session, tx.id)).status.value == "SUCCEEDED"


@pytest.mark.asyncio
async def test_same_idempotency_key_does_not_start_a_second_deposit(client, auth_headers, db_session):
    body = {"amount_cents": 50000, "idempotency_key": "dep-repeat-1"}
    first = await client.post("/payments/wallet/deposit", json=body, headers=auth_headers)
    second = await client.post("/payments/wallet/deposit", json=body, headers=auth_headers)
    assert first.json()["transaction_id"] == second.json()["transaction_id"]
    assert len((await db_session.execute(select(Transaction))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_callback_without_the_secret_is_rejected(client, auth_headers, db_session):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx = await _tx(db_session, r.json()["transaction_id"])

    for url in ("/mpesa/stk-callback/wrong-secret", "/mpesa/stk-callback", "/mpesa/stk-callback/"):
        cb = await client.post(url, json=_stk_body(tx.provider_ref, amount_ksh=500.0))
        assert cb.status_code in (404, 405, 307), url
    assert await _balance(client, auth_headers) == 0


@pytest.mark.asyncio
async def test_callbacks_rejected_when_no_secret_is_configured(client, auth_headers, db_session, monkeypatch):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx = await _tx(db_session, r.json()["transaction_id"])
    monkeypatch.setattr(settings, "MPESA_CALLBACK_SECRET", None)
    cb = await client.post("/mpesa/stk-callback/None", json=_stk_body(tx.provider_ref, amount_ksh=500.0))
    assert cb.status_code == 404
    assert await _balance(client, auth_headers) == 0


@pytest.mark.asyncio
async def test_success_callback_is_not_trusted_if_mpesa_says_otherwise(client, auth_headers, db_session, fake_provider):
    """Even with the secret, a 'success' is only acted on once M-Pesa itself confirms it."""
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx = await _tx(db_session, r.json()["transaction_id"])

    fake_provider.deposit_status = "failed"
    await client.post(STK_URL, json=_stk_body(tx.provider_ref, amount_ksh=500.0))
    assert await _balance(client, auth_headers) == 0
    assert (await _tx(db_session, tx.id)).status.value == "FAILED"


@pytest.mark.asyncio
async def test_callback_with_wrong_amount_does_not_credit(client, auth_headers, db_session):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx = await _tx(db_session, r.json()["transaction_id"])
    await client.post(STK_URL, json=_stk_body(tx.provider_ref, amount_ksh=5.0))
    assert await _balance(client, auth_headers) == 0
    assert (await _tx(db_session, tx.id)).status.value == "PENDING"


@pytest.mark.asyncio
async def test_failed_deposit_callback_marks_failed_and_later_success_is_ignored(client, auth_headers, db_session):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx = await _tx(db_session, r.json()["transaction_id"])
    await client.post(STK_URL, json=_stk_body(tx.provider_ref, result_code=1032))
    assert (await _tx(db_session, tx.id)).status.value == "FAILED"
    await client.post(STK_URL, json=_stk_body(tx.provider_ref, amount_ksh=500.0))
    assert await _balance(client, auth_headers) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("amount", [50, 999, 10050])  # below minimum; not whole shillings
async def test_deposit_rejects_bad_amounts(client, auth_headers, amount):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": amount}, headers=auth_headers)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_deposit_requires_confirmed_email_and_phone(client, auth_headers, db_session):
    user = await db_session.get(User, await _get_user_id(db_session))
    user.email_verified = False
    await db_session.commit()
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    assert r.status_code == 403

    user.email_verified, user.phone_number = True, None
    await db_session.commit()
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_reconcile_settles_a_deposit_whose_callback_never_came(client, auth_headers, db_session):
    started = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    assert started.status_code == 201
    assert await _svc().reconcile_pending_deposits(db_session, older_than_seconds=0) == 1
    assert await _balance(client, auth_headers) == 50000
    # and a second pass has nothing left to do
    assert await _svc().reconcile_pending_deposits(db_session, older_than_seconds=0) == 0
    assert await _balance(client, auth_headers) == 50000


# ---------------------------------------------------------------- withdrawals
@pytest.mark.asyncio
async def test_withdraw_holds_funds_then_succeeds(client, auth_headers, db_session, fund):
    await fund(await _get_user_id(db_session), 8000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 3000, "idempotency_key": "wd-success-1"}, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    # the reference a callback is matched on must not be handed to the user
    assert "provider_ref" not in resp.json()
    assert await _balance(client, auth_headers) == 5000

    tx = await _tx(db_session, resp.json()["transaction_id"])
    assert tx.status.value == "PENDING"
    assert tx.destination == "254700900002"  # the phone on the account, not one from the request

    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref))
    assert (await _tx(db_session, tx.id)).status.value == "SUCCEEDED"
    assert await _balance(client, auth_headers) == 5000


@pytest.mark.asyncio
async def test_withdraw_ignores_a_destination_in_the_request(client, auth_headers, db_session, fund):
    await fund(await _get_user_id(db_session), 8000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 3000, "destination": "254711111111"}, headers=auth_headers)
    assert resp.status_code == 201
    assert (await _tx(db_session, resp.json()["transaction_id"])).destination == "254700900002"


@pytest.mark.asyncio
async def test_failed_withdrawal_is_refunded_only_once_however_often_the_callback_repeats(client, auth_headers, db_session, fund):
    await fund(await _get_user_id(db_session), 9000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)
    tx = await _tx(db_session, resp.json()["transaction_id"])
    assert await _balance(client, auth_headers) == 5000

    for _ in range(5):
        cb = await client.post(B2C_URL, json=_b2c_body(tx.provider_ref, result_code=2001))
        assert cb.status_code == 200
    assert (await _tx(db_session, tx.id)).status.value == "FAILED"
    assert await _balance(client, auth_headers) == 9000  # refunded once, not five times


@pytest.mark.asyncio
async def test_failure_callback_after_success_does_not_refund(client, auth_headers, db_session, fund):
    await fund(await _get_user_id(db_session), 9000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)
    tx = await _tx(db_session, resp.json()["transaction_id"])
    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref))
    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref, result_code=2001))
    assert await _balance(client, auth_headers) == 5000


@pytest.mark.asyncio
async def test_b2c_callback_without_the_secret_is_rejected(client, auth_headers, db_session, fund):
    await fund(await _get_user_id(db_session), 9000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)
    tx = await _tx(db_session, resp.json()["transaction_id"])
    cb = await client.post("/mpesa/b2c/result/nope", json=_b2c_body(tx.provider_ref, result_code=2001))
    assert cb.status_code == 404
    assert await _balance(client, auth_headers) == 5000


@pytest.mark.asyncio
async def test_withdraw_refunds_when_mpesa_refuses_the_request(client, auth_headers, db_session, fund, fake_provider):
    await fund(await _get_user_id(db_session), 9000)
    fake_provider.fail_payout = True
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)
    assert resp.status_code == 502
    assert await _balance(client, auth_headers) == 9000


@pytest.mark.asyncio
async def test_withdraw_insufficient_funds(client, auth_headers):
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 1000}, headers=auth_headers)
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_withdraw_daily_limit(client, auth_headers, db_session, fund, monkeypatch):
    monkeypatch.setattr(settings, "WITHDRAW_DAILY_LIMIT_CENTS", 5000)
    await fund(await _get_user_id(db_session), 20000)
    assert (await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)).status_code == 201
    over = await client.post("/payments/wallet/withdraw", json={"amount_cents": 2000}, headers=auth_headers)
    assert over.status_code == 400
    assert await _balance(client, auth_headers) == 16000  # the refused one took nothing


@pytest.mark.asyncio
async def test_large_withdrawal_waits_for_admin_approval(client, auth_headers, admin_headers, db_session, fund, monkeypatch):
    monkeypatch.setattr(settings, "WITHDRAW_APPROVAL_THRESHOLD_CENTS", 5000)
    await fund(await _get_user_id(db_session), 20000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 10000}, headers=auth_headers)
    assert resp.json()["status"] == "AWAITING_APPROVAL"
    tx_id = resp.json()["transaction_id"]
    assert await _balance(client, auth_headers) == 10000  # held
    assert (await _tx(db_session, tx_id)).provider_ref is None  # nothing sent to M-Pesa yet

    assert (await client.post(f"/admin/transactions/withdrawals/{tx_id}/approve", headers=auth_headers)).status_code == 403
    ok = await client.post(f"/admin/transactions/withdrawals/{tx_id}/approve", headers=admin_headers)
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "PENDING"
    assert (await _tx(db_session, tx_id)).provider_ref is not None
    # approving twice must not send the money twice
    assert (await client.post(f"/admin/transactions/withdrawals/{tx_id}/approve", headers=admin_headers)).status_code == 400


@pytest.mark.asyncio
async def test_rejected_withdrawal_returns_the_funds(client, auth_headers, admin_headers, db_session, fund, monkeypatch):
    monkeypatch.setattr(settings, "WITHDRAW_APPROVAL_THRESHOLD_CENTS", 5000)
    await fund(await _get_user_id(db_session), 20000)
    tx_id = (await client.post("/payments/wallet/withdraw", json={"amount_cents": 10000}, headers=auth_headers)).json()["transaction_id"]
    r = await client.post(f"/admin/transactions/withdrawals/{tx_id}/reject", json={"reason": "looks suspicious"}, headers=admin_headers)
    assert r.status_code == 200, r.text
    assert await _balance(client, auth_headers) == 20000
    again = await client.post(f"/admin/transactions/withdrawals/{tx_id}/reject", json={"reason": "looks suspicious"}, headers=admin_headers)
    assert again.status_code == 400
    assert await _balance(client, auth_headers) == 20000


# ---------------------------------------------------------------- atomicity
TIMEOUT_URL = f"/mpesa/b2c/timeout/{TEST_CALLBACK_SECRET}"


def _settle_url(tx_id: int) -> str:
    return f"/admin/transactions/withdrawals/{tx_id}/settle"


async def _timed_out_withdrawal(client, auth_headers, db_session, fund) -> Transaction:
    await fund(await _get_user_id(db_session), 9000)
    resp = await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)
    tx = await _tx(db_session, resp.json()["transaction_id"])
    assert (await client.post(TIMEOUT_URL, json=_b2c_body(tx.provider_ref))).status_code == 200
    tx = await _tx(db_session, tx.id)
    assert tx.status.value == "PENDING"  # a timeout alone settles nothing
    return tx


@pytest.mark.asyncio
async def test_timed_out_withdrawal_settled_as_refunded_returns_the_funds_once(
    client, auth_headers, super_admin_headers, db_session, fund,
):
    tx = await _timed_out_withdrawal(client, auth_headers, db_session, fund)
    assert await _balance(client, auth_headers) == 5000

    r = await client.post(_settle_url(tx.id), json={"outcome": "refunded", "note": "Not on the M-Pesa statement"},
                          headers=super_admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "FAILED"
    assert await _balance(client, auth_headers) == 9000

    again = await client.post(_settle_url(tx.id), json={"outcome": "refunded", "note": "Not on the M-Pesa statement"},
                              headers=super_admin_headers)
    assert again.status_code == 400
    assert await _balance(client, auth_headers) == 9000

    # a late result can't move it again
    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref, result_code=2001))
    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref))
    assert (await _tx(db_session, tx.id)).status.value == "FAILED"
    assert await _balance(client, auth_headers) == 9000

    audit = (await db_session.execute(select(AuditLog).where(AuditLog.action == "withdrawal.settle_refunded"))).scalars().all()
    assert [a.target_id for a in audit] == [str(tx.id)]


@pytest.mark.asyncio
async def test_timed_out_withdrawal_settled_as_paid_keeps_the_debit(
    client, auth_headers, super_admin_headers, db_session, fund,
):
    tx = await _timed_out_withdrawal(client, auth_headers, db_session, fund)
    r = await client.post(_settle_url(tx.id), json={"outcome": "paid", "note": "Receipt QK12AB34CD on statement"},
                          headers=super_admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "SUCCEEDED"
    # a late failure report doesn't refund money that was paid
    await client.post(B2C_URL, json=_b2c_body(tx.provider_ref, result_code=2001))
    assert (await _tx(db_session, tx.id)).status.value == "SUCCEEDED"
    assert await _balance(client, auth_headers) == 5000


@pytest.mark.asyncio
async def test_withdrawal_still_in_flight_cannot_be_settled_until_it_is_stuck(
    client, auth_headers, super_admin_headers, db_session, fund,
):
    await fund(await _get_user_id(db_session), 9000)
    tx_id = (await client.post("/payments/wallet/withdraw", json={"amount_cents": 4000}, headers=auth_headers)).json()["transaction_id"]
    body = {"outcome": "refunded", "note": "Not on the M-Pesa statement"}
    early = await client.post(_settle_url(tx_id), json=body, headers=super_admin_headers)
    assert early.status_code == 400
    assert await _balance(client, auth_headers) == 5000

    # its result callback never comes
    await db_session.execute(
        update(Transaction).where(Transaction.id == tx_id)
        .values(updated_at=datetime.now(timezone.utc) - timedelta(hours=1))
    )
    await db_session.commit()
    late = await client.post(_settle_url(tx_id), json=body, headers=super_admin_headers)
    assert late.status_code == 200, late.text
    assert await _balance(client, auth_headers) == 9000


@pytest.mark.asyncio
async def test_settling_a_withdrawal_is_super_admin_only(client, auth_headers, admin_headers, db_session, fund):
    tx = await _timed_out_withdrawal(client, auth_headers, db_session, fund)
    body = {"outcome": "refunded", "note": "Not on the M-Pesa statement"}
    assert (await client.post(_settle_url(tx.id), json=body, headers=admin_headers)).status_code == 403
    assert (await client.post(_settle_url(tx.id), json=body, headers=auth_headers)).status_code == 403
    assert await _balance(client, auth_headers) == 5000


@pytest.mark.asyncio
async def test_wallet_changes_roll_back_with_the_rest_of_the_operation(db_session, make_user):
    """adjust_wallet_balance must not commit on its own: if a later step of the
    same operation fails, the debit has to disappear with it."""
    user = await make_user()
    await pay_crud.adjust_wallet_balance(db_session, user["id"], 5000)
    await db_session.commit()

    await pay_crud.adjust_wallet_balance(db_session, user["id"], -3000)
    await db_session.rollback()  # stands in for any later failure
    wallet = await db_session.get(Wallet, user["id"], populate_existing=True)
    assert wallet.balance_cents == 5000

    with pytest.raises(PaymentError):
        await pay_crud.adjust_wallet_balance(db_session, user["id"], -9000)


@pytest.mark.asyncio
async def test_removed_money_routes_are_gone(client, auth_headers, create_league):
    """The self-service payout and free-form contribution endpoints no longer exist."""
    league = create_league
    me = (await client.get("/auth/me", headers=auth_headers)).json()
    r = await client.post("/payments/leagues/payout", json={"league_id": league["id"], "winner_user_id": me["id"]}, headers=auth_headers)
    assert r.status_code == 404
    r = await client.post("/payments/leagues/contribute", json={"league_id": league["id"], "amount_cents": 1000}, headers=auth_headers)
    assert r.status_code == 404
    for path in ("/stripe/withdraw", "/stripe/onboard-user", "/stripe/webhook"):
        assert (await client.post(path)).status_code == 404
    assert (await client.get("/stripe/create-payment-intent?amount=1&user_id=1")).status_code == 404


# ---------------------------------------------------------------- one transaction
@pytest.mark.asyncio
async def test_a_deposit_can_be_followed_by_its_transaction_id(client, auth_headers, db_session):
    """What the mobile app polls after starting a deposit."""
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx_id = r.json()["transaction_id"]

    before = await client.get(f"/payments/transactions/{tx_id}", headers=auth_headers)
    assert before.status_code == 200
    assert before.json()["status"] == "PENDING"
    assert before.json()["amount_cents"] == 50000
    # provider_ref is what a callback is matched on: never shown to a user
    assert "provider_ref" not in before.json()

    tx = await _tx(db_session, tx_id)
    await client.post(STK_URL, json=_stk_body(tx.provider_ref, amount_ksh=500.0))
    after = await client.get(f"/payments/transactions/{tx_id}", headers=auth_headers)
    assert after.json()["status"] == "SUCCEEDED"


@pytest.mark.asyncio
async def test_someone_elses_transaction_looks_like_it_does_not_exist(client, auth_headers, make_user):
    r = await client.post("/payments/wallet/deposit", json={"amount_cents": 50000}, headers=auth_headers)
    tx_id = r.json()["transaction_id"]
    other = await make_user()

    theirs = await client.get(f"/payments/transactions/{tx_id}", headers=other["headers"])
    missing = await client.get("/payments/transactions/999999", headers=other["headers"])
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json()
    assert (await client.get(f"/payments/transactions/{tx_id}")).status_code == 401
