"""Funding sources, liquid assets, cash accounts and currency exposures (TECHNICAL_PLAN §4.3).

Everyone reads and exports; analysts create and edit; admins delete, except
currency exposures, which analysts close (delete) as routine.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import AdminUser, AnalystUser, CurrentUser, DbSession
from app.schemas import positions as s
from app.schemas.common import Page
from app.services import cash_accounts, exposures, funding, liquid_assets

CSV = {"response_class": Response, "responses": {200: {"content": {"text/csv": {}}}}}
Version = Annotated[int, Query()]

# ---------- funding sources ----------

funding_router = APIRouter(prefix="/funding-sources", tags=["funding sources"])
FundingFilters = Annotated[s.FundingFilters, Query()]


@funding_router.get("")
def list_funding(_: CurrentUser, db: DbSession, filters: FundingFilters) -> Page[s.FundingItem]:
    return funding.list_sources(db, filters)


@funding_router.get("/summary")
def funding_summary(_: CurrentUser, db: DbSession, filters: FundingFilters) -> s.FundingSummary:
    """Funding mix in the base currency: deposits, drawn lines, headroom (§5.10)."""
    return funding.summary(db, filters)


@funding_router.get("/export.csv", **CSV)  # type: ignore[arg-type]
def export_funding(user: CurrentUser, db: DbSession, filters: FundingFilters) -> Response:
    return funding.export_csv(db, filters, user)


@funding_router.post("", status_code=status.HTTP_201_CREATED)
def create_funding(body: s.FundingInput, user: AnalystUser, db: DbSession) -> s.FundingSource:
    return funding.create(db, body, user)


@funding_router.get("/{id}")
def get_funding(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.FundingSource:
    return funding.get_source(db, id)


@funding_router.patch("/{id}")
def update_funding(id: uuid.UUID, patch: s.FundingPatch, user: AnalystUser, db: DbSession) -> s.FundingSource:
    return funding.update(db, id, patch, user)


@funding_router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_funding(id: uuid.UUID, version: Version, user: AdminUser, db: DbSession) -> None:
    funding.delete(db, id, version, user)


# ---------- liquid assets ----------

assets_router = APIRouter(prefix="/liquid-assets", tags=["liquid assets"])
AssetFilters = Annotated[s.LiquidAssetFilters, Query()]


@assets_router.get("")
def list_assets(_: CurrentUser, db: DbSession, filters: AssetFilters) -> Page[s.LiquidAssetItem]:
    return liquid_assets.list_assets(db, filters)


@assets_router.get("/summary")
def assets_summary(_: CurrentUser, db: DbSession, filters: AssetFilters) -> s.LiquidAssetSummary:
    """Buffer totals in the base currency (§5.5)."""
    return liquid_assets.summary(db, filters)


@assets_router.get("/export.csv", **CSV)  # type: ignore[arg-type]
def export_assets(user: CurrentUser, db: DbSession, filters: AssetFilters) -> Response:
    return liquid_assets.export_csv(db, filters, user)


@assets_router.post("", status_code=status.HTTP_201_CREATED)
def create_asset(body: s.LiquidAssetInput, user: AnalystUser, db: DbSession) -> s.LiquidAsset:
    return liquid_assets.create(db, body, user)


@assets_router.get("/{id}")
def get_asset(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.LiquidAsset:
    return liquid_assets.get_asset(db, id)


@assets_router.patch("/{id}")
def update_asset(id: uuid.UUID, patch: s.LiquidAssetPatch, user: AnalystUser, db: DbSession) -> s.LiquidAsset:
    return liquid_assets.update(db, id, patch, user)


@assets_router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_asset(id: uuid.UUID, version: Version, user: AdminUser, db: DbSession) -> None:
    liquid_assets.delete(db, id, version, user)


# ---------- cash accounts ----------

accounts_router = APIRouter(prefix="/cash-accounts", tags=["cash accounts"])
AccountFilters = Annotated[s.CashAccountFilters, Query()]


@accounts_router.get("")
def list_accounts(_: CurrentUser, db: DbSession, filters: AccountFilters) -> Page[s.CashAccountItem]:
    return cash_accounts.list_accounts(db, filters)


@accounts_router.get("/export.csv", **CSV)  # type: ignore[arg-type]
def export_accounts(user: CurrentUser, db: DbSession, filters: AccountFilters) -> Response:
    return cash_accounts.export_csv(db, filters, user)


@accounts_router.post("", status_code=status.HTTP_201_CREATED)
def create_account(body: s.CashAccountInput, user: AnalystUser, db: DbSession) -> s.CashAccount:
    """One account per currency."""
    return cash_accounts.create(db, body, user)


@accounts_router.get("/{id}")
def get_account(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.CashAccount:
    return cash_accounts.get_account(db, id)


@accounts_router.patch("/{id}")
def update_account(id: uuid.UUID, patch: s.CashAccountPatch, user: AnalystUser, db: DbSession) -> s.CashAccount:
    return cash_accounts.update(db, id, patch, user)


@accounts_router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(id: uuid.UUID, version: Version, user: AdminUser, db: DbSession) -> None:
    """Refused while settled flows depend on the account's opening balance."""
    cash_accounts.delete(db, id, version, user)


# ---------- currency exposures ----------

exposures_router = APIRouter(prefix="/currency-exposures", tags=["currency exposures"])
ExposureFilters = Annotated[s.ExposureFilters, Query()]


@exposures_router.get("")
def list_exposures(_: CurrentUser, db: DbSession, filters: ExposureFilters) -> Page[s.ExposureItem]:
    return exposures.list_exposures(db, filters)


@exposures_router.get("/summary")
def exposures_summary(_: CurrentUser, db: DbSession, filters: ExposureFilters) -> s.ExposureSummary:
    """Net manual position per currency in the base currency."""
    return exposures.summary(db, filters)


@exposures_router.get("/export.csv", **CSV)  # type: ignore[arg-type]
def export_exposures(user: CurrentUser, db: DbSession, filters: ExposureFilters) -> Response:
    return exposures.export_csv(db, filters, user)


@exposures_router.post("", status_code=status.HTTP_201_CREATED)
def create_exposure(body: s.ExposureInput, user: AnalystUser, db: DbSession) -> s.CurrencyExposure:
    return exposures.create(db, body, user)


@exposures_router.get("/{id}")
def get_exposure(id: uuid.UUID, _: CurrentUser, db: DbSession) -> s.CurrencyExposure:
    return exposures.get_exposure(db, id)


@exposures_router.patch("/{id}")
def update_exposure(id: uuid.UUID, patch: s.ExposurePatch, user: AnalystUser, db: DbSession) -> s.CurrencyExposure:
    return exposures.update(db, id, patch, user)


@exposures_router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exposure(id: uuid.UUID, version: Version, user: AnalystUser, db: DbSession) -> None:
    """Close the position. Analysts may do this."""
    exposures.delete(db, id, version, user)
