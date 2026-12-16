import secrets
from sqlalchemy import or_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.db.leagues import models
from app.db.payments.models import LeaguePot


def new_invite_code() -> str:
    return secrets.token_hex(4)  # 8-char hex code


async def record_member_team(db: AsyncSession, league_id: int, user_id: int, fpl_manager_id: int | None) -> None:
    """Pin the FPL team a member is scored with. Call after the membership row is flushed."""
    await db.execute(
        update(models.league_members)
        .where(models.league_members.c.league_id == league_id, models.league_members.c.user_id == user_id)
        .values(fpl_manager_id=fpl_manager_id)
    )


async def get_member_teams(db: AsyncSession, league_id: int) -> dict[int, int | None]:
    """user_id -> the FPL team that member joined the league with."""
    rows = await db.execute(
        select(models.league_members.c.user_id, models.league_members.c.fpl_manager_id)
        .where(models.league_members.c.league_id == league_id)
    )
    return {user_id: manager_id for user_id, manager_id in rows.all()}


async def get_league_by_code(db: AsyncSession, code: str, *, for_update: bool = False):
    q = select(models.League).where(models.League.code == code)
    if for_update:
        # Serialises concurrent joins so max_members can't be overshot
        q = q.with_for_update()
    result = await db.execute(q.execution_options(populate_existing=True))
    return result.scalars().first()

async def get_league(db: AsyncSession, league_id: int, *, for_update: bool = False):
    if for_update:
        return await db.get(models.League, league_id, with_for_update=True, populate_existing=True)
    return await db.get(models.League, league_id)

async def list_visible_leagues(db: AsyncSession, user_id: int, *, is_private: bool | None = None, limit: int = 50, offset: int = 0):
    """Public leagues, plus private ones this user belongs to."""
    member_of = select(models.league_members.c.league_id).where(models.league_members.c.user_id == user_id)
    query = select(models.League).where(
        or_(models.League.is_private.is_(False), models.League.id.in_(member_of))
    )
    if is_private is not None:
        query = query.where(models.League.is_private == is_private)
    query = query.order_by(models.League.id.desc()).limit(limit).offset(offset)
    result = await db.execute(query)
    return result.scalars().all()

async def list_my_leagues(db: AsyncSession, user_id: int):
    query = (
        select(models.League)
        .join(models.league_members, models.league_members.c.league_id == models.League.id)
        .where(models.league_members.c.user_id == user_id)
        .order_by(models.League.id.desc())
    )
    result = await db.execute(query)
    return result.scalars().all()

async def get_prize_pool_cents(db: AsyncSession, league_id: int) -> int:
    pot = await db.get(LeaguePot, league_id)
    return pot.pot_cents if pot else 0

async def get_prize_pools_cents(db: AsyncSession, league_ids: list[int]) -> dict[int, int]:
    if not league_ids:
        return {}
    result = await db.execute(select(LeaguePot).where(LeaguePot.league_id.in_(league_ids)))
    return {pot.league_id: pot.pot_cents for pot in result.scalars().all()}

async def get_standings(db: AsyncSession, league_id: int) -> list[models.LeagueStanding]:
    result = await db.execute(
        select(models.LeagueStanding)
        .where(models.LeagueStanding.league_id == league_id)
        .order_by(models.LeagueStanding.rank, models.LeagueStanding.user_id)
    )
    return result.scalars().all()
