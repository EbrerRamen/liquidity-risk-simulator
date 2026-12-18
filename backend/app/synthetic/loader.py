"""Load a generated dataset into PostgreSQL (TECHNICAL_PLAN §6.1).

Replaces every synthetic and master-data table in one transaction with COPY,
moves the business date to the dataset's reference date, records a seed_runs
row and one audit entry. Users, sessions and the audit trail are kept.
"""

import os
import time
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Connection, func, insert, select, text, update

from app.core.security import PASSWORD_MIN_LENGTH, hash_password
from app.models import AppSettings, AuditLog, SeedRun, User
from app.models.enums import AuditAction, Role
from app.synthetic.config import GENERATOR_VERSION, SeedConfig
from app.synthetic.generator import COLUMNS, TABLES, Dataset

#: Replaced on every seed, children first. Not users, refresh_tokens or audit_logs.
REPLACED = (
    "synthetic_labels", "cash_flows", "money_market_deals", "counterparty_rating_history", "funding_sources", "liquid_assets",
    "currency_exposures", "cash_accounts", "counterparties", "fx_rates", "seed_runs",
)  # fmt: skip

#: Demo accounts, matching the sign-in page. Their password comes from the environment, never the code (§6.1).
DEMO_USERS = (
    ("admin@lrs.local", "Alex Admin", Role.ADMIN),
    ("analyst@lrs.local", "Riley Analyst", Role.RISK_ANALYST),
    ("viewer@lrs.local", "Sam Viewer", Role.VIEWER),
)
DEMO_PASSWORD_ENV = "LRS_DEMO_PASSWORD"


class SeedRefused(Exception):
    pass


@dataclass(frozen=True)
class SeedResult:
    seed_run_id: str
    fingerprint: str
    row_counts: dict[str, int]
    demo_users: list[str]
    seconds: float


def has_data(conn: Connection) -> bool:
    return bool(conn.scalar(text("SELECT EXISTS (SELECT 1 FROM counterparties) OR EXISTS (SELECT 1 FROM money_market_deals)")))


def _copy(conn: Connection, table: str, rows: list[tuple[object, ...]]) -> None:
    columns = COLUMNS[table]
    raw = conn.connection.driver_connection
    assert raw is not None
    with raw.cursor() as cur, cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row([getattr(v, "value", v) for v in row])


def _demo_users(conn: Connection) -> list[str]:
    password = os.environ.get(DEMO_PASSWORD_ENV)
    created = []
    for email, name, role in DEMO_USERS:
        if conn.scalar(select(User.id).where(func.lower(User.email) == email)):
            continue
        if not password:
            continue
        if len(password) < PASSWORD_MIN_LENGTH:
            raise SeedRefused(f"{DEMO_PASSWORD_ENV} must be at least {PASSWORD_MIN_LENGTH} characters")
        conn.execute(insert(User).values(email=email, full_name=name, role=role, password_hash=hash_password(password)))
        created.append(email)
    return created


def load(conn: Connection, dataset: Dataset, config: SeedConfig, *, reset: bool = False) -> SeedResult:
    """Load inside the caller's transaction: either the whole dataset lands or nothing changes."""
    started = time.perf_counter()
    if has_data(conn) and not reset:
        raise SeedRefused("The database already has master data. Seeding replaces it: run again with --reset to confirm.")

    conn.execute(text(f"TRUNCATE {', '.join(REPLACED)} RESTART IDENTITY"))
    labels = dataset.rows["synthetic_labels"]
    for table in TABLES:
        if table != "synthetic_labels":
            _copy(conn, table, dataset.rows[table])

    fingerprint = dataset.fingerprint()
    counts = dataset.counts()
    run_id = conn.execute(
        insert(SeedRun)
        .values(
            seed=config.seed,
            generator_version=GENERATOR_VERSION,
            reference_date=config.reference_date,
            config=config.as_json() | {"dataset_hash": fingerprint},
            row_counts=counts,
        )
        .returning(SeedRun.id)
    ).scalar_one()
    # Labels belong to this run; read only by evaluation code, never by features (C6).
    _copy_labels(conn, run_id, labels)

    conn.execute(
        update(AppSettings)
        .where(AppSettings.id == 1)
        .values(
            business_date=config.reference_date,
            min_liquidity_buffer=Decimal(config.min_liquidity_buffer),
            include_facilities_default=False,
            version=AppSettings.version + 1,
            updated_at=func.now(),
            updated_by=None,
        )
    )
    users = _demo_users(conn)
    summary = f"Seeded synthetic data: seed {config.seed}, reference date {config.reference_date}, {counts['cash_flows']:,} cash flows"
    conn.execute(
        insert(AuditLog).values(
            action=AuditAction.CREATE,
            entity_type="seed run",
            entity_id=str(run_id),
            summary=summary,
            changes={"dataset_hash": [None, fingerprint]},
        )
    )
    return SeedResult(str(run_id), fingerprint, counts, users, time.perf_counter() - started)


def _copy_labels(conn: Connection, run_id: object, labels: list[tuple[object, ...]]) -> None:
    raw = conn.connection.driver_connection
    assert raw is not None
    with (
        raw.cursor() as cur,
        cur.copy("COPY synthetic_labels (seed_run_id, cash_flow_id, currency_code, label_date, anomaly_type) FROM STDIN") as copy,
    ):
        for row in labels:
            copy.write_row([run_id, *row])
