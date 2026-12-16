"""League lifecycle: locking at the deadline, scoring from FPL, and paying out.

Everything here is driven by FPL's public data:
  - bootstrap-static `events` say when each gameweek locks and when its points are final
  - /entry/{id}/history/ gives a manager's points per gameweek

`run_lifecycle` is called on a timer (see app/main.py) and on demand by admins.
"""
from __future__ import annotations
import logging
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.admin.enums import LeagueStatus
from app.db.admin.models import LeaguePayout
from app.db.leagues import crud as league_crud
from app.db.leagues.models import League, LeagueStanding, DEFAULT_PRIZE_SCHEME
from app.db.payments import crud as pay_crud
from app.db.payments.interfaces import PaymentError
from app.db.payments.models import Transaction, TxStatus, TxType
from app.services.fpl_adapter import FPLAdapter, FPLEntryNotFound

logger = logging.getLogger(__name__)

MIN_MEMBERS_TO_START = 2
_PRIZE_ORDER = ("first", "second", "third", "fourth", "fifth")


# ----------------------------------------------------------------------
# Gameweek calendar
# ----------------------------------------------------------------------
def _parse_deadline(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class Calendar:
    """The season's gameweeks, from FPL's bootstrap-static `events`."""

    def __init__(self, events: Iterable[dict]):
        self._events = {e["id"]: e for e in events if isinstance(e, dict) and "id" in e}

    @classmethod
    async def load(cls, adapter: FPLAdapter) -> "Calendar":
        data = await adapter.bootstrap_static()
        return cls(data.get("events") or [])

    def __bool__(self) -> bool:
        return bool(self._events)

    @property
    def last_event(self) -> int | None:
        return max(self._events) if self._events else None

    def has(self, event_id: int) -> bool:
        return event_id in self._events

    def deadline(self, event_id: int) -> datetime | None:
        event = self._events.get(event_id)
        if not event or not event.get("deadline_time"):
            return None
        return _parse_deadline(event["deadline_time"])

    def deadline_passed(self, event_id: int, now: datetime | None = None) -> bool:
        deadline = self.deadline(event_id)
        return deadline is not None and (now or datetime.now(timezone.utc)) >= deadline

    def is_final(self, event_id: int) -> bool:
        """A gameweek's points only stop changing once FPL has checked bonus points."""
        event = self._events.get(event_id) or {}
        return bool(event.get("finished")) and bool(event.get("data_checked"))

    def next_open_event(self, now: datetime | None = None) -> int | None:
        """The first gameweek whose deadline hasn't passed yet."""
        now = now or datetime.now(timezone.utc)
        for event_id in sorted(self._events):
            deadline = self.deadline(event_id)
            if deadline and deadline > now:
                return event_id
        return None

    def latest_started_event(self, now: datetime | None = None) -> int | None:
        started = [e for e in self._events if self.deadline_passed(e, now)]
        return max(started) if started else None


# ----------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------
def score_history(history: dict, start_event: int, end_event: int) -> tuple[int, int | None]:
    """Net points (after transfer hits) over start..end, and the last gameweek counted."""
    total, through = 0, None
    for gw in history.get("current") or []:
        event = gw.get("event")
        if event is None or not (start_event <= event <= end_event):
            continue
        total += int(gw.get("points") or 0) - int(gw.get("event_transfers_cost") or 0)
        through = event if through is None else max(through, event)
    return total, through


def assign_ranks(scores: dict[int, int]) -> dict[int, int]:
    """Competition ranking: equal points share a rank, the next rank skips (1, 1, 3)."""
    ranks: dict[int, int] = {}
    ordered = sorted(scores.items(), key=lambda kv: -kv[1])
    for position, (user_id, points) in enumerate(ordered, start=1):
        if position > 1 and points == ordered[position - 2][1]:
            ranks[user_id] = ranks[ordered[position - 2][0]]
        else:
            ranks[user_id] = position
    return ranks


async def sync_league_standings(db: AsyncSession, adapter: FPLAdapter, league: League) -> int:
    """Recompute every member's score from FPL. Does not commit. Returns members scored.

    Each member is scored with the FPL team they joined with (league_members),
    not whatever team their account links today. If FPL can't be reached for any
    member the whole sync is abandoned, so a leaderboard is never a mix of fresh
    and missing scores. A team FPL no longer has (404, e.g. deleted) scores 0, so
    one deleted team can't hold the league - and its pot - open forever."""
    if league.start_event is None or league.end_event is None:
        return 0
    teams = await league_crud.get_member_teams(db, league.id)
    scores: dict[int, int] = {}
    through: dict[int, int | None] = {}
    names: dict[int, tuple[str | None, str | None]] = {}
    for member in league.members:
        manager_id = teams.get(member.id)
        if manager_id is None:
            scores[member.id], through[member.id], names[member.id] = 0, None, (None, None)
            continue
        try:
            history = await adapter.get_entry_history(manager_id, use_cache=False)
        except FPLEntryNotFound:
            logger.warning("League %s: FPL team %s of user %s no longer exists; scoring 0", league.id, manager_id, member.id)
            scores[member.id], through[member.id], names[member.id] = 0, None, (None, None)
            continue
        scores[member.id], through[member.id] = score_history(history, league.start_event, league.end_event)
        try:
            entry = await adapter.get_entry(manager_id)
            manager = f"{entry.get('player_first_name', '')} {entry.get('player_last_name', '')}".strip() or None
            names[member.id] = (entry.get("name"), manager)
        except Exception:
            names[member.id] = (None, None)

    ranks = assign_ranks(scores)
    existing = {
        s.user_id: s
        for s in (await db.execute(select(LeagueStanding).where(LeagueStanding.league_id == league.id))).scalars().all()
    }
    for user_id, points in scores.items():
        row = existing.pop(user_id, None)
        if row is None:
            row = LeagueStanding(league_id=league.id, user_id=user_id)
            db.add(row)
        row.points = points
        row.rank = ranks[user_id]
        row.through_event = through[user_id]
        team_name, manager_name = names[user_id]
        row.team_name = team_name or row.team_name
        row.manager_name = manager_name or row.manager_name
    for stale in existing.values():
        await db.delete(stale)
    await db.flush()
    return len(scores)


# ----------------------------------------------------------------------
# Prize split
# ----------------------------------------------------------------------
def compute_payouts(standings: list[tuple[int, int]], prize_scheme: dict | None, pot_cents: int) -> dict[int, int]:
    """Split the pot by prize_scheme. `standings` is [(user_id, rank)].

    Members tied on a rank share the prizes for the places they jointly occupy
    (two tied for 1st split first + second). Prize places nobody fills, and any
    cents left over from rounding, go to the winner(s). The result always sums
    to pot_cents exactly.
    """
    if pot_cents <= 0 or not standings:
        return {}
    scheme = prize_scheme or DEFAULT_PRIZE_SCHEME
    percents = [int(scheme[k]) for k in _PRIZE_ORDER if k in scheme and int(scheme[k]) > 0]
    if not percents or sum(percents) != 100:
        percents = [100]

    ordered = sorted(standings, key=lambda s: (s[1], s[0]))
    payouts: dict[int, int] = {}
    position = 0
    while position < len(ordered) and position < len(percents):
        rank = ordered[position][1]
        tied = [uid for uid, r in ordered if r == rank]
        places = percents[position:position + len(tied)]
        share_cents = (pot_cents * sum(places)) // 100
        each = share_cents // len(tied)
        for uid in tied:
            payouts[uid] = payouts.get(uid, 0) + each
        position += len(tied)

    leftover = pot_cents - sum(payouts.values())
    if leftover:
        top_rank = ordered[0][1]
        winners = [uid for uid, r in ordered if r == top_rank]
        each, remainder = divmod(leftover, len(winners))
        for i, uid in enumerate(winners):
            payouts[uid] = payouts.get(uid, 0) + each + (remainder if i == 0 else 0)
    return {uid: cents for uid, cents in payouts.items() if cents > 0}


async def payout_league(db: AsyncSession, league_id: int) -> list[LeaguePayout]:
    """Pay a completed league's pot to its winners, from the stored standings.
    Does not commit. A league can only ever be settled once."""
    league = await db.get(League, league_id, with_for_update=True, populate_existing=True)
    if not league:
        raise PaymentError("League not found")
    if league.status != LeagueStatus.completed:
        raise PaymentError("Only a completed league can be paid out.")
    if league.settled_at is not None:
        raise PaymentError("This league has already been paid out.")

    pot = await pay_crud.get_league_pot_for_update(db, league.id)
    member_ids = {m.id for m in league.members}
    rows = (await db.execute(select(LeagueStanding).where(LeagueStanding.league_id == league.id))).scalars().all()
    standings = [(s.user_id, s.rank) for s in rows if s.user_id in member_ids]
    if pot.pot_cents > 0 and not standings:
        raise PaymentError("This league has no standings yet. Recalculate them first.")

    now = datetime.now(timezone.utc)
    results: list[LeaguePayout] = []
    for user_id, cents in compute_payouts(standings, league.prize_scheme, pot.pot_cents).items():
        await pay_crud.adjust_wallet_balance(db, user_id, cents)
        await pay_crud.create_tx(
            db, user_id=user_id, league_id=league.id, type=TxType.PAYOUT, provider=None,
            amount_cents=cents, currency="KES", status=TxStatus.SUCCEEDED,
        )
        record = LeaguePayout(league_id=league.id, winner_user_id=user_id, amount_cents=cents, executed_at=now)
        db.add(record)
        results.append(record)
    pot.pot_cents = 0
    league.settled_at = now
    await db.flush()
    return results


async def cancel_league(db: AsyncSession, league_id: int) -> int:
    """Cancel a league that never started and give every entry fee back in full
    (including the house's share). Does not commit. Returns members refunded."""
    league = await db.get(League, league_id, with_for_update=True, populate_existing=True)
    if not league or league.status != LeagueStatus.open or league.settled_at is not None:
        return 0
    pot = await pay_crud.get_league_pot_for_update(db, league.id)
    paid = (await db.execute(
        select(Transaction).where(
            Transaction.league_id == league.id,
            Transaction.type == TxType.LEAGUE_CONTRIBUTION,
            Transaction.status == TxStatus.SUCCEEDED,
        )
    )).scalars().all()
    for tx in paid:
        await pay_crud.adjust_wallet_balance(db, tx.user_id, tx.amount_cents)
        await pay_crud.create_tx(
            db, user_id=tx.user_id, league_id=league.id, type=TxType.ADJUSTMENT, provider=None,
            amount_cents=tx.amount_cents, currency="KES", status=TxStatus.SUCCEEDED,
            error="Entry fee refunded - league cancelled",
        )
    pot.pot_cents = 0
    pot.house_cents = 0
    league.status = LeagueStatus.cancelled
    league.settled_at = datetime.now(timezone.utc)
    await db.flush()
    return len(paid)


# ----------------------------------------------------------------------
# The periodic job
# ----------------------------------------------------------------------
async def run_lifecycle(db: AsyncSession, adapter: FPLAdapter) -> dict[str, int]:
    """Advance every league one step. Each league commits on its own, so one
    league failing (FPL hiccup, bad data) never blocks the rest."""
    calendar = await Calendar.load(adapter)
    summary = {"started": 0, "cancelled": 0, "synced": 0, "completed": 0, "errors": 0}
    if not calendar:
        return summary

    league_ids = (await db.execute(
        select(League.id).where(League.status.in_([LeagueStatus.open, LeagueStatus.ongoing]))
    )).scalars().all()

    for league_id in league_ids:
        try:
            league = await db.get(League, league_id, populate_existing=True)
            if league is None or league.start_event is None or league.end_event is None:
                continue

            if league.status == LeagueStatus.open:
                if not calendar.deadline_passed(league.start_event):
                    continue
                if len(league.members) < MIN_MEMBERS_TO_START:
                    await cancel_league(db, league.id)
                    await db.commit()
                    summary["cancelled"] += 1
                    continue
                league.status = LeagueStatus.ongoing
                summary["started"] += 1

            if league.status == LeagueStatus.ongoing:
                await sync_league_standings(db, adapter, league)
                summary["synced"] += 1
                if calendar.is_final(league.end_event):
                    league.status = LeagueStatus.completed
                    summary["completed"] += 1
            await db.commit()
        except Exception:
            await db.rollback()
            summary["errors"] += 1
            logger.exception("League %s could not be advanced", league_id)
    return summary
