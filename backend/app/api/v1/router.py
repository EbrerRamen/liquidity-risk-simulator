"""Every /api/v1 route. Each declares its access: PUBLIC or a RequireRole guard (enforced by the RBAC matrix test)."""

from fastapi import APIRouter

from app.api.v1 import auth, cash_flows, counterparties, deals, health, system
from app.core.errors import PROBLEM_RESPONSES

api_router = APIRouter(responses=PROBLEM_RESPONSES)
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(system.router)
api_router.include_router(counterparties.router)
api_router.include_router(deals.router)
api_router.include_router(cash_flows.router)
