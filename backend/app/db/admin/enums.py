# app/db/admin/enums.py
from __future__ import annotations
import enum

class Role(str, enum.Enum):
    user = "user"
    admin = "admin"
    super_admin = "super_admin"

class UserStatus(str, enum.Enum):
    active = "active"
    suspended = "suspended"

class LeagueStatus(str, enum.Enum):
    open = "open"            # accepting members until its first gameweek's deadline
    ongoing = "ongoing"      # locked; standings are being scored
    completed = "completed"  # last gameweek final; ready to pay out (or already paid)
    cancelled = "cancelled"  # never started (too few members); entry fees refunded
