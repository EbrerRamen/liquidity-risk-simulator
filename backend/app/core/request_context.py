"""Per-request context: request ID, client IP, security headers and the last-resort 500 (TECHNICAL_PLAN §1.4).

A plain ASGI middleware rather than BaseHTTPMiddleware, so it sits around the
whole app: every response, including an unexpected 500, carries X-Request-ID.
"""

import ipaddress
import logging
import re
import time
import uuid
from contextvars import ContextVar

from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_INCOMING_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
client_ip_var: ContextVar[str | None] = ContextVar("client_ip", default=None)

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
]

access_log = logging.getLogger("lrs.access")
error_log = logging.getLogger("lrs.errors")


def current_request_id() -> str | None:
    return request_id_var.get()


def current_client_ip() -> str | None:
    return client_ip_var.get()


def _request_id(scope: Scope) -> str:
    """Keep a well-formed ID from a proxy or client, so logs can be joined across hops; otherwise make one."""
    for name, value in scope.get("headers", []):
        if name == b"x-request-id":
            incoming: str = value.decode("latin-1")
            if _VALID_INCOMING_ID.match(incoming):
                return incoming
    return uuid.uuid4().hex


def _client_ip(scope: Scope) -> str | None:
    client = scope.get("client")
    if not client:
        return None
    try:
        return str(ipaddress.ip_address(client[0]))
    except ValueError:
        return None  # e.g. the test client's "testclient"


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id(scope)
        rid_token = request_id_var.set(request_id)
        ip_token = client_ip_var.set(_client_ip(scope))
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.lower().encode(), request_id.encode()))
                headers.extend(SECURITY_HEADERS)
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Anything the exception handlers didn't turn into a problem response.
            error_log.exception("Unhandled error on %s %s", scope["method"], scope["path"])
            if response_started:
                raise
            from app.core.errors import internal_error_response  # avoid an import cycle

            await internal_error_response(scope["path"])(scope, receive, send_with_headers)
        finally:
            access_log.info(
                "%s %s %s",
                scope["method"],
                scope["path"],
                status,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(rid_token)
            client_ip_var.reset(ip_token)
