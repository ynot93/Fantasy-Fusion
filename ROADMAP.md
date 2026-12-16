# Fantasy Fusion — Road to Launch

What is done, what has only been proven in tests, and what still stands between this codebase and taking real money from the public. `README.md` describes how the system works; this file is only about what is left.

Last full update: 2026-12-16, after the security and payments rebuild and the pre-launch code review.

## Where things stand

The application is functionally complete for a first version: accounts, FPL linking and verification, wallet deposits and withdrawals over M-Pesa, paid leagues that lock, score, complete and pay out on the FPL calendar, and an admin panel with no mock data.

It is **not ready for real money**. Three things have never touched the real world (sections 1–3), and one is not a coding problem at all (section 4).

## Done

| Area | State |
|---|---|
| Stripe | Removed entirely (routes, provider, settings, dependency, enum value). M-Pesa only, KES only. |
| Money authorization | No route pays an arbitrary user. Payouts are admin-only and computed from standings. |
| M-Pesa callbacks | Secret in the URL, optional IP allow-list, amount check, and confirmation with Daraja before any credit. |
| Ledger integrity | One commit per operation, row locks, status-guarded transitions. Replayed callbacks are harmless. Proven under concurrency on Postgres. |
| Withdrawals | Own phone number only, daily limit, admin approval above a threshold, refund-once on failure. |
| Sessions | Typed access/refresh tokens, `/auth/refresh`, `token_version` revocation, suspension and lock enforced. |
| Accounts | Email confirmation (required to deposit), rate-limited signup/login/reset. |
| Privacy | No member emails in league responses; private leagues hidden from non-members. |
| Admin | Audit log on every action, separation of duties, real transactions/withdrawal review/content/health/stats. |
| League engine | Entry fee charged on join, deadline lock, standings from FPL, automatic lifecycle, prize split with ties, cancellation with full refund. |
| Platform | Security headers, Host allow-list, docs off in production, config validation outside development, SQL logging off. |
| Frontend | Tailwind compiled at build time, no third-party scripts, token refresh, accessible modal, mock pages removed. |
| Infrastructure | Dockerfiles, local compose stack, CI (lint, migrations from empty, drift check, tests incl. Postgres, frontend build, audit). |
| League integrity | Each member is scored with the FPL team they joined with; re-linking mid-league changes nothing. A deleted FPL team scores 0 and no longer blocks completion. |
| Client IPs | The container no longer lets uvicorn take the client address from `X-Forwarded-For`; only `TRUSTED_PROXY_COUNT` decides, so rate limits and the M-Pesa IP allow-list can't be spoofed. |
| Config guard | Outside development the API refuses localhost URLs; production also requires https, `MPESA_ENV=live`, `TRUSTED_PROXY_COUNT` ≥ 1 and the FPL verification league. |
| Stuck withdrawals | A `super_admin` settles a timed-out (or 30-minute silent) withdrawal as paid or refunded from the Transactions page, audited, after checking M-Pesa. |
| Signup consent | Signup requires ticking "18 or older and accept the Terms"; the time is stored in `users.terms_accepted_at`. |
| Branding | "Fantasy Fusion" everywhere in the UI. |

## 1. M-Pesa against real Daraja — not yet done

Everything M-Pesa is written to Safaricom's documented API and tested against a fake provider. **No request has been sent to Daraja, sandbox or live.** Expect small mismatches (field names, response shapes, error codes) on first contact.

- [ ] Set `MPESA_CALLBACK_SECRET` and a public `BACKEND_URL` (ngrok) and run a sandbox STK push end to end: prompt → callback → wallet credited.
- [ ] Confirm the STK query (`capture_deposit`) reports success the way the code expects; a deposit is not credited unless it does.
- [ ] Run a sandbox B2C withdrawal end to end, including a deliberately failed one (refund) and the timeout callback.
- [ ] Confirm Safaricom's callback source IPs and set `MPESA_CALLBACK_ALLOWED_IPS`.
- [ ] Go-live with Safaricom: production shortcode, passkey, B2C initiator and security credential; `MPESA_ENV=live`.
- [x] Decide what an admin does with a withdrawal flagged "provider timed out": a `super_admin` checks the M-Pesa statement and settles it as paid or refunded.

## 2. A real gameweek — not yet done

The league engine is tested against a simulated calendar and simulated scores.

- [ ] Run a free league through at least one real gameweek: lock at the deadline, standings appear, completion once FPL finalises bonus points.
- [ ] Confirm `points − event_transfers_cost` from `/entry/{id}/history/` matches what FPL shows as a manager's net gameweek score.
- [ ] Decide the rule for chips (today chip points count like any other points).
- [x] A member whose FPL team is deleted mid-league scores 0 from then on, and the league still completes.
- [ ] Watch FPL request volume with real league sizes: a sync makes one uncached request per member per run.

## 3. Production operations — not started

- [ ] Choose hosting (a container host + managed Postgres is enough) and deploy from the Dockerfiles. Run **one** API process: rate limits, the FPL cache and the scheduler are per-process.
- [ ] Secrets in the host's secret store; `ENVIRONMENT=production` (the API refuses to start with weak settings).
- [ ] Production SMTP. Until then confirmation and reset links only reach the server log.
- [ ] Error tracking (Sentry or similar) on both sides, and an uptime check on `/healthz`.
- [ ] Automated database backups, and one restore actually performed.
- [ ] `TRUSTED_PROXY_COUNT` set to match the host's proxy, or all users share one rate-limit bucket.
- [ ] A daily look at `/admin/transactions/summary`: deposits less withdrawals should match wallets + pots + platform fees, apart from admin adjustments.

## 4. Legal and compliance — needs people, not code

- [ ] Licensing advice for paid-entry fantasy sports in Kenya (BCLB and related), and tax treatment of winnings and of the platform fee. Nothing here substitutes for counsel.
- [ ] Real Terms of Service, Privacy Policy and Responsible Gaming text. The current pages are placeholders.
- [ ] Age verification and KYC before payout. Signup now records a self-declared 18+ (`users.terms_accepted_at`, null for older accounts); that is not verification. `users.kyc_level` exists and is not enforced anywhere.
- [ ] Responsible-gaming controls enforced by the server: deposit limits, cool-off, self-exclusion.
- [ ] Data-protection duties (Kenya Data Protection Act): retention, export and deletion of personal data. There is no account-deletion flow.

## 5. Known gaps in the code

Smaller than the above, but real:

- **No frontend tests.** Type-check and build only.
- **Rate limits and caches are in-process.** Fine for one process; move to Redis before running several.
- **No 2FA**, including for admins.
- **`HOUSE_FEE` transactions are not written.** The platform's cut is tracked per league in `league_pots.house_cents`, not as ledger rows.
- **Phone numbers are not verified** beyond format. A deposit prompt goes to whatever number the user saves (rate-limited).
- **Admin CMS is generic** (title, slug, body). Nothing in the user-facing app displays those pages yet.
- **Stuck withdrawals are not reconciled automatically.** Pending deposits are re-checked with Daraja every 10 minutes. A withdrawal whose result never arrives stays `PENDING` until a `super_admin` settles it by hand; Daraja's Transaction Status API could automate that check.
- **Support address** `support@fantasyfusion.com` is shown in the footer; confirm the domain is ours and the mailbox exists.
- **Mobile app signups** must send `accept_terms: true`; an older build that doesn't is refused (use `APP_MIN_VERSION_*` to force an update).

## 6. Launch checklist

Do not open to the public until every line is true:

- [ ] A real deposit and a real withdrawal have completed on live M-Pesa
- [ ] A league has run through real gameweeks to a correct payout
- [ ] Legal sign-off for Kenya; real legal pages published
- [ ] KYC and age checks enforced before payout
- [ ] Responsible-gaming limits enforced server-side
- [ ] Deployed with `ENVIRONMENT=production`, monitored, backed up, and a restore tested
- [ ] CI green on the release commit
- [ ] A closed beta with low caps has run one full league cycle with the finance summary balancing

## 7. After launch

Live gameweek leaderboards, head-to-head and single-gameweek leagues, a public league browser with search, email/SMS notifications for deadlines and payouts, referrals, 2FA, analytics once there is real usage to analyse, an installable mobile web app.
