"""Schema conventions (TECHNICAL_PLAN §3.1), checked on the models without a database."""

from sqlalchemy.orm import configure_mappers

import app.models  # noqa: F401  (registers every table)
from app.db.base import Base

#: Mutable tables carry timestamps, authors and an optimistic-locking version (§3.1).
AUDITED = {
    "counterparties",
    "money_market_deals",
    "cash_flows",
    "funding_sources",
    "liquid_assets",
    "cash_accounts",
    "currency_exposures",
    "users",
}


def test_foreign_keys_restrict_deletes() -> None:
    lenient = [
        f"{fk.parent.table.name}.{fk.parent.name}"
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.ondelete != "RESTRICT"
    ]
    assert lenient == []


def test_mutable_tables_are_audited_and_versioned() -> None:
    configure_mappers()
    for mapper in Base.registry.mappers:
        table = mapper.tables[0].name
        if table in AUDITED:
            assert {"created_at", "updated_at", "created_by", "updated_by", "version"} <= set(mapper.columns.keys()), table
            assert mapper.version_id_col is not None, table


def test_master_data_records_synthetic_provenance() -> None:
    master = AUDITED - {"users"}
    for name in master:
        assert "is_synthetic" in Base.metadata.tables[name].c, name


def test_money_columns_are_exact_decimals() -> None:
    for table in Base.metadata.tables.values():
        for column in table.c:
            if column.name in {"amount", "principal", "market_value", "opening_balance", "exposure_amount", "available_amount"}:
                assert (column.type.precision, column.type.scale) == (20, 4), f"{table.name}.{column.name}"  # type: ignore[attr-defined]
