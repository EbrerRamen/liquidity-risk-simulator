"""Sign-in, refresh-token rotation and sign-out (TECHNICAL_PLAN §4.2, D9, C12).

- Five failed sign-ins in a row lock an account for 15 minutes.
- Every attempt is audited (LOGIN / LOGIN_FAILED).
- Refresh tokens rotate on every use. Presenting a token that was already
  rotated means it was copied, so every session of that user is revoked.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AccountLocked, AppError, Unauthenticated
from app.core.security import create_access_token, hash_refresh_token, new_refresh_token, verify_password
from app.models import RefreshToken, User
from app.models.enums import AuditAction
from app.services import audit

MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)

_INVALID = "The email or password is incorrect."


class InvalidCredentials(AppError):
    status, slug, title = 401, "invalid-credentials", "Invalid credentials"


class AccountInactive(AppError):
    status, slug, title = 403, "account-inactive", "Account deactivated"


@dataclass(frozen=True)
class IssuedTokens:
    user: User
    access_token: str
    expires_in: int
    refresh_token: str


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _now() -> datetime:
    return datetime.now(UTC)


def _issue(db: Session, user: User, settings: Settings, now: datetime) -> IssuedTokens:
    ttl = timedelta(minutes=settings.access_token_minutes)
    refresh = new_refresh_token()
    db.add(
        RefreshToken(user_id=user.id, token_hash=hash_refresh_token(refresh), expires_at=now + timedelta(days=settings.refresh_token_days))
    )
    return IssuedTokens(
        user=user,
        access_token=create_access_token(user.id, settings.jwt_secret.get_secret_value(), ttl, now),
        expires_in=int(ttl.total_seconds()),
        refresh_token=refresh,
    )


def _locked(locked_until: datetime) -> AccountLocked:
    return AccountLocked(
        f"Too many failed sign-in attempts. Try again after {int(LOCK_DURATION.total_seconds() // 60)} minutes.",
        locked_until=locked_until.isoformat(),
    )


def _set_sign_in_state(db: Session, user: User, **values: object) -> None:
    """Sign-in bookkeeping, outside optimistic locking: it mustn't make an admin's open edit of this user stale."""
    db.execute(
        update(User).where(User.id == user.id).values(**values, updated_at=User.updated_at),
        execution_options={"synchronize_session": False},
    )


def login(db: Session, email: str, password: str, settings: Settings) -> IssuedTokens:
    now = _now()
    key = normalize_email(email)
    user = db.scalar(select(User).where(User.email == key).with_for_update())

    if user is not None and user.locked_until is not None and user.locked_until > now:
        audit.record(
            db,
            actor=None,
            action=AuditAction.LOGIN_FAILED,
            entity_type="user",
            entity_id=user.id,
            summary=f"Sign-in refused for {key}: account locked",
        )
        db.commit()
        raise _locked(user.locked_until)

    # Always verify, even for an unknown email, so the response time doesn't reveal which emails exist.
    password_ok = verify_password(password, user.password_hash if user else None)
    if user is None or not password_ok:
        summary = f"Failed sign-in for {key}"
        locked_until: datetime | None = None
        if user is not None:
            failures = user.failed_login_count + 1
            if failures >= MAX_FAILED_ATTEMPTS:
                failures, locked_until = 0, now + LOCK_DURATION
                summary += f"; locked for {int(LOCK_DURATION.total_seconds() // 60)} minutes after {MAX_FAILED_ATTEMPTS} attempts"
            _set_sign_in_state(db, user, failed_login_count=failures, locked_until=locked_until)
        audit.record(
            db, actor=None, action=AuditAction.LOGIN_FAILED, entity_type="user", entity_id=user.id if user else None, summary=summary
        )
        db.commit()
        # The attempt that triggers the lock reports the lock, not just "incorrect".
        if locked_until is not None:
            raise _locked(locked_until)
        raise InvalidCredentials(_INVALID)

    if not user.is_active:
        audit.record(
            db,
            actor=None,
            action=AuditAction.LOGIN_FAILED,
            entity_type="user",
            entity_id=user.id,
            summary=f"Sign-in refused for {key}: account deactivated",
        )
        db.commit()
        raise AccountInactive("This account has been deactivated. Contact an administrator.")

    _set_sign_in_state(db, user, failed_login_count=0, locked_until=None, last_login_at=now)
    issued = _issue(db, user, settings, now)
    audit.record(db, actor=user, action=AuditAction.LOGIN, entity_type="user", entity_id=user.id, summary=f"Signed in as {key}")
    db.commit()
    return issued


def _revoke_all(db: Session, user_id: object, now: datetime) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now))


def refresh(db: Session, token: str | None, settings: Settings) -> IssuedTokens:
    now = _now()
    expired = Unauthenticated("Your session has expired. Sign in again.")
    if not token:
        raise Unauthenticated("No session.")
    # Locked so two refreshes with the same token can't both rotate it.
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token)).with_for_update())
    if row is None:
        raise expired
    if row.revoked_at is not None:
        # Reuse of a rotated token: someone else may hold a copy. End every session of this user.
        _revoke_all(db, row.user_id, now)
        user = db.get(User, row.user_id)
        audit.record(
            db,
            actor=None,
            action=AuditAction.LOGIN_FAILED,
            entity_type="user",
            entity_id=row.user_id,
            summary=f"Reused refresh token for {user.email if user else row.user_id}; all sessions ended",
        )
        db.commit()
        raise expired
    if row.expires_at <= now:
        raise expired
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        row.revoked_at = now
        db.commit()
        raise expired
    row.revoked_at = now
    issued = _issue(db, user, settings, now)
    db.commit()
    return issued


def logout(db: Session, token: str | None) -> None:
    if not token:
        return
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(token), RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )
    db.commit()
