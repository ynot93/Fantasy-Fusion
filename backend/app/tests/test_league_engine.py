"""Entry fees, the gameweek lifecycle, standings and prize payouts."""
import pytest
from sqlalchemy import select

from app.db.admin.models import LeaguePayout
from app.db.leagues.models import League, LeagueStanding
from app.db.payments.models import LeaguePot
from app.services import league_engine
from app.services.fpl_adapter import FPLEntryNotFound
from app.services.league_engine import compute_payouts, assign_ranks, score_history
from app.tests.conftest import make_events

SCHEME = {"first": 60, "second": 30, "third": 10}


# ---------------------------------------------------------------- pure functions
def test_score_history_counts_only_the_leagues_gameweeks_net_of_hits():
    history = {"current": [
        {"event": 1, "points": 50, "event_transfers_cost": 0},
        {"event": 2, "points": 60, "event_transfers_cost": 4},
        {"event": 3, "points": 70, "event_transfers_cost": 8},
        {"event": 4, "points": 99, "event_transfers_cost": 0},
    ]}
    assert score_history(history, 2, 3) == (118, 3)
    assert score_history({"current": []}, 2, 3) == (0, None)


def test_ranks_share_on_ties_and_skip_after():
    assert assign_ranks({1: 90, 2: 90, 3: 70, 4: 10}) == {1: 1, 2: 1, 3: 3, 4: 4}


@pytest.mark.parametrize("standings,pot,expected", [
    ([(1, 1), (2, 2), (3, 3), (4, 4)], 10000, {1: 6000, 2: 3000, 3: 1000}),
    # two tied for first split first + second
    ([(1, 1), (2, 1), (3, 3)], 10000, {1: 4500, 2: 4500, 3: 1000}),
    # only two members: the unfilled third prize goes to the winner
    ([(1, 1), (2, 2)], 10000, {1: 7000, 2: 3000}),
    ([(1, 1)], 10000, {1: 10000}),
    # everyone tied
    ([(1, 1), (2, 1), (3, 1), (4, 1)], 10000, {1: 2500, 2: 2500, 3: 2500, 4: 2500}),
    # awkward cents: nothing is lost to rounding
    ([(1, 1), (2, 1), (3, 1)], 10001, {1: 3335, 2: 3333, 3: 3333}),
    ([], 10000, {}),
    ([(1, 1)], 0, {}),
])
def test_compute_payouts(standings, pot, expected):
    result = compute_payouts(standings, SCHEME, pot)
    assert result == expected
    if standings and pot:
        assert sum(result.values()) == pot


def test_compute_payouts_always_sums_to_the_pot():
    for pot in (1, 7, 999, 12345, 1_000_003):
        for n in range(1, 7):
            for tie_at in range(1, n + 1):
                standings = [(i, min(i, tie_at)) for i in range(1, n + 1)]
                assert sum(compute_payouts(standings, SCHEME, pot).values()) == pot


# ---------------------------------------------------------------- entry fees
async def _balance(client, headers) -> int:
    return (await client.get("/payments/wallet", headers=headers)).json()["balance_cents"]


@pytest.mark.asyncio
async def test_joining_a_paid_league_charges_the_fee_into_the_pot(client, auth_headers, make_user, fund, db_session):
    creator = (await client.get("/auth/me", headers=auth_headers)).json()
    await fund(creator["id"], 50000)
    created = await client.post("/leagues/", json={"name": "Paid", "entry_fee_cents": 20000}, headers=auth_headers)
    assert created.status_code == 201, created.text
    league = created.json()
    assert await _balance(client, auth_headers) == 30000  # the creator paid too
    assert league["prize_pool_cents"] == 18000  # 10% to the house

    joiner = await make_user()
    broke = await client.post("/leagues/join", json={"code": league["code"]}, headers=joiner["headers"])
    assert broke.status_code == 400
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["member_count"] == 1  # not a member without paying

    await fund(joiner["id"], 20000)
    joined = await client.post("/leagues/join", json={"code": league["code"]}, headers=joiner["headers"])
    assert joined.status_code == 200, joined.text
    assert await _balance(client, joiner["headers"]) == 0
    assert joined.json()["prize_pool_cents"] == 36000

    # joining again is a no-op, not a second charge
    await fund(joiner["id"], 20000)
    await client.post("/leagues/join", json={"code": league["code"]}, headers=joiner["headers"])
    assert await _balance(client, joiner["headers"]) == 20000

    pot = await db_session.get(LeaguePot, league["id"], populate_existing=True)
    assert (pot.pot_cents, pot.house_cents) == (36000, 4000)


@pytest.mark.asyncio
async def test_cannot_create_paid_league_without_funds(client, auth_headers, db_session):
    r = await client.post("/leagues/", json={"name": "Paid", "entry_fee_cents": 20000}, headers=auth_headers)
    assert r.status_code == 400
    assert (await db_session.execute(select(League))).scalars().all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    {"name": "x"}, {"name": "Neg", "entry_fee_cents": -5}, {"name": "Tiny", "max_members": 1},
])
async def test_league_create_validation(client, auth_headers, payload):
    assert (await client.post("/leagues/", json=payload, headers=auth_headers)).status_code == 422


@pytest.mark.asyncio
async def test_full_league_rejects_new_members(client, auth_headers, make_user):
    league = (await client.post("/leagues/", json={"name": "Duo", "max_members": 2}, headers=auth_headers)).json()
    a, b = await make_user(), await make_user()
    assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=a["headers"])).status_code == 200
    assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=b["headers"])).status_code == 400


@pytest.mark.asyncio
async def test_cannot_join_after_the_first_deadline(client, auth_headers, make_user, mock_fpl_adapter):
    league = (await client.post("/leagues/", json={"name": "Locked"}, headers=auth_headers)).json()
    assert league["start_event"] == 1
    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=1)}
    late = await make_user()
    r = await client.post("/leagues/join", json={"code": league["code"]}, headers=late["headers"])
    assert r.status_code == 400

    # and a league can't be created to start in a gameweek that has already locked
    r = await client.post("/leagues/", json={"name": "Backdated", "start_event": 1}, headers=auth_headers)
    assert r.status_code == 400


# ---------------------------------------------------------------- full lifecycle
def _history(points_by_event: dict[int, int]) -> dict:
    return {"current": [{"event": e, "points": p, "event_transfers_cost": 0} for e, p in points_by_event.items()]}


@pytest.mark.asyncio
async def test_league_runs_from_join_to_split_payout(client, auth_headers, admin_headers, make_user, fund, db_session, mock_fpl_adapter):
    creator = (await client.get("/auth/me", headers=auth_headers)).json()
    second, third = await make_user(), await make_user()
    for uid in (creator["id"], second["id"], third["id"]):
        await fund(uid, 10000)

    league = (await client.post(
        "/leagues/", json={"name": "Two Weeks", "entry_fee_cents": 10000, "start_event": 1, "end_event": 2}, headers=auth_headers,
    )).json()
    for u in (second, third):
        assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=u["headers"])).status_code == 200

    # FPL manager ids: creator 900002, then make_user's 800001 and 800002
    scores = {900002: {1: 40, 2: 50}, 800001: {1: 70, 2: 60}, 800002: {1: 30, 2: 20}}

    async def history(manager_id, **_):
        return _history(scores[manager_id])
    mock_fpl_adapter.get_entry_history.side_effect = history

    # Before the deadline: nothing happens
    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert summary["started"] == 0
    # No payout while it is still open
    assert (await client.post(f"/admin/leagues/{league['id']}/payouts", headers=admin_headers)).status_code == 400

    # Gameweek 1 locks: league starts and is scored
    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=1)}
    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert (summary["started"], summary["completed"]) == (1, 0)
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["status"] == "ongoing"

    # Gameweek 2 is final: league completes with final standings
    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=2, final_through=2)}
    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert summary["completed"] == 1
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["status"] == "completed"
    assert [(m["id"], m["points"], m["rank"]) for m in detail["members"]] == [
        (second["id"], 130, 1), (creator["id"], 90, 2), (third["id"], 50, 3),
    ]

    # Payout: 30,000 in, 10% house, 27,000 pot split 60/30/10
    assert (await client.post(f"/admin/leagues/{league['id']}/payouts", headers=auth_headers)).status_code == 403
    paid = await client.post(f"/admin/leagues/{league['id']}/payouts", headers=admin_headers)
    assert paid.status_code == 200, paid.text
    assert paid.json()["amount_cents"] == 27000
    assert await _balance(client, second["headers"]) == 16200
    assert await _balance(client, auth_headers) == 8100
    assert await _balance(client, third["headers"]) == 2700

    # A league pays out once
    again = await client.post(f"/admin/leagues/{league['id']}/payouts", headers=admin_headers)
    assert again.status_code == 400
    assert await _balance(client, second["headers"]) == 16200
    pot = await db_session.get(LeaguePot, league["id"], populate_existing=True)
    assert (pot.pot_cents, pot.house_cents) == (0, 3000)
    assert len((await db_session.execute(select(LeaguePayout))).scalars().all()) == 3


@pytest.mark.asyncio
async def test_league_with_one_member_is_cancelled_and_refunded_in_full(client, auth_headers, fund, db_session, mock_fpl_adapter):
    creator = (await client.get("/auth/me", headers=auth_headers)).json()
    await fund(creator["id"], 10000)
    league = (await client.post("/leagues/", json={"name": "Lonely", "entry_fee_cents": 10000}, headers=auth_headers)).json()
    assert await _balance(client, auth_headers) == 0

    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=1)}
    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert summary["cancelled"] == 1
    assert await _balance(client, auth_headers) == 10000  # house share included
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert (detail["status"], detail["prize_pool_cents"]) == ("cancelled", 0)

    # running again must not refund twice
    await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert await _balance(client, auth_headers) == 10000


@pytest.mark.asyncio
async def test_fpl_failure_leaves_standings_untouched(client, auth_headers, make_user, db_session, mock_fpl_adapter):
    league = (await client.post("/leagues/", json={"name": "Flaky", "end_event": 2}, headers=auth_headers)).json()
    other = await make_user()
    await client.post("/leagues/join", json={"code": league["code"]}, headers=other["headers"])
    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=1)}
    mock_fpl_adapter.get_entry_history.side_effect = RuntimeError("FPL down")

    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert summary["errors"] == 1
    assert (await db_session.execute(select(LeagueStanding))).scalars().all() == []
    # the league did not start half-way either; next run retries cleanly
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["status"] == "open"


@pytest.mark.asyncio
async def test_relinking_another_team_mid_league_does_not_change_whose_points_count(
    client, auth_headers, make_user, db_session, mock_fpl_adapter,
):
    """Manager IDs are public: re-linking a top manager's team just before the
    end must not win the league with their points."""
    league = (await client.post("/leagues/", json={"name": "Pinned", "start_event": 1, "end_event": 2}, headers=auth_headers)).json()
    other = await make_user()  # manager 800001
    assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=other["headers"])).status_code == 200

    scores = {900002: {1: 10, 2: 10}, 800001: {1: 50, 2: 50}, 777777: {1: 100, 2: 100}}

    async def history(manager_id, **_):
        return _history(scores[manager_id])
    mock_fpl_adapter.get_entry_history.side_effect = history

    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=1)}
    await league_engine.run_lifecycle(db_session, mock_fpl_adapter)

    # Creator swaps to someone else's high-scoring team mid-league
    relink = await client.post("/fpl/link", json={"team": "777777"}, headers=auth_headers)
    assert relink.status_code == 200, relink.text

    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=2, final_through=2)}
    await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["status"] == "completed"
    rows = {m["id"]: (m["points"], m["rank"]) for m in detail["members"]}
    creator_id = (await client.get("/auth/me", headers=auth_headers)).json()["id"]
    assert rows == {other["id"]: (100, 1), creator_id: (20, 2)}
    assert 777777 not in [c.args[0] for c in mock_fpl_adapter.get_entry_history.call_args_list]


@pytest.mark.asyncio
async def test_deleted_fpl_team_scores_zero_and_the_league_still_completes(
    client, auth_headers, make_user, db_session, mock_fpl_adapter,
):
    league = (await client.post("/leagues/", json={"name": "Deleted", "start_event": 1, "end_event": 2}, headers=auth_headers)).json()
    other = await make_user()  # manager 800001, deleted on FPL
    assert (await client.post("/leagues/join", json={"code": league["code"]}, headers=other["headers"])).status_code == 200

    async def history(manager_id, **_):
        if manager_id == 800001:
            raise FPLEntryNotFound(f"/entry/{manager_id}/history/")
        return _history({1: 30, 2: 40})
    mock_fpl_adapter.get_entry_history.side_effect = history

    mock_fpl_adapter.bootstrap_static.return_value = {"events": make_events(locked_through=2, final_through=2)}
    summary = await league_engine.run_lifecycle(db_session, mock_fpl_adapter)
    assert summary["errors"] == 0
    assert summary["completed"] == 1
    detail = (await client.get(f"/leagues/{league['id']}", headers=auth_headers)).json()
    assert detail["status"] == "completed"
    deleted_row = next(m for m in detail["members"] if m["id"] == other["id"])
    assert (deleted_row["points"], deleted_row["rank"]) == (0, 2)


@pytest.mark.asyncio
async def test_admin_cannot_change_fee_once_members_have_joined(client, auth_headers, admin_headers, create_league):
    r = await client.patch(f"/admin/leagues/{create_league['id']}", json={"entry_fee_cents": 99900}, headers=admin_headers)
    assert r.status_code == 400
    r = await client.patch(f"/admin/leagues/{create_league['id']}", json={"prize_scheme": {"first": 50, "second": 20}}, headers=admin_headers)
    assert r.status_code == 422  # doesn't add up to 100
