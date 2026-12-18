"""GET /system/info for every user; GET and PATCH /system/settings for admins (TECHNICAL_PLAN §4.3)."""

from fastapi import APIRouter

from app.api.deps import AdminUser, CurrentUser, DbSession
from app.schemas.system import AppSettingsOut, AppSettingsPatch, SystemInfo
from app.services import system as service

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/info")
def info(_: CurrentUser, db: DbSession) -> SystemInfo:
    """Version, business date, base currency and feature flags for the top bar."""
    return service.info(db)


@router.get("/settings")
def get_settings(_: AdminUser, db: DbSession) -> AppSettingsOut:
    return service.get_settings(db)


@router.patch("/settings")
def update_settings(patch: AppSettingsPatch, user: AdminUser, db: DbSession) -> AppSettingsOut:
    """Change the business date, minimum buffer or facilities default. Audited."""
    return service.update_settings(db, patch, user)
