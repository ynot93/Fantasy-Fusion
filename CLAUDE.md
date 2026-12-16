# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

Fantasy Fusion is a Premier League fantasy football app where users form or join leagues, pay an entry fee into a prize pool, and win cash based on real Fantasy Premier League (FPL) points.

- `backend/` — FastAPI + SQLAlchemy (async) API: auth, leagues, wallets/payments (M-Pesa), FPL data, league scoring, admin.
- `frontend/` — React 19 + Vite SPA. Every page goes through `frontend/services/fantasyApi.ts`, and every method there calls the real API. **There is no mock data; do not add any.** If a page needs data the backend doesn't serve, add the endpoint.

`README.md` is the reference for endpoints, setup and how money and leagues work. `ROADMAP.md` lists what is left before launch. This file is about how to change the code safely.

## Commands

### Backend (`backend/`)

```bash
pip install -r requirements-dev.txt     # runtime + tests + ruff
uvicorn app.main:app --reload           # http://127.0.0.1:8000
pytest                                  # all tests (SQLite, fake M-Pesa, mocked FPL)
pytest app/tests/test_payments.py       # one file
ruff check app                          # lint (correctness rules only)
alembic revision --autogenerate -m "message"
alembic upgrade head && alembic check   # check must report no changes
```

`app/core/config.py` (`Settings`) needs a `backend/.env` to boot outside tests; `backend/.env.example` documents every field. Ask the user before assuming any value beyond what's in their `.env`.

Row-locking tests need a real Postgres and are skipped otherwise:
`TEST_POSTGRES_URL=postgresql+asyncpg://… pytest app/tests/test_postgres_concurrency.py` (the database must be disposable and already migrated). **Run these whenever you touch `db/payments/` or anything that locks rows** — SQLite silently ignores `FOR UPDATE`, so the main suite cannot catch a locking bug.

### Frontend (`frontend/`)

```bash
npm install
npm run dev            # Vite dev server on port 3000
npx tsc --noEmit       # type-check — the only automated frontend check
npm run build
```

`frontend/.env.local` must set `VITE_API_BASE_URL`. Tailwind is compiled at build time (`tailwind.config.js`); brand colours live there. The page must load **no third-party scripts, styles or images** — tokens are in `localStorage`, so any injected script is an account takeover. CI fails the build if `index.html` references an external script.

Routing is **hash-based** (`HashRouter`). Links emailed to users are built by `routes/auth.py::_frontend_link` as `FRONTEND_URL/l/<route>#token=…`: a real path so the mobile apps can claim it (app links match on path, never on the hash), with the token in the fragment so it never reaches a web server's logs. `frontend/index.tsx` rewrites such a URL to the hash route `/#/<route>?token=…` before the router starts. Always use `_frontend_link`; never put a token in a query string on a real path.

## Rules that must not be broken

These exist because each was a real vulnerability or bug in this codebase. Tests cover all of them; if a change makes one of those tests inconvenient, the change is wrong.

1. **Nothing in `db/payments/crud.py` commits.** `adjust_wallet_balance` and friends change rows inside the caller's transaction. The caller (`PaymentsService`, `league_engine`, a route) commits once, after the balance change *and* its `Transaction` row are both written. Never issue raw `BEGIN`/`COMMIT`.
2. **Every wallet or pot change goes through `adjust_wallet_balance` / `get_league_pot_for_update`** (row-locked), and is paired with a `Transaction` row in the same commit.
3. **State transitions on a transaction are guarded by its status under a row lock.** A deposit is credited only from `PENDING`; a withdrawal refunded only from `PENDING`/`AWAITING_APPROVAL`. This is what makes callbacks safe to receive any number of times. Load with `get_tx_by_provider_ref(..., for_update=True)` / `get_tx_for_update`.
4. **M-Pesa callbacks are never trusted on their own.** `routes/mpesa.py::verify_mpesa_caller` checks the URL secret; a success report is then confirmed with Daraja (`PaymentsService.confirm_deposit`) before any credit. Don't add a callback route that skips either.
5. **Never return `provider_ref` to a user** — it is what a callback is matched on.
6. **Withdrawals go to `user.phone_number` only.** Never accept a destination from the request.
7. **Users never choose who gets paid.** League payouts are computed in `league_engine.payout_league` from stored standings. There is deliberately no endpoint taking a `winner_user_id`.
8. **Debit before calling the provider, and commit the debit first** (see `PaymentsService.withdraw`). A crash may strand a held withdrawal; it must never be able to pay one twice.
9. **Every admin mutation calls `db/admin/audit.py::record_audit`** before its commit.
10. **Never return another user's email.** League members are serialised with `LeagueMemberResponse`, which has no email field — don't make it inherit from `UserResponse`.
11. **After `await db.rollback()`, don't touch ORM objects loaded earlier** (including the `current_user`/`admin` from a dependency): rollback expires them and attribute access raises `MissingGreenlet` in async. Either raise immediately or read what you need first.
12. **Token types are not interchangeable.** `deps.load_user_from_token` checks `type` and `ver`; reset and email-verification tokens are signed with *derived* keys (`security._reset_signing_key`, `_verify_signing_key`), never `JWT_SECRET_KEY` itself. Bump `user.token_version` whenever existing sessions should die.
13. **Score a league from the team each member joined with** (`league_members.fpl_manager_id`, set by `crud.record_member_team` on create/join), never from `users.fpl_manager_id`. Manager IDs are public, so scoring the current link lets anyone re-link a top manager's team mid-league and take the pot.
14. **Do not reintroduce Stripe, Pesapal, card payments, multi-currency, or "log in with FPL"** unless the user asks. FPL has no server-usable login and its terms forbid sharing account access; the backend only ever uses FPL's public endpoints.

## Backend architecture

`app/main.py` assembles the app: the lifespan hook creates the `aiohttp` session + `FPLAdapter` singleton (`app/api/deps_fpl.py`) and starts the scheduler; middleware adds security headers, an optional Host allow-list and CORS; `/docs` is off in production.

**Domain modules** under `app/db/<domain>/` follow a `models.py` / `schemas.py` / `crud.py` split:
- `auth/` — `User`: `role`, `status`, `is_locked`, `email_verified`, `token_version`, `phone_number` (M-Pesa number), and the linked FPL team (`fpl_manager_id`, `fpl_verified`). An FPL team is exclusive **only once verified** (partial unique index `uq_users_fpl_manager_id_verified`); unverified claims can overlap and are released when the owner verifies.
- `leagues/` — `League` (`status`, `entry_fee_cents`, `prize_scheme`, `start_event`/`end_event`, `settled_at`), the `league_members` association, and `LeagueStanding` (one row per member: `points`, `rank`).
- `payments/` — `Wallet`, `Transaction` (`TxStatus`: `PENDING`, `AWAITING_APPROVAL`, `SUCCEEDED`, `FAILED`), `LeaguePot`. Money is **KES cents as integers**. `PaymentsService` (`service.py`) holds all wallet business logic and is built per request by `routes/payments.py::get_payments_service` with the provider map `{"MPESA": MpesaProvider()}`. Providers implement `interfaces.PaymentProvider` (`create_deposit`, `capture_deposit` → `{"status": "succeeded"|"failed"|"pending"}`, `payout`). `PaymentError` → HTTP 400, `ProviderError` → 502. `ADJUSTMENT` is the one `TxType` whose `amount_cents` carries its own sign.
- `admin/` — enums (`Role`, `UserStatus`, `LeagueStatus`), `Setting`, `AdminContent`, `AuditLog`, `LeaguePayout`, and `audit.py`.

**League engine** (`app/services/league_engine.py`): `Calendar` wraps FPL's `events` (deadlines, finality); `score_history` sums a manager's net points over a league's gameweeks; `sync_league_standings` rewrites a league's standings all-or-nothing; `compute_payouts` is a pure function that splits a pot by `prize_scheme` (ties share places; result always sums to the pot); `payout_league` and `cancel_league` move the money; `run_lifecycle` advances every league (`open → ongoing → completed`, or `→ cancelled` with refunds) with one commit per league.

**Scheduler** (`app/services/scheduler.py`): one asyncio task, every 10 minutes: `run_lifecycle`, then `reconcile_pending_deposits`. A Postgres advisory lock stops multiple API processes doing the same run. Disable with `ENABLE_SCHEDULER=false`.

**FPL** (`app/services/fpl_adapter.py`): thin client over FPL's public API with a bounded in-process TTL cache. `get_entry(..., use_cache=False)` when you need to see something the user just changed on FPL. `FPLEntryNotFound` → 404.

**Auth/RBAC**: `deps.get_current_user` (access token, right version, account usable) → `get_current_linked_fpl_user` → `get_current_verified_fpl_user`; `get_current_email_verified_user` gates deposits. `core/rbac.py::require_role(*roles)` gates admin routes. Admin-on-admin actions go through `admin/users.py::_guard_target`.

**Rate limiting** (`core/rate_limit.py`): in-process limiters; always key by `client_ip(request)`, which only believes `X-Forwarded-For` when `TRUSTED_PROXY_COUNT` is set. A new limiter must be added to `ALL_LIMITERS` so tests reset it.

**Migrations**: Alembic under `backend/migrations/`, using `SYNC_DATABASE_URL`. `migrations/env.py` imports every model module — add new ones there or autogenerate won't see them. Only change schema through migrations. Autogenerate does **not** detect new enum values: add them by hand with `ALTER TYPE … ADD VALUE` inside `op.get_context().autocommit_block()` (see `b2d8f6a3c715`).

## Frontend architecture

`App.tsx` splits the public app (`components/Layout.tsx`) from `/admin/*` (`components/admin/AdminLayout.tsx`); authenticated routes are wrapped in `components/ProtectedRoute.tsx` (UI convenience only — the server enforces everything).

**Auth**: `context/AuthContext.tsx` stores `{accessToken, refreshToken, user}` in `localStorage` and re-reads the user from `/auth/me` on load. `services/http.ts::apiFetch` attaches the token, and on a 401 refreshes once (shared across concurrent requests) and retries before logging out.

**API layer**: `services/fantasyApi.ts` maps backend shapes (snake_case, integer ids, cents) to frontend shapes (camelCase, string ids, shillings via `services/money.ts`). Types live in `types.ts`. Actions the UI reports on return `{success, message}` built by `attempt()`, with the message taken from the API's own error text (`http.ts::errorMessage`) — show that message rather than a generic one.

Nullable backend fields are typed `| null` (`League.code`, `League.maxMembers`, `Member.rank`, `AuthUser.phoneNumber`…): guard before using. `League.members` is only populated on the detail view and for your own leagues; use `memberCount` for counts.

## Testing conventions

- `conftest.py`: `auth_headers` / `admin_headers` / `super_admin_headers` are fully onboarded users; `make_user()` creates more; `fund(user_id, cents)` puts money in a wallet; `fake_provider` controls what "M-Pesa" reports; `mock_fpl_adapter` controls FPL (use `make_events(locked_through=, final_through=)` to move the gameweek calendar).
- Test money paths through the HTTP routes and the real callback URLs, not by calling service internals.
- When a test needs to see a row changed by a request, re-read it with `populate_existing` (the session caches).
