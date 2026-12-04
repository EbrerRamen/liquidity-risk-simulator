"""Enumerations shared by the models and the API. Values match the frontend's reference data."""

from enum import StrEnum


class CounterpartyType(StrEnum):
    BANK = "BANK"
    CENTRAL_BANK = "CENTRAL_BANK"
    SOVEREIGN = "SOVEREIGN"
    CORPORATE = "CORPORATE"
    NBFI = "NBFI"
    FUND = "FUND"


class CreditRating(StrEnum):
    AAA = "AAA"
    AA_PLUS = "AA+"
    AA = "AA"
    AA_MINUS = "AA-"
    A_PLUS = "A+"
    A = "A"
    A_MINUS = "A-"
    BBB_PLUS = "BBB+"
    BBB = "BBB"
    BBB_MINUS = "BBB-"
    BB_PLUS = "BB+"
    BB = "BB"
    BB_MINUS = "BB-"
    B_PLUS = "B+"
    B = "B"
    B_MINUS = "B-"
    CCC = "CCC"
    CC = "CC"
    C = "C"
    D = "D"


class RiskBand(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class DayCount(StrEnum):
    ACT_360 = "ACT_360"
    ACT_365F = "ACT_365F"


class DealType(StrEnum):
    TERM_DEPOSIT = "TERM_DEPOSIT"
    OVERNIGHT = "OVERNIGHT"
    REPO = "REPO"
    CD = "CD"
    CP = "CP"


class DealDirection(StrEnum):
    LEND = "LEND"
    BORROW = "BORROW"


class InterestFrequency(StrEnum):
    AT_MATURITY = "AT_MATURITY"
    MONTHLY = "MONTHLY"
    QUARTERLY = "QUARTERLY"
    SEMI_ANNUAL = "SEMI_ANNUAL"


class DealStatus(StrEnum):
    PENDING = "PENDING"
    SETTLED = "SETTLED"
    MATURED = "MATURED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class FlowDirection(StrEnum):
    IN = "IN"
    OUT = "OUT"


class CashFlowCategory(StrEnum):
    PRINCIPAL = "PRINCIPAL"
    INTEREST = "INTEREST"
    DEPOSIT = "DEPOSIT"
    CUSTOMER = "CUSTOMER"
    PAYROLL = "PAYROLL"
    TAX = "TAX"
    COUPON = "COUPON"
    FEE = "FEE"
    OTHER = "OTHER"


class CashFlowSource(StrEnum):
    DEAL_SCHEDULE = "DEAL_SCHEDULE"
    MANUAL = "MANUAL"
    SYNTHETIC = "SYNTHETIC"


class CashFlowStatus(StrEnum):
    PROJECTED = "PROJECTED"
    SETTLED = "SETTLED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class AccountType(StrEnum):
    NOSTRO = "NOSTRO"
    CENTRAL_BANK_RESERVE = "CENTRAL_BANK_RESERVE"


class FundingType(StrEnum):
    RETAIL_DEPOSITS = "RETAIL_DEPOSITS"
    CORPORATE_DEPOSITS = "CORPORATE_DEPOSITS"
    COMMITTED_LINE = "COMMITTED_LINE"
    UNCOMMITTED_LINE = "UNCOMMITTED_LINE"
    REPO_FACILITY = "REPO_FACILITY"
    CENTRAL_BANK_FACILITY = "CENTRAL_BANK_FACILITY"


class AssetClass(StrEnum):
    GOVT_BOND = "GOVT_BOND"
    SUPRANATIONAL = "SUPRANATIONAL"
    COVERED_BOND = "COVERED_BOND"
    CORPORATE_BOND = "CORPORATE_BOND"


class ExposureType(StrEnum):
    FX_SPOT = "FX_SPOT"
    FX_FORWARD = "FX_FORWARD"
    OFF_BALANCE_SHEET = "OFF_BALANCE_SHEET"
    OTHER = "OTHER"


class Position(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


class FxRateSource(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    MANUAL = "MANUAL"


class Role(StrEnum):
    VIEWER = "VIEWER"
    RISK_ANALYST = "RISK_ANALYST"
    ADMIN = "ADMIN"


class AuditAction(StrEnum):
    """Phase 2 actions. Later phases add theirs (EXECUTE, TRAIN, ...) with a migration."""

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    CANCEL = "CANCEL"
    SETTLE = "SETTLE"
    FAIL = "FAIL"
    EXPORT = "EXPORT"
    LOGIN = "LOGIN"
    LOGIN_FAILED = "LOGIN_FAILED"
