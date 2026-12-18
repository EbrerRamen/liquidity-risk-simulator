"""Domain errors and RFC 9457 problem+json responses (TECHNICAL_PLAN §1.4, §4.1).

Problem types match the ones the frontend already handles, e.g.
`https://lrs.local/problems/conflict`.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_context import current_request_id

PROBLEM_BASE = "https://lrs.local/problems/"
PROBLEM_MEDIA_TYPE = "application/problem+json"


class FieldError(BaseModel):
    field: str
    message: str


class Problem(BaseModel):
    """The error body every endpoint returns."""

    type: str
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[FieldError] | None = None
    locked_until: str | None = None


class AppError(Exception):
    """Base for errors services raise on purpose. Each maps to one problem type."""

    status = 400
    slug = "bad-request"
    title = "Bad request"

    def __init__(
        self, detail: str, *, errors: list[FieldError] | None = None, slug: str | None = None, title: str | None = None, **extra: Any
    ):
        super().__init__(detail)
        self.detail = detail
        self.errors = errors
        self.extra = extra
        if slug:
            self.slug = slug
        if title:
            self.title = title


class Unauthenticated(AppError):
    status, slug, title = 401, "unauthenticated", "Not signed in"


class PermissionDenied(AppError):
    status, slug, title = 403, "forbidden", "Not allowed"


class NotFound(AppError):
    status, slug, title = 404, "not-found", "Not found"


class Conflict(AppError):
    status, slug, title = 409, "conflict", "Changed by someone else"


class ValidationFailed(AppError):
    status, slug, title = 422, "validation", "Validation failed"


class AccountLocked(AppError):
    status, slug, title = 423, "account-locked", "Account locked"


class CalculationError(AppError):
    status, slug, title = 422, "calculation", "Calculation failed"


def problem_response(status: int, slug: str, title: str, detail: str | None, instance: str | None, **extra: Any) -> JSONResponse:
    body = Problem(
        type=PROBLEM_BASE + slug,
        title=title,
        status=status,
        detail=detail,
        instance=instance,
        request_id=current_request_id(),
        **extra,
    )
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), status_code=status, media_type=PROBLEM_MEDIA_TYPE)


def internal_error_response(instance: str) -> JSONResponse:
    """Unexpected failures: no internals in the body. The log has the stack trace under the same request ID."""
    return problem_response(
        500, "internal", "Something went wrong", "An unexpected error occurred. Quote the request ID if you report it.", instance
    )


async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return problem_response(exc.status, exc.slug, exc.title, exc.detail, request.url.path, errors=exc.errors, **exc.extra)


def _field_name(loc: tuple[Any, ...]) -> str:
    # ("body", "email") → "email"; ("query", "page") → "page"; nested fields keep their path.
    parts = [str(p) for p in loc[1:]] if loc and loc[0] in {"body", "query", "path", "header", "cookie"} else [str(p) for p in loc]
    return ".".join(parts) or "body"


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [FieldError(field=_field_name(tuple(e["loc"])), message=e["msg"]) for e in exc.errors()]
    detail = "; ".join(f"{e.field}: {e.message}" for e in errors)
    return problem_response(422, "validation", "Validation failed", detail, request.url.path, errors=errors)


_HTTP_SLUGS = {404: ("not-found", "Not found"), 405: ("method-not-allowed", "Method not allowed")}


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    slug, title = _HTTP_SLUGS.get(exc.status_code, ("http-error", "Request failed"))
    detail = "No endpoint matches this address." if exc.status_code == 404 else str(exc.detail)
    response = problem_response(exc.status_code, slug, title, detail, request.url.path)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)


#: OpenAPI: the problem body for the errors every protected route can return.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem, "content": {PROBLEM_MEDIA_TYPE: {}}, "description": description}
    for status, description in [(401, "Not signed in"), (403, "Role not allowed"), (422, "Validation failed")]
}
