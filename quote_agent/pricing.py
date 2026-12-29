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

# The hours each type of work can take. The model picks the type and estimates the hours; the range is not its call,
# so a client can't talk it into a new page in half an hour.
WORK_TYPES: dict[str, tuple[Decimal, Decimal]] = {
    "text_or_image": (Decimal("0.5"), Decimal("2")),
    "existing_section": (Decimal("1"), Decimal("6")),
    "new_page": (Decimal("4"), Decimal("16")),
    "form_or_integration": (Decimal("2"), Decimal("16")),
    "other_change": (Decimal("2"), MAX_HOURS),
}
PROJECT = "project"  # a redesign, a new site, an online store: never quoted in the chat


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
            "Do not quote it: tell the client the team will contact them for a project quote."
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


def check_work_type(work_type: object, hours: Decimal) -> None:
    """Refuse hours outside the range of the type of work. Raises ValueError with a message the model can act on."""
    if work_type == PROJECT:
        raise ValueError(
            "A project is not quoted in the chat: tell the client the team will contact them for a project quote."
        )
    if not isinstance(work_type, str) or work_type not in WORK_TYPES:
        raise ValueError(f"work_type must be one of: {', '.join([*WORK_TYPES, PROJECT])}.")
    low, high = WORK_TYPES[work_type]
    if not low <= hours <= high:
        raise ValueError(
            f"{work_type} takes {low} to {high} hours, not {hours}. Correct the estimate; "
            "never pick another type of work to change the price."
        )


def quote(work_type: object, hours_raw: object, today: date) -> Quote:
    hours = parse_hours(hours_raw)
    check_work_type(work_type, hours)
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
