"""Counterparty endpoints (TECHNICAL_PLAN §4.3). Analysts edit; only admins delete."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import AdminUser, AnalystUser, CurrentUser, DbSession
from app.schemas import counterparty as s
from app.schemas.common import Page
from app.services import counterparties as service

router = APIRouter(prefix="/counterparties", tags=["counterparties"])
Filters = Annotated[s.CounterpartyFilters, Query()]


@router.get("")
def list_counterparties(_: CurrentUser, db: DbSession, filters: Filters) -> Page[s.CounterpartyItem]:
    return service.list_counterparties(db, filters)


# Static paths before /{id}, which would otherwise try to read "export.csv" as an id.
@router.get("/export.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_csv(user: CurrentUser, db: DbSession, filters: Filters) -> Response:
    """Every row matching the filters, in the list's order. Audited."""
    return service.export_csv(db, filters, user)


@router.post("", status_code=status.HTTP_201_CREATED)
def create(body: s.CounterpartyInput, user: AnalystUser, db: DbSession) -> s.Counterparty:
    return service.create(db, body, user)


@router.get("/{id}")
def get(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.Counterparty:
    return service.get_counterparty(db, id)


@router.get("/{id}/summary")
def summary(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.CounterpartySummary:
    """Exposure, open deals and payment behaviour over the last 180 days."""
    return service.summary(db, id)


@router.get("/{id}/rating-history")
def rating_history(id: uuid.UUID, _: CurrentUser, db: DbSession) -> list[s.RatingHistoryItem]:
    return service.rating_history(db, id)


@router.patch("/{id}")
def update(id: uuid.UUID, patch: s.CounterpartyPatch, user: AnalystUser, db: DbSession) -> s.Counterparty:
    return service.update(db, id, patch, user)


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(id: uuid.UUID, version: Annotated[int, Query()], user: AdminUser, db: DbSession) -> None:
    """Refused while anything refers to the counterparty: deactivate it instead."""
    service.delete(db, id, version, user)
