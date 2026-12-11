# app/tests/admin/test_adjust_balance.py
import pytest
from sqlalchemy import select
from app.db.admin.models import AuditLog


@pytest.mark.asyncio
async def test_adjust_balance_credits_wallet_and_is_audited(client, super_admin_headers, make_user, db_session):
    user = await make_user()
    r = await client.patch(f"/admin/users/{user['id']}/balance",
                           json={"delta_cents": 1500, "reason": "manual credit"},
                           headers=super_admin_headers)
    assert r.status_code == 200
    w = await client.get("/payments/wallet", headers=user["headers"])
    assert w.json()["balance_cents"] == 1500

    log = (await db_session.execute(select(AuditLog).where(AuditLog.action == "user.balance_adjust"))).scalars().one()
    assert log.target_id == str(user["id"])
    assert log.meta["delta_cents"] == 1500


@pytest.mark.asyncio
async def test_plain_admin_cannot_adjust_balances(client, admin_headers, make_user):
    user = await make_user()
    r = await client.patch(f"/admin/users/{user['id']}/balance",
                           json={"delta_cents": 1500, "reason": "manual credit"},
                           headers=admin_headers)
    assert r.status_code == 403
    w = await client.get("/payments/wallet", headers=user["headers"])
    assert w.json()["balance_cents"] == 0


@pytest.mark.asyncio
async def test_super_admin_cannot_adjust_own_balance(client, super_admin_headers):
    me = (await client.get("/auth/me", headers=super_admin_headers)).json()
    r = await client.patch(f"/admin/users/{me['id']}/balance",
                           json={"delta_cents": 1500, "reason": "manual credit"},
                           headers=super_admin_headers)
    assert r.status_code == 400
