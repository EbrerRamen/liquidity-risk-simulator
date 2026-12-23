"""Command line: `uv run python -m app.cli <command>` from backend/ (TECHNICAL_PLAN §2).

create-admin --email admin@example.com --name "Alex Admin"
    Creates an admin account. Prompts for the password (or reads it from
    LRS_ADMIN_PASSWORD), so it never appears in shell history.

seed [--seed 42] [--reference-date 2026-11-12] [--small] [--reset]
    Generates the synthetic dataset and loads it, replacing all master data
    (users and the audit trail are kept). --reset confirms replacing existing
    data. With LRS_DEMO_PASSWORD set, also creates the three demo accounts.

openapi [--out ../frontend/openapi.json]
    Writes the API's OpenAPI document, from which the frontend generates its
    types (`npm run gen:api`). Prints it when --out is omitted.
"""

import argparse
import getpass
import json
import os
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import PASSWORD_MIN_LENGTH, hash_password
from app.db.engine import make_engine
from app.models import User
from app.models.enums import AuditAction, Role
from app.services import audit
from app.services.auth import normalize_email


def _password() -> str:
    if from_env := os.environ.get("LRS_ADMIN_PASSWORD"):
        return from_env
    first = getpass.getpass(f"Password (at least {PASSWORD_MIN_LENGTH} characters): ")
    if getpass.getpass("Repeat it: ") != first:
        sys.exit("The passwords don't match.")
    return first


def create_admin(email: str, name: str) -> None:
    email = normalize_email(email)
    if len(name.strip()) < 2:
        sys.exit("The name needs at least 2 characters.")
    password = _password()
    if len(password) < PASSWORD_MIN_LENGTH:
        sys.exit(f"The password needs at least {PASSWORD_MIN_LENGTH} characters.")

    engine = make_engine(get_settings().database_url)
    with Session(engine) as db:
        if db.scalar(select(User).where(func.lower(User.email) == email)):
            sys.exit(f"{email} already has an account.")
        user = User(email=email, full_name=name.strip(), password_hash=hash_password(password), role=Role.ADMIN)
        db.add(user)
        db.flush()
        audit.record(
            db,
            actor=None,
            action=AuditAction.CREATE,
            entity_type="user",
            entity_id=user.id,
            summary=f"Created {user.full_name} (Admin) from the command line",
        )
        db.commit()
    engine.dispose()
    print(f"Created admin {email}.")


def seed(seed_value: int, reference_date: date | None, small: bool, reset: bool) -> None:
    from app.synthetic.config import SMALL, SeedConfig
    from app.synthetic.generator import generate
    from app.synthetic.loader import DEMO_PASSWORD_ENV, SeedRefused, load

    config = replace(SMALL if small else SeedConfig(), seed=seed_value)
    if reference_date:
        config = replace(config, reference_date=reference_date)
    started = time.perf_counter()
    dataset = generate(config)
    generated = time.perf_counter() - started
    engine = make_engine(get_settings().database_url)
    try:
        with engine.begin() as conn:
            result = load(conn, dataset, config, reset=reset)
    except SeedRefused as e:
        sys.exit(str(e))
    finally:
        engine.dispose()
    print(f"Seeded in {time.perf_counter() - started:.1f}s (generate {generated:.1f}s, load {result.seconds:.1f}s)")
    print(f"  seed {config.seed}, reference date {config.reference_date}, dataset {result.fingerprint}")
    for table, n in result.row_counts.items():
        print(f"  {table:28} {n:>8,}")
    if result.demo_users:
        print(f"  demo accounts created: {', '.join(result.demo_users)}")
    elif not os.environ.get(DEMO_PASSWORD_ENV):
        print(f"  no demo accounts created: set {DEMO_PASSWORD_ENV} to create admin@, analyst@ and viewer@lrs.local")


def openapi_document() -> dict[str, Any]:
    """The OpenAPI document, as the frontend's generated types expect it."""
    from app.main import app

    return app.openapi()


def write_openapi(out: Path | None) -> None:
    text = json.dumps(openapi_document(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if out is None:
        sys.stdout.write(text)
    else:
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {out}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="create an admin account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    seeding = commands.add_parser("seed", help="generate and load the synthetic dataset")
    seeding.add_argument("--seed", type=int, default=42)
    seeding.add_argument(
        "--reference-date", type=date.fromisoformat, default=None, help="the business date to generate around (YYYY-MM-DD)"
    )
    seeding.add_argument("--small", action="store_true", help="a few months of data, for a quick look")
    seeding.add_argument("--reset", action="store_true", help="confirm replacing existing master data")
    spec = commands.add_parser("openapi", help="write the OpenAPI document")
    spec.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        create_admin(args.email, args.name)
    elif args.command == "seed":
        seed(args.seed, args.reference_date, args.small, args.reset)
    elif args.command == "openapi":
        write_openapi(args.out)


if __name__ == "__main__":
    main()
