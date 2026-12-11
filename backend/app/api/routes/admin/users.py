# app/api/routes/admin/users.py
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_
from app.api.deps import get_db
from app.core.rbac import require_role
from app.db.admin.audit import record_audit
from app.db.admin.enums import Role, UserStatus
from app.db.auth.models import User
from app.db.admin.schemas import (
    AdminUserBase, AdminUserDetail, AdminUserUpdate,
    AdminChangeRole, AdminAdjustBalance
)
from app.db.payments.crud import adjust_wallet_balance, create_tx
from app.db.payments.interfaces import PaymentError
from app.db.payments.models import TxType, TxStatus, Wallet

router = APIRouter(prefix="/admin/users", tags=["admin:users"])


def _guard_target(actor: User, target: User) -> None:
    """Admins can't act on accounts at or above their own level (only a
    super_admin can touch an admin), and nobody suspends or demotes themselves."""
    if target.id == actor.id:
        raise HTTPException(400, "You can't do this to your own account.")
    if target.role != Role.user and actor.role != Role.super_admin:
        raise HTTPException(403, "Only a super admin can change another admin's account.")


async def _detail(db: AsyncSession, u: User) -> AdminUserDetail:
    wallet = await db.get(Wallet, u.id)
    return AdminUserDetail.model_validate(u).model_copy(update={"balance_cents": wallet.balance_cents if wallet else 0})


@router.get("", response_model=list[AdminUserBase])
async def list_users(
    q: str | None = Query(default=None, max_length=100),
    role: Role | None = Query(default=None),
    status: UserStatus | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin))
):
    statement = select(User)
    if role:
        statement = statement.where(User.role == role)
    if status:
        statement = statement.where(User.status == status)
    if q:
        # autoescape: % and _ in the search text are matched literally
        statement = statement.where(or_(User.email.icontains(q, autoescape=True), User.username.icontains(q, autoescape=True)))
    statement = statement.order_by(User.id.desc()).limit(limit).offset(offset)
    return (await db.execute(statement)).scalars().all()

@router.get("/{user_id}", response_model=AdminUserDetail)
async def get_user_detail(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin))
):
    u = await db.get(User, user_id)
    if not u: raise HTTPException(404, "User not found")
    return await _detail(db, u)

@router.patch("/{user_id}", response_model=AdminUserDetail)
async def update_user(
    user_id: int, payload: AdminUserUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin))
):
    u = await db.get(User, user_id)
    if not u: raise HTTPException(404, "User not found")
    _guard_target(admin, u)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "email" in changes:
        changes["email"] = changes["email"].lower()
        if changes["email"] != u.email:
            # A new address hasn't been proven to belong to anyone yet
            u.email_verified = False
    for k, v in changes.items():
        setattr(u, k, v)
    if changes:
        # Any of these changes should end the user's existing sessions
        u.token_version += 1
    record_audit(db, actor_user_id=admin.id, action="user.update", target_type="user", target_id=u.id,
                 meta={k: (v.value if hasattr(v, "value") else v) for k, v in changes.items()})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Another account already uses that email.")
    await db.refresh(u)
    return await _detail(db, u)

@router.patch("/{user_id}/role")
async def change_role(
    user_id: int, payload: AdminChangeRole,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.super_admin))  # 🔒 super_admin only
):
    u = await db.get(User, user_id)
    if not u: raise HTTPException(404, "User not found")
    if u.id == admin.id:
        raise HTTPException(400, "You can't change your own role.")
    record_audit(db, actor_user_id=admin.id, action="user.role", target_type="user", target_id=u.id,
                 meta={"from": u.role.value, "to": payload.role.value})
    u.role = payload.role
    await db.commit()
    return {"ok": True}

@router.patch("/{user_id}/balance")
async def adjust_balance(
    user_id: int, payload: AdminAdjustBalance,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.super_admin))  # 🔒 super_admin only: this creates or destroys money
):
    if user_id == admin.id:
        raise HTTPException(400, "You can't adjust your own balance.")
    u = await db.get(User, user_id)
    if not u: raise HTTPException(404, "User not found")
    try:
        await adjust_wallet_balance(db, user_id, payload.delta_cents)
    except PaymentError as e:
        await db.rollback()
        raise HTTPException(400, str(e))
    # ADJUSTMENT keeps delta_cents' own sign (credit or debit), unlike other
    # tx types where amount_cents is a positive magnitude and `type` implies direction.
    tx = await create_tx(
        db,
        user_id=user_id,
        type=TxType.ADJUSTMENT,
        provider=None,
        amount_cents=payload.delta_cents,
        currency="KES",
        status=TxStatus.SUCCEEDED,
        error=payload.reason,
    )
    record_audit(db, actor_user_id=admin.id, action="user.balance_adjust", target_type="user", target_id=user_id,
                 meta={"delta_cents": payload.delta_cents, "reason": payload.reason, "transaction_id": tx.id})
    await db.commit()
    return {"ok": True}

@router.patch("/{user_id}/suspend")
async def suspend_user(
    user_id: int, suspend: bool = True,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin))
):
    u = await db.get(User, user_id)
    if not u: raise HTTPException(404, "User not found")
    _guard_target(admin, u)
    u.status = UserStatus.suspended if suspend else UserStatus.active
    # Kills every session the user currently holds
    u.token_version += 1
    record_audit(db, actor_user_id=admin.id, action="user.suspend" if suspend else "user.unsuspend",
                 target_type="user", target_id=u.id)
    await db.commit()
    return {"ok": True}
