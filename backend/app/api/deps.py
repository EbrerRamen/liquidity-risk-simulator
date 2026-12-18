"""Shared route dependencies: database session, current user, role guards (TECHNICAL_PLAN §2)."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import PermissionDenied, Unauthenticated
from app.core.rbac import ROLE_LABEL, has_role
from app.core.security import InvalidToken, decode_access_token
from app.models import User
from app.models.enums import Role


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    """One session per request. Services commit; anything uncommitted is rolled back on close."""
    with request.app.state.sessionmaker() as session:
        yield session


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DbSession = Annotated[Session, Depends(get_db)]

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /auth/login or /auth/refresh")


def get_current_user(
    db: DbSession,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise Unauthenticated("Sign in to continue.")
    try:
        user_id = decode_access_token(credentials.credentials, settings.jwt_secret.get_secret_value())
    except InvalidToken:
        raise Unauthenticated("Your session has expired or is not valid. Sign in again.") from None
    user = db.get(User, user_id)
    # A deactivated account loses access at once, not when its token expires.
    if user is None or not user.is_active:
        raise Unauthenticated("Your session has expired or is not valid. Sign in again.")
    return user


@dataclass(frozen=True)
class RequireRole:
    """Route guard. The RBAC matrix test finds it on each route to learn the route's minimum role."""

    role: Role

    def __call__(self, user: Annotated[User, Depends(get_current_user)]) -> User:
        if not has_role(user.role, self.role):
            raise PermissionDenied(f"This needs the {ROLE_LABEL[self.role]} role.")
        return user


class Public:
    """Marks a route as open to anyone. Every route carries this or a RequireRole guard."""

    def __call__(self) -> None:
        return None


PUBLIC = Public()

CurrentUser = Annotated[User, Depends(RequireRole(Role.VIEWER))]
AnalystUser = Annotated[User, Depends(RequireRole(Role.RISK_ANALYST))]
AdminUser = Annotated[User, Depends(RequireRole(Role.ADMIN))]
