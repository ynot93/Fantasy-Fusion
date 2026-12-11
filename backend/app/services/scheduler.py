"""Background loop that keeps leagues and deposits moving without anyone clicking.

One asyncio task, started from the app's lifespan. With several API processes,
a Postgres advisory lock makes sure only one of them does each run.
"""
from __future__ import annotations
import asyncio
import logging
import time

from sqlalchemy import text

from app.api import deps_fpl
from app.db.database import AsyncSessionLocal
from app.services import league_engine

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 600
_ADVISORY_LOCK_KEY = 7_316_001  # arbitrary; just has to be unique within this database

_task: asyncio.Task | None = None
last_run_at: float | None = None
last_summary: dict | None = None


def is_running() -> bool:
    return _task is not None and not _task.done()


async def run_once() -> dict | None:
    """Do one pass. Returns None if another process holds the lock."""
    global last_run_at, last_summary
    from app.api.routes.payments import get_payments_service

    async with AsyncSessionLocal() as db:
        is_postgres = db.bind.dialect.name == "postgresql"
        if is_postgres:
            got = (await db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _ADVISORY_LOCK_KEY})).scalar()
            await db.commit()
            if not got:
                return None
        try:
            summary = await league_engine.run_lifecycle(db, deps_fpl.get_fpl_adapter())
            summary["deposits_settled"] = await get_payments_service().reconcile_pending_deposits(db)
        finally:
            if is_postgres:
                await db.rollback()
                await db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _ADVISORY_LOCK_KEY})
                await db.commit()
    last_run_at, last_summary = time.time(), summary
    return summary


async def _loop() -> None:
    while True:
        try:
            summary = await run_once()
            if summary and any(summary.values()):
                logger.info("Scheduler run: %s", summary)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Scheduler run failed")
        await asyncio.sleep(INTERVAL_SECONDS)


def start() -> None:
    global _task
    if not is_running():
        _task = asyncio.create_task(_loop(), name="fantasy-fusion-scheduler")


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
        _task = None
