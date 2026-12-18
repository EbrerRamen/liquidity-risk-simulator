"""The synthetic dataset (TECHNICAL_PLAN §6.1). A pure function of SeedConfig: no database, no clock.

Every random draw comes from one NumPy generator seeded by the config, in a
fixed order, and no step iterates over a set, so the same config always gives
the same rows. `Dataset.fingerprint()` hashes them; the tests check it.

Amounts are integer minor units until the rows are written out, so nothing
passes through floating point once sized.

Steps, in order:
  counterparties and their latent health  ->  rating history
  FX paths and policy rates               ->  money-market deals and their schedules (§5.3 engine)
  operational flows (customer, deposit, payroll, tax, coupon), settled with health-driven delays
  injected anomalies, labelled in synthetic_labels
  treasury sweeps that steer each currency's cash, and the cash accounts they anchor
  positions at the reference date: funding sources, securities, manual FX exposures
"""

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import numpy as np

from app.core.calendar import add_months, following, is_business_day, modified_following, next_business_day
from app.engines.schedule import ScheduleInput, build_schedule
from app.models.enums import (
    AccountType,
    AssetClass,
    CashFlowCategory,
    CashFlowSource,
    CashFlowStatus,
    CounterpartyType,
    CreditRating,
    DayCount,
    DealDirection,
    DealStatus,
    DealType,
    ExposureType,
    FlowDirection,
    FundingType,
    FxRateSource,
    InterestFrequency,
    Position,
    RiskBand,
)
from app.synthetic.config import SeedConfig

# ---------- the universe ----------

BASE = "USD"
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "AUD", "SGD")
MINOR = {"JPY": 0}
#: Share of activity per currency.
SHARE = {"USD": 0.46, "EUR": 0.22, "GBP": 0.12, "JPY": 0.08, "CHF": 0.055, "AUD": 0.04, "SGD": 0.025}
#: Plausible but synthetic starting levels: base units per 1 unit.
START_FX = {"EUR": 1.0842, "GBP": 1.2716, "JPY": 0.006618, "CHF": 1.1235, "AUD": 0.6531, "SGD": 0.7458}
FX_VOL = {"EUR": 0.07, "GBP": 0.08, "JPY": 0.10, "CHF": 0.07, "AUD": 0.11, "SGD": 0.05}
DAY_COUNT = {"USD": DayCount.ACT_360, "EUR": DayCount.ACT_360, "CHF": DayCount.ACT_360}
#: Policy rates (annual %): start of history and the reference date.
POLICY = {
    "USD": (5.25, 4.50),
    "EUR": (4.00, 2.75),
    "GBP": (5.25, 4.25),
    "JPY": (-0.10, 0.25),
    "CHF": (1.75, 0.75),
    "AUD": (4.35, 4.10),
    "SGD": (3.60, 3.00),
}
#: Cash at the reference date per currency, in that currency (the sweeps land on it).
TARGET_CASH = {
    "USD": 352_000_000,
    "EUR": 128_000_000,
    "GBP": 61_000_000,
    "JPY": 6_900_000_000,
    "CHF": 38_000_000,
    "AUD": 52_000_000,
    "SGD": 31_000_000,
}
HOME = {"USD": "US", "EUR": "DE", "GBP": "GB", "JPY": "JP", "CHF": "CH", "AUD": "AU", "SGD": "SG"}
COUNTRY_CURRENCY = {
    "US": "USD",
    "CA": "USD",
    "DE": "EUR",
    "FR": "EUR",
    "NL": "EUR",
    "IE": "EUR",
    "LU": "EUR",
    "LV": "EUR",
    "GB": "GBP",
    "JP": "JPY",
    "CH": "CHF",
    "NO": "EUR",
    "AU": "AUD",
    "SG": "SGD",
    "XV": "USD",
}
COUNTRY_NAME = {
    "US": "United States",
    "DE": "Germany",
    "GB": "United Kingdom",
    "JP": "Japan",
    "CH": "Switzerland",
    "AU": "Australia",
    "SG": "Singapore",
}

RATINGS = tuple(CreditRating)
TYPE_WEIGHTS = {CounterpartyType.BANK: 0.55, CounterpartyType.CORPORATE: 0.26, CounterpartyType.FUND: 0.09, CounterpartyType.NBFI: 0.10}
#: Median deal size per counterparty type, base currency.
DEAL_SIZE = {
    CounterpartyType.BANK: 25e6,
    CounterpartyType.CORPORATE: 8e6,
    CounterpartyType.FUND: 15e6,
    CounterpartyType.NBFI: 10e6,
    CounterpartyType.SOVEREIGN: 40e6,
    CounterpartyType.CENTRAL_BANK: 80e6,
}
#: Share of deals where we lend, by counterparty type.
LEND_SHARE = {
    CounterpartyType.BANK: 0.5,
    CounterpartyType.CORPORATE: 0.2,
    CounterpartyType.FUND: 0.15,
    CounterpartyType.NBFI: 0.5,
    CounterpartyType.SOVEREIGN: 0.9,
    CounterpartyType.CENTRAL_BANK: 1.0,
}
TENORS = (("ON", 0.38), ("1W", 0.17), ("1M", 0.18), ("3M", 0.14), ("6M", 0.08), ("12M", 0.05))
TENOR_PREMIUM = {"ON": 0.0, "1W": 0.02, "1M": 0.06, "3M": 0.12, "6M": 0.20, "12M": 0.30}  # % points
HAIRCUT = {
    AssetClass.GOVT_BOND: "0.02",
    AssetClass.SUPRANATIONAL: "0.05",
    AssetClass.COVERED_BOND: "0.15",
    AssetClass.CORPORATE_BOND: "0.25",
}

# Invented, deliberately generic name parts. Any likeness to a real firm is coincidental.
NAME_WORDS = (
    "Kestrel",
    "Ashford",
    "Larkspur",
    "Ironbridge",
    "Riverstone",
    "Northbridge",
    "Halcyon",
    "Marlow",
    "Wrenfield",
    "Copperleaf",
    "Silverfen",
    "Thornbury",
    "Glenmoor",
    "Brightwater",
    "Oakhaven",
    "Redcliff",
    "Stonegate",
    "Elmstead",
    "Westbrook",
    "Harrowgate",
    "Lindenfeld",
    "Valcourt",
    "Montclair",
    "Seabright",
    "Fairhaven",
    "Greywater",
    "Highmoor",
    "Blackthorn",
    "Willowmere",
    "Amberly",
    "Calderon",
    "Ravensworth",
    "Aldergrove",
    "Kingsmere",
    "Ferncliff",
    "Hollowell",
    "Juniper",
    "Mistral",
    "Orrinford",
    "Quillon",
    "Saltmarsh",
    "Tamberly",
    "Umberfield",
    "Vexley",
    "Wyndham",
    "Yarrow",
    "Zephyrine",
    "Brackenridge",
    "Coldharbour",
    "Dunmore",
)
NAME_SUFFIX = {
    CounterpartyType.BANK: ("Bank", "Capital Bank", "Commercial Bank", "Savings Bank", "Private Bank", "Trust Bank", "Bank AG", "Bank plc"),
    CounterpartyType.CORPORATE: ("Holdings", "Group", "Industries", "Logistics", "Energy", "Retail Group", "Foods", "Manufacturing"),
    CounterpartyType.FUND: ("Asset Management", "Liquidity Fund", "Capital Partners", "Investment Trust"),
    CounterpartyType.NBFI: ("Securities", "Finance", "Leasing", "Insurance"),
}

NS = uuid.UUID("5f0c9a52-6f1e-4c43-9d8a-6c5e2b8f1a30")


def det_id(kind: str, n: int | str) -> uuid.UUID:
    """A stable id for the n-th thing of a kind, independent of the draw order."""
    return uuid.uuid5(NS, f"{kind}:{n}")


def minor_units(currency: str) -> int:
    return MINOR.get(currency, 2)


def to_decimal(minor: int, currency: str) -> Decimal:
    return Decimal(minor).scaleb(-minor_units(currency))


def business_days(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if is_business_day(d):
            days.append(d)
        d += timedelta(days=1)
    return days


# ---------- output ----------

COLUMNS: dict[str, tuple[str, ...]] = {
    "counterparties": (
        "id",
        "name",
        "counterparty_type",
        "country_code",
        "credit_rating",
        "risk_classification",
        "is_active",
        "is_synthetic",
    ),
    "counterparty_rating_history": ("counterparty_id", "credit_rating", "effective_date"),
    "fx_rates": ("currency_code", "rate_date", "rate_to_base", "source"),
    "money_market_deals": (
        "id",
        "deal_reference",
        "counterparty_id",
        "currency_code",
        "deal_type",
        "direction",
        "principal",
        "interest_rate",
        "day_count",
        "deal_date",
        "value_date",
        "maturity_date",
        "interest_frequency",
        "settlement_status",
        "is_synthetic",
    ),
    "cash_flows": (
        "id",
        "transaction_reference",
        "deal_id",
        "counterparty_id",
        "currency_code",
        "direction",
        "category",
        "source",
        "amount",
        "expected_date",
        "settled_amount",
        "actual_date",
        "status",
        "note",
        "is_synthetic",
    ),
    "cash_accounts": ("id", "currency_code", "name", "account_type", "opening_balance", "opening_date", "is_synthetic"),
    "funding_sources": (
        "id",
        "name",
        "funding_type",
        "currency_code",
        "counterparty_id",
        "available_amount",
        "utilized_amount",
        "maturity_date",
        "is_synthetic",
    ),
    "liquid_assets": (
        "id",
        "security_id",
        "name",
        "asset_class",
        "currency_code",
        "issuer_counterparty_id",
        "market_value",
        "haircut",
        "is_encumbered",
        "maturity_date",
        "is_synthetic",
    ),
    "currency_exposures": (
        "id",
        "currency_code",
        "exposure_type",
        "position",
        "exposure_amount",
        "value_date",
        "counterparty_id",
        "description",
        "is_synthetic",
    ),
    "synthetic_labels": ("cash_flow_id", "currency_code", "label_date", "anomaly_type"),
}
#: Load order: referenced tables first.
TABLES = tuple(COLUMNS)


def _cell(v: object) -> str:
    if v is None:
        return "\\N"
    if hasattr(v, "value"):
        return str(v.value)
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


@dataclass
class Dataset:
    rows: dict[str, list[tuple[Any, ...]]] = field(default_factory=lambda: {t: [] for t in TABLES})

    def counts(self) -> dict[str, int]:
        return {t: len(r) for t, r in self.rows.items()}

    def fingerprint(self) -> str:
        """sha256 over every row of every table, in load order: the reproducibility check (§6.1, C13)."""
        h = hashlib.sha256()
        for table in TABLES:
            h.update(table.encode())
            for row in self.rows[table]:
                h.update("\x1f".join(_cell(v) for v in row).encode())
                h.update(b"\x1e")
        return "sha256:" + h.hexdigest()


# ---------- generation state ----------


@dataclass(slots=True)
class Party:
    id: uuid.UUID
    name: str
    type: CounterpartyType
    country: str
    currencies: list[str]
    rating_index: int
    band: RiskBand
    active: bool
    #: Latent health per month of history: higher is healthier (§6.1).
    health: list[float]


@dataclass(slots=True)
class Flow:
    n: int
    deal_id: uuid.UUID | None
    party: uuid.UUID | None
    currency: str
    direction: FlowDirection
    category: CashFlowCategory
    source: CashFlowSource
    amount: int  # minor units, > 0
    expected: date
    status: CashFlowStatus
    actual: date | None = None
    settled: int | None = None
    note: str | None = None

    @property
    def id(self) -> uuid.UUID:
        return det_id("cf", self.n)


class Generator:
    def __init__(self, config: SeedConfig) -> None:
        self.cfg = config
        self.rng = np.random.default_rng(config.seed)
        self.t0 = config.reference_date
        self.start = self.t0 - timedelta(days=config.history_days)
        self.days = business_days(self.start, self.t0)
        self.future_days = business_days(self.t0 + timedelta(days=1), self.t0 + timedelta(days=config.forward_days))
        self.out = Dataset()
        self.flows: list[Flow] = []
        self.flow_n = 0
        span = (self.t0 - self.start).days
        # Two stress episodes of a few weeks (§6.1): deposit run-off, delays, FX volatility, a rate spike.
        self.stress = [(self.start + timedelta(days=int(span * f)), self.start + timedelta(days=int(span * f) + 24)) for f in (0.35, 0.78)]

    # ----- helpers -----

    def in_stress(self, d: date) -> bool:
        return any(a <= d <= b for a, b in self.stress)

    def month(self, d: date) -> int:
        return (d.year - self.start.year) * 12 + d.month - self.start.month

    def pick(self, options: Sequence[Any], weights: Sequence[float] | None = None) -> Any:
        p = None if weights is None else np.asarray(weights, dtype=float) / sum(weights)
        return options[int(self.rng.choice(len(options), p=p))]

    def local_minor(self, base_amount: float, currency: str, round_to: float = 1.0) -> int:
        """A base-currency size in the currency's minor units, at the starting FX level (sizes don't track FX)."""
        rate = 1.0 if currency == BASE else START_FX[currency]
        local = base_amount / rate
        if round_to > 1:
            local = max(round_to, round(local / round_to) * round_to)
        return max(1, round(float(local) * 10.0 ** minor_units(currency)))

    def add_flow(self, **kw: Any) -> Flow:
        self.flow_n += 1
        flow = Flow(n=self.flow_n, **kw)
        self.flows.append(flow)
        return flow

    # ----- steps -----

    def counterparties(self) -> list[Party]:
        parties: list[Party] = []
        months = self.month(self.t0) + 1
        taken: list[str] = []

        def health_path(rating_index: int) -> list[float]:
            h = (7 - rating_index) / 4 + float(self.rng.normal(0, 0.3))
            path = []
            for m in range(months):
                d = add_months(self.start.replace(day=1), m)
                h += float(self.rng.normal(0, 0.08)) - (0.25 if self.in_stress(d) else 0.0)
                path.append(h)
            return path

        def band(idx: int) -> RiskBand:
            b = 0 if idx <= 4 else 1 if idx <= 9 else 2 if idx <= 12 else 3
            if self.rng.random() < 0.1:
                b = min(3, max(0, b + int(self.pick((-1, 1)))))
            return tuple(RiskBand)[b]

        # One central bank and one sovereign per currency area.
        for ccy in CURRENCIES:
            country = HOME[ccy]
            for kind, label, idx in (
                (CounterpartyType.CENTRAL_BANK, "Central Bank", 0),
                (CounterpartyType.SOVEREIGN, "Treasury", 1 if ccy != "AUD" else 0),
            ):
                name = f"{COUNTRY_NAME[country]} {label} (synthetic)"
                parties.append(Party(det_id("cp", len(parties)), name, kind, country, [ccy], idx, RiskBand.LOW, True, health_path(idx)))

        rating_weights = {
            CounterpartyType.BANK: [1, 3, 6, 9, 12, 14, 14, 12, 9, 7, 4, 3, 2, 1, 1, 1, 0.5, 0.3, 0.1, 0.1],
            CounterpartyType.CORPORATE: [0.2, 0.5, 1, 2, 4, 6, 8, 10, 12, 12, 10, 8, 7, 6, 4, 3, 2, 1, 0.5, 0.2],
            CounterpartyType.FUND: [2, 4, 6, 8, 10, 10, 10, 8, 6, 4, 3, 2, 1, 1, 0.5, 0.5, 0.2, 0.1, 0.1, 0.1],
            CounterpartyType.NBFI: [0.2, 0.5, 1, 2, 3, 5, 7, 9, 10, 10, 9, 8, 7, 6, 4, 3, 2, 1, 0.5, 0.2],
        }
        countries = list(COUNTRY_CURRENCY)
        country_weights = [14 if c in ("US", "GB", "DE") else 2 if c == "XV" else 5 for c in countries]
        types = list(TYPE_WEIGHTS)
        while len(parties) < self.cfg.counterparties:
            kind = self.pick(types, list(TYPE_WEIGHTS.values()))
            for _ in range(50):
                name = f"{self.pick(NAME_WORDS)} {self.pick(NAME_SUFFIX[kind])}"
                if name not in taken:
                    break
            else:
                name = f"{name} {len(parties)}"
            taken.append(name)
            country = self.pick(countries, country_weights)
            home = COUNTRY_CURRENCY[country]
            currencies = [home] + [c for c in CURRENCIES if c != home and self.rng.random() < (0.6 if c == BASE else 0.15)]
            idx = int(self.pick(range(len(RATINGS)), rating_weights[kind]))
            active = self.rng.random() > 0.05
            parties.append(Party(det_id("cp", len(parties)), name, kind, country, currencies, idx, band(idx), active, health_path(idx)))
        return parties[: self.cfg.counterparties]

    def rating_history(self, parties: list[Party]) -> None:
        """A rating at the start, then one-notch migrations when the latent health drifts far enough (A14)."""
        for p in parties:
            current = p.rating_index
            self.out.rows["counterparty_rating_history"].append((p.id, RATINGS[current], following(self.start)))
            for m, h in enumerate(p.health[1:], start=1):
                implied = min(len(RATINGS) - 1, max(0, round(7 - 4 * h)))
                if abs(implied - current) >= 2 and self.rng.random() < 0.5:
                    current += 1 if implied > current else -1
                    effective = following(add_months(self.start.replace(day=1), m))
                    if effective <= self.t0:
                        self.out.rows["counterparty_rating_history"].append((p.id, RATINGS[current], effective))
            p.rating_index = current
            self.out.rows["counterparties"].append((p.id, p.name, p.type, p.country, RATINGS[current], p.band, p.active, True))

    def fx_rates(self) -> None:
        for ccy, level in START_FX.items():
            x = float(np.log(level))
            for d in self.days:
                vol = FX_VOL[ccy] / np.sqrt(252) * (3.0 if self.in_stress(d) else 1.0)
                x += float(self.rng.normal(0, vol))
                self.out.rows["fx_rates"].append(
                    (ccy, d, Decimal(float(np.exp(x))).quantize(Decimal("0.00000001")), FxRateSource.SYNTHETIC)
                )

    def policy_rate(self, ccy: str, d: date) -> float:
        """Piecewise steps from the start level to the reference level (one per quarter), plus a spike in stress."""
        a, b = POLICY[ccy]
        quarters = max(1, (self.t0 - self.start).days // 91)
        q = min(quarters, (d - self.start).days // 91)
        level = a + (b - a) * q / quarters
        return (level + (0.75 if self.in_stress(d) else 0.0)) / 100

    def deals(self, parties: list[Party]) -> None:
        live = [p for p in parties if p.active]
        weights = [DEAL_SIZE[p.type] ** 0.5 for p in live]
        retired = [p for p in parties if not p.active]
        per_year: dict[int, int] = {}
        n = 0
        tenor_names, tenor_weights = zip(*TENORS, strict=True)
        for d in self.days:
            for _ in range(int(self.rng.poisson(self.cfg.deals_per_day))):
                # Deactivated counterparties only appear in the first half of history.
                pool = retired if retired and d < self.start + (self.t0 - self.start) / 2 and self.rng.random() < 0.05 else live
                party: Party = self.pick(pool) if pool is retired else self.pick(live, weights)
                ccy = party.currencies[0] if self.rng.random() < 0.6 else self.pick(party.currencies)
                tenor = "ON" if party.type is CounterpartyType.CENTRAL_BANK else self.pick(tenor_names, tenor_weights)
                value = following(d + timedelta(days=int(self.rng.integers(0, 3))))
                if tenor == "ON":
                    maturity = next_business_day(value)
                elif tenor == "1W":
                    maturity = following(value + timedelta(days=7))
                else:
                    maturity = modified_following(add_months(value, int(tenor.removesuffix("M"))))
                if pool is retired and maturity >= self.t0:
                    continue
                lend = self.rng.random() < LEND_SHARE[party.type]
                size = DEAL_SIZE[party.type] * float(np.exp(self.rng.normal(0, 0.8))) * (SHARE[ccy] / SHARE[BASE]) ** 0.5
                principal = self.local_minor(size, ccy, round_to=100_000 if ccy != "JPY" else 10_000_000)
                spread = 0.04 * party.rating_index - (0.0 if lend else 0.05)
                rate = self.policy_rate(ccy, value) * 100 + spread + TENOR_PREMIUM[tenor] + float(self.rng.normal(0, 0.05))
                rate_fraction = Decimal(str(round(min(99.0, max(-9.9, rate)) / 100, 6)))
                deal_type = (
                    DealType.OVERNIGHT
                    if tenor == "ON"
                    else self.pick((DealType.TERM_DEPOSIT, DealType.REPO, DealType.CD, DealType.CP), (60, 15, 15, 10))
                )
                frequency = InterestFrequency.AT_MATURITY
                if tenor in ("6M", "12M") and self.rng.random() < 0.4:
                    frequency = (
                        self.pick((InterestFrequency.QUARTERLY, InterestFrequency.SEMI_ANNUAL))
                        if tenor == "12M"
                        else InterestFrequency.QUARTERLY
                    )
                deal_date = min(d, self.t0)
                per_year[deal_date.year] = per_year.get(deal_date.year, 0) + 1
                deal_id = det_id("deal", n)
                n += 1
                status = DealStatus.PENDING if value > self.t0 else DealStatus.MATURED if maturity <= self.t0 else DealStatus.SETTLED
                roll = self.rng.random()
                cancelled = roll < 0.007
                failed = not cancelled and roll < 0.009 and value <= self.t0
                if cancelled:
                    status = DealStatus.CANCELLED
                elif failed:
                    status = DealStatus.FAILED
                schedule = build_schedule(
                    ScheduleInput(
                        direction=DealDirection.LEND if lend else DealDirection.BORROW,
                        principal=to_decimal(principal, ccy),
                        interest_rate=rate_fraction,
                        day_count=DAY_COUNT.get(ccy, DayCount.ACT_365F),
                        value_date=value,
                        maturity_date=maturity,
                        interest_frequency=frequency,
                        minor_units=minor_units(ccy),
                    )
                )
                self.out.rows["money_market_deals"].append(
                    (
                        deal_id,
                        f"MMD-{deal_date.year}-{per_year[deal_date.year]:06d}",
                        party.id,
                        ccy,
                        deal_type,
                        DealDirection.LEND if lend else DealDirection.BORROW,
                        to_decimal(principal, ccy),
                        rate_fraction,
                        DAY_COUNT.get(ccy, DayCount.ACT_365F),
                        deal_date,
                        value,
                        maturity,
                        frequency,
                        status,
                        True,
                    )
                )
                for i, f in enumerate(schedule.flows):
                    amount = int(f.amount.scaleb(minor_units(ccy)))
                    if cancelled or (failed and i > 0):
                        flow_status = CashFlowStatus.CANCELLED
                    elif failed:
                        flow_status = CashFlowStatus.FAILED
                    else:
                        flow_status = CashFlowStatus.SETTLED if f.date <= self.t0 else CashFlowStatus.PROJECTED
                    settled = flow_status is CashFlowStatus.SETTLED
                    self.add_flow(
                        deal_id=deal_id,
                        party=party.id,
                        currency=ccy,
                        direction=f.direction,
                        category=CashFlowCategory(f.kind),
                        source=CashFlowSource.DEAL_SCHEDULE,
                        amount=amount,
                        expected=f.date,
                        status=flow_status,
                        actual=f.date if settled else None,
                        settled=amount if settled else None,
                        note="Value-date payment not received" if failed and i == 0 else None,
                    )

    def _settle(self, flow: Flow, party: Party | None, lateness: float) -> None:
        """Settle a past flow: maybe late (by the payer's health), rarely short or failed. Late past T0 stays overdue."""
        stress = self.in_stress(flow.expected)
        if party is not None and self.rng.random() < 0.002 * (3 if stress else 1):
            flow.status, flow.note = CashFlowStatus.FAILED, "Payment not received"
            return
        delay = 0
        if party is not None and lateness > 0:
            h = party.health[min(len(party.health) - 1, self.month(flow.expected))]
            p_late = lateness / (1 + np.exp(2.0 + 1.2 * h - (0.9 if stress else 0.0)))
            if self.rng.random() < p_late:
                delay = 1 + int(min(19, self.rng.geometric(0.45)))
        actual = flow.expected
        for _ in range(delay):
            actual = next_business_day(actual)
        if actual > self.t0:
            return  # still projected: an overdue item at the reference date (§5.4)
        flow.status, flow.actual, flow.settled = CashFlowStatus.SETTLED, actual, flow.amount
        if self.rng.random() < 0.004:
            flow.settled = max(0, flow.amount - max(1, int(flow.amount * float(self.rng.uniform(0.001, 0.02)))))
            flow.note = "Short paid: charges deducted"

    def operational_flows(self, parties: list[Party]) -> None:
        customers = [
            p for p in parties if p.type in (CounterpartyType.CORPORATE, CounterpartyType.NBFI, CounterpartyType.FUND) and p.active
        ]
        by_ccy = {c: [p for p in customers if c in p.currencies] or customers for c in CURRENCIES}
        sovereign = {p.currencies[0]: p for p in parties if p.type is CounterpartyType.SOVEREIGN}
        weekday = {0: 1.15, 1: 1.0, 2: 0.95, 3: 1.0, 4: 1.1}
        party_of = {p.id: p for p in parties}

        for d in self.days:
            month_end = next_business_day(d).month != d.month
            for ccy in CURRENCIES:
                lam = self.cfg.customer_flows_per_day * SHARE[ccy] * weekday[d.weekday()] * (1.3 if month_end else 1.0) / 2
                for direction, lateness in ((FlowDirection.IN, 1.0), (FlowDirection.OUT, 0.15)):
                    for _ in range(int(self.rng.poisson(lam))):
                        party = self.pick(by_ccy[ccy])
                        amount = self.local_minor(800_000 * float(np.exp(self.rng.normal(0, 1.0))), ccy, round_to=10)
                        flow = self.add_flow(
                            deal_id=None,
                            party=party.id,
                            currency=ccy,
                            direction=direction,
                            category=CashFlowCategory.CUSTOMER,
                            source=CashFlowSource.SYNTHETIC,
                            amount=amount,
                            expected=d,
                            status=CashFlowStatus.PROJECTED,
                        )
                        self._settle(flow, party_of[party.id], lateness)
                # Deposit pools: steady churn, outflows triple in stress (§6.1 regimes).
                for direction in (FlowDirection.IN, FlowDirection.OUT):
                    count = int(self.rng.poisson(1.5 * (3.0 if direction is FlowDirection.OUT and self.in_stress(d) else 1.0)))
                    for _ in range(count):
                        amount = self.local_minor(3_000_000 * SHARE[ccy] * float(np.exp(self.rng.normal(0, 0.7))), ccy, round_to=1_000)
                        flow = self.add_flow(
                            deal_id=None,
                            party=None,
                            currency=ccy,
                            direction=direction,
                            category=CashFlowCategory.DEPOSIT,
                            source=CashFlowSource.SYNTHETIC,
                            amount=amount,
                            expected=d,
                            status=CashFlowStatus.PROJECTED,
                        )
                        self._settle(flow, None, 0.0)
            self._contractual(d, sovereign, settled=True)
        # Contractual items ahead of the reference date are known: payroll, tax, coupons (§6.1).
        # Customer flows ahead are not: forecasting them is the ML task.
        for d in self.future_days:
            self._contractual(d, sovereign, settled=False)

    def _contractual(self, d: date, sovereign: dict[str, Party], *, settled: bool) -> None:
        month_end = next_business_day(d).month != d.month
        tax_day = d == following(d.replace(day=15)) and d.month in (1, 4, 7, 10)
        coupon_day = d == following(d.replace(day=15))
        for ccy in CURRENCIES:
            items: list[tuple[FlowDirection, CashFlowCategory, uuid.UUID | None, int]] = []
            if month_end and ccy in ("USD", "EUR", "GBP"):
                items.append(
                    (FlowDirection.OUT, CashFlowCategory.PAYROLL, None, self.local_minor(18_000_000 * SHARE[ccy], ccy, round_to=1_000))
                )
            if tax_day:
                items.append(
                    (FlowDirection.OUT, CashFlowCategory.TAX, None, self.local_minor(30_000_000 * SHARE[ccy], ccy, round_to=1_000))
                )
            if coupon_day and ccy in sovereign:
                items.append(
                    (
                        FlowDirection.IN,
                        CashFlowCategory.COUPON,
                        sovereign[ccy].id,
                        self.local_minor(4_000_000 * SHARE[ccy], ccy, round_to=100),
                    )
                )
            for direction, category, party, amount in items:
                status = CashFlowStatus.SETTLED if settled else CashFlowStatus.PROJECTED
                self.add_flow(
                    deal_id=None,
                    party=party,
                    currency=ccy,
                    direction=direction,
                    category=category,
                    source=CashFlowSource.SYNTHETIC,
                    amount=amount,
                    expected=d,
                    status=status,
                    actual=d if settled else None,
                    settled=amount if settled else None,
                )

    def anomalies(self, parties: list[Party]) -> None:
        """Inject labelled anomalies into settled customer flows (§6.1, §6.3). About anomaly_rate of all flows."""
        labels = self.out.rows["synthetic_labels"]
        candidates = [f for f in self.flows if f.category is CashFlowCategory.CUSTOMER and f.status is CashFlowStatus.SETTLED]
        if not candidates:
            return
        budget = max(6, int(len(self.flows) * self.cfg.anomaly_rate))
        mix = {
            "amount_spike": 0.25,
            "duplicate_payment": 0.20,
            "unusual_pair": 0.15,
            "structuring": 0.15,
            "drift": 0.15,
            "outflow_surge": 0.10,
        }
        party_of = {p.id: p for p in parties}
        used: list[int] = []

        def candidate() -> Flow:
            for _ in range(20):
                f: Flow = candidates[int(self.rng.integers(len(candidates)))]
                if f.n not in used:
                    used.append(f.n)
                    return f
            return candidates[int(self.rng.integers(len(candidates)))]

        for kind, share in mix.items():
            for _ in range(max(1, int(budget * share / (4 if kind in ("structuring", "drift") else 1)))):
                f = candidate()
                if kind == "amount_spike":
                    f.amount = f.settled = f.amount * int(self.rng.integers(8, 21))
                    labels.append((f.id, f.currency, f.expected, kind))
                elif kind == "duplicate_payment":
                    f.direction = FlowDirection.OUT
                    when = min(self.t0, following(f.expected + timedelta(days=int(self.rng.integers(0, 3)))))
                    dup = self.add_flow(
                        deal_id=None,
                        party=f.party,
                        currency=f.currency,
                        direction=FlowDirection.OUT,
                        category=f.category,
                        source=f.source,
                        amount=f.amount,
                        expected=when,
                        status=CashFlowStatus.SETTLED,
                        actual=when,
                        settled=f.amount,
                    )
                    labels.append((dup.id, dup.currency, when, kind))
                elif kind == "unusual_pair":
                    party = party_of[f.party] if f.party else None
                    others = [c for c in CURRENCIES if party is None or c not in party.currencies]
                    if not others:
                        continue
                    ccy = self.pick(others)
                    f.amount = f.settled = self.local_minor(
                        float(to_decimal(f.amount, f.currency)) * (START_FX.get(f.currency, 1.0)), ccy, round_to=10
                    )
                    f.currency = ccy
                    labels.append((f.id, ccy, f.expected, kind))
                elif kind == "structuring":
                    # One large payment split into several medium transfers just under a round threshold.
                    parts = int(self.rng.integers(3, 6))
                    each = self.local_minor(float(self.rng.uniform(1_800_000, 2_400_000)), f.currency, round_to=10)
                    f.direction, f.amount, f.settled = FlowDirection.OUT, each, each
                    labels.append((f.id, f.currency, f.expected, kind))
                    for k in range(1, parts):
                        when = min(self.t0, following(f.expected + timedelta(days=k // 2)))
                        extra = self.add_flow(
                            deal_id=None,
                            party=f.party,
                            currency=f.currency,
                            direction=FlowDirection.OUT,
                            category=f.category,
                            source=f.source,
                            amount=each - int(self.rng.integers(0, 1000)),
                            expected=when,
                            status=CashFlowStatus.SETTLED,
                            actual=when,
                        )
                        extra.settled = extra.amount
                        labels.append((extra.id, extra.currency, when, kind))
                elif kind == "drift":
                    # A counterparty's amounts creep upwards over about two months.
                    series = [
                        g
                        for g in candidates
                        if g.party == f.party and g.currency == f.currency and f.expected <= g.expected <= f.expected + timedelta(days=60)
                    ]
                    for k, g in enumerate(series[:10]):
                        g.amount = g.settled = int(g.amount * (1.0 + 0.25 * (k + 1)))
                        labels.append((g.id, g.currency, g.expected, kind))
                elif kind == "outflow_surge":
                    # A daily-level anomaly: many extra payments on one day in one currency.
                    day, ccy = f.expected, f.currency
                    for _ in range(int(self.rng.integers(15, 30))):
                        amount = self.local_minor(1_500_000 * float(np.exp(self.rng.normal(0, 0.5))), ccy, round_to=10)
                        self.add_flow(
                            deal_id=None,
                            party=f.party,
                            currency=ccy,
                            direction=FlowDirection.OUT,
                            category=CashFlowCategory.CUSTOMER,
                            source=CashFlowSource.SYNTHETIC,
                            amount=amount,
                            expected=day,
                            status=CashFlowStatus.SETTLED,
                            actual=day,
                            settled=amount,
                        )
                    labels.append((None, ccy, day, kind))

    def sweeps_and_accounts(self) -> None:
        """Steer each currency's cash along a path that lands exactly on TARGET_CASH at the reference date.

        A treasury funds shortfalls and places surpluses daily; the sweeps are booked as settled flows, so
        the cash history (rebuilt from flows, §5.12) and Cash(T0) (§5.5) stay consistent.
        """
        opening_date = self.start - timedelta(days=1)
        net: dict[str, dict[date, int]] = {c: {} for c in CURRENCIES}
        for f in self.flows:
            if f.status is CashFlowStatus.SETTLED and f.actual is not None and f.settled is not None:
                sign = 1 if f.direction is FlowDirection.IN else -1
                net[f.currency][f.actual] = net[f.currency].get(f.actual, 0) + sign * f.settled
        for ccy in CURRENCIES:
            end = TARGET_CASH[ccy] * 10 ** minor_units(ccy)
            start = int(end * 1.08)
            cash = start
            for i, d in enumerate(self.days):
                cash += net[ccy].get(d, 0)
                target = start + (end - start) * (i + 1) // len(self.days)
                sweep = end - cash if d == self.days[-1] else int(0.35 * (target - cash))
                if sweep:
                    self.add_flow(
                        deal_id=None,
                        party=None,
                        currency=ccy,
                        direction=FlowDirection.IN if sweep > 0 else FlowDirection.OUT,
                        category=CashFlowCategory.OTHER,
                        source=CashFlowSource.SYNTHETIC,
                        amount=abs(sweep),
                        expected=d,
                        status=CashFlowStatus.SETTLED,
                        actual=d,
                        settled=abs(sweep),
                        note="Treasury sweep",
                    )
                    cash += sweep
            kind = AccountType.CENTRAL_BANK_RESERVE if ccy in ("USD", "EUR") else AccountType.NOSTRO
            label = "central bank reserve account" if kind is AccountType.CENTRAL_BANK_RESERVE else "nostro account"
            self.out.rows["cash_accounts"].append(
                (det_id("account", ccy), ccy, f"{ccy} {label}", kind, to_decimal(start, ccy), opening_date, True)
            )

    def positions(self, parties: list[Party]) -> None:
        banks = [p for p in parties if p.type is CounterpartyType.BANK and p.active]
        corporates = [p for p in parties if p.type is CounterpartyType.CORPORATE and p.active]
        sovereign = {p.currencies[0]: p for p in parties if p.type is CounterpartyType.SOVEREIGN}
        central = {p.currencies[0]: p for p in parties if p.type is CounterpartyType.CENTRAL_BANK}
        rows = self.out.rows

        def amount(base: float, ccy: str, round_to: float = 1_000_000) -> Decimal:
            return to_decimal(self.local_minor(base, ccy, round_to if ccy != "JPY" else round_to * 100), ccy)

        n = 0

        names: list[str] = []

        def fund(
            name: str, kind: FundingType, ccy: str, party: Party | None, available: Decimal, utilised: Decimal, maturity: date | None
        ) -> None:
            nonlocal n
            if name in names:  # the same bank twice in one currency (small datasets): names are unique
                name = f"{name} {sum(x.startswith(name) for x in names) + 1}"
            names.append(name)
            rows["funding_sources"].append(
                (det_id("funding", n), name, kind, ccy, party.id if party else None, available, utilised, maturity, True)
            )
            n += 1

        for ccy in CURRENCIES:
            balance = amount(900_000_000 * SHARE[ccy] * float(np.exp(self.rng.normal(0, 0.1))), ccy)
            fund(f"Corporate deposits {ccy}", FundingType.CORPORATE_DEPOSITS, ccy, None, balance, balance, None)
            if ccy in ("USD", "EUR", "GBP"):
                retail = amount(1_400_000_000 * SHARE[ccy], ccy)
                fund(f"Retail deposits {ccy}", FundingType.RETAIL_DEPOSITS, ccy, None, retail, retail, None)
        for i in range(min(6, len(banks))):
            bank = banks[(i * 7) % len(banks)]
            ccy = ("USD", "EUR", "USD", "GBP", "EUR", "USD")[i]
            limit = amount(float(self.rng.choice([150, 200, 250, 400])) * 1e6 * (1 if ccy == "USD" else 0.8), ccy)
            drawn = (limit * Decimal(str(round(float(self.rng.uniform(0.1, 0.5)), 2)))).quantize(Decimal(1).scaleb(-minor_units(ccy)))
            fund(
                f"{bank.name} committed {ccy} line",
                FundingType.COMMITTED_LINE,
                ccy,
                bank,
                limit,
                drawn,
                following(self.t0 + timedelta(days=int(self.rng.integers(180, 720)))),
            )
        for i in range(min(4, len(banks))):
            bank = banks[(i * 11 + 3) % len(banks)]
            ccy = ("USD", "EUR", "SGD", "AUD")[i]
            limit = amount(100e6 * SHARE[ccy] / 0.2, ccy)
            fund(f"{bank.name} uncommitted {ccy} line", FundingType.UNCOMMITTED_LINE, ccy, bank, limit, Decimal(0), None)
        if banks:
            limit = to_decimal(self.local_minor(30_000_000_000 * START_FX["JPY"], "JPY", 1e8), "JPY")
            fund(
                "JPY repo facility",
                FundingType.REPO_FACILITY,
                "JPY",
                banks[1 % len(banks)],
                limit,
                (limit * Decimal("0.4")).quantize(Decimal(1)),
                following(self.t0 + timedelta(days=180)),
            )
        cb_limit = amount(500e6, "USD")
        fund("Standing central bank facility", FundingType.CENTRAL_BANK_FACILITY, "USD", central.get("USD"), cb_limit, Decimal(0), None)

        # About 40 securities. The ISIN-like identifiers get a real check digit (Luhn on the letter-expanded code).
        classes = (AssetClass.GOVT_BOND, AssetClass.SUPRANATIONAL, AssetClass.COVERED_BOND, AssetClass.CORPORATE_BOND)
        for i in range(40):
            ccy = self.pick(CURRENCIES, [SHARE[c] for c in CURRENCIES])
            cls = self.pick(classes, (50, 15, 20, 15))
            issuer = (
                sovereign.get(ccy)
                if cls is AssetClass.GOVT_BOND
                else self.pick(banks)
                if cls is AssetClass.COVERED_BOND and banks
                else self.pick(corporates)
                if cls is AssetClass.CORPORATE_BOND and corporates
                else None
            )
            maturity = following(self.t0 + timedelta(days=int(self.rng.integers(120, 3650))))
            coupon = round(self.policy_rate(ccy, self.t0) * 100 + float(self.rng.uniform(-0.5, 1.5)), 2)
            label = {
                AssetClass.GOVT_BOND: "Govt",
                AssetClass.SUPRANATIONAL: "Supranational",
                AssetClass.COVERED_BOND: "Covered",
                AssetClass.CORPORATE_BOND: "Corp",
            }[cls]
            market_value = amount(28e6 * float(np.exp(self.rng.normal(0, 0.6))), ccy, round_to=100_000)
            rows["liquid_assets"].append(
                (
                    det_id("security", i),
                    isin(HOME[ccy] if cls is not AssetClass.SUPRANATIONAL else "XS", i),
                    f"{ccy} {label} {coupon:.2f}% {maturity.year}",
                    cls,
                    ccy,
                    issuer.id if issuer else None,
                    market_value,
                    Decimal(HAIRCUT[cls]),
                    bool(self.rng.random() < 0.15),
                    maturity,
                    True,
                )
            )

        # About 40 manual FX positions not captured elsewhere (A2).
        counterparties = [p for p in parties if p.active and p.type in (CounterpartyType.BANK, CounterpartyType.CORPORATE)]
        for i in range(40):
            ccy = self.pick(CURRENCIES[1:], [SHARE[c] for c in CURRENCIES[1:]])
            kind = self.pick(tuple(ExposureType), (25, 45, 15, 15))
            position = self.pick(tuple(Position))
            value = (
                following(self.t0 + timedelta(days=2 if kind is ExposureType.FX_SPOT else int(self.rng.integers(7, 270))))
                if kind in (ExposureType.FX_SPOT, ExposureType.FX_FORWARD)
                else None
            )
            party = self.pick(counterparties) if counterparties and kind is not ExposureType.OTHER else None
            describe = {
                ExposureType.FX_SPOT: f"Spot {'purchase' if position is Position.LONG else 'sale'} of {ccy}",
                ExposureType.FX_FORWARD: f"{'Buy' if position is Position.LONG else 'Sell'} {ccy} forward against USD",
                ExposureType.OFF_BALANCE_SHEET: "Documentary credit receivable" if position is Position.LONG else "Guarantee issued",
                ExposureType.OTHER: "Accrued income" if position is Position.LONG else "Tax payable",
            }[kind]
            rows["currency_exposures"].append(
                (
                    det_id("exposure", i),
                    ccy,
                    kind,
                    position,
                    amount(12e6 * float(np.exp(self.rng.normal(0, 0.7))), ccy, round_to=100_000),
                    value,
                    party.id if party else None,
                    describe,
                    True,
                )
            )

    # ----- assembly -----

    def run(self) -> Dataset:
        parties = self.counterparties()
        self.rating_history(parties)
        self.fx_rates()
        self.deals(parties)
        self.operational_flows(parties)
        self.anomalies(parties)
        self.sweeps_and_accounts()
        self.positions(parties)
        rows = self.out.rows["cash_flows"]
        for f in self.flows:
            rows.append(
                (
                    f.id,
                    f"CF-{f.expected:%Y%m%d}-{f.n:06d}",
                    f.deal_id,
                    f.party,
                    f.currency,
                    f.direction,
                    f.category,
                    f.source,
                    to_decimal(f.amount, f.currency),
                    f.expected,
                    None if f.settled is None else to_decimal(f.settled, f.currency),
                    f.actual,
                    f.status,
                    f.note,
                    True,
                )
            )
        return self.out


def isin(country: str, n: int) -> str:
    """A 12-character ISIN-format code with a valid check digit. Synthetic: the body says LRS."""
    body = f"{country}LRS{n:06d}"
    digits = "".join(str(int(ch, 36)) for ch in body)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 == 0 else 1)
        total += d // 10 + d % 10
    return body + str((10 - total % 10) % 10)


def generate(config: SeedConfig) -> Dataset:
    return Generator(config).run()
