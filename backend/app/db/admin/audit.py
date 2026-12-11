# app/db/admin/audit.py
from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.admin.models import AuditLog


def record_audit(
    db: AsyncSession,
    *,
    actor_user_id: int,
    action: str,
    target_type: str,
    target_id: int | str | None = None,
    meta: dict | None = None,
) -> AuditLog:
    """Add an audit row to the current transaction. It is committed together
    with the change it describes, so neither can exist without the other.
    Call this from every admin action that changes anything."""
    entry = AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        meta=meta,
    )
    db.add(entry)
    return entry
