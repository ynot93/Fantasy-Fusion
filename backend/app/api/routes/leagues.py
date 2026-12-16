from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
from app.db.leagues import schemas, crud, models
from app.db.admin.enums import LeagueStatus
from app.api.deps import get_db, get_current_user
from app.api.deps_fpl import get_fpl_adapter
from app.api.routes.payments import get_payments_service
from app.db.payments.interfaces import PaymentError
from app.db.payments.service import PaymentsService
from app.services.fpl_adapter import FPLAdapter
from app.services.league_engine import Calendar

router = APIRouter()


def _require_fpl_for_league(user, entry_fee_cents: int) -> None:
    """Every league member needs a linked FPL team (it's what the leaderboard
    scores); leagues with an entry fee also need that team's ownership verified."""
    if user.fpl_manager_id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Link your FPL team first.")
    if entry_fee_cents > 0 and not user.fpl_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verify your FPL team before joining a league with an entry fee.",
        )


def _is_member(league, user_id: int) -> bool:
    return any(m.id == user_id for m in league.members)


def _to_response(league, prize_pool_cents: int, viewer_id: int, *, with_members: bool = False) -> schemas.LeagueResponse:
    """Shape a league for one viewer. A private league's invite code is only
    shown to its members; the member list is only sent on the detail view."""
    is_member = _is_member(league, viewer_id)
    return schemas.LeagueResponse(
        id=league.id,
        name=league.name,
        code=league.code if (is_member or not league.is_private) else None,
        created_by_id=league.created_by_id,
        status=league.status.value,
        is_private=league.is_private,
        max_members=league.max_members,
        entry_fee_cents=league.entry_fee_cents,
        prize_pool_cents=prize_pool_cents,
        prize_scheme=league.prize_scheme or {},
        start_event=league.start_event,
        end_event=league.end_event,
        member_count=len(league.members),
        is_member=is_member,
        members=[schemas.LeagueMemberResponse.model_validate(m) for m in league.members] if with_members else [],
    )


async def _enrich_members(adapter: FPLAdapter, members: List[schemas.LeagueMemberResponse]) -> List[schemas.LeagueMemberResponse]:
    """Fill in name/team_name/points from each member's public FPL entry.
    get_entry() is cached ~1hr per manager by the adapter, so this stays cheap
    across repeated leaderboard views. Any member whose FPL lookup fails keeps
    the (null) defaults rather than failing the whole league fetch.
    """
    enriched = []
    for m in members:
        if m.fpl_manager_id is None:
            enriched.append(m)
            continue
        try:
            entry = await adapter.get_entry(m.fpl_manager_id)
            name = f"{entry.get('player_first_name', '')} {entry.get('player_last_name', '')}".strip() or None
            enriched.append(m.model_copy(update={
                "name": name,
                "team_name": entry.get("name"),
                "points": entry.get("summary_event_points"),
            }))
        except Exception:
            enriched.append(m)
    return enriched


async def build_leaderboard(db: AsyncSession, adapter: FPLAdapter, league) -> List[schemas.LeagueMemberResponse]:
    """The league's members with their scores. Once a league has started this
    is the stored standings (league score + rank); before that there is nothing
    to rank, so it shows each member's live FPL gameweek points instead."""
    members = [schemas.LeagueMemberResponse.model_validate(m) for m in league.members]
    standings = {s.user_id: s for s in await crud.get_standings(db, league.id)}
    if not standings:
        return await _enrich_members(adapter, members)
    board = []
    for m in members:
        s = standings.get(m.id)
        board.append(m.model_copy(update={
            "name": s.manager_name if s else None,
            "team_name": s.team_name if s else None,
            "points": s.points if s else 0,
            "rank": s.rank if s else None,
        }))
    board.sort(key=lambda m: (m.rank is None, m.rank or 0, m.id))
    return board


async def _load_calendar(adapter: FPLAdapter) -> Calendar:
    try:
        calendar = await Calendar.load(adapter)
    except Exception:
        calendar = Calendar([])
    if not calendar:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="FPL service currently unavailable.")
    return calendar


@router.get("/", response_model=List[schemas.LeagueResponse])
async def list_leagues(
    is_private: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Public leagues, plus the private leagues the caller belongs to."""
    leagues = await crud.list_visible_leagues(db, current_user.id, is_private=is_private, limit=limit, offset=offset)
    pools = await crud.get_prize_pools_cents(db, [l.id for l in leagues])
    return [_to_response(l, pools.get(l.id, 0), current_user.id) for l in leagues]


@router.post("/", response_model=schemas.LeagueResponse, status_code=status.HTTP_201_CREATED)
async def create_league(
    league_in: schemas.LeagueCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
    svc: PaymentsService = Depends(get_payments_service),
):
    """Creates a league and adds the creator as its first member - which means
    the creator pays the entry fee too, in the same transaction."""
    _require_fpl_for_league(current_user, league_in.entry_fee_cents)

    calendar = await _load_calendar(adapter)
    next_event = calendar.next_open_event()
    if next_event is None:
        raise HTTPException(status_code=400, detail="The season has no gameweeks left to play.")
    start_event = league_in.start_event or next_event
    end_event = league_in.end_event or calendar.last_event
    if start_event < next_event:
        raise HTTPException(status_code=400, detail=f"Gameweek {start_event} has already locked. The earliest start is gameweek {next_event}.")
    if not calendar.has(end_event) or end_event < start_event:
        raise HTTPException(status_code=400, detail="The last gameweek must be on or after the first, and within this season.")

    league = models.League(
        name=league_in.name.strip(),
        code=crud.new_invite_code(),
        created_by_id=current_user.id,
        is_private=league_in.is_private,
        max_members=league_in.max_members,
        entry_fee_cents=league_in.entry_fee_cents,
        start_event=start_event,
        end_event=end_event,
    )
    league.members.append(current_user)
    db.add(league)
    try:
        await db.flush()
        await crud.record_member_team(db, league.id, current_user.id, current_user.fpl_manager_id)
        await svc.charge_entry_fee(db, user_id=current_user.id, league_id=league.id, amount_cents=league.entry_fee_cents)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A league with that name already exists.")
    except PaymentError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    await db.refresh(league)
    prize_pool_cents = await crud.get_prize_pool_cents(db, league.id)
    return _to_response(league, prize_pool_cents, current_user.id, with_members=True)


@router.get("/mine", response_model=List[schemas.LeagueResponse])
async def list_my_leagues(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    leagues = await crud.list_my_leagues(db, current_user.id)
    pools = await crud.get_prize_pools_cents(db, [l.id for l in leagues])
    return [_to_response(l, pools.get(l.id, 0), current_user.id, with_members=True) for l in leagues]


@router.post("/join", response_model=schemas.LeagueResponse)
async def join_league(
    league_in: schemas.LeagueJoin,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
    svc: PaymentsService = Depends(get_payments_service),
):
    """Joins by invite code. For a league with an entry fee, the fee is taken
    from the wallet and the membership added in one transaction."""
    league = await crud.get_league_by_code(db, league_in.code.strip(), for_update=True)
    if not league:
        raise HTTPException(status_code=404, detail="League not found")

    if not _is_member(league, current_user.id):
        _require_fpl_for_league(current_user, league.entry_fee_cents)
        if league.status != LeagueStatus.open:
            raise HTTPException(status_code=400, detail="This league is no longer accepting members.")
        if league.start_event is not None:
            calendar = await _load_calendar(adapter)
            if calendar.deadline_passed(league.start_event):
                raise HTTPException(status_code=400, detail="This league has already started.")
        if league.max_members is not None and len(league.members) >= league.max_members:
            raise HTTPException(status_code=400, detail="League is full")
        league.members.append(current_user)
        try:
            await db.flush()
            await crud.record_member_team(db, league.id, current_user.id, current_user.fpl_manager_id)
            await svc.charge_entry_fee(db, user_id=current_user.id, league_id=league.id, amount_cents=league.entry_fee_cents)
            await db.commit()
        except PaymentError as exc:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        await db.refresh(league)

    prize_pool_cents = await crud.get_prize_pool_cents(db, league.id)
    return _to_response(league, prize_pool_cents, current_user.id, with_members=True)


@router.get("/{league_id}", response_model=schemas.LeagueResponse)
async def get_league(
    league_id: int,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
    adapter: FPLAdapter = Depends(get_fpl_adapter),
):
    league = await crud.get_league(db, league_id)
    # A private league doesn't exist as far as non-members are concerned
    if not league or (league.is_private and not _is_member(league, current_user.id)):
        raise HTTPException(status_code=404, detail="League not found")
    prize_pool_cents = await crud.get_prize_pool_cents(db, league.id)
    response = _to_response(league, prize_pool_cents, current_user.id)
    response.members = await build_leaderboard(db, adapter, league)
    return response
