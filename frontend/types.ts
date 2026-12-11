
// The authenticated user, shaped directly after the backend's UserResponse
export interface AuthUser {
  id: string;
  email: string;
  username: string;
  // false until the user opens the confirmation link emailed at signup; required to deposit
  emailVerified: boolean;
  // M-Pesa number (2547XXXXXXXX) deposits are requested from and withdrawals are sent to
  phoneNumber: string | null;
  // null until the user links an FPL team on /link-fpl
  fplManagerId: number | null;
  // true once ownership is proven via the verification league; required for paid leagues
  fplVerified: boolean;
  role: 'user' | 'admin' | 'super_admin';
}

export interface FplTeamPreview {
  managerId: number;
  teamName: string | null;
  managerName: string | null;
  overallPoints: number | null;
}

export interface FplVerificationStatus {
  linked: boolean;
  verified: boolean;
  leagueCode: string | null;
}

export interface Member {
  id: string;
  name: string;
  teamName: string;
  // League score once the league has started; live gameweek points before that
  points: number;
  // Position in the league (ties share a rank); null until the league has been scored
  rank: number | null;
  isCurrentUser?: boolean;
}

export type LeagueStatus = 'open' | 'ongoing' | 'completed' | 'cancelled';

export const LEAGUE_STATUS_LABELS: Record<LeagueStatus, string> = {
  open: 'Open',
  ongoing: 'Ongoing',
  completed: 'Completed',
  cancelled: 'Cancelled',
};

export const LEAGUE_STATUS_COLORS: Record<LeagueStatus, string> = {
  open: 'bg-green-500/20 text-green-300',
  ongoing: 'bg-blue-500/20 text-blue-300',
  completed: 'bg-slate-500/20 text-slate-400',
  cancelled: 'bg-red-500/20 text-red-300',
};

// Share of the pot per finishing place, in percent, e.g. { first: 60, second: 30, third: 10 }
export type PrizeScheme = Record<string, number>;

export interface League {
  id: string;
  // Invite code. Null for a private league the viewer isn't a member of.
  code: string | null;
  name: string;
  status: LeagueStatus;
  entryFee: number;
  maxMembers: number | null;
  memberCount: number;
  // Only populated on the detail view and for the viewer's own leagues
  members: Member[];
  isMember: boolean;
  isPrivate: boolean;
  prizePool: number;
  prizeScheme: PrizeScheme;
  // FPL gameweeks the league is scored over (inclusive)
  startEvent: number | null;
  endEvent: number | null;
}

export interface FplSummary {
    teamName: string;
    overallPoints: number;
    overallRank: number;
    totalPlayers: number;
    gameweekPoints: number;
}

export interface Transaction {
  id: string;
  date: string;
  description: string;
  amount: number;
  type: 'winnings' | 'deposit' | 'withdrawal' | 'entry_fee' | 'house_fee' | 'adjustment';
  status: 'Completed' | 'Pending' | 'Awaiting approval' | 'Failed';
}

// Admin User Management
export type UserStatus = 'active' | 'suspended';
export type UserRole = 'user' | 'admin' | 'super_admin';

export interface AdminUser {
  id: string;
  name: string;
  email: string;
  avatarUrl: string;
  role: UserRole;
  status: UserStatus;
  joinedDate: string;
}

// Admin League Management
export interface AdminLeague {
  id: string;
  code: string;
  name: string;
  creator: {
    id: string;
    name: string;
  } | null;
  entryFee: number;
  participants: number;
  maxParticipants: number | null;
  prizePool: number;
  // The platform's cut of the entry fees collected so far
  houseCut: number;
  prizeScheme: PrizeScheme;
  status: LeagueStatus;
  startEvent: number | null;
  endEvent: number | null;
  // True once the pot has been paid out or refunded - it can't be paid again
  isSettled: boolean;
  members: Member[];
}

// Admin Transactions
export interface AdminTransaction extends Transaction {
  user: {
    id: string;
    name: string;
    email: string;
    avatarUrl: string;
  };
  // Withdrawals: the M-Pesa number the money goes to
  destination: string | null;
  // Failure reason, rejection reason, or the reason given for an adjustment
  note: string | null;
}

export interface FinanceSummary {
  deposits: number;
  withdrawals: number;
  entryFees: number;
  payouts: number;
  houseCut: number;
  walletsTotal: number;
  potsTotal: number;
  pendingWithdrawals: number;
  awaitingApproval: number;
}

export interface AdminDashboardStats {
  totalUsers: number;
  activeLeagues: number;
  houseCut: number;
  transactionCount: number;
}

export interface HealthCheck {
  name: string;
  ok: boolean;
  detail: string | null;
}

export interface SystemHealth {
  status: 'ok' | 'degraded';
  checks: HealthCheck[];
}

export interface AuditLogEntry {
  id: string;
  actorUserId: string;
  action: string;
  targetType: string;
  targetId: string | null;
  meta: Record<string, unknown> | null;
  date: string;
}

// Admin CMS: a page of text addressed by its slug (e.g. "help-withdrawals")
export interface ContentPage {
  id: string;
  title: string;
  slug: string;
  body: string;
  updatedAt: string;
}
