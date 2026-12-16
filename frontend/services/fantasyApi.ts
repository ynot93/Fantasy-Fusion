import {
  League, Member, Transaction, AdminUser, UserStatus, UserRole, AdminLeague, LeagueStatus, AdminTransaction,
  FplSummary, AuthUser, FplTeamPreview, FplVerificationStatus, PrizeScheme, FinanceSummary, AdminDashboardStats,
  SystemHealth, AuditLogEntry, ContentPage,
} from '../types';
import { apiFetch, errorMessage } from './http';
import { centsToKsh, kshToCents } from './money';

// Every method here calls the real backend. Backend shapes (snake_case, integer
// ids, cents) are mapped to frontend shapes (camelCase, string ids, shillings)
// in this file and nowhere else.

type Result = { success: boolean; message: string };

interface BackendUserResponse {
  id: number;
  email: string;
  username: string;
  email_verified: boolean;
  phone_number: string | null;
  fpl_manager_id: number | null;
  fpl_verified: boolean;
  role: string;
}

interface BackendTokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user: BackendUserResponse;
}

const toAuthUser = (u: BackendUserResponse): AuthUser => ({
  id: String(u.id),
  email: u.email,
  username: u.username,
  emailVerified: u.email_verified,
  phoneNumber: u.phone_number,
  fplManagerId: u.fpl_manager_id,
  fplVerified: u.fpl_verified,
  role: u.role as AuthUser['role'],
});

const toTokens = (res: BackendTokenResponse) => ({
  accessToken: res.access_token,
  refreshToken: res.refresh_token,
  user: toAuthUser(res.user),
});

interface BackendFplLinkResponse {
  user: BackendUserResponse;
  team: {
    manager_id: number;
    team_name: string | null;
    manager_name: string | null;
    overall_points: number | null;
  };
}

// Members never carry an email address - the backend doesn't send one.
interface BackendLeagueMember {
  id: number;
  username: string;
  fpl_manager_id: number | null;
  name?: string | null;
  team_name?: string | null;
  points?: number | null;
  rank?: number | null;
}

interface BackendLeague {
  id: number;
  code: string | null;
  name: string;
  status: LeagueStatus;
  created_by_id: number;
  is_private: boolean;
  max_members: number | null;
  entry_fee_cents: number;
  prize_pool_cents: number;
  prize_scheme: PrizeScheme;
  start_event: number | null;
  end_event: number | null;
  member_count: number;
  is_member: boolean;
  members: BackendLeagueMember[];
}

const toMember = (m: BackendLeagueMember): Member => ({
  id: String(m.id),
  name: m.name ?? m.username,
  teamName: m.team_name ?? '—',
  points: m.points ?? 0,
  rank: m.rank ?? null,
});

// Ranked members first (by rank), then by points
const byStanding = (a: Member, b: Member) =>
  (a.rank ?? Infinity) - (b.rank ?? Infinity) || b.points - a.points;

const toLeague = (l: BackendLeague): League => ({
  id: String(l.id),
  code: l.code,
  name: l.name,
  status: l.status,
  entryFee: centsToKsh(l.entry_fee_cents),
  maxMembers: l.max_members,
  memberCount: l.member_count,
  members: l.members.map(toMember).sort(byStanding),
  isMember: l.is_member,
  isPrivate: l.is_private,
  prizePool: centsToKsh(l.prize_pool_cents),
  prizeScheme: l.prize_scheme ?? {},
  startEvent: l.start_event,
  endEvent: l.end_event,
});

type BackendTxType = 'DEPOSIT' | 'WITHDRAW' | 'LEAGUE_CONTRIBUTION' | 'PAYOUT' | 'HOUSE_FEE' | 'ADJUSTMENT';
type BackendTxStatus = 'PENDING' | 'AWAITING_APPROVAL' | 'SUCCEEDED' | 'FAILED';

interface BackendTransaction {
  id: number;
  league_id: number | null;
  type: BackendTxType;
  provider: string | null;
  amount_cents: number;
  currency: string;
  status: BackendTxStatus;
  created_at: string;
}

const TX_TYPE_MAP: Record<BackendTxType, Transaction['type']> = {
  DEPOSIT: 'deposit',
  WITHDRAW: 'withdrawal',
  LEAGUE_CONTRIBUTION: 'entry_fee',
  PAYOUT: 'winnings',
  HOUSE_FEE: 'house_fee',
  ADJUSTMENT: 'adjustment',
};

const TX_STATUS_MAP: Record<BackendTxStatus, Transaction['status']> = {
  PENDING: 'Pending',
  AWAITING_APPROVAL: 'Awaiting approval',
  SUCCEEDED: 'Completed',
  FAILED: 'Failed',
};

const TX_DESCRIPTIONS: Record<BackendTxType, string> = {
  DEPOSIT: 'Deposit',
  WITHDRAW: 'Withdrawal',
  LEAGUE_CONTRIBUTION: 'League Entry',
  PAYOUT: 'Winnings',
  HOUSE_FEE: 'Service Fee',
  ADJUSTMENT: 'Balance Adjustment',
};

const toTransaction = (t: BackendTransaction): Transaction => {
  // amount_cents is a positive magnitude for every type except ADJUSTMENT,
  // which already carries its own sign (see admin balance-adjustment endpoint).
  const isDebit = t.type === 'WITHDRAW' || t.type === 'LEAGUE_CONTRIBUTION' || t.type === 'HOUSE_FEE';
  const signedCents = t.type === 'ADJUSTMENT' ? t.amount_cents : (isDebit ? -t.amount_cents : t.amount_cents);
  return {
    id: String(t.id),
    date: t.created_at,
    description: `${TX_DESCRIPTIONS[t.type]}${t.provider ? ' via M-Pesa' : ''}`,
    amount: centsToKsh(signedCents),
    type: TX_TYPE_MAP[t.type],
    status: TX_STATUS_MAP[t.status],
  };
};

interface BackendAdminUser {
  id: number;
  username: string;
  email: string;
  role: UserRole;
  status: UserStatus;
  is_locked: boolean;
  created_at: string;
}

// Initials avatar drawn locally: no user names are sent to a third-party avatar service.
const avatarFor = (seed: string): string => {
  const initials = seed.replace(/[^a-zA-Z0-9]/g, '').slice(0, 2).toUpperCase() || '?';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" fill="#1e293b"/><text x="32" y="41" font-family="sans-serif" font-size="26" fill="#fff" text-anchor="middle">${initials}</text></svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
};

const toAdminUser = (u: BackendAdminUser): AdminUser => ({
  id: String(u.id),
  name: u.username,
  email: u.email,
  avatarUrl: avatarFor(u.username),
  role: u.role,
  status: u.status,
  joinedDate: u.created_at,
});

interface BackendAdminLeague {
  id: number;
  code: string;
  created_by_id: number;
  is_private: boolean;
  max_members: number | null;
  name: string;
  status: LeagueStatus;
  entry_fee_cents: number;
  prize_pool_cents: number;
  house_cents: number;
  participant_count: number;
  prize_scheme: PrizeScheme;
  official: boolean;
  start_event: number | null;
  end_event: number | null;
  settled_at: string | null;
  creator: { id: number; username: string } | null;
  members?: BackendLeagueMember[];
}

const toAdminLeague = (l: BackendAdminLeague): AdminLeague => ({
  id: String(l.id),
  code: l.code,
  name: l.name,
  creator: l.creator ? { id: String(l.creator.id), name: l.creator.username } : null,
  entryFee: centsToKsh(l.entry_fee_cents),
  participants: l.participant_count,
  maxParticipants: l.max_members,
  prizePool: centsToKsh(l.prize_pool_cents),
  houseCut: centsToKsh(l.house_cents),
  prizeScheme: l.prize_scheme ?? {},
  status: l.status,
  startEvent: l.start_event,
  endEvent: l.end_event,
  isSettled: l.settled_at !== null,
  members: (l.members ?? []).map(toMember).sort(byStanding),
});

interface BackendAdminTransaction extends BackendTransaction {
  user: { id: number; username: string; email: string };
  destination: string | null;
  note: string | null;
}

const toAdminTransaction = (t: BackendAdminTransaction): AdminTransaction => ({
  ...toTransaction(t),
  user: { id: String(t.user.id), name: t.user.username, email: t.user.email, avatarUrl: avatarFor(t.user.username) },
  destination: t.destination,
  note: t.note,
});

interface BackendContent {
  id: number;
  title: string;
  slug: string;
  body: string;
  updated_at: string;
}

const toContentPage = (c: BackendContent): ContentPage => ({
  id: String(c.id), title: c.title, slug: c.slug, body: c.body, updatedAt: c.updated_at,
});

/** Run a request whose outcome the UI reports as a success/failure message. */
const attempt = async (run: () => Promise<string>, fallback: string): Promise<Result> => {
  try {
    return { success: true, message: await run() };
  } catch (err) {
    return { success: false, message: errorMessage(err, fallback) };
  }
};

const joinByCode = (code: string): Promise<Result> =>
  attempt(async () => {
    const joined = await apiFetch<BackendLeague>('/leagues/join', { method: 'POST', body: { code } });
    return `Successfully joined ${joined.name}!`;
  }, 'Could not join league.');

export const fantasyApi = {
  // ---------------------------------------------------------------- auth
  login: async (email: string, password: string) =>
    toTokens(await apiFetch<BackendTokenResponse>('/auth/login', { method: 'POST', body: { email, password }, auth: false })),

  signup: async (email: string, password: string, acceptTerms: boolean) =>
    toTokens(await apiFetch<BackendTokenResponse>('/auth/signup', {
      method: 'POST', body: { email, password, accept_terms: acceptTerms }, auth: false,
    })),

  refreshSession: async (refreshToken: string) =>
    toTokens(await apiFetch<BackendTokenResponse>('/auth/refresh', { method: 'POST', body: { refresh_token: refreshToken }, auth: false })),

  // Always resolves the same way whether or not the email has an account
  requestPasswordReset: async (email: string): Promise<string> => {
    const res = await apiFetch<{ detail: string }>('/auth/password-reset/request', { method: 'POST', body: { email }, auth: false });
    return res.detail;
  },

  confirmPasswordReset: async (token: string, password: string): Promise<string> => {
    const res = await apiFetch<{ detail: string }>('/auth/password-reset/confirm', { method: 'POST', body: { token, password }, auth: false });
    return res.detail;
  },

  // Confirms the address using the token from the emailed link
  verifyEmail: async (token: string): Promise<AuthUser> =>
    toAuthUser(await apiFetch<BackendUserResponse>('/auth/verify-email', { method: 'POST', body: { token }, auth: false })),

  resendVerificationEmail: (): Promise<Result> =>
    attempt(async () => (await apiFetch<{ detail: string }>('/auth/verify-email/resend', { method: 'POST' })).detail,
      'Could not send the confirmation email.'),

  getMe: async (): Promise<AuthUser> => toAuthUser(await apiFetch<BackendUserResponse>('/auth/me')),

  // phoneNumber must be 2547XXXXXXXX or 2541XXXXXXXX
  updatePhoneNumber: async (phoneNumber: string): Promise<AuthUser> =>
    toAuthUser(await apiFetch<BackendUserResponse>('/auth/me', { method: 'PATCH', body: { phone_number: phoneNumber } })),

  // ---------------------------------------------------------------- FPL
  // `team` is a bare manager ID or a pasted FPL Points-page URL; the backend parses either
  linkFplTeam: async (team: string): Promise<{ user: AuthUser; team: FplTeamPreview }> => {
    const res = await apiFetch<BackendFplLinkResponse>('/fpl/link', { method: 'POST', body: { team } });
    return {
      user: toAuthUser(res.user),
      team: {
        managerId: res.team.manager_id,
        teamName: res.team.team_name,
        managerName: res.team.manager_name,
        overallPoints: res.team.overall_points,
      },
    };
  },

  getFplVerification: async (): Promise<FplVerificationStatus> => {
    const res = await apiFetch<{ linked: boolean; verified: boolean; league_code: string | null }>('/fpl/verification');
    return { linked: res.linked, verified: res.verified, leagueCode: res.league_code };
  },

  verifyFplTeam: async (): Promise<AuthUser> =>
    toAuthUser(await apiFetch<BackendUserResponse>('/fpl/verify', { method: 'POST' })),

  getFplSummary: async (fplManagerId: number): Promise<FplSummary> => {
    const [entry, bootstrap] = await Promise.all([
      apiFetch<{ name: string; summary_overall_points: number; summary_overall_rank: number; summary_event_points: number }>(`/fpl/entry/${fplManagerId}`),
      apiFetch<{ total_players: number }>('/fpl/bootstrap', { auth: false }),
    ]);
    return {
      teamName: entry.name,
      overallPoints: entry.summary_overall_points,
      overallRank: entry.summary_overall_rank,
      gameweekPoints: entry.summary_event_points,
      totalPlayers: bootstrap.total_players,
    };
  },

  // ---------------------------------------------------------------- leagues
  getPublicLeagues: async (): Promise<League[]> =>
    (await apiFetch<BackendLeague[]>('/leagues/?is_private=false')).map(toLeague),

  getMyLeagues: async (): Promise<League[]> =>
    (await apiFetch<BackendLeague[]>('/leagues/mine')).map(toLeague),

  getLeagueDetails: async (leagueId: string): Promise<League | undefined> => {
    try {
      return toLeague(await apiFetch<BackendLeague>(`/leagues/${leagueId}`));
    } catch {
      return undefined;
    }
  },

  // Joining a league with an entry fee takes the fee from the wallet in the same step
  joinLeague: async (leagueId: string): Promise<Result> => {
    try {
      const league = await apiFetch<BackendLeague>(`/leagues/${leagueId}`);
      if (!league.code) return { success: false, message: 'This league needs an invite code.' };
      return await joinByCode(league.code);
    } catch (err) {
      return { success: false, message: errorMessage(err, 'Could not join league.') };
    }
  },

  joinLeagueByCode: (code: string): Promise<Result> => joinByCode(code),

  // The creator joins their own league, so a league with an entry fee charges them on creation
  createLeague: async (name: string, entryFee: number, isPrivate: boolean, maxMembers: number): Promise<{ success: true, newLeague: League } | { success: false, message: string }> => {
    try {
      const league = await apiFetch<BackendLeague>('/leagues/', {
        method: 'POST',
        body: { name, is_private: isPrivate, max_members: maxMembers, entry_fee_cents: kshToCents(entryFee) },
      });
      return { success: true, newLeague: toLeague(league) };
    } catch (err) {
      return { success: false, message: errorMessage(err, 'Could not create league.') };
    }
  },

  // ---------------------------------------------------------------- wallet
  getWalletDetails: async (): Promise<{ currentBalance: number }> => {
    const wallet = await apiFetch<{ user_id: number; balance_cents: number }>('/payments/wallet');
    return { currentBalance: centsToKsh(wallet.balance_cents) };
  },

  getTransactions: async (): Promise<Transaction[]> =>
    (await apiFetch<BackendTransaction[]>('/payments/transactions')).map(toTransaction),

  // Sends an M-Pesa prompt to the phone number on the user's profile
  deposit: (amountKsh: number): Promise<Result> =>
    attempt(async () => {
      await apiFetch('/payments/wallet/deposit', {
        method: 'POST',
        body: { amount_cents: kshToCents(amountKsh), idempotency_key: crypto.randomUUID() },
      });
      return 'Deposit started — enter your M-Pesa PIN on your phone to complete it.';
    }, 'Could not start deposit.'),

  // Always paid to the phone number on the user's profile
  withdraw: (amountKsh: number): Promise<Result> =>
    attempt(async () => {
      const res = await apiFetch<{ status: string }>('/payments/wallet/withdraw', {
        method: 'POST',
        body: { amount_cents: kshToCents(amountKsh), idempotency_key: crypto.randomUUID() },
      });
      return res.status === 'AWAITING_APPROVAL'
        ? 'Withdrawal requested. Withdrawals of this size are reviewed before they are sent.'
        : 'Withdrawal requested — it will arrive on your M-Pesa shortly.';
    }, 'Could not start withdrawal.'),

  // ---------------------------------------------------------------- admin: overview
  getAdminDashboardStats: async (): Promise<AdminDashboardStats> => {
    const s = await apiFetch<{ total_users: number; active_leagues: number; house_cents: number; transaction_count: number }>('/admin/dashboard/stats');
    return { totalUsers: s.total_users, activeLeagues: s.active_leagues, houseCut: centsToKsh(s.house_cents), transactionCount: s.transaction_count };
  },

  getSystemHealth: async (): Promise<SystemHealth> => {
    const res = await apiFetch<{ status: 'ok' | 'degraded'; checks: Record<string, { ok: boolean; error?: string; seconds_since_last_run?: number | null }> }>('/admin/health');
    return {
      status: res.status,
      checks: Object.entries(res.checks).map(([name, c]) => ({
        name,
        ok: c.ok,
        detail: c.error ?? (c.seconds_since_last_run != null ? `last run ${Math.round(c.seconds_since_last_run / 60)} min ago` : null),
      })),
    };
  },

  getAuditLogs: async (limit = 20): Promise<AuditLogEntry[]> => {
    const rows = await apiFetch<{ id: number; actor_user_id: number; action: string; target_type: string; target_id: string | null; meta: Record<string, unknown> | null; created_at: string }[]>(`/admin/audit-logs?limit=${limit}`);
    return rows.map(r => ({
      id: String(r.id), actorUserId: String(r.actor_user_id), action: r.action, targetType: r.target_type,
      targetId: r.target_id, meta: r.meta, date: r.created_at,
    }));
  },

  // ---------------------------------------------------------------- admin: users
  getUsers: async (): Promise<AdminUser[]> =>
    (await apiFetch<BackendAdminUser[]>('/admin/users')).map(toAdminUser),

  updateUserStatus: (userId: string, status: UserStatus): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/users/${userId}/suspend?suspend=${status === 'suspended'}`, { method: 'PATCH' });
      return status === 'suspended' ? 'User suspended.' : 'User reinstated.';
    }, 'Could not update this user.'),

  updateUserRole: (userId: string, role: UserRole): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/users/${userId}/role`, { method: 'PATCH', body: { role } });
      return 'Role updated.';
    }, 'Could not change this user’s role.'),

  // ---------------------------------------------------------------- admin: leagues
  getAdminLeagues: async (): Promise<AdminLeague[]> =>
    (await apiFetch<BackendAdminLeague[]>('/admin/leagues')).map(toAdminLeague),

  getAdminLeagueDetails: async (leagueId: string): Promise<AdminLeague | undefined> => {
    try {
      return toAdminLeague(await apiFetch<BackendAdminLeague>(`/admin/leagues/${leagueId}`));
    } catch {
      return undefined;
    }
  },

  // An open league is cancelled and refunded; one in progress is completed on its current standings
  closeLeague: (leagueId: string): Promise<Result> =>
    attempt(async () => {
      const res = await apiFetch<{ status: LeagueStatus }>(`/admin/leagues/${leagueId}/close`, { method: 'POST' });
      return res.status === 'cancelled' ? 'League cancelled and entry fees refunded.' : 'League completed on its current standings.';
    }, 'Could not close this league.'),

  // Winners and amounts are worked out by the backend from the final standings
  approveLeaguePayout: (leagueId: string): Promise<Result> =>
    attempt(async () => {
      const result = await apiFetch<{ amount_cents: number; payouts: unknown[] }>(`/admin/leagues/${leagueId}/payouts`, { method: 'POST' });
      return `Paid out Ksh ${centsToKsh(result.amount_cents).toLocaleString()} to ${result.payouts.length} member(s).`;
    }, 'Could not process payout.'),

  recalculateLeaguePoints: (leagueId: string): Promise<Result> =>
    attempt(async () => {
      const res = await apiFetch<{ members_scored: number }>(`/admin/leagues/${leagueId}/recalculate`, { method: 'POST' });
      return `Standings refreshed from FPL for ${res.members_scored} member(s).`;
    }, 'Could not recalculate standings.'),

  // ---------------------------------------------------------------- admin: money
  getAdminTransactions: async (): Promise<AdminTransaction[]> =>
    (await apiFetch<BackendAdminTransaction[]>('/admin/transactions?limit=200')).map(toAdminTransaction),

  getFinancialSummary: async (): Promise<FinanceSummary> => {
    const s = await apiFetch<{
      deposits_cents: number; withdrawals_cents: number; entry_fees_cents: number; payouts_cents: number;
      house_cents: number; wallets_cents: number; pots_cents: number; pending_withdrawals: number; awaiting_approval: number;
    }>('/admin/transactions/summary');
    return {
      deposits: centsToKsh(s.deposits_cents),
      withdrawals: centsToKsh(s.withdrawals_cents),
      entryFees: centsToKsh(s.entry_fees_cents),
      payouts: centsToKsh(s.payouts_cents),
      houseCut: centsToKsh(s.house_cents),
      walletsTotal: centsToKsh(s.wallets_cents),
      potsTotal: centsToKsh(s.pots_cents),
      pendingWithdrawals: s.pending_withdrawals,
      awaitingApproval: s.awaiting_approval,
    };
  },

  approveWithdrawal: (transactionId: string): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/transactions/withdrawals/${transactionId}/approve`, { method: 'POST' });
      return 'Withdrawal approved and sent to M-Pesa.';
    }, 'Could not approve this withdrawal.'),

  rejectWithdrawal: (transactionId: string, reason: string): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/transactions/withdrawals/${transactionId}/reject`, { method: 'POST', body: { reason } });
      return 'Withdrawal rejected and the funds returned to the user.';
    }, 'Could not reject this withdrawal.'),

  settleWithdrawal: (transactionId: string, outcome: 'paid' | 'refunded', note: string): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/transactions/withdrawals/${transactionId}/settle`, { method: 'POST', body: { outcome, note } });
      return outcome === 'paid'
        ? 'Withdrawal marked as paid.'
        : 'Withdrawal marked as not paid and the funds returned to the user.';
    }, 'Could not settle this withdrawal.'),

  // ---------------------------------------------------------------- admin: content
  getContentPages: async (): Promise<ContentPage[]> =>
    (await apiFetch<BackendContent[]>('/admin/content')).map(toContentPage),

  // Pass an id to update an existing page; omit it to create one
  saveContentPage: async (page: { id?: string; title: string; slug: string; body: string }): Promise<Result> =>
    attempt(async () => {
      if (page.id) {
        await apiFetch(`/admin/content/${page.id}`, { method: 'PATCH', body: { title: page.title, body: page.body } });
      } else {
        await apiFetch('/admin/content', { method: 'POST', body: { title: page.title, slug: page.slug, body: page.body } });
      }
      return 'Saved.';
    }, 'Could not save this page.'),

  deleteContentPage: (id: string): Promise<Result> =>
    attempt(async () => {
      await apiFetch(`/admin/content/${id}`, { method: 'DELETE' });
      return 'Deleted.';
    }, 'Could not delete this page.'),
};
