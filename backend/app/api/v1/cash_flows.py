"""Cash-flow endpoints (TECHNICAL_PLAN §4.3, §5.4)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import AdminUser, AnalystUser, CurrentUser, DbSession
from app.schemas import cash_flow as s
from app.schemas.common import Page, VersionOnly
from app.services import cash_flows as service

router = APIRouter(prefix="/cash-flows", tags=["cash flows"])
Filters = Annotated[s.CashFlowFilters, Query()]


@router.get("")
def list_cash_flows(_: CurrentUser, db: DbSession, filters: Filters) -> Page[s.CashFlowItem]:
    return service.list_cash_flows(db, filters)


# Static paths before /{id}.
@router.get("/summary")
def summary(_: CurrentUser, db: DbSession, filters: Filters) -> s.CashFlowSummary:
    """Counts and base-currency totals for the upcoming, overdue and settled views."""
    return service.summary(db, filters)


@router.get("/export.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_csv(user: CurrentUser, db: DbSession, filters: Filters) -> Response:
    return service.export_csv(db, filters, user)


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: s.CashFlowInput, user: AnalystUser, db: DbSession) -> s.CashFlow:
    """Record a manual projected flow (not principal or interest: those come from deals)."""
    return service.create(db, body, user)


@router.get("/{id}")
def get(id: uuid.UUID, user: CurrentUser, db: DbSession) -> s.CashFlow:
    return service.get_cash_flow(db, id, user)


@router.patch("/{id}")
def update(id: uuid.UUID, patch: s.CashFlowPatch, user: AnalystUser, db: DbSession) -> s.CashFlow:
    return service.update(db, id, patch, user)


@router.post("/{id}/settle")
def settle(id: uuid.UUID, body: s.SettleInput, user: AnalystUser, db: DbSession) -> s.CashFlow:
    """Record the actual date and amount. A different amount needs a note."""
    return service.settle(db, id, body, user)


@router.post("/{id}/fail")
def fail(id: uuid.UUID, body: s.FailInput, user: AnalystUser, db: DbSession) -> s.CashFlow:
    return service.fail(db, id, body, user)


@router.post("/{id}/cancel")
def cancel(id: uuid.UUID, body: VersionOnly, user: AnalystUser, db: DbSession) -> s.CashFlow:
    return service.cancel(db, id, body.version, user)


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(id: uuid.UUID, version: Annotated[int, Query()], user: AdminUser, db: DbSession) -> None:
    service.delete(db, id, version, user)
