"""All ORM models. Importing this package registers every table on Base.metadata (Alembic relies on it)."""

from app.models.cash_flow import CashFlow
from app.models.counterparty import Counterparty, CounterpartyRatingHistory
from app.models.deal import MoneyMarketDeal
from app.models.fx import FxRate
from app.models.positions import CashAccount, CurrencyExposure, FundingSource, LiquidAsset
from app.models.reference import Country, Currency
from app.models.system import AppSettings, AuditLog, SeedRun, SyntheticLabel
from app.models.user import RefreshToken, User

__all__ = [
    "AppSettings",
    "AuditLog",
    "CashAccount",
    "CashFlow",
    "Counterparty",
    "CounterpartyRatingHistory",
    "Country",
    "Currency",
    "CurrencyExposure",
    "FundingSource",
    "FxRate",
    "LiquidAsset",
    "MoneyMarketDeal",
    "RefreshToken",
    "SeedRun",
    "SyntheticLabel",
    "User",
]
