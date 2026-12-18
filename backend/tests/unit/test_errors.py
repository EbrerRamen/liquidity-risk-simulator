"""problem+json errors, request IDs, security headers and JSON logs (TECHNICAL_PLAN §1.4, §4.1)."""

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

import pytest
from fastapi.testclient import TestClient

from app.core.logging import JsonFormatter
from app.core.request_context import request_id_var

ClientFactory = Callable[..., AbstractContextManager[TestClient]]
UNREACHABLE_DB = "postgresql+psycopg://lrs:lrs@127.0.0.1:1/none"


@pytest.fixture
def client(app_client: ClientFactory) -> Iterator[TestClient]:
    with app_client(database_url=UNREACHABLE_DB) as c:
        app = c.app

        @app.get("/api/v1/boom")  # type: ignore[attr-defined,untyped-decorator]
        def boom() -> None:
            raise RuntimeError("secret internals")

        yield c


def _problem(response: object) -> dict[str, object]:
    assert response.headers["content-type"] == "application/problem+json"  # type: ignore[attr-defined]
    body: dict[str, object] = response.json()  # type: ignore[attr-defined]
    assert body["request_id"] == response.headers["x-request-id"]  # type: ignore[attr-defined]
    return body


def test_unknown_routes_are_problem_404s(client: TestClient) -> None:
    response = client.get("/api/v1/nowhere")
    assert response.status_code == 404
    body = _problem(response)
    assert body["type"] == "https://lrs.local/problems/not-found"
    assert body["instance"] == "/api/v1/nowhere"


def test_wrong_method_is_a_problem_405(client: TestClient) -> None:
    response = client.delete("/api/v1/health")
    assert response.status_code == 405
    assert _problem(response)["type"] == "https://lrs.local/problems/method-not-allowed"


def test_validation_errors_name_each_field(client: TestClient) -> None:
    response = client.post("/api/v1/auth/login", json={"email": "a@b.c"})
    assert response.status_code == 422
    body = _problem(response)
    assert body["type"] == "https://lrs.local/problems/validation"
    assert body["errors"] == [{"field": "password", "message": "Field required"}]


def test_unexpected_errors_hide_internals(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="lrs.errors"):
        response = client.get("/api/v1/boom")
    assert response.status_code == 500
    body = _problem(response)
    assert body["type"] == "https://lrs.local/problems/internal"
    assert "secret internals" not in response.text
    # ...but the log has the stack trace, under the same request ID.
    assert any("secret internals" in (r.exc_text or "") or r.exc_info for r in caplog.records)


def test_a_well_formed_request_id_is_kept(client: TestClient) -> None:
    assert client.get("/api/v1/health", headers={"X-Request-ID": "proxy-1234abcd"}).headers["x-request-id"] == "proxy-1234abcd"


@pytest.mark.parametrize("incoming", ["short", "has spaces in it!", "x" * 65])
def test_a_malformed_request_id_is_replaced(client: TestClient, incoming: str) -> None:
    returned = client.get("/api/v1/health", headers={"X-Request-ID": incoming}).headers["x-request-id"]
    assert returned != incoming
    assert len(returned) == 32


def test_responses_carry_security_headers(client: TestClient) -> None:
    headers = client.get("/api/v1/health").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"


def test_logs_are_json_with_the_request_id() -> None:
    token = request_id_var.set("req-0001-abcd")
    try:
        record = logging.LogRecord("lrs.test", logging.INFO, __file__, 1, "Settled %s", ("CF-1",), None)
        record.status = 200
        line = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert line["message"] == "Settled CF-1"
    assert line["request_id"] == "req-0001-abcd"
    assert line["status"] == 200
    assert line["level"] == "INFO"
