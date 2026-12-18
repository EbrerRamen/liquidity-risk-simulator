"""The audit helper (TECHNICAL_PLAN §1.4, C14).

Services call `record` inside the transaction that makes the change, so the
entry and the change commit or roll back together. Nothing here commits.
"""

import json
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.request_context import current_client_ip, current_request_id
from app.models import AuditLog, User
from app.models.enums import AuditAction

Changes = dict[str, tuple[Any, Any]]


def diff(before: dict[str, Any], after: dict[str, Any]) -> Changes:
    """Fields whose value changed, as {field: (before, after)}."""
    return {k: (before.get(k), v) for k, v in after.items() if before.get(k) != v}


def record(
    db: Session,
    *,
    actor: User | None,
    action: AuditAction,
    entity_type: str,
    entity_id: str | int | uuid.UUID | None,
    summary: str,
    changes: Changes | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_user_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        summary=summary,
        # Dates and decimals become strings, so the diff reads the same as the API showed it.
        changes=json.loads(json.dumps({k: list(v) for k, v in changes.items()}, default=str)) if changes else None,
        request_id=current_request_id(),
        ip_address=current_client_ip(),
    )
    db.add(entry)
    return entry
