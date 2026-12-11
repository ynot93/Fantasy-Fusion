# app/api/routes/admin/leagues.py
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.api.deps import get_db
from app.core.rbac import require_role
from app.db.admin.audit import record_audit
from app.db.admin.enums import Role, LeagueStatus
from app.db.leagues.models import League
from app.db.leagues.crud import new_invite_code
from app.db.auth.models import User
from app.db.admin.schemas import (
    AdminLeagueBase, AdminLeagueDetail, AdminLeagueCreator, AdminLeagueCreate, AdminLeagueUpdate,
    AdminPayoutResult, AdminPayoutLine,
)
from app.db.payments.interfaces import PaymentError
from app.db.payments.models import LeaguePot
from app.api.routes.leagues import build_leaderboard
from app.api.deps_fpl import get_fpl_adapter
from app.services.fpl_adapter import FPLAdapter
from app.services import league_engine

router = APIRouter(prefix="/admin/leagues", tags=["admin:leagues"])


def _to_admin_response(league: League, pot: LeaguePot | None, creator: User | None) -> AdminLeagueBase:
    return AdminLeagueBase.model_validate(league).model_copy(update={
        "prize_pool_cents": pot.pot_cents if pot else 0,
        "house_cents": pot.house_cents if pot else 0,
        "participant_count": len(league.members),
        "creator": AdminLeagueCreator.model_validate(creator) if creator else None,
    })


async def _one(db: AsyncSession, league: League) -> AdminLeagueBase:
    return _to_admin_response(league, await db.get(LeaguePot, league.id), await db.get(User, league.created_by_id))


@router.get("", response_model=list[AdminLeagueBase])
async def list_leagues(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin))
):
    leagues = (await db.execute(select(League).order_by(League.id.desc()).limit(limit).offset(offset))).scalars().all()
    ids = [l.id for l in leagues]
    pots = {p.league_id: p for p in (await db.execute(select(LeaguePot).where(LeaguePot.league_id.in_(ids)))).scalars().all()} if ids else {}
    creator_ids = {l.created_by_id for l in leagues}
    creators = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(creator_ids)))).scalars().all()} if creator_ids else {}
    return [_to_admin_response(l, pots.get(l.id), creators.get(l.created_by_id)) for l in leagues]

@router.post("", response_model=AdminLeagueBase)
async def create_league_admin(
    payload: AdminLeagueCreate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
):
    """Creates a league owned by the calling admin. The admin is not added as a
    member (and so pays no entry fee) - official leagues are run, not played, by staff."""
    try:
        calendar = await league_engine.Calendar.load(adapter)
    except Exception:
        calendar = league_engine.Calendar([])
    next_event = calendar.next_open_event() if calendar else None
    if next_event is None:
        raise HTTPException(503, "FPL's gameweek calendar is unavailable right now.")
    start_event = payload.start_event or next_event
    end_event = payload.end_event or calendar.last_event
    if start_event < next_event or not calendar.has(end_event) or end_event < start_event:
        raise HTTPException(400, f"Gameweeks must run from {next_event} or later, to a later gameweek in this season.")

    created_league = League(
        name=payload.name.strip(),
        code=new_invite_code(),
        created_by_id=admin.id,
        entry_fee_cents=payload.entry_fee_cents,
        prize_scheme=payload.prize_scheme,
        official=payload.official,
        status=LeagueStatus.open,
        start_event=start_event,
        end_event=end_event,
    )
    db.add(created_league)
    try:
        await db.flush()
        record_audit(db, actor_user_id=admin.id, action="league.create", target_type="league", target_id=created_league.id,
                     meta={"name": created_league.name, "entry_fee_cents": created_league.entry_fee_cents})
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "A league with that name already exists.")
    await db.refresh(created_league)
    return await _one(db, created_league)

@router.get("/{league_id}", response_model=AdminLeagueDetail)
async def get_league(
    league_id: int,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_role(Role.admin, Role.super_admin)),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
):
    league = await db.get(League, league_id)
    if not league: raise HTTPException(404, "League not found")
    base = await _one(db, league)
    return AdminLeagueDetail(**base.model_dump(), members=await build_leaderboard(db, adapter, league))

@router.patch("/{league_id}", response_model=AdminLeagueBase)
async def update_league(
    league_id: int, payload: AdminLeagueUpdate,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    league = await db.get(League, league_id, with_for_update=True, populate_existing=True)
    if not league: raise HTTPException(404, "League not found")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    # People joined (and paid) on the terms they were shown: once anyone is in,
    # or the league has left `open`, the fee and prize split are fixed.
    if {"entry_fee_cents", "prize_scheme"} & changes.keys():
        if league.status != LeagueStatus.open or league.members:
            raise HTTPException(400, "The entry fee and prize split can't change once a league has members or has started.")
    for k, v in changes.items():
        setattr(league, k, v.strip() if k == "name" else v)
    record_audit(db, actor_user_id=admin.id, action="league.update", target_type="league", target_id=league.id, meta=changes)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "A league with that name already exists.")
    await db.refresh(league)
    return await _one(db, league)

@router.post("/{league_id}/recalculate")
async def recalc(
    league_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
):
    """Re-score the league from FPL now, instead of waiting for the next scheduled run."""
    league = await db.get(League, league_id)
    if not league: raise HTTPException(404, "League not found")
    if league.settled_at is not None:
        raise HTTPException(400, "This league has been settled; its standings are final.")
    if league.start_event is None or league.end_event is None:
        raise HTTPException(400, "This league has no gameweeks set.")
    try:
        scored = await league_engine.sync_league_standings(db, adapter, league)
    except Exception:
        await db.rollback()
        raise HTTPException(503, "FPL service currently unavailable.")
    record_audit(db, actor_user_id=admin.id, action="league.recalculate", target_type="league", target_id=league.id)
    await db.commit()
    return {"ok": True, "members_scored": scored}

@router.post("/{league_id}/payouts", response_model=AdminPayoutResult)
async def trigger_payouts(
    league_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
):
    """Pay a completed league's pot to its winners. Who wins and how much is
    computed from the stored standings and the league's prize split - the
    caller chooses nothing."""
    try:
        payouts = await league_engine.payout_league(db, league_id)
    except PaymentError as exc:
        await db.rollback()
        raise HTTPException(400, str(exc))
    lines = [AdminPayoutLine.model_validate(p) for p in payouts]
    record_audit(db, actor_user_id=admin.id, action="league.payout", target_type="league", target_id=league_id,
                 meta={"payouts": [l.model_dump() for l in lines]})
    await db.commit()
    return AdminPayoutResult(amount_cents=sum(l.amount_cents for l in lines), payouts=lines)

@router.post("/{league_id}/close")
async def close_league(
    league_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(Role.admin, Role.super_admin)),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
):
    """End a league early. A league nobody has played in yet (still `open`) is
    cancelled and every entry fee refunded; a league in progress is completed on
    its standings as they are right now, ready for payout."""
    league = await db.get(League, league_id, with_for_update=True, populate_existing=True)
    if not league: raise HTTPException(404, "League not found")
    if league.status in (LeagueStatus.completed, LeagueStatus.cancelled):
        return {"ok": True, "status": league.status.value}
    if league.status == LeagueStatus.open:
        refunded = await league_engine.cancel_league(db, league.id)
        record_audit(db, actor_user_id=admin.id, action="league.cancel", target_type="league", target_id=league.id,
                     meta={"refunded_members": refunded})
        await db.commit()
        return {"ok": True, "status": LeagueStatus.cancelled.value}
    try:
        await league_engine.sync_league_standings(db, adapter, league)
    except Exception:
        await db.rollback()
        raise HTTPException(503, "Couldn't fetch final scores from FPL. Try again shortly.")
    league.status = LeagueStatus.completed
    record_audit(db, actor_user_id=admin.id, action="league.close", target_type="league", target_id=league.id)
    await db.commit()
    return {"ok": True, "status": LeagueStatus.completed.value}
