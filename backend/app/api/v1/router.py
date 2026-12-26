"""Every /api/v1 route. Each declares its access: PUBLIC or a RequireRole guard (enforced by the RBAC matrix test)."""

from fastapi import APIRouter

from app.api.v1 import admin, auth, cash_flows, counterparties, dashboard, deals, health, positions, system
from app.core.errors import PROBLEM_RESPONSES

api_router = APIRouter(responses=PROBLEM_RESPONSES)
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(system.router)
api_router.include_router(dashboard.router)
api_router.include_router(counterparties.router)
api_router.include_router(deals.router)
api_router.include_router(cash_flows.router)
api_router.include_router(positions.funding_router)
api_router.include_router(positions.assets_router)
api_router.include_router(positions.accounts_router)
api_router.include_router(positions.exposures_router)
api_router.include_router(admin.fx_router)
api_router.include_router(admin.reference_router)
api_router.include_router(admin.users_router)
api_router.include_router(admin.audit_router)
