"""Money-market deal endpoints (TECHNICAL_PLAN §4.3, §5.3)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import AdminUser, AnalystUser, CurrentUser, DbSession
from app.schemas import deal as s
from app.schemas.cash_flow import CashFlowItem
from app.schemas.common import Page, VersionOnly
from app.services import deals as service

router = APIRouter(prefix="/deals", tags=["deals"])
Filters = Annotated[s.DealFilters, Query()]


@router.get("")
def list_deals(_: CurrentUser, db: DbSession, filters: Filters) -> Page[s.DealItem]:
    return service.list_deals(db, filters)


# Static paths before /{id}.
@router.get("/summary")
def summary(_: CurrentUser, db: DbSession, filters: Filters) -> s.DealSummary:
    """Live deals in the filter: count, principal borrowed and lent in the base currency, next maturity."""
    return service.summary(db, filters)


@router.get("/export.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_csv(user: CurrentUser, db: DbSession, filters: Filters) -> Response:
    return service.export_csv(db, filters, user)


@router.post("/preview-schedule")
def preview_schedule(body: s.DealInput, _: AnalystUser, db: DbSession) -> s.SchedulePreview:
    """The schedule a draft deal would get. Nothing is saved."""
    return service.preview(db, body)


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: s.DealInput, user: AnalystUser, db: DbSession) -> s.Deal:
    """Book a deal and generate its cash-flow schedule."""
    return service.create(db, body, user)


@router.get("/{id}")
def get(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.Deal:
    return service.get_deal(db, id)


@router.get("/{id}/cash-flows")
def cash_flows(id: uuid.UUID, _: CurrentUser, db: DbSession) -> list[CashFlowItem]:
    return service.deal_cash_flows(db, id)


@router.patch("/{id}")
def amend(id: uuid.UUID, patch: s.DealPatch, user: AnalystUser, db: DbSession) -> s.Deal:
    """Change the terms while no flow has settled. The projected schedule is regenerated."""
    return service.amend(db, id, patch, user)


@router.post("/{id}/cancel")
def cancel(id: uuid.UUID, body: VersionOnly, user: AnalystUser, db: DbSession) -> s.Deal:
    """Cancel the deal and its projected flows. Settled flows stay."""
    return service.cancel(db, id, body.version, user)


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(id: uuid.UUID, version: Annotated[int, Query()], user: AdminUser, db: DbSession) -> None:
    """Only for a deal none of whose flows has settled; otherwise cancel it."""
    service.delete_deal(db, id, version, user)
