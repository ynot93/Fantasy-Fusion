from __future__ import annotations
from sqlalchemy import Integer, String, Boolean, DateTime, Enum, Index, func, text
from sqlalchemy.orm import relationship, Mapped, mapped_column
from app.db.leagues.models import league_members
from app.db.database import Base
from app.db.admin.enums import Role, UserStatus

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone_number: Mapped[str | None] = mapped_column(String(12), unique=True, index=True, nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.user, nullable=False)
    status: Mapped[UserStatus] = mapped_column(Enum(UserStatus), default=UserStatus.active, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    # Embedded in every token as `ver`. Bumping it (password reset, suspend,
    # lock) invalidates every token issued before.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)

    kyc_level: Mapped[int] = mapped_column(Integer, default=0)  # optional
    # When the user confirmed they are 18+ and accepted the Terms at signup.
    # Null for accounts created before that checkbox existed.
    terms_accepted_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    leagues_created = relationship("League", back_populates="created_by")
    leagues_joined = relationship("League", secondary=league_members, back_populates="members")
    wallet = relationship('Wallet', back_populates="user", uselist=False)

    # Linked FPL team. Null until the user links one; fpl_verified flips once
    # they've proven ownership by joining the verification league on FPL.
    # Only a *verified* link is exclusive (see __table_args__): linking is by
    # public manager ID, so an unverified claim must not block the real owner.
    fpl_manager_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    fpl_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fpl_verified_at: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_users_fpl_manager_id_verified",
            "fpl_manager_id",
            unique=True,
            postgresql_where=text("fpl_verified"),
            sqlite_where=text("fpl_verified"),
        ),
    )
