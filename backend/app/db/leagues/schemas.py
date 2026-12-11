from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional


class LeagueCreate(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    is_private: bool = False
    max_members: Optional[int] = Field(default=None, ge=2, le=10_000)
    entry_fee_cents: int = Field(default=0, ge=0, le=10_000_000)
    # FPL gameweeks to score over. Default: from the next gameweek to the end of the season.
    start_event: Optional[int] = Field(default=None, ge=1, le=38)
    end_event: Optional[int] = Field(default=None, ge=1, le=38)

class LeagueJoin(BaseModel):
    code: str = Field(min_length=1, max_length=32)

class LeagueMemberResponse(BaseModel):
    """What one member sees of another. Deliberately no email address."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    fpl_manager_id: Optional[int] = None
    fpl_verified: bool = False
    name: Optional[str] = None
    team_name: Optional[str] = None
    # League score once it has started; current-gameweek points before that
    points: Optional[int] = None
    rank: Optional[int] = None

class LeagueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    # Invite code. Null for a private league the caller isn't a member of.
    code: Optional[str] = None
    created_by_id: int
    status: str
    is_private: bool
    max_members: Optional[int] = None
    entry_fee_cents: int
    prize_pool_cents: int = 0
    prize_scheme: dict = {}
    start_event: Optional[int] = None
    end_event: Optional[int] = None
    member_count: int = 0
    is_member: bool = False
    members: List[LeagueMemberResponse] = []
