# app/db/admin/schemas.py
from pydantic import BaseModel, EmailStr, ConfigDict, Field, field_validator
from typing import Optional, List, Dict, Annotated, Literal
from datetime import datetime
from app.db.admin.enums import Role, UserStatus, LeagueStatus
from app.db.leagues.schemas import LeagueMemberResponse

class AdminUserBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    email: EmailStr
    role: Role
    status: UserStatus
    is_locked: bool
    created_at: datetime

class AdminUserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    status: Optional[UserStatus] = None
    is_locked: Optional[bool] = None

class AdminChangeRole(BaseModel):
    role: Role

class AdminAdjustBalance(BaseModel):
    delta_cents: Annotated[int, Field(strict=True, ge=-1_000_000, le=1_000_000)]
    reason: str = Field(min_length=5, max_length=200)

    @field_validator("delta_cents")
    @classmethod
    def _non_zero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("delta_cents must not be zero")
        return v

class AdminUserDetail(AdminUserBase):
    kyc_level: int | None = None
    email_verified: bool = False
    phone_number: Optional[str] = None
    fpl_manager_id: Optional[int] = None
    fpl_verified: bool = False
    last_login_at: Optional[datetime] = None
    balance_cents: int = 0

# Leagues
class AdminLeagueCreator(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str

def _validate_prize_scheme(v: Dict[str, int] | None) -> Dict[str, int] | None:
    if v is None:
        return v
    allowed = {"first", "second", "third", "fourth", "fifth"}
    if not v or set(v) - allowed:
        raise ValueError(f"prize_scheme keys must be among {sorted(allowed)}")
    if any(p < 0 for p in v.values()) or sum(v.values()) != 100:
        raise ValueError("prize_scheme percentages must be non-negative and add up to 100")
    return v

class AdminLeagueBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    code: str
    created_by_id: int
    is_private: bool
    max_members: Optional[int] = None
    status: LeagueStatus
    entry_fee_cents: int
    prize_pool_cents: int = 0
    house_cents: int = 0
    participant_count: int = 0
    prize_scheme: Dict[str,int]
    official: bool
    start_event: Optional[int] = None
    end_event: Optional[int] = None
    settled_at: Optional[datetime] = None
    creator: Optional[AdminLeagueCreator] = None

class AdminLeagueDetail(AdminLeagueBase):
    members: List[LeagueMemberResponse] = []

class AdminLeagueCreate(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    entry_fee_cents: int = Field(default=0, ge=0, le=10_000_000)
    prize_scheme: Dict[str,int] = {"first":70,"second":20,"third":10}
    official: bool = False
    start_event: Optional[int] = Field(default=None, ge=1, le=38)
    end_event: Optional[int] = Field(default=None, ge=1, le=38)

    _check_scheme = field_validator("prize_scheme")(_validate_prize_scheme)

class AdminLeagueUpdate(BaseModel):
    """Status is not editable here: leagues move open -> ongoing -> completed on
    the FPL calendar (or via /close). Money terms can only change before anyone
    else has paid in - the route enforces that."""
    name: Optional[str] = Field(default=None, min_length=3, max_length=120)
    entry_fee_cents: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    prize_scheme: Optional[Dict[str,int]] = None
    official: Optional[bool] = None

    _check_scheme = field_validator("prize_scheme")(_validate_prize_scheme)

class AdminPayoutLine(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    winner_user_id: int
    amount_cents: int

class AdminPayoutResult(BaseModel):
    amount_cents: int
    payouts: List[AdminPayoutLine]

# Transactions
class AdminTransactionUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    email: EmailStr

class AdminTransaction(BaseModel):
    id: int
    user: AdminTransactionUser
    league_id: Optional[int] = None
    type: str
    provider: Optional[str] = None
    amount_cents: int
    currency: str
    status: str
    destination: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime

class AdminRejectWithdrawal(BaseModel):
    reason: str = Field(min_length=5, max_length=200)

class AdminSettleWithdrawal(BaseModel):
    """What the admin found on M-Pesa for a withdrawal whose result never came."""
    outcome: Literal["paid", "refunded"]
    note: str = Field(min_length=5, max_length=200)

class AdminFinanceSummary(BaseModel):
    deposits_cents: int
    withdrawals_cents: int
    entry_fees_cents: int
    payouts_cents: int
    house_cents: int
    wallets_cents: int
    pots_cents: int
    pending_withdrawals: int
    awaiting_approval: int

class AdminDashboardStats(BaseModel):
    total_users: int
    active_leagues: int
    house_cents: int
    transaction_count: int

# Content
class ContentIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=200, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    body: str = Field(max_length=50_000)

class ContentUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    body: Optional[str] = Field(default=None, max_length=50_000)

class ContentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    slug: str
    body: str
    updated_at: datetime

# Audit
class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor_user_id: int
    action: str
    target_type: str
    target_id: Optional[str] = None
    meta: Optional[dict] = None
    created_at: datetime

# Settings
class SettingKV(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: dict
