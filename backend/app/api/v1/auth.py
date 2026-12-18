"""POST /auth/login, /auth/refresh, /auth/logout and GET /auth/me (TECHNICAL_PLAN §4.3, C12).

The access token travels in the response body and lives only in the SPA's
memory. The refresh token is an httpOnly, SameSite=Strict cookie scoped to
/api/v1/auth, so scripts can't read it and other routes never receive it.
"""

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import PUBLIC, CurrentUser, DbSession, SettingsDep
from app.core.config import Settings
from app.core.errors import PermissionDenied, Unauthenticated, problem_response
from app.schemas.auth import LoginRequest, SessionUser, TokenResponse
from app.services import auth as service

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "lrs_refresh"
COOKIE_PATH = "/api/v1/auth"
#: A header a cross-site form can't set: refresh requires it on top of SameSite=Strict (§4.2).
CSRF_HEADER = "X-Requested-With"


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _token_response(issued: service.IssuedTokens, response: Response, settings: Settings) -> TokenResponse:
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=settings.refresh_token_days * 86_400,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
    )
    _no_store(response)
    return TokenResponse(access_token=issued.access_token, expires_in=issued.expires_in, user=SessionUser.of(issued.user))


@router.post("/login", dependencies=[Depends(PUBLIC)])
def login(body: LoginRequest, response: Response, db: DbSession, settings: SettingsDep) -> TokenResponse:
    """Sign in with email and password. Sets the refresh cookie."""
    return _token_response(service.login(db, body.email, body.password, settings), response, settings)


@router.post("/refresh", dependencies=[Depends(PUBLIC)], response_model=TokenResponse)
def refresh(
    request: Request,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    refresh_cookie: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
    csrf: Annotated[str | None, Header(alias=CSRF_HEADER)] = None,
) -> TokenResponse | JSONResponse:
    """Rotate the refresh cookie and issue a new access token. Needs the X-Requested-With header."""
    if not csrf:
        raise PermissionDenied(f"Send the {CSRF_HEADER} header to refresh a session.", slug="csrf", title="Missing request header")
    try:
        issued = service.refresh(db, refresh_cookie, settings)
    except Unauthenticated as e:
        # Built here rather than raised, so the dead cookie is cleared along with the error.
        failed = problem_response(e.status, e.slug, e.title, e.detail, request.url.path)
        failed.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)
        return failed
    return _token_response(issued, response, settings)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(PUBLIC)])
def logout(
    response: Response,
    db: DbSession,
    refresh_cookie: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> None:
    """Revoke the session's refresh token and clear the cookie. Works with an expired access token."""
    service.logout(db, refresh_cookie)
    response.delete_cookie(REFRESH_COOKIE, path=COOKIE_PATH)
    _no_store(response)


@router.get("/me")
def me(user: CurrentUser) -> SessionUser:
    """The signed-in user, with any name or role change since sign-in."""
    return SessionUser.of(user)
