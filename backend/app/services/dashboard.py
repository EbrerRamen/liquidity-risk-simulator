"""Dashboard v1 (TECHNICAL_PLAN §4.3, M3.4): SQL aggregates over the data tables, with the §5 formulas.

T0 is always the business date. Every endpoint reports in one currency: the base
for the consolidated view (currency=ALL, converted at S_c(T0)), else the chosen
currency in its own units. A currency with no FX rate yet is left out of
consolidated totals rather than guessed.

Phase 4 replaces the liquidity figures with the engine (§5.6 to 5.9); this module
keeps to what simple aggregates can give.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from sqlalchemy import and_, case, func, not_, select, true
from sqlalchemy.orm import Session

from app.core.calendar import preceding
from app.core.errors import FieldError, ValidationFailed
from app.models import AppSettings, CashAccount, CashFlow, Counterparty, FundingSource, FxRate, LiquidAsset, MoneyMarketDeal
from app.models.enums import CashFlowStatus, DealDirection, FlowDirection, FundingType
from app.schemas import dashboard as s
from app.services.common import Context, context, rates_table
from app.services.counterparties import LIVE_DEALS, exposure_columns
from app.services.liquid_assets import LIQUIDITY_VALUE

ZERO = Decimal(0)
RATIO = Decimal("0.000001")
SLCI_DAYS = 30  # fixed window, whatever the horizon (§5.9)
INFLOW_CAP = Decimal("0.75")
SINGLE_NAME_LIMIT = Decimal("0.10")  # §5.10
WEEKLY_ABOVE_DAYS = 75  # inflows-outflows: weekly buckets once lookback + horizon exceeds this
EN_DASH, MINUS = "\u2013", "\u2212"  # typographic, as the UI shows them
LADDER = (
    ("O/N", 1, 1),
    (f"2{EN_DASH}7d", 2, 7),
    (f"8{EN_DASH}14d", 8, 14),
    (f"15{EN_DASH}30d", 15, 30),
    (f"31{EN_DASH}90d", 31, 90),
    (f"91{EN_DASH}180d", 91, 180),
    (f"181{EN_DASH}365d", 181, 365),
)


def _ratio(x: Decimal) -> Decimal:
    return x.quantize(RATIO)


def _days(first: date, n: int) -> list[date]:
    return [first + timedelta(days=i) for i in range(n)]


# ---------- scope: which currencies, in which reporting currency ----------


@dataclass(frozen=True)
class Scope:
    ctx: Context
    currency: str | None  # None: consolidated
    rates: Mapping[str, Decimal]  # S_c(T0)
    min_buffer: Decimal
    include_facilities: bool

    @property
    def t0(self) -> date:
        return self.ctx.business_date

    @property
    def consolidated(self) -> bool:
        return self.currency is None

    @property
    def report(self) -> str:
        return self.currency or self.ctx.base_currency

    def factor(self, ccy: str, rates: Mapping[str, Decimal] | None = None) -> Decimal | None:
        """Reporting units per unit of `ccy`; None when it can't be converted (excluded from totals)."""
        if self.currency is not None:
            return Decimal(1) if ccy == self.currency else None
        return (self.rates if rates is None else rates).get(ccy)

    def convert(self, amount: Decimal, ccy: str, rates: Mapping[str, Decimal] | None = None) -> Decimal:
        f = self.factor(ccy, rates)
        return ZERO if f is None else amount * f

    def money(self, amount: Decimal) -> Decimal:
        return self.ctx.money(amount, self.report)

    def only(self, column: Any) -> Any:
        return true() if self.currency is None else column == self.currency


def scope(db: Session, currency: str) -> Scope:
    ctx = context(db)
    settings = db.get_one(AppSettings, 1)
    code = currency.upper()
    if code != "ALL" and code not in ctx.minor_units:
        raise ValidationFailed(
            f'Unknown currency "{currency}".', errors=[FieldError(field="currency", message="use ALL or a currency code")]
        )
    t = rates_table(ctx.business_date, ctx.base_currency)
    return Scope(
        ctx=ctx,
        currency=None if code == "ALL" else code,
        rates=dict(db.execute(select(t.c.currency_code, t.c.rate)).all()),
        min_buffer=settings.min_liquidity_buffer,
        include_facilities=settings.include_facilities_default,
    )


def _rates_on(db: Session, ctx: Context, d: date) -> dict[str, Decimal]:
    t = rates_table(d, ctx.base_currency)
    return dict(db.execute(select(t.c.currency_code, t.c.rate)).all())


def _rate_path(db: Session, ctx: Context, days: list[date]) -> dict[date, dict[str, Decimal]]:
    """S_c(d) for each day: the latest rate on or before d (§5.2, §5.12)."""
    current = _rates_on(db, ctx, days[0])
    changes: dict[date, list[tuple[str, Decimal]]] = defaultdict(list)
    for ccy, d, rate in db.execute(
        select(FxRate.currency_code, FxRate.rate_date, FxRate.rate_to_base).where(FxRate.rate_date > days[0], FxRate.rate_date <= days[-1])
    ):
        changes[d].append((ccy, rate))
    out = {}
    for d in days:
        current.update(changes.get(d, ()))
        out[d] = dict(current)
    return out


# ---------- opening liquidity (§5.5) ----------


@dataclass
class Components:
    cash: Decimal = ZERO
    securities: Decimal = ZERO
    facilities: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.cash + self.securities + self.facilities


def _cash_at(db: Session, sc: Scope, d: date) -> dict[str, Decimal]:
    """Cash_c(d) = OB_c + settled IN - settled OUT with actual_date in (D_c, d], per currency in scope."""
    signed = case((CashFlow.direction == FlowDirection.IN, CashFlow.settled_amount), else_=-CashFlow.settled_amount)
    movement = (
        select(func.coalesce(func.sum(signed), 0))
        .where(
            CashFlow.currency_code == CashAccount.currency_code,
            CashFlow.status == CashFlowStatus.SETTLED,
            CashFlow.actual_date > CashAccount.opening_date,
            CashFlow.actual_date <= d,
        )
        .scalar_subquery()
    )
    rows = db.execute(select(CashAccount.currency_code, CashAccount.opening_balance + movement).where(sc.only(CashAccount.currency_code)))
    return {ccy: amount for ccy, amount in rows}  # noqa: C416 (dict(rows) loses the row types)


def _components(db: Session, sc: Scope, cash_date: date | None = None) -> dict[str, Components]:
    """L0,c split by component, in each currency's own units. Securities and lines are today's (no history)."""
    out: dict[str, Components] = defaultdict(Components)
    for ccy, amount in _cash_at(db, sc, cash_date or sc.t0).items():
        out[ccy].cash = amount
    for ccy, amount in db.execute(
        select(LiquidAsset.currency_code, func.sum(LIQUIDITY_VALUE))
        .where(sc.only(LiquidAsset.currency_code))
        .group_by(LiquidAsset.currency_code)
    ):
        out[ccy].securities = amount
    if sc.include_facilities:
        for ccy, amount in db.execute(
            select(FundingSource.currency_code, func.sum(FundingSource.available_amount - FundingSource.utilized_amount))
            .where(FundingSource.funding_type == FundingType.COMMITTED_LINE, sc.only(FundingSource.currency_code))
            .group_by(FundingSource.currency_code)
        ):
            out[ccy].facilities = amount
    return dict(out)


def _in_reporting(sc: Scope, parts: Mapping[str, Components], rates: Mapping[str, Decimal] | None = None) -> Components:
    total = Components()
    for ccy, c in parts.items():
        total.cash += sc.convert(c.cash, ccy, rates)
        total.securities += sc.convert(c.securities, ccy, rates)
        total.facilities += sc.convert(c.facilities, ccy, rates)
    return total


# ---------- daily flows ----------


@dataclass
class Day:
    date: date
    inflows: Decimal = ZERO
    outflows: Decimal = ZERO

    @property
    def net(self) -> Decimal:
        return self.inflows - self.outflows


def _add(day: Day, direction: FlowDirection, amount: Decimal) -> None:
    if direction is FlowDirection.IN:
        day.inflows += amount
    else:
        day.outflows += amount


def _projected(db: Session, sc: Scope, n: int) -> list[Day]:
    """I_t, O_t for t = 1..n (§5.4, §5.6): overdue outflows fall on day 1, overdue inflows are left out."""
    t0 = sc.t0
    days = [Day(d) for d in _days(t0 + timedelta(days=1), n)]
    rows = db.execute(
        select(CashFlow.currency_code, CashFlow.direction, CashFlow.expected_date, func.sum(CashFlow.amount))
        .where(
            CashFlow.status == CashFlowStatus.PROJECTED,
            CashFlow.expected_date <= t0 + timedelta(days=n),
            not_(and_(CashFlow.expected_date <= t0, CashFlow.direction == FlowDirection.IN)),
            sc.only(CashFlow.currency_code),
        )
        .group_by(CashFlow.currency_code, CashFlow.direction, CashFlow.expected_date)
    )
    for ccy, direction, expected, amount in rows:
        _add(days[max(1, (expected - t0).days) - 1], direction, sc.convert(amount, ccy))
    return days


def _settled(db: Session, sc: Scope, days: list[date], rates: Mapping[date, Mapping[str, Decimal]] | None) -> list[Day]:
    """Settled flows by actual date. The consolidated view converts each day at that day's rate."""
    out = {d: Day(d) for d in days}
    rows = db.execute(
        select(CashFlow.currency_code, CashFlow.direction, CashFlow.actual_date, func.sum(CashFlow.settled_amount))
        .where(
            CashFlow.status == CashFlowStatus.SETTLED,
            CashFlow.actual_date >= days[0],
            CashFlow.actual_date <= days[-1],
            sc.only(CashFlow.currency_code),
        )
        .group_by(CashFlow.currency_code, CashFlow.direction, CashFlow.actual_date)
    )
    for ccy, direction, d, amount in rows:
        if d is not None and amount is not None:  # always set on SETTLED rows (check constraint)
            _add(out[d], direction, sc.convert(amount, ccy, rates[d] if rates else None))
    return list(out.values())


# ---------- the liquidity path (§5.6, §5.8) ----------


@dataclass
class Path:
    opening: Decimal
    days: list[Day]
    balances: list[Decimal]
    min_buffer: Decimal | None
    breach: date | None = None
    low: tuple[date, Decimal] = (date.min, ZERO)

    @property
    def inflows(self) -> Decimal:
        return sum((d.inflows for d in self.days), ZERO)

    @property
    def outflows(self) -> Decimal:
        return sum((d.outflows for d in self.days), ZERO)


def _path(sc: Scope, opening: Decimal, days: list[Day]) -> Path:
    """AL_t = L0 + cumulative net. B_min is set on the consolidated position only, so breaches are found there."""
    buffer = sc.min_buffer if sc.consolidated else None
    p = Path(opening=opening, days=days, balances=[], min_buffer=buffer)
    al = opening
    for i, d in enumerate(days):
        al += d.net
        p.balances.append(al)
        if i == 0 or al < p.low[1]:
            p.low = (d.date, al)
        if buffer is not None and p.breach is None and al < buffer:
            p.breach = d.date
    return p


def _slci(opening: Decimal, days: list[Day]) -> Decimal | None:
    """SLCI_30 = L0 / (O - min(I, 0.75·O)) over days 1..30 (§5.9); null when nothing flows out."""
    window = days[:SLCI_DAYS]
    o = sum((d.outflows for d in window), ZERO)
    i = sum((d.inflows for d in window), ZERO)
    net_out = o - min(i, INFLOW_CAP * o)
    return _ratio(opening / net_out) if net_out > 0 else None


# ---------- deals ----------


def _maturing(sc: Scope, horizon: int) -> Any:
    """Live deals maturing in (T0, T0 + horizon], in scope."""
    return and_(
        MoneyMarketDeal.settlement_status.in_(LIVE_DEALS),
        MoneyMarketDeal.maturity_date > sc.t0,
        MoneyMarketDeal.maturity_date <= sc.t0 + timedelta(days=horizon),
        sc.only(MoneyMarketDeal.currency_code),
    )


def _overdue_inflows(db: Session, sc: Scope) -> s.Memo:
    rows = db.execute(
        select(CashFlow.currency_code, func.count(), func.sum(CashFlow.amount))
        .where(
            CashFlow.status == CashFlowStatus.PROJECTED,
            CashFlow.direction == FlowDirection.IN,
            CashFlow.expected_date <= sc.t0,
            sc.only(CashFlow.currency_code),
        )
        .group_by(CashFlow.currency_code)
    ).all()
    return s.Memo(count=sum(n for _, n, _ in rows), amount=sc.money(sum((sc.convert(a, c) for c, _, a in rows), ZERO)))


def _band_counts(db: Session) -> tuple[int, s.BandCounts]:
    """Active counterparties by analyst classification. Model bands arrive with risk assessments (Phase 6)."""
    rows = db.execute(
        select(Counterparty.risk_classification, func.count()).where(Counterparty.is_active).group_by(Counterparty.risk_classification)
    ).all()
    counts = {band.value: n for band, n in rows}
    return sum(counts.values()), s.BandCounts(**counts)


# ---------- endpoints ----------


def kpis(db: Session, currency: str, horizon: int) -> s.Kpis:
    sc = scope(db, currency)
    parts = _components(db, sc)
    opening = _in_reporting(sc, parts)
    flows = _projected(db, sc, max(horizon, SLCI_DAYS))
    p = _path(sc, opening.total, flows[:horizon])

    # Previous business day: cash rebuilt from settled flows; securities and lines at today's values.
    prev = preceding(sc.t0 - timedelta(days=1))
    prev_parts = _components(db, sc, cash_date=prev)
    previous = _in_reporting(sc, prev_parts, _rates_on(db, sc.ctx, prev) if sc.consolidated else None)

    count, borrow, lend = 0, ZERO, ZERO
    for ccy, direction, n, principal in db.execute(
        select(MoneyMarketDeal.currency_code, MoneyMarketDeal.direction, func.count(), func.sum(MoneyMarketDeal.principal))
        .where(_maturing(sc, horizon))
        .group_by(MoneyMarketDeal.currency_code, MoneyMarketDeal.direction)
    ):
        count += n
        if direction is DealDirection.BORROW:
            borrow += sc.convert(principal, ccy)
        else:
            lend += sc.convert(principal, ccy)

    survival = None
    if p.min_buffer is not None:
        survival = s.Survival(
            min_buffer=sc.money(p.min_buffer),
            survival_days=(p.breach - sc.t0).days - 1 if p.breach else None,
            first_breach_date=p.breach,
            min_available_liquidity=sc.money(p.low[1]),
            min_date=p.low[0],
            funding_requirement=sc.money(max(ZERO, p.min_buffer - p.low[1])),
        )
    total, analyst = _band_counts(db)

    return s.Kpis(
        as_of=sc.t0,
        horizon_days=horizon,
        currency=sc.report,
        consolidated=sc.consolidated,
        facilities_included=sc.include_facilities,
        available_liquidity=sc.money(opening.total),
        available_liquidity_previous=sc.money(previous.total),
        opening_breakdown=s.Breakdown(
            cash=sc.money(opening.cash), securities=sc.money(opening.securities), facilities=sc.money(opening.facilities)
        ),
        expected_inflows=sc.money(p.inflows),
        expected_outflows=sc.money(p.outflows),
        net_cash_flow=sc.money(p.inflows - p.outflows),
        maturities=s.Maturities(count=count, borrow=sc.money(borrow), lend=sc.money(lend)),
        slci_30d=_slci(opening.total, flows),
        slci_30d_previous=None,
        survival=survival,
        high_risk_counterparties=s.HighRisk(count=analyst.HIGH + analyst.CRITICAL, total=total, assessed=0, disagreements=0),
        active_scenarios=None,
        overdue_inflows=_overdue_inflows(db, sc),
    )


def _projection_path(db: Session, sc: Scope, horizon: int) -> Path:
    return _path(sc, _in_reporting(sc, _components(db, sc)).total, _projected(db, sc, horizon))


def projection(db: Session, currency: str, horizon: int) -> s.Projection:
    sc = scope(db, currency)
    p = _projection_path(db, sc, horizon)
    return s.Projection(
        currency=sc.report,
        opening_liquidity=sc.money(p.opening),
        min_buffer=None if p.min_buffer is None else sc.money(p.min_buffer),
        first_breach_date=p.breach,
        min=s.LowPoint(date=p.low[0], value=sc.money(p.low[1])),
        series=[
            s.ProjectionPoint(
                date=d.date,
                inflows=sc.money(d.inflows),
                outflows=sc.money(d.outflows),
                net=sc.money(d.net),
                available_liquidity=sc.money(al),
            )
            for d, al in zip(p.days, p.balances, strict=True)
        ],
    )


def cash_history(db: Session, currency: str, lookback: int) -> s.CashHistory:
    """Cash_c(d) for the `lookback` days ending at T0 (§5.12), walked back from Cash_c(T0) through settled flows."""
    sc = scope(db, currency)
    days = _days(sc.t0 - timedelta(days=lookback - 1), lookback)
    opened = dict(db.execute(select(CashAccount.currency_code, CashAccount.opening_date).where(sc.only(CashAccount.currency_code))).all())
    nets: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
    signed = case((CashFlow.direction == FlowDirection.IN, CashFlow.settled_amount), else_=-CashFlow.settled_amount)
    for ccy, d, net in db.execute(
        select(CashFlow.currency_code, CashFlow.actual_date, func.sum(signed))
        .where(
            CashFlow.status == CashFlowStatus.SETTLED,
            CashFlow.actual_date > days[0],
            CashFlow.actual_date <= sc.t0,
            sc.only(CashFlow.currency_code),
        )
        .group_by(CashFlow.currency_code, CashFlow.actual_date)
    ):
        nets[ccy, d] = net

    balance = _cash_at(db, sc, sc.t0)
    local: dict[date, dict[str, Decimal]] = {}
    for d in reversed(days):
        local[d] = dict(balance)
        for ccy in balance:
            if d > opened[ccy]:
                balance[ccy] -= nets.get((ccy, d), ZERO)

    path = _rate_path(db, sc.ctx, days) if sc.consolidated else None
    series = []
    for d in days:
        rates = path[d] if path else None
        series.append(s.CashPoint(date=d, cash=sc.money(sum((sc.convert(v, c, rates) for c, v in local[d].items()), ZERO))))
    return s.CashHistory(currency=sc.report, series=series)


def _buckets(days: list[Day], size: int, kind: Literal["actual", "projected"], backwards: bool, sc: Scope) -> list[s.FlowBucket]:
    """Blocks of `size` days. Actual blocks are anchored back from T0, projected ones forward from it (§5.6)."""
    n = len(days)
    starts = [max(0, end - size) for end in range(n, 0, -size)][::-1] if backwards else list(range(0, n, size))
    out = []
    for i, start in enumerate(starts):
        stop = starts[i + 1] if backwards and i + 1 < len(starts) else min(n, start + size)
        chunk = days[start:stop]
        inflows = sum((d.inflows for d in chunk), ZERO)
        outflows = sum((d.outflows for d in chunk), ZERO)
        out.append(
            s.FlowBucket(
                start=chunk[0].date,
                end=chunk[-1].date,
                kind=kind,
                inflows=sc.money(inflows),
                outflows=sc.money(outflows),
                net=sc.money(inflows - outflows),
            )
        )
    return out


def flows(db: Session, currency: str, horizon: int, lookback: int, granularity: s.Granularity | None) -> s.Flows:
    """Actual flows (settled, at each day's rate) for the lookback, then projected flows (at S(T0)) for the horizon."""
    sc = scope(db, currency)
    days = _days(sc.t0 - timedelta(days=lookback - 1), lookback)
    actual = _settled(db, sc, days, _rate_path(db, sc.ctx, days) if sc.consolidated else None)
    projected = _projected(db, sc, horizon)
    granularity = granularity or ("week" if lookback + horizon > WEEKLY_ABOVE_DAYS else "day")
    size = 7 if granularity == "week" else 1
    return s.Flows(
        currency=sc.report,
        granularity=granularity,
        buckets=_buckets(actual, size, "actual", True, sc) + _buckets(projected, size, "projected", False, sc),
    )


def maturity_schedule(db: Session, currency: str, horizon: int) -> s.MaturitySchedule:
    sc = scope(db, currency)
    rows = db.execute(
        select(
            MoneyMarketDeal.currency_code,
            MoneyMarketDeal.direction,
            MoneyMarketDeal.maturity_date,
            func.count(),
            func.sum(MoneyMarketDeal.principal),
        )
        .where(_maturing(sc, horizon))
        .group_by(MoneyMarketDeal.currency_code, MoneyMarketDeal.direction, MoneyMarketDeal.maturity_date)
    ).all()
    buckets = []
    for label, lo, hi in LADDER:
        if lo > horizon:
            break
        hi = min(hi, horizon)
        amounts = {DealDirection.LEND: ZERO, DealDirection.BORROW: ZERO}
        counts = {DealDirection.LEND: 0, DealDirection.BORROW: 0}
        for ccy, direction, maturity, n, principal in rows:
            if lo <= (maturity - sc.t0).days <= hi:
                amounts[direction] += sc.convert(principal, ccy)
                counts[direction] += n
        buckets.append(
            s.MaturityBucket(
                bucket=label,
                from_day=lo,
                to_day=hi,
                lend=sc.money(amounts[DealDirection.LEND]),
                borrow=sc.money(amounts[DealDirection.BORROW]),
                lend_count=counts[DealDirection.LEND],
                borrow_count=counts[DealDirection.BORROW],
            )
        )
    return s.MaturitySchedule(currency=sc.report, buckets=buckets)


def currency_distribution(db: Session) -> s.CurrencyDistribution:
    """L0,c per currency: local amount and base equivalent at S_c(T0)."""
    sc = scope(db, "ALL")
    base = sc.ctx.base_currency
    rows = []
    for ccy, c in _components(db, sc).items():
        if c.total == 0:
            continue
        rate = sc.rates.get(ccy)
        rows.append((ccy, c.total, None if rate is None else c.total * rate))
    total = sum((b for _, _, b in rows if b is not None), ZERO)
    rows.sort(key=lambda r: (r[2] is None, -(r[2] or ZERO), r[0]))
    return s.CurrencyDistribution(
        base_currency=base,
        total=sc.ctx.money(total, base),
        items=[
            s.CurrencyShare(
                currency=ccy,
                amount=sc.ctx.money(local, ccy),
                amount_base=None if b is None else sc.ctx.money(b, base),
                share=_ratio(b / total) if b is not None and total else None,
            )
            for ccy, local, b in rows
        ],
    )


def concentration(db: Session, basis: Literal["funding", "credit"], top: int) -> s.Concentration:
    """Shares and HHI over every counterparty with exposure on this basis (§5.10), in the base currency.

    Inactive counterparties count too: deactivating a name doesn't remove what is still outstanding with it.
    """
    ctx = context(db)
    funding, credit, _, joins = exposure_columns(ctx)
    x = (funding if basis == "funding" else credit).label("x")
    stmt = select(Counterparty.id, Counterparty.name, Counterparty.counterparty_type, Counterparty.risk_classification, x)
    for target, on in joins:
        stmt = stmt.outerjoin(target, on)
    ranked = db.execute(stmt.where(x > 0).order_by(x.desc(), Counterparty.name)).all()
    total = sum((r.x for r in ranked), ZERO)
    shares = [r.x / total for r in ranked] if total else []
    hhi = sum((sh * sh for sh in shares), ZERO) if shares else None
    tail = sum((r.x for r in ranked[top:]), ZERO)
    base = ctx.base_currency
    return s.Concentration(
        basis=basis,
        currency=base,
        total=ctx.money(total, base),
        hhi=None if hhi is None else _ratio(hhi),
        effective_n=None if not hhi else _ratio(1 / hhi),
        top_share_1=_ratio(shares[0]) if shares else None,
        top_share_5=_ratio(sum(shares[:5], ZERO)) if shares else None,
        single_name_limit=SINGLE_NAME_LIMIT,
        items=[
            s.ConcentrationItem(
                counterparty_id=r.id,
                name=r.name,
                type=r.counterparty_type,
                exposure=ctx.money(r.x, base),
                share=_ratio(sh),
                band=r.risk_classification,  # until model bands exist (Phase 6)
            )
            for r, sh in zip(ranked[:top], shares[:top], strict=True)
        ],
        others=s.Others(count=max(0, len(ranked) - top), exposure=ctx.money(tail, base), share=_ratio(tail / total) if total else ZERO),
    )


def risk_distribution(db: Session) -> s.RiskDistribution:
    total, analyst = _band_counts(db)
    return s.RiskDistribution(total=total, assessed=0, model=s.BandCounts(), analyst=analyst, disagreements=0, anomalies=[])


def upcoming_maturities(db: Session, currency: str, horizon: int, limit: int) -> s.UpcomingMaturities:
    sc = scope(db, currency)
    where = _maturing(sc, horizon)
    total = db.scalar(select(func.count()).select_from(MoneyMarketDeal).where(where)) or 0
    rows = db.execute(
        select(MoneyMarketDeal, Counterparty.name, Counterparty.risk_classification)
        .join(Counterparty, Counterparty.id == MoneyMarketDeal.counterparty_id)
        .where(where)
        .order_by(MoneyMarketDeal.maturity_date, MoneyMarketDeal.deal_reference)
        .limit(limit)
    ).all()
    ctx = sc.ctx
    items = []
    for deal, name, band in rows:
        rate = sc.rates.get(deal.currency_code)
        items.append(
            s.UpcomingMaturity(
                deal_id=deal.id,
                reference=deal.deal_reference,
                counterparty=name,
                counterparty_band=band,
                deal_type=deal.deal_type,
                direction=deal.direction,
                currency=deal.currency_code,
                principal=ctx.money(deal.principal, deal.currency_code),
                principal_base=None if rate is None else ctx.money(deal.principal * rate, ctx.base_currency),
                rate=deal.interest_rate,
                maturity_date=deal.maturity_date,
            )
        )
    return s.UpcomingMaturities(total=total, items=items)


# ---------- findings: deterministic checks over the same figures ----------


def _compact(x: Decimal) -> str:
    """35.2m, 1.25bn, 480k: rounded half up, as the UI rounds."""
    sign, a = (MINUS if x < 0 else ""), abs(x)
    for unit, suffix, places in ((Decimal("1e9"), "bn", "0.01"), (Decimal("1e6"), "m", "0.1"), (Decimal("1e3"), "k", "1")):
        if a >= unit or suffix == "k":
            return f"{sign}{(a / unit).quantize(Decimal(places), ROUND_HALF_UP)}{suffix}"
    raise AssertionError  # unreachable


def _short(d: date) -> str:
    return f"{d:%d %b}"


def _names(items: list[str], most: int = 3) -> str:
    shown = ", ".join(items[:most])
    return f"{shown} and {len(items) - most} more" if len(items) > most else shown


def findings(db: Session, currency: str, horizon: int) -> list[s.Finding]:
    """The dashboard subset of the insights engine (Phase 6 adds the rest)."""
    sc = scope(db, currency)
    p = _projection_path(db, sc, horizon)

    def fmt(x: Decimal) -> str:
        return f"{_compact(x)} {sc.report}"

    out: list[s.Finding] = []
    if p.min_buffer is not None and p.breach:
        low_date, low = p.low
        out.append(
            s.Finding(
                id="breach",
                severity="critical",
                title=f"Buffer breach on {_short(p.breach)}",
                detail=(
                    f"Available liquidity falls below the {fmt(p.min_buffer)} minimum buffer on day {(p.breach - sc.t0).days}, "
                    f"reaching {fmt(low)} on {_short(low_date)}. Funding requirement {fmt(p.min_buffer - low)}."
                ),
                link=s.FindingLink(label="Liquidity position", to=f"/liquidity/position?horizon={horizon}"),
            )
        )

    worst = min(p.days, key=lambda d: d.net, default=None)
    if worst is not None and worst.net < 0:
        refs = db.execute(
            select(MoneyMarketDeal.deal_reference, Counterparty.name)
            .join(Counterparty, Counterparty.id == MoneyMarketDeal.counterparty_id)
            .where(
                MoneyMarketDeal.settlement_status.in_(LIVE_DEALS),
                MoneyMarketDeal.maturity_date == worst.date,
                MoneyMarketDeal.direction == DealDirection.BORROW,
                sc.only(MoneyMarketDeal.currency_code),
            )
            .order_by(MoneyMarketDeal.deal_reference)
        ).all()
        why = f" driven by {_names([f'{ref} ({name})' for ref, name in refs])}" if refs else ""
        day = worst.date.isoformat()
        out.append(
            s.Finding(
                id="largest-outflow",
                severity="warning",
                title=f"Largest net outflow on {_short(worst.date)}",
                detail=f"Net {fmt(worst.net)}{why}.",
                link=s.FindingLink(label="Cash flows", to=f"/data/cash-flows?expected_from={day}&expected_to={day}"),
            )
        )

    conc = concentration(db, "funding", 10)
    over = [i for i in conc.items if i.share > conc.single_name_limit]
    if over:
        out.append(
            s.Finding(
                id="single-name",
                severity="warning",
                title=f"{len(over)} funding provider{'s' if len(over) > 1 else ''} above the 10% single-name limit",
                detail=" · ".join(f"{o.name} {o.share * 100:.1f}%" for o in over),
                link=s.FindingLink(label="Concentration", to="/liquidity/concentration?basis=funding"),
            )
        )

    # Disagreements need model assessments (Phase 6): no finding until then.

    overdue = _overdue_inflows(db, sc)
    if overdue.count:
        out.append(
            s.Finding(
                id="overdue",
                severity="info",
                title=f"{overdue.count} overdue inflow{'s' if overdue.count > 1 else ''} excluded",
                detail=f"{fmt(overdue.amount)} expected but not received. Conservatively excluded from projections.",
                link=s.FindingLink(label="Cash flows", to="/data/cash-flows?view=overdue"),
            )
        )
    return out
