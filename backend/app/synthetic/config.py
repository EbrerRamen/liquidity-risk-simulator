"""What the generator is asked to produce. Same config, same dataset (§6.1)."""

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

#: Bump when the generator's output changes for the same config, so seed_runs tell datasets apart.
GENERATOR_VERSION = "1.0.0"


@dataclass(frozen=True)
class SeedConfig:
    seed: int = 42
    #: The business date the data is generated around; becomes app_settings.business_date.
    reference_date: date = date(2026, 11, 12)
    history_days: int = 3 * 365
    forward_days: int = 365
    counterparties: int = 200
    #: Average new money-market deals per business day.
    deals_per_day: float = 10.0
    #: Average customer receipts plus payments per business day, all currencies together.
    customer_flows_per_day: float = 160.0
    #: Share of flows carrying an injected, labelled anomaly.
    anomaly_rate: float = 0.005
    #: B_min written to app_settings, in the base currency.
    min_liquidity_buffer: int = 600_000_000
    extra: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["reference_date"] = self.reference_date.isoformat()
        return out


#: A few months of data, for fast tests.
SMALL = SeedConfig(history_days=120, forward_days=120, counterparties=40, deals_per_day=3.0, customer_flows_per_day=30.0)
