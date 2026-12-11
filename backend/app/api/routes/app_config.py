from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import settings

router = APIRouter()


class AppConfigResponse(BaseModel):
    min_version_ios: str | None
    min_version_android: str | None
    latest_version_android: str | None
    android_apk_url: str | None


@router.get("/config", response_model=AppConfigResponse)
async def get_app_config():
    """What the mobile apps read on launch. An installed app can't be force-updated
    (the Android APK is downloaded from our own site, not a store), so a build older
    than the minimum shows an "update required" screen instead of calling an API it
    no longer matches. Null means no restriction."""
    return AppConfigResponse(
        min_version_ios=settings.APP_MIN_VERSION_IOS,
        min_version_android=settings.APP_MIN_VERSION_ANDROID,
        latest_version_android=settings.APP_LATEST_VERSION_ANDROID,
        android_apk_url=settings.APP_ANDROID_APK_URL,
    )
