from datetime import date
from decimal import Decimal

import pytest

from quote_agent import pricing

FRIDAY = date(2026, 11, 27)


def test_price_is_reference_rate_minus_discount():
    q = pricing.quote("text_or_image", 1, FRIDAY)
    assert q.reference_price == Decimal("120.00")
    assert q.price == Decimal("84.00")
    assert q.savings == Decimal("36.00")


@pytest.mark.parametrize(("raw", "expected"), [(1.2, "1"), (1.3, "1.5"), ("2.75", "3"), (0.5, "0.5"), (40, "40")])
def test_hours_round_to_half_hours(raw, expected):
    assert pricing.parse_hours(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", [0, 0.2, -3, "abc", None, float("nan"), float("inf")])
def test_invalid_hours_are_rejected(raw):
    with pytest.raises(ValueError):
        pricing.parse_hours(raw)


def test_projects_over_40_hours_are_rejected_with_guidance():
    with pytest.raises(ValueError, match="project"):
        pricing.parse_hours(41)


def test_delivery_skips_weekends():
    q = pricing.quote("text_or_image", 1, FRIDAY)  # 1 work day + 1 review day
    assert q.business_days == 2
    assert q.delivery_date == date(2026, 12, 1)  # Mon, Tue


def test_tool_result_uses_formatted_money():
    result = pricing.quote("new_page", 10, FRIDAY).as_tool_result()
    assert result["price"] == "$840.00 CAD"
    assert result["reference_price"] == "$1,200.00 CAD"


@pytest.mark.parametrize(("work_type", "low", "high"), [(k, *v) for k, v in pricing.WORK_TYPES.items()])
def test_hours_must_fit_the_type_of_work(work_type, low, high):
    assert pricing.quote(work_type, low, FRIDAY).hours == low
    assert pricing.quote(work_type, high, FRIDAY).hours == high
    if low > pricing.MIN_HOURS:
        with pytest.raises(ValueError, match=work_type):
            pricing.quote(work_type, low - Decimal("0.5"), FRIDAY)
    with pytest.raises(ValueError):
        pricing.quote(work_type, high + Decimal("0.5"), FRIDAY)


@pytest.mark.parametrize("work_type", ["project", "magic", None, [], 1])
def test_other_types_of_work_are_never_priced(work_type):
    with pytest.raises(ValueError):
        pricing.quote(work_type, 1, FRIDAY)
