"""Reading the audit trail (TECHNICAL_PLAN §4.3): newest first, cursor-paginated (§4.1)."""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, User
from app.schemas import admin as s
from app.schemas.common import csv_uuids, csv_values


def list_entries(db: Session, f: s.AuditFilters) -> s.AuditPage:
    stmt = select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.actor_user_id)
    if f.cursor is not None:
        stmt = stmt.where(AuditLog.id < int(f.cursor))
    if f.actor:
        stmt = stmt.where(AuditLog.actor_user_id.in_(csv_uuids(f.actor)))
    if actions := csv_values(f.action):
        stmt = stmt.where(AuditLog.action.in_(actions))
    if types := csv_values(f.entity_type):
        stmt = stmt.where(AuditLog.entity_type.in_(types))
    if f.entity_id:
        stmt = stmt.where(AuditLog.entity_id == f.entity_id)
    # Date filters are inclusive UTC calendar days; comparing timestamps keeps the occurred_at index usable.
    if f.from_:
        stmt = stmt.where(AuditLog.occurred_at >= datetime.combine(f.from_, time.min, UTC))
    if f.to:
        stmt = stmt.where(AuditLog.occurred_at < datetime.combine(f.to + timedelta(days=1), time.min, UTC))
    # ids only grow, so id order is time order and a stable cursor.
    rows = db.execute(stmt.order_by(AuditLog.id.desc()).limit(f.limit + 1)).all()
    page = rows[: f.limit]
    items = [
        s.AuditEntry(
            id=e.id,
            occurred_at=e.occurred_at,
            actor_user_id=e.actor_user_id,
            actor_name=name,
            action=e.action,
            entity_type=e.entity_type,
            entity_id=e.entity_id,
            summary=e.summary,
            changes=e.changes,
            request_id=e.request_id,
            ip_address=str(e.ip_address) if e.ip_address else None,
        )
        for e, name in page
    ]
    return s.AuditPage(items=items, next_cursor=str(items[-1].id) if len(rows) > f.limit else None)
