# app/api/routes/admin/system.py
import time
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_db
from app.api import deps_fpl
from app.core.rbac import require_role
from app.db.admin.enums import Role, LeagueStatus
from app.db.admin.models import AuditLog
from app.db.admin.schemas import AuditLogOut, AdminDashboardStats
from app.db.auth.models import User
from app.db.leagues.models import League
from app.db.payments.models import Transaction, LeaguePot
from app.services import scheduler

router = APIRouter(prefix="/admin", tags=["admin:system"])

@router.get("/health")
async def health(db: AsyncSession = Depends(get_db), _=Depends(require_role(Role.admin, Role.super_admin))):
    """Real checks of what the app depends on. `status` is "ok" only if all pass."""
    checks: dict[str, dict] = {}

    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = {"ok": True}
    except Exception as exc:
        checks["database"] = {"ok": False, "error": type(exc).__name__}

    try:
        data = await deps_fpl.get_fpl_adapter().bootstrap_static()
        checks["fpl"] = {"ok": bool(data.get("events"))}
    except Exception as exc:
        checks["fpl"] = {"ok": False, "error": type(exc).__name__}

    last_run = scheduler.last_run_at
    checks["scheduler"] = {
        "ok": scheduler.is_running() and (last_run is None or time.time() - last_run < scheduler.INTERVAL_SECONDS * 3),
        "running": scheduler.is_running(),
        "seconds_since_last_run": round(time.time() - last_run) if last_run else None,
        "last_summary": scheduler.last_summary,
    }
    return {"status": "ok" if all(c["ok"] for c in checks.values()) else "degraded", "checks": checks}

@router.get("/audit-logs", response_model=list[AuditLogOut])
async def audit_logs(
    action: str | None = Query(default=None, max_length=120),
    actor_user_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _=Depends(require_role(Role.admin, Role.super_admin)),
):
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action == action)
    if actor_user_id:
        q = q.where(AuditLog.actor_user_id == actor_user_id)
    q = q.order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    return (await db.execute(q)).scalars().all()

@router.get("/dashboard/stats", response_model=AdminDashboardStats)
async def dashboard_stats(db: AsyncSession = Depends(get_db), _=Depends(require_role(Role.admin, Role.super_admin))):
    total_users = (await db.execute(select(func.count(User.id)))).scalar_one()
    active_leagues = (await db.execute(
        select(func.count(League.id)).where(League.status.in_([LeagueStatus.open, LeagueStatus.ongoing]))
    )).scalar_one()
    house = (await db.execute(select(func.coalesce(func.sum(LeaguePot.house_cents), 0)))).scalar_one()
    tx_count = (await db.execute(select(func.count(Transaction.id)))).scalar_one()
    return AdminDashboardStats(
        total_users=total_users, active_leagues=active_leagues, house_cents=int(house), transaction_count=tx_count,
    )
