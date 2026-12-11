import logging
from contextlib import asynccontextmanager

import aiohttp
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import text

import app.api.deps_fpl as deps_fpl_module
from app.api.routes import auth, leagues, payments, mpesa, fpl, app_config
from app.api.routes.admin import users as admin_users, leagues as admin_leagues, transactions as admin_tx, content as admin_content, settings as admin_settings, system as admin_system
from app.core.config import settings
from app.db.database import AsyncSessionLocal
from app.services import scheduler
from app.services.fpl_adapter import FPLAdapter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

IS_PRODUCTION = settings.ENVIRONMENT == "production"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup
    session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
    adapter = FPLAdapter(session)
    deps_fpl_module._fpl_adapter = adapter   # wire into dependency module
    try:
        await adapter.bootstrap_static(ttl=600)
    except Exception:
        # don't crash entire app if FPL is momentarily unreachable
        pass
    if settings.ENABLE_SCHEDULER:
        scheduler.start()
    yield
    # shutdown
    await scheduler.stop()
    try:
        await adapter._session.close()
    except Exception:
        pass
    deps_fpl_module._fpl_adapter = None


app = FastAPI(
    title="Fantasy Fusion",
    lifespan=lifespan,
    # The interactive docs describe every route, including admin ones - not for the public internet
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # API responses carry balances and personal data: never cache them
    response.headers.setdefault("Cache-Control", "no-store")
    if settings.ENVIRONMENT != "development":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


if settings.ALLOWED_HOSTS != ["*"]:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.ALLOWED_HOSTS)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    # Auth is a bearer header, not a cookie, so the browser never needs to send credentials
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Liveness/readiness probe for the host platform: is the API up and can it reach its database."""
    async with AsyncSessionLocal() as db:
        await db.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(leagues.router, prefix="/leagues", tags=["leagues"])
app.include_router(payments.router, prefix="/payments", tags=["payments"])
app.include_router(mpesa.router, prefix="/mpesa", tags=["mpesa"], include_in_schema=False)
app.include_router(fpl.router, prefix="/fpl", tags=["fpl Fantasy Premier League Data"])
app.include_router(app_config.router, prefix="/app", tags=["app"])
app.include_router(admin_content.public_router)
app.include_router(admin_users.router)
app.include_router(admin_leagues.router)
app.include_router(admin_tx.router)
app.include_router(admin_content.router)
app.include_router(admin_settings.router)
app.include_router(admin_system.router)
