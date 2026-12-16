# Fantasy Fusion

A Premier League fantasy football app where users form or join leagues, contribute to prize pools, and compete for cash prizes based on real Fantasy Premier League (FPL) performance.

The repo is a FastAPI backend and a React frontend, wired together: the frontend is a real client of the backend API, with local email/password accounts linked to users' real FPL teams, and real wallet/payments and league data. Every page reads and writes through the real API — there is no mock data. M-Pesa is the only payment provider and the wallet is KES-only. See [What's left before launch](#whats-left-before-launch) for what still stands between this and real money.

## Table of contents

- [Tech stack](#tech-stack)
- [Folder structure](#folder-structure)
- [Prerequisites](#prerequisites)
- [Setup](#setup)
- [Running the app](#running-the-app)
- [Docker](#docker)
- [Running tests](#running-tests)
- [Environment variables](#environment-variables)
- [Authentication model](#authentication-model)
- [API reference](#api-reference)
- [Database & migrations](#database--migrations)
- [How money moves](#how-money-moves)
- [League lifecycle](#league-lifecycle)
- [Security model](#security-model)
- [What's left before launch](#whats-left-before-launch)

## Tech stack

**Backend**
| | |
|---|---|
| Language / runtime | Python 3.11 |
| Framework | FastAPI 0.116 |
| ORM | SQLAlchemy 2.0 (async, via `asyncpg`) |
| Migrations | Alembic |
| Database | PostgreSQL (SQLite in-memory for most tests, via `aiosqlite`) |
| Auth | JWT (`python-jose`) + local email/password (`bcrypt`); FPL teams linked by manager ID |
| FPL data | Direct `aiohttp` calls to FPL's public API (`app/services/fpl_adapter.py`) |
| Payments | M-Pesa (Daraja) only, behind a `PaymentProvider` protocol. Stripe and Pesapal were removed. |
| Background work | One asyncio loop in the API process (`app/services/scheduler.py`) |
| Testing / lint | `pytest`, `pytest-asyncio`, `httpx` test client, `ruff` |

**Frontend**
| | |
|---|---|
| Language | TypeScript |
| Framework | React 19 |
| Build tool | Vite 6 |
| Routing | `react-router-dom` v7 — **hash-based** (`/#/wallet`), so it runs on any static host |
| Animation | `framer-motion` |
| Styling | Tailwind CSS 3, compiled at build time (`tailwind.config.js`) |
| State | React Context (`AuthContext`) + local component state |
| HTTP | Native `fetch`, wrapped in `services/http.ts` (adds the token, renews it on 401) |

The built page loads no third-party scripts, styles or images.

## Folder structure

```
Fantasy-Fusion/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py              # get_db, get_current_user (+ linked / verified / email-verified variants)
│   │   │   ├── deps_fpl.py          # FPLAdapter singleton accessor
│   │   │   └── routes/
│   │   │       ├── auth.py          # signup, login, refresh, password reset, email verification, profile
│   │   │       ├── leagues.py       # /leagues/* (create and join charge the entry fee)
│   │   │       ├── payments.py      # /payments/* (wallet, deposit, withdraw)
│   │   │       ├── mpesa.py         # /mpesa/* callbacks from Safaricom
│   │   │       ├── fpl.py           # /fpl/*
│   │   │       └── admin/           # users, leagues, transactions, content, settings, system
│   │   ├── core/
│   │   │   ├── config.py            # Settings (pydantic-settings, reads .env); refuses weak config outside dev
│   │   │   ├── security.py          # Password hashing; access / refresh / reset / verification tokens
│   │   │   ├── rbac.py              # require_role() dependency factory
│   │   │   └── rate_limit.py        # In-process rate limiters + client_ip()
│   │   ├── db/
│   │   │   ├── auth/                # User model/schemas/crud
│   │   │   ├── leagues/             # League, LeagueStanding
│   │   │   ├── payments/            # Wallet, Transaction, LeaguePot, PaymentsService
│   │   │   │   └── providers/       # mpesa_provider.py, fake.py (tests)
│   │   │   ├── admin/               # Enums, admin models/schemas, audit.py (record_audit)
│   │   │   └── database.py          # Async engine/session setup
│   │   ├── services/
│   │   │   ├── fpl_adapter.py       # FPL public API client + TTL cache
│   │   │   ├── league_engine.py     # Gameweek calendar, scoring, lifecycle, prize split, payout
│   │   │   ├── scheduler.py         # Background loop: league lifecycle + deposit reconciliation
│   │   │   └── email.py             # SMTP sender (logs instead when SMTP_HOST is unset)
│   │   ├── tests/                   # pytest suite
│   │   └── main.py                  # App assembly, middleware, router registration, lifespan
│   ├── migrations/                  # Alembic migration scripts
│   ├── Dockerfile
│   ├── requirements.txt             # runtime
│   ├── requirements-dev.txt         # runtime + tests + ruff
│   ├── pyproject.toml               # ruff + pytest config
│   ├── .env.example                 # Documents every setting
│   └── .env                         # Not committed — copy from .env.example
├── frontend/
│   ├── pages/                       # One file per route; pages/admin/ for the admin panel
│   ├── components/                  # Shared UI (Header, Layout, LeagueCard, Modal, ProtectedRoute, …)
│   ├── context/AuthContext.tsx      # Auth state, token storage, login/logout, session refresh
│   ├── services/
│   │   ├── fantasyApi.ts            # The single API surface every page calls through
│   │   ├── http.ts                  # apiFetch() — auth header, refresh-on-401, error typing
│   │   └── money.ts                 # centsToKsh / kshToCents converters
│   ├── types.ts                     # All shared TypeScript types
│   ├── App.tsx                      # Route definitions
│   ├── index.tsx / index.css        # Entry point; Tailwind entry
│   ├── tailwind.config.js, postcss.config.js, vite.config.ts
│   ├── Dockerfile, nginx.conf       # Static build served by nginx with a strict CSP
│   └── .env.example                 # VITE_API_BASE_URL
├── docs/DATABASE.md                 # Schema and migration guide
├── docker-compose.yml               # Local stack: Postgres + API + frontend
├── .github/workflows/ci.yml         # Lint, migrations from empty, tests, frontend build
├── CLAUDE.md                        # Architecture guidance for AI-assisted development
├── ROADMAP.md                       # What is done and what is left before launch
└── README.md                        # This file
```

## Prerequisites

- **Python 3.11**
- **Node.js** 20 LTS or newer
- **PostgreSQL** — a running instance reachable from the backend. SQLite is only used by the automated tests.
- A **Fantasy Premier League team** to link after signing up (only its public manager ID is needed — never the FPL password). To test verification end-to-end you also need a free FPL classic league to use as the verification league (see [Authentication model](#authentication-model)).
- For real deposits/withdrawals: **Safaricom Daraja** credentials and a public URL for callbacks (see [How money moves](#how-money-moves)).

## Setup

### 1. Clone and enter the repo

```bash
git clone <repo-url>
cd Fantasy-Fusion
```

### 2. Backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
# edit .env — set DATABASE_URL, SYNC_DATABASE_URL and JWT_SECRET_KEY.
# The M-Pesa fields are required to boot but only matter if you deposit or
# withdraw — placeholder strings are fine otherwise.
alembic upgrade head             # creates all tables in your Postgres database
```

### 3. Frontend

```bash
cd frontend
npm install
cp .env.example .env.local       # VITE_API_BASE_URL defaults to http://127.0.0.1:8000
```

## Running the app

Run both from separate terminals:

```bash
# Terminal 1 — backend (http://127.0.0.1:8000)
cd backend
source venv/bin/activate
uvicorn app.main:app --reload

# Terminal 2 — frontend (http://localhost:3000)
cd frontend
npm run dev
```

Open **http://localhost:3000** and sign up with an email and password. Interactive API docs (Swagger UI) are at **http://127.0.0.1:8000/docs** (disabled when `ENVIRONMENT=production`).

In development `SMTP_HOST` is unset, so the **address-confirmation link and password-reset links are printed in the backend log** instead of emailed — copy them from there.

**⚠️ Deposits and withdrawals call Safaricom for real.** With real Daraja credentials in `.env`, **Add Funds** sends an actual STK push and **Withdraw** an actual B2C payment. Keep `MPESA_ENV=sandbox` unless you mean it.

## Docker

```bash
cp backend/.env.example backend/.env    # fill in JWT_SECRET_KEY and the M-Pesa values
docker compose up --build
```

Brings up Postgres, the API on `:8000` (migrations run on start) and the built frontend on `:3000`. It is a local stack — the database password in `docker-compose.yml` is a local default — not a production deployment.

## Running tests

```bash
cd backend
pytest                                   # full suite
pytest app/tests/test_payments.py        # one file
pytest --cov=app                         # with coverage
ruff check app                           # lint
```

Tests never touch your real database or call M-Pesa: `app/tests/conftest.py` overrides the DB dependency with an in-memory SQLite engine (fresh schema per test), swaps in `FakeProvider` for payments, and mocks the FPL adapter.

SQLite can't exercise row locking, so the tests that prove money can't be double-spent under concurrency live in `app/tests/test_postgres_concurrency.py` and only run when given a disposable, migrated Postgres database:

```bash
TEST_POSTGRES_URL=postgresql+asyncpg://user@localhost:5432/scratch_db pytest app/tests/test_postgres_concurrency.py
```

CI (`.github/workflows/ci.yml`) runs everything, including those, against a Postgres service, and also builds the schema from an empty database and checks it matches the models.

```bash
cd frontend
npx tsc --noEmit                         # type-check
npm run build                            # production build
```

There is no frontend test runner yet.

## Environment variables

Every setting is documented inline in the committed example files — read those rather than this section going stale:

- `backend/.env.example`
- `frontend/.env.example` — `VITE_API_BASE_URL`

Settings that most often cause confusion:

- **`ENVIRONMENT`** — `development` (default), `staging` or `production`. Outside development the API **refuses to start** unless `JWT_SECRET_KEY` is ≥ 32 characters, `MPESA_CALLBACK_SECRET` is set, `SMTP_HOST` is set, `ALLOWED_HOSTS` lists real hostnames, `SQL_ECHO` is off, and `BACKEND_URL`, `FRONTEND_URL` and `CORS_ORIGINS` are not localhost. `production` additionally requires https URLs, `MPESA_ENV=live`, `TRUSTED_PROXY_COUNT` ≥ 1 and the FPL verification league.
- **`BACKEND_URL`** — the API's public URL. M-Pesa callback URLs are built from it, so for local M-Pesa testing it must be a tunnel (ngrok etc.).
- **`MPESA_CALLBACK_SECRET`** — without it every M-Pesa callback is rejected and no deposit is ever credited.
- **`CORS_ORIGINS`** — must include the origin the frontend runs on.
- **`TRUSTED_PROXY_COUNT`** — set to the number of reverse proxies in front of the API, or rate limiting sees every user as the proxy's IP.
- **`VITE_API_BASE_URL`** (frontend) — compiled into the bundle at build time.

## Authentication model

Accounts are local: `POST /auth/signup` with `{email, password, accept_terms: true}` and `POST /auth/login` with `{email, password}` (bcrypt-hashed, 8–72 chars). `accept_terms` is the signup checkbox (18 or older, accepts the Terms and Privacy Policy); signup is refused without it, and its time is stored as `users.terms_accepted_at`.

**Tokens.** Login returns a short-lived **access token** and a longer-lived **refresh token**. They are different types: only an access token authenticates API calls; a refresh token can only be exchanged at `POST /auth/refresh` for a new pair. The frontend does this automatically on a 401. Every token embeds the account's `token_version`; resetting the password, or an admin suspending or locking the account, bumps it and **all existing sessions stop working immediately**.

**Suspended or locked accounts** cannot log in, refresh, or call anything.

**Email confirmation.** Signup emails a link to `FRONTEND_URL/l/verify-email#token=…` (a real path, so the mobile apps can open it; in a browser the frontend turns it into `/#/verify-email?token=…`). Until it is used, the account works but **cannot deposit**. `POST /auth/verify-email/resend` sends another.

**Password reset** (frontend: `/forgot-password` → emailed link `/l/reset-password#token=…` → `/#/reset-password?token=…`): `POST /auth/password-reset/request` always returns the same 202 whether or not the email has an account. The token is signed with a key derived from `JWT_SECRET_KEY` (so it can't be used as a bearer token), expires after `PASSWORD_RESET_EXPIRE_MINUTES`, and embeds a fingerprint of the current password hash, so it is single-use.

> **Why not "log in with FPL"?** FPL moved its login to PingOne OIDC in 2026/27. There is no supported way for a third-party server to log in to FPL, and FPL's terms forbid letting anyone else access your account. Everything the app needs from FPL is public, so the backend never holds FPL credentials or sessions.

After signing up, users onboard their FPL team in two steps (frontend: `/link-fpl`):
1. **Link** — `POST /fpl/link` with a manager ID or a pasted Points-page URL. Manager IDs are public, so an unverified link is **not exclusive**: several accounts may claim the same team.
2. **Verify ownership** — the user joins the **verification league** on FPL (a free classic league you create from your own FPL account; set `FPL_VERIFICATION_LEAGUE_ID` + `FPL_VERIFICATION_LEAGUE_CODE`), then `POST /fpl/verify` checks the league appears on their public entry. Verifying makes the link exclusive: everyone else's unverified claim on that team is removed, and nobody else can link it afterwards.

What each stage unlocks:
- **No team linked** — can browse and use the wallet; cannot join or create any league (403).
- **Linked, unverified** — can join/create **free** leagues.
- **Verified** — can also join/create leagues with an entry fee.

Roles (`user`/`admin`/`super_admin`) are never self-assignable. To get a first admin, promote a user in the database:
```sql
UPDATE users SET role = 'super_admin' WHERE email = 'you@example.com';
```

Tokens are kept in `localStorage` (the API issues bearer tokens, not cookies). That is only as safe as the page is free of injected script, which is why the frontend loads no third-party code and is served with a strict Content-Security-Policy.

## How money moves

All money is KES, stored as integer **cents**. The only provider is M-Pesa, and it moves whole shillings.

**Deposit** (`POST /payments/wallet/deposit {amount_cents}`): requires a confirmed email and an M-Pesa number on the profile. The API records a `PENDING` transaction and sends an STK push to that number. Nothing is credited yet. When Safaricom calls back, the API checks the callback's secret, checks the amount matches, **asks Daraja itself to confirm the payment**, and only then credits the wallet — exactly once, however many times the callback arrives. If the callback never comes, the scheduler asks Daraja about pending deposits every 10 minutes and settles or (after 24h) expires them.

**Withdrawal** (`POST /payments/wallet/withdraw {amount_cents}`): the money is **always sent to the phone number on the user's own profile**; a number in the request is ignored. The amount is taken from the wallet and committed *before* M-Pesa is called, so a crash can strand a held withdrawal but never pay one twice. Limits: `WITHDRAW_DAILY_LIMIT_CENTS` per rolling 24 hours, and anything above `WITHDRAW_APPROVAL_THRESHOLD_CENTS` is held as `AWAITING_APPROVAL` until an admin approves or rejects it. A failed withdrawal is refunded once. If M-Pesa times out, or no result arrives within 30 minutes, the withdrawal stays `PENDING` and a `super_admin` settles it by hand after checking the M-Pesa statement (`/settle`, as paid or refunded).

**Callbacks** are `POST /mpesa/stk-callback/{secret}`, `/mpesa/b2c/result/{secret}` and `/mpesa/b2c/timeout/{secret}`. The secret is `MPESA_CALLBACK_SECRET`; the API builds these URLs itself from `BACKEND_URL` and hands them to Daraja with each request. A wrong or missing secret gets a 404. `MPESA_CALLBACK_ALLOWED_IPS` can additionally restrict the source address.

**Atomicity.** Nothing in `db/payments/crud.py` commits. Each operation in `PaymentsService` changes the balance and writes its ledger row in one transaction, under row locks, and commits once.

## League lifecycle

A league is scored over a range of FPL gameweeks (`start_event`…`end_event`; default: next gameweek to the end of the season).

| Status | Meaning | How it gets there |
|---|---|---|
| `open` | Accepting members | Created |
| `ongoing` | Locked; being scored | `start_event`'s FPL deadline passes (scheduler) |
| `completed` | Final standings; ready to pay | `end_event` is finished and FPL has checked its bonus points (scheduler), or an admin ends it early |
| `cancelled` | Never started; fees refunded | Fewer than 2 members at the deadline, or an admin cancels it while open |

- **Joining charges the entry fee.** Creating or joining a league with a fee moves the fee from wallet to pot and adds the membership in one transaction — nobody is a member without paying. `HOUSE_CUT_BPS` (default 10%) of each fee goes to the platform.
- **Standings** are each member's FPL points over the league's gameweeks, net of transfer hits, stored in `league_standings`. Ties share a rank. A member is scored with the FPL team they **joined with** (`league_members.fpl_manager_id`); re-linking another team later changes nothing for that league. A team FPL no longer has (deleted) scores 0 from then on, so it can't stop the league completing.
- **Payout** (`POST /admin/leagues/{id}/payouts`) takes no input: winners and amounts come from the stored standings and the league's `prize_scheme`. Tied members share the prizes for the places they occupy; unfilled places and rounding remainders go to the winner(s); the amounts always sum to the pot. A league pays out once.
- **Cancellation** refunds every entry fee in full, including the platform's share.

## Security model

- **Authorization**: every money-moving route requires a login and acts only on the caller's own wallet. Payouts are admin-only and computed, not chosen. There is no route that pays an arbitrary user.
- **Admin actions are audited**: every admin change writes an `audit_logs` row in the same transaction (`GET /admin/audit-logs`).
- **Separation of duties**: adjusting a wallet balance is `super_admin`-only and never on your own account; admins can't act on other admins; an admin can't approve their own withdrawal.
- **Privacy**: other members' email addresses are never returned. A private league is invisible (and its invite code hidden) to non-members.
- **Rate limits** (in-process): login per IP+email and per IP, signup, password reset, verification emails, FPL verification, deposits and withdrawals.
- **Hardening**: security headers on every response, optional Host allow-list, API docs off in production, SQL logging off by default.

Known limits of the current design: rate limits and the FPL cache are per-process (run one API process, or move them to Redis before scaling out); there is no 2FA; KYC is not enforced (see below).

## API reference

Base URL: `http://127.0.0.1:8000` (local). The interactive docs at `/docs` are the complete, always-current reference; this is an overview. Everything requires `Authorization: Bearer <access token>` except the routes marked *public*.

### Auth
| Method | Path | Notes |
|---|---|---|
| POST | `/auth/signup` | *public*. `{email, password, accept_terms}` → tokens + user. `accept_terms` must be `true`. Sends a confirmation email. |
| POST | `/auth/login` | *public*. `{email, password}` → tokens + user. |
| POST | `/auth/refresh` | *public*. `{refresh_token}` → new tokens. |
| POST | `/auth/password-reset/request` | *public*. `{email}` → always 202. |
| POST | `/auth/password-reset/confirm` | *public*. `{token, password}`. Ends all sessions. |
| POST | `/auth/verify-email` | *public*. `{token}` from the emailed link. |
| POST | `/auth/verify-email/resend` | Sends a new confirmation link. |
| GET | `/auth/me` | Current user. |
| PATCH | `/auth/me` | `{phone_number}` — `2547XXXXXXXX` or `2541XXXXXXXX`. |

### Leagues
| Method | Path | Notes |
|---|---|---|
| GET | `/leagues/` | Public leagues plus private ones you belong to. `?is_private=`, `limit`, `offset`. |
| POST | `/leagues/` | `{name, is_private?, max_members?, entry_fee_cents?, start_event?, end_event?}`. Charges the creator the entry fee. |
| GET | `/leagues/mine` | Leagues you are a member of. |
| POST | `/leagues/join` | `{code}`. Charges the entry fee. Rejected once the league has started or is full. |
| GET | `/leagues/{id}` | League with its leaderboard. 404 for a private league you are not in. |

### Payments
| Method | Path | Notes |
|---|---|---|
| GET | `/payments/wallet` | Your balance. |
| GET | `/payments/transactions` | Your transaction history. `limit`, `offset`. |
| GET | `/payments/transactions/{id}` | One of your transactions (404 for anyone else's). Poll it to follow a deposit. |
| POST | `/payments/wallet/deposit` | `{amount_cents, idempotency_key?}` → STK push to your number. |
| POST | `/payments/wallet/withdraw` | `{amount_cents, idempotency_key?}` → B2C to your number. |

### FPL data
| Method | Path | Notes |
|---|---|---|
| GET | `/fpl/bootstrap` | *public*. Cached FPL static data. |
| GET | `/fpl/entry/{id}` | Public profile of any FPL manager. |
| POST | `/fpl/link` | `{team}` — manager ID or Points-page URL. |
| GET | `/fpl/verification` | Link/verify status and the verification league's join code. |
| POST | `/fpl/verify` | Checks your team has joined the verification league. |
| GET | `/fpl/my-picks/{event_id}` | Your squad for a gameweek. |

### Content
| Method | Path | Notes |
|---|---|---|
| GET | `/content/{slug}` | *public*. A page of text written in the admin CMS. |

### Admin (role `admin` or `super_admin`)
| Method | Path | Notes |
|---|---|---|
| GET | `/admin/users` | `q`, `role`, `status`, `limit`, `offset`. |
| GET / PATCH | `/admin/users/{id}` | Detail (with balance); update `email`, `status`, `is_locked`. |
| PATCH | `/admin/users/{id}/suspend?suspend=` | Suspend or reinstate; ends the user's sessions. |
| PATCH | `/admin/users/{id}/role` | **super_admin**. |
| PATCH | `/admin/users/{id}/balance` | **super_admin**. `{delta_cents, reason}`. Not on your own account. |
| GET / POST | `/admin/leagues` | List; create an official league. |
| GET / PATCH | `/admin/leagues/{id}` | Detail with leaderboard; rename, or change fee/prize split before anyone has joined. |
| POST | `/admin/leagues/{id}/recalculate` | Re-score from FPL now. |
| POST | `/admin/leagues/{id}/close` | Cancel-and-refund an open league, or complete one in progress. |
| POST | `/admin/leagues/{id}/payouts` | Pay the winners. No body. |
| GET | `/admin/transactions` | All transactions. `status`, `type`, `user_id`, `limit`, `offset`. |
| GET | `/admin/transactions/summary` | Platform totals, for reconciliation. |
| POST | `/admin/transactions/withdrawals/{id}/approve` | Release a held withdrawal. |
| POST | `/admin/transactions/withdrawals/{id}/reject` | `{reason}`. Refunds the user. |
| POST | `/admin/transactions/withdrawals/{id}/settle` | **super_admin**. `{outcome: "paid"\|"refunded", note}`. Closes a withdrawal that timed out or has had no result for 30 minutes. Check M-Pesa first. |
| GET / POST | `/admin/content` | List / create CMS pages. |
| PATCH / DELETE | `/admin/content/{id}` | Edit / delete. |
| GET / PATCH | `/admin/settings` | Key/value settings (PATCH is **super_admin**). |
| GET | `/admin/health` | Database, FPL feed and scheduler checks. |
| GET | `/admin/audit-logs` | Admin action log. `action`, `actor_user_id`, `limit`, `offset`. |
| GET | `/admin/dashboard/stats` | Headline counts. |

`GET /healthz` (*public*) is a liveness probe for the hosting platform.

`GET /app/config` (*public*) tells the mobile apps the oldest version still allowed to run and where the newest Android APK is (`APP_MIN_VERSION_IOS`, `APP_MIN_VERSION_ANDROID`, `APP_LATEST_VERSION_ANDROID`, `APP_ANDROID_APK_URL`; unset means no restriction).

## Database & migrations

See [docs/DATABASE.md](docs/DATABASE.md). In short: the schema only ever changes through Alembic (`alembic revision --autogenerate`, read the file, `alembic upgrade head`, `alembic check`). `alembic upgrade head` on an empty database builds the whole schema; CI proves that on every push.

## What's left before launch

The code paths are in place and tested, but several things have **never been run against the real world**, and some are not code at all. See [ROADMAP.md](ROADMAP.md) for the full list. The short version:

- **M-Pesa has not been exercised against Daraja**, sandbox or live. The provider is written to Daraja's documented API and tested against a fake; the first real STK push, callback and B2C payout still need doing.
- **The league engine has not run through a real gameweek.** It is tested against a simulated FPL calendar.
- **Legal and compliance**: paid-entry fantasy in Kenya needs licensing advice; the Terms, Privacy and Responsible Gaming pages are placeholder text; KYC (`users.kyc_level`), age checks, deposit limits and self-exclusion are not built.
- **Operations**: no production hosting, no error tracking, no backups, no production SMTP.
- **Frontend**: no automated tests.
