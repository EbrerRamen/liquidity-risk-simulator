"""User management (TECHNICAL_PLAN §4.3). Users are deactivated, never deleted: the audit trail names them.

Admins can't change their own role or deactivate themselves, and the last
active admin can't lose the role.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, case, func, select, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, FieldError
from app.core.rbac import ROLE_LABEL, ROLE_RANK
from app.core.security import hash_password
from app.models import RefreshToken, User
from app.models.enums import AuditAction, Role
from app.schemas import admin as s
from app.schemas.common import Page, csv_values
from app.services import audit
from app.services.auth import normalize_email
from app.services.common import apply_sort, audited_names, check_version, get_or_404, paginate, raise_if

NOUN = "user"


def _sorters() -> dict[str, Any]:
    return {
        "full_name": func.lower(User.full_name),
        "email": User.email,
        "role": case(ROLE_RANK, value=User.role),
        "last_login_at": User.last_login_at,
        "created_at": User.created_at,
    }


def _filtered(stmt: Select[Any], f: s.UserFilters) -> Select[Any]:
    if f.q and (q := f.q.strip()):
        stmt = stmt.where(User.full_name.ilike(f"%{q}%") | User.email.ilike(f"%{q}%"))
    if roles := csv_values(f.role):
        stmt = stmt.where(User.role.in_(roles))
    if f.status != "all":
        stmt = stmt.where(User.is_active.is_(f.status == "active"))
    return stmt


def _item(u: User) -> s.UserItem:
    now = datetime.now(UTC)
    return s.UserItem(
        id=u.id,
        email=u.email,
        full_name=u.full_name,
        role=u.role,
        is_active=u.is_active,
        failed_login_count=u.failed_login_count,
        locked_until=u.locked_until if u.locked_until and u.locked_until > now else None,  # a lock that ran out no longer counts
        last_login_at=u.last_login_at,
        version=u.version,
    )


def _entity(db: Session, u: User) -> s.UserOut:
    return s.UserOut(**(_item(u).model_dump() | audited_names(db, u)))


def list_users(db: Session, f: s.UserFilters) -> Page[s.UserItem]:
    page = paginate(db, apply_sort(_filtered(select(User), f), f.sort, _sorters(), "full_name", User.id), f.page, f.page_size)
    return Page(items=[_item(row[0]) for row in page.rows], total=page.total, page=page.page, page_size=page.page_size)


def get_user(db: Session, id: uuid.UUID) -> s.UserOut:
    return _entity(db, get_or_404(db, User, id, NOUN))


def create(db: Session, body: s.UserCreate, actor: User) -> s.UserOut:
    email = normalize_email(body.email)
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise Conflict(
            f"{email} already has an account",
            slug="duplicate",
            title="Already exists",
            errors=[FieldError(field="email", message="already has an account")],
        )
    user = User(
        email=email,
        full_name=body.full_name,
        role=body.role,
        password_hash=hash_password(body.password),
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(user)
    db.flush()
    audit.record(
        db,
        actor=actor,
        action=AuditAction.CREATE,
        entity_type=NOUN,
        entity_id=user.id,
        summary=f"Created {user.full_name} ({ROLE_LABEL[user.role]})",
    )
    db.commit()
    return _entity(db, user)


def update_user(db: Session, id: uuid.UUID, patch: s.UserPatch, actor: User) -> s.UserOut:
    user = get_or_404(db, User, id, NOUN)
    check_version(db, user, patch.version, NOUN)
    requested = patch.model_dump(exclude={"version"}, exclude_none=True)
    changes = audit.diff({k: getattr(user, k) for k in requested}, requested)
    if not changes:
        return _entity(db, user)

    errors: list[FieldError] = []
    if user.id == actor.id and "role" in changes:
        errors.append(FieldError(field="role", message="you can't change your own role"))
    if user.id == actor.id and changes.get("is_active", (None, True))[1] is False:
        errors.append(FieldError(field="is_active", message="you can't deactivate your own account"))
    raise_if(errors)

    new_role = requested.get("role", user.role)
    stays_active = requested.get("is_active", user.is_active)
    if user.is_active and user.role is Role.ADMIN and (not stays_active or new_role is not Role.ADMIN):
        # Lock every active admin's row, the target's included, then count the others. Two admins demoting each
        # other at once then run one after the other, and the second sees the first's change. (FOR UPDATE can't
        # apply to a count, hence the rows.)
        admins = db.scalars(select(User.id).where(User.is_active.is_(True), User.role == Role.ADMIN).with_for_update()).all()
        if not [a for a in admins if a != user.id]:
            raise Conflict(
                f"{user.full_name} is the only active admin. Make someone else an admin first.", slug="last-admin", title="Last admin"
            )

    if "is_active" in changes:
        summary = f"{'Reactivated' if stays_active else 'Deactivated'} {user.full_name}"
    elif "role" in changes:
        summary = f"Changed {user.full_name}'s role from {ROLE_LABEL[user.role]} to {ROLE_LABEL[new_role]}"
    else:
        summary = f"Updated {user.full_name}"

    for field, (_, value) in changes.items():
        setattr(user, field, value)
    user.updated_by = actor.id
    if "is_active" in changes:
        if stays_active:
            user.failed_login_count, user.locked_until = 0, None  # reactivation starts from a clean sign-in record
        else:
            # End every session now, not when the refresh token would expire.
            db.execute(
                update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)).values(revoked_at=func.now())
            )
    db.flush()
    audit.record(db, actor=actor, action=AuditAction.UPDATE, entity_type=NOUN, entity_id=user.id, summary=summary, changes=changes)
    db.commit()
    db.refresh(user)
    return _entity(db, user)
