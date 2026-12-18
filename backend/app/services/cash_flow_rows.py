"""Cash-flow rows as the API shows them, shared by the cash-flow and deal services."""

import secrets
import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CashFlow, Counterparty, MoneyMarketDeal
from app.models.enums import CashFlowStatus
from app.schemas.cash_flow import CashFlowItem
from app.services.common import Context


def transaction_reference(expected: date, manual: bool = False) -> str:
    """CF-20261116-3FA9C1D2, with an M for manual entries. Random, so concurrent bookings never collide."""
    return f"CF-{expected:%Y%m%d}-{'M' if manual else ''}{secrets.token_hex(4).upper()}"


def item_query() -> Any:  # Select of (CashFlow, deal reference, counterparty name)
    return (
        select(CashFlow, MoneyMarketDeal.deal_reference, Counterparty.name)
        .outerjoin(MoneyMarketDeal, MoneyMarketDeal.id == CashFlow.deal_id)
        .outerjoin(Counterparty, Counterparty.id == CashFlow.counterparty_id)
    )


def is_overdue(flow: CashFlow, business_date: date) -> bool:
    """Projected but past its expected date (§5.4). Derived, never stored."""
    return flow.status is CashFlowStatus.PROJECTED and flow.expected_date <= business_date


def to_item(flow: CashFlow, deal_reference: str | None, counterparty_name: str | None, ctx: Context) -> CashFlowItem:
    """Amounts leave rounded to the currency's minor units (D4)."""
    return CashFlowItem(
        id=flow.id,
        transaction_reference=flow.transaction_reference,
        deal_id=flow.deal_id,
        deal_reference=deal_reference,
        counterparty_id=flow.counterparty_id,
        counterparty_name=counterparty_name,
        currency_code=flow.currency_code,
        direction=flow.direction,
        category=flow.category,
        source=flow.source,
        amount=ctx.money(flow.amount, flow.currency_code),
        expected_date=flow.expected_date,
        settled_amount=ctx.money(flow.settled_amount, flow.currency_code) if flow.settled_amount is not None else None,
        actual_date=flow.actual_date,
        status=flow.status,
        overdue=is_overdue(flow, ctx.business_date),
        version=flow.version,
    )


def items_for_deal(db: Session, deal_id: uuid.UUID, ctx: Context) -> list[CashFlowItem]:
    rows = db.execute(
        item_query().where(CashFlow.deal_id == deal_id).order_by(CashFlow.expected_date, CashFlow.category.desc(), CashFlow.id)
    ).all()
    return [to_item(f, ref, name, ctx) for f, ref, name in rows]
