from sqlalchemy import Column, Integer, String, ForeignKey, Table, Enum, Boolean, JSON, DateTime, func
from app.db.admin.enums import LeagueStatus
from sqlalchemy.orm import relationship, Mapped, mapped_column
from app.db.database import Base

# Association table for many-to-many relationship between User and League
league_members = Table(
    "league_members",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("league_id", Integer, ForeignKey("leagues.id", ondelete="CASCADE"), primary_key=True),
    # The FPL team the member joined with. The league is scored from this, never
    # from users.fpl_manager_id: re-linking a different team mid-league must not
    # change whose points count.
    Column("fpl_manager_id", Integer, nullable=True),
)

DEFAULT_PRIZE_SCHEME = {"first": 60, "second": 30, "third": 10}  # % of the pot


class League(Base):
    __tablename__ = "leagues"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)

    status: Mapped[LeagueStatus] = mapped_column(Enum(LeagueStatus), default=LeagueStatus.open, nullable=False)
    entry_fee_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prize_scheme: Mapped[dict] = mapped_column(JSON, default=lambda: dict(DEFAULT_PRIZE_SCHEME))
    official: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_members: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # FPL gameweeks (event ids) this league is scored over, inclusive. Members
    # can join until start_event's deadline; the league completes once
    # end_event's points are final.
    start_event: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_event: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Set when the pot has been paid out (or refunded) - a league pays once.
    settled_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by = relationship("User", back_populates="leagues_created")
    members = relationship("User", secondary=league_members, lazy="selectin", back_populates="leagues_joined")


class LeagueStanding(Base):
    """One row per league member: their score over the league's gameweeks,
    refreshed from FPL by the league engine (app/services/league_engine.py)."""
    __tablename__ = "league_standings"

    league_id: Mapped[int] = mapped_column(ForeignKey("leagues.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # Net of transfer hits, summed over start_event..end_event
    points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 1 = leader. Tied members share a rank.
    rank: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # Last gameweek included in `points`
    through_event: Mapped[int | None] = mapped_column(Integer, nullable=True)
    team_name: Mapped[str | None] = mapped_column(String(120))
    manager_name: Mapped[str | None] = mapped_column(String(120))
    updated_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
