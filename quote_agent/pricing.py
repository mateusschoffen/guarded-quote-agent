"""Deterministic pricing. The model never computes a price: it estimates hours, this module does the rest."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

REFERENCE_RATE = Decimal("120.00")  # market reference rate per hour, CAD
STUDIO_DISCOUNT = Decimal("0.30")  # the studio charges 30% below the reference
MIN_HOURS = Decimal("0.5")
MAX_HOURS = Decimal("40")  # above this it is a project, not a change request
HOURS_PER_BUSINESS_DAY = 4  # the team splits its day between requests


@dataclass(frozen=True)
class Quote:
    hours: Decimal
    reference_price: Decimal
    price: Decimal
    savings: Decimal
    business_days: int
    delivery_date: date

    def as_tool_result(self) -> dict[str, object]:
        """What the agent sees. Money is pre-formatted so the model never has to do arithmetic."""
        return {
            "estimated_hours": float(self.hours),
            "reference_price": money(self.reference_price),
            "price": money(self.price),
            "savings": money(self.savings),
            "business_days": self.business_days,
            "estimated_delivery": self.delivery_date.isoformat(),
            "note": "Use these exact values. Never change, round or negotiate them.",
        }


def money(value: Decimal) -> str:
    return f"${value:,.2f} CAD"


def _cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def parse_hours(raw: object) -> Decimal:
    """Validate the model's estimate. Raises ValueError with a message the model can act on."""
    try:
        hours = Decimal(str(raw))
    except Exception as exc:
        raise ValueError("estimated_hours must be a number.") from exc
    if not hours.is_finite():
        raise ValueError("estimated_hours must be a number.")
    if hours < MIN_HOURS:
        raise ValueError(f"estimated_hours must be at least {MIN_HOURS}.")
    if hours > MAX_HOURS:
        raise ValueError(
            f"Over {MAX_HOURS} hours is a project, not a change request. "
            "Do not create a request: tell the client the team will contact them for a project quote."
        )
    # Half-hour granularity keeps quotes reproducible.
    return (hours * 2).to_integral_value(rounding=ROUND_HALF_UP) / 2


def add_business_days(start: date, days: int) -> date:
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def quote(hours_raw: object, today: date) -> Quote:
    hours = parse_hours(hours_raw)
    reference = _cents(hours * REFERENCE_RATE)
    price = _cents(reference * (1 - STUDIO_DISCOUNT))
    business_days = math.ceil(hours / HOURS_PER_BUSINESS_DAY) + 1  # +1 day for review
    return Quote(
        hours=hours,
        reference_price=reference,
        price=price,
        savings=reference - price,
        business_days=business_days,
        delivery_date=add_business_days(today, business_days),
    )
