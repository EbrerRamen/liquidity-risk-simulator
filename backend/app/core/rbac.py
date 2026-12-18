"""Role hierarchy (TECHNICAL_PLAN §4.2): each role includes the ones below it."""

from app.models.enums import Role

ROLE_RANK = {Role.VIEWER: 0, Role.RISK_ANALYST: 1, Role.ADMIN: 2}
ROLE_LABEL = {Role.VIEWER: "Viewer", Role.RISK_ANALYST: "Risk analyst", Role.ADMIN: "Admin"}


def has_role(actual: Role, required: Role) -> bool:
    return ROLE_RANK[actual] >= ROLE_RANK[required]
