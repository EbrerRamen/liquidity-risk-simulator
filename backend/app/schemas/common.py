"""List conventions (TECHNICAL_PLAN §4.1): `?page=1&page_size=25&sort=-maturity_date,deal_reference`."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

MAX_PAGE_SIZE = 200


class ListParams(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=MAX_PAGE_SIZE)
    sort: str | None = Field(default=None, description="Comma-separated fields; a leading '-' sorts descending")


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int


class Audited(BaseModel):
    """Who and when, on every editable record (§3.1). Names, not IDs: the screens show them as they are."""

    version: int
    created_at: datetime
    updated_at: datetime
    created_by: str | None = Field(description="Name of who created it; null for seed data")
    updated_by: str | None


class VersionOnly(BaseModel):
    version: int


def csv_values(raw: str | None) -> list[str]:
    """`?currency_code=USD,EUR` → ["USD", "EUR"]."""
    return [v for v in (raw or "").split(",") if v]


def csv_uuids(raw: str | None) -> list[uuid.UUID]:
    out = []
    for v in csv_values(raw):
        try:
            out.append(uuid.UUID(v))
        except ValueError:
            continue  # an unknown id matches nothing
    return out
