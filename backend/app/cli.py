"""Command line: `uv run python -m app.cli <command>` from backend/ (TECHNICAL_PLAN §2).

create-admin --email admin@example.com --name "Alex Admin"
    Creates an admin account. Prompts for the password (or reads it from
    LRS_ADMIN_PASSWORD), so it never appears in shell history.
"""

import argparse
import getpass
import os
import sys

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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="create an admin account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        create_admin(args.email, args.name)


if __name__ == "__main__":
    main()
