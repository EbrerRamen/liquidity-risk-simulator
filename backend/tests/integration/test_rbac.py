"""The RBAC matrix (M2.3 exit criterion, TECHNICAL_PLAN §4.2).

EXPECTED below is the specification: the minimum role for every /api/v1
route, written down from §4.2. The tests check that

- every published route has a line in EXPECTED (a new route fails until it gets one);
- the guard in the code matches its line (weakening a guard fails);
- requests behave accordingly: no token gets 401, every role below the
  minimum gets 403, and the minimum role gets through.
"""

import re
import uuid
from collections.abc import Callable, Iterable, Iterator

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import BaseRoute

from app.api.deps import Public, RequireRole
from app.api.v1.router import api_router
from app.core.config import Settings
from app.core.rbac import ROLE_RANK
from app.main import API_PREFIX, create_app
from app.models import User
from app.models.enums import Role
from tests.conftest import UserFactory

pytestmark = pytest.mark.integration

Access = Role | None  # None: public

V, A, ADMIN = Role.VIEWER, Role.RISK_ANALYST, Role.ADMIN

EXPECTED: dict[tuple[str, str], Access] = {
    ("GET", "/api/v1/health"): None,
    ("GET", "/api/v1/health/ready"): None,
    ("POST", "/api/v1/auth/login"): None,
    ("POST", "/api/v1/auth/refresh"): None,  # needs the refresh cookie instead
    ("POST", "/api/v1/auth/logout"): None,  # works with an expired access token
    ("GET", "/api/v1/auth/me"): V,
    ("GET", "/api/v1/system/info"): V,
    ("GET", "/api/v1/system/settings"): ADMIN,
    ("PATCH", "/api/v1/system/settings"): ADMIN,
    # Dashboard (§4.3): everyone reads.
    ("GET", "/api/v1/dashboard/kpis"): V,
    ("GET", "/api/v1/dashboard/cash-flow-projection"): V,
    ("GET", "/api/v1/dashboard/liquidity-history"): V,
    ("GET", "/api/v1/dashboard/inflows-outflows"): V,
    ("GET", "/api/v1/dashboard/maturity-schedule"): V,
    ("GET", "/api/v1/dashboard/currency-distribution"): V,
    ("GET", "/api/v1/dashboard/counterparty-concentration"): V,
    ("GET", "/api/v1/dashboard/risk-distribution"): V,
    ("GET", "/api/v1/dashboard/upcoming-maturities"): V,
    ("GET", "/api/v1/dashboard/findings"): V,
    # Master data (§4.2): everyone reads and exports, analysts edit, admins hard-delete.
    ("GET", "/api/v1/counterparties"): V,
    ("GET", "/api/v1/counterparties/export.csv"): V,
    ("POST", "/api/v1/counterparties"): A,
    ("GET", "/api/v1/counterparties/{id}"): V,
    ("GET", "/api/v1/counterparties/{id}/summary"): V,
    ("GET", "/api/v1/counterparties/{id}/rating-history"): V,
    ("PATCH", "/api/v1/counterparties/{id}"): A,
    ("DELETE", "/api/v1/counterparties/{id}"): ADMIN,
    ("GET", "/api/v1/deals"): V,
    ("GET", "/api/v1/deals/summary"): V,
    ("GET", "/api/v1/deals/export.csv"): V,
    ("POST", "/api/v1/deals/preview-schedule"): A,
    ("POST", "/api/v1/deals"): A,
    ("GET", "/api/v1/deals/{id}"): V,
    ("GET", "/api/v1/deals/{id}/cash-flows"): V,
    ("PATCH", "/api/v1/deals/{id}"): A,
    ("POST", "/api/v1/deals/{id}/cancel"): A,
    ("DELETE", "/api/v1/deals/{id}"): ADMIN,
    ("GET", "/api/v1/cash-flows"): V,
    ("GET", "/api/v1/cash-flows/summary"): V,
    ("GET", "/api/v1/cash-flows/export.csv"): V,
    ("POST", "/api/v1/cash-flows"): A,
    ("GET", "/api/v1/cash-flows/{id}"): V,
    ("PATCH", "/api/v1/cash-flows/{id}"): A,
    ("POST", "/api/v1/cash-flows/{id}/settle"): A,
    ("POST", "/api/v1/cash-flows/{id}/fail"): A,
    ("POST", "/api/v1/cash-flows/{id}/cancel"): A,
    ("DELETE", "/api/v1/cash-flows/{id}"): ADMIN,
    ("GET", "/api/v1/funding-sources"): V,
    ("GET", "/api/v1/funding-sources/summary"): V,
    ("GET", "/api/v1/funding-sources/export.csv"): V,
    ("POST", "/api/v1/funding-sources"): A,
    ("GET", "/api/v1/funding-sources/{id}"): V,
    ("PATCH", "/api/v1/funding-sources/{id}"): A,
    ("DELETE", "/api/v1/funding-sources/{id}"): ADMIN,
    ("GET", "/api/v1/liquid-assets"): V,
    ("GET", "/api/v1/liquid-assets/summary"): V,
    ("GET", "/api/v1/liquid-assets/export.csv"): V,
    ("POST", "/api/v1/liquid-assets"): A,
    ("GET", "/api/v1/liquid-assets/{id}"): V,
    ("PATCH", "/api/v1/liquid-assets/{id}"): A,
    ("DELETE", "/api/v1/liquid-assets/{id}"): ADMIN,
    ("GET", "/api/v1/cash-accounts"): V,
    ("GET", "/api/v1/cash-accounts/export.csv"): V,
    ("POST", "/api/v1/cash-accounts"): A,
    ("GET", "/api/v1/cash-accounts/{id}"): V,
    ("PATCH", "/api/v1/cash-accounts/{id}"): A,
    ("DELETE", "/api/v1/cash-accounts/{id}"): ADMIN,
    ("GET", "/api/v1/currency-exposures"): V,
    ("GET", "/api/v1/currency-exposures/summary"): V,
    ("GET", "/api/v1/currency-exposures/export.csv"): V,
    ("POST", "/api/v1/currency-exposures"): A,
    ("GET", "/api/v1/currency-exposures/{id}"): V,
    ("PATCH", "/api/v1/currency-exposures/{id}"): A,
    # Closing a manual FX position is routine analyst work, not destroying master data.
    ("DELETE", "/api/v1/currency-exposures/{id}"): A,
    ("GET", "/api/v1/fx-rates"): V,
    ("GET", "/api/v1/fx-rates/latest"): V,
    ("POST", "/api/v1/fx-rates"): A,
    ("DELETE", "/api/v1/fx-rates/{id}"): ADMIN,
    ("GET", "/api/v1/currencies"): V,
    ("GET", "/api/v1/countries"): V,
    # Users, the audit log and settings are admin-only (§4.2).
    ("GET", "/api/v1/users"): ADMIN,
    ("POST", "/api/v1/users"): ADMIN,
    ("GET", "/api/v1/users/{id}"): ADMIN,
    ("PATCH", "/api/v1/users/{id}"): ADMIN,
    ("GET", "/api/v1/audit-logs"): ADMIN,
}

#: Public routes that refuse a bare request for reasons other than roles.
NEEDS_SESSION = {("POST", "/api/v1/auth/refresh")}


def _guards(dependant: Dependant) -> Iterator[object]:
    for sub in dependant.dependencies:
        yield sub.call
        yield from _guards(sub)


def _access(route: APIRoute) -> Access | str:
    calls = list(_guards(route.dependant))
    roles = [c.role for c in calls if isinstance(c, RequireRole)]
    if roles:
        return max(roles, key=ROLE_RANK.__getitem__)
    if any(isinstance(c, Public) for c in calls):
        return None
    return "undeclared"


def _walk(routes: Iterable[BaseRoute]) -> Iterator[APIRoute]:
    """Every APIRoute under a router. Recent FastAPI keeps included routers nested rather than flattened."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif (inner := getattr(route, "original_router", None)) is not None:
            yield from _walk(inner.routes)


def _routes() -> list[tuple[str, str, Access | str]]:
    # Our routers carry their own prefixes, and only API_PREFIX is added on inclusion.
    return sorted((method, API_PREFIX + route.path, _access(route)) for route in _walk(api_router.routes) for method in route.methods or ())


ROUTES = _routes()


def test_the_matrix_covers_every_published_route() -> None:
    """If the walk above ever misses a route, the matrix would pass vacuously. The OpenAPI schema is the reference."""
    schema = create_app(Settings(app_env="test")).openapi()["paths"]
    published = sorted((method.upper(), path) for path, ops in schema.items() if path.startswith(API_PREFIX) for method in ops)
    assert published, "no routes published"
    assert [(m, p) for m, p, _ in ROUTES] == published


def _url(path: str) -> str:
    return re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


def test_every_route_declares_its_access() -> None:
    assert [f"{m} {p}" for m, p, access in ROUTES if access == "undeclared"] == []


def test_every_route_is_in_the_specification() -> None:
    assert sorted(f"{m} {p}" for m, p, _ in ROUTES if (m, p) not in EXPECTED) == [], "add the new route to EXPECTED"
    assert sorted(f"{m} {p}" for m, p in EXPECTED if (m, p) not in {(m2, p2) for m2, p2, _ in ROUTES}) == [], (
        "EXPECTED lists a route that no longer exists"
    )


@pytest.mark.parametrize(("method", "path", "declared"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_guards_match_the_specification(method: str, path: str, declared: Access | str) -> None:
    assert declared == EXPECTED.get((method, path), "missing"), (
        f"{method} {path} is guarded for {declared}, the specification says {EXPECTED.get((method, path))}"
    )


@pytest.mark.parametrize(("method", "path"), sorted(EXPECTED), ids=[f"{m} {p}" for m, p in sorted(EXPECTED)])
def test_rbac_matrix(
    api: TestClient, make_user: UserFactory, auth_headers: Callable[[User], dict[str, str]], method: str, path: str
) -> None:
    access = EXPECTED[(method, path)]
    url = _url(path)
    if access is None:
        response = api.request(method, url)
        if (method, path) not in NEEDS_SESSION:
            assert response.status_code not in (401, 403), f"public route refused: {response.text}"
        return

    assert api.request(method, url).status_code == 401, "no token must be 401"
    for role in Role:
        response = api.request(method, url, headers=auth_headers(make_user(role)))
        if ROLE_RANK[role] < ROLE_RANK[access]:
            assert response.status_code == 403, f"{role} must be refused"
        else:
            assert response.status_code not in (401, 403), f"{role} must be allowed: {response.text}"
