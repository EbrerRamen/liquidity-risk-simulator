"""System info and settings bodies. Shapes match the frontend's `SystemInfoDto` and `AppSettings`."""

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class SystemInfo(BaseModel):
    version: str
    business_date: date
    base_currency: str
    synthetic: bool
    llm_available: bool


class AppSettingsOut(BaseModel):
    business_date: date
    base_currency: str
    min_liquidity_buffer: Decimal = Field(description="B_min in the base currency, as a decimal string")
    include_facilities_default: bool
    earliest_business_date: date | None = Field(
        description="The business date can't move before this: the latest recorded activity. Null with no data."
    )
    version: int
    updated_at: datetime
    updated_by: str | None = Field(description="Name of who last changed the settings; null for the initial row")


class AppSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    business_date: date | None = None
    min_liquidity_buffer: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    include_facilities_default: bool | None = None
    version: int = Field(description="The version you read; a mismatch is a 409 (optimistic locking)")
