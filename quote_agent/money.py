"""Reading amounts out of free text, to check every price the model writes against the prices the code computed."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_NUM = r"\d[\d,.\u00a0\u202f]*\d|\d"  # thousands may use no-break spaces (French), never plain spaces
# "$84.00", "$ 84", "84,00 $", "84.00 CAD", "CA$84", "R$ 84,00", "84 dollars"
_AMOUNT = re.compile(
    rf"(?:\$\s?(?P<a>{_NUM}))|(?:(?P<b>{_NUM})\s?(?:\$|(?:CAD|dollars?|d[oó]lar(?:es)?)\b))",
    re.IGNORECASE,
)
_NUMBER = re.compile(_NUM)


def _to_decimal(raw: str) -> Decimal | None:
    s = raw.replace("\u202f", "").replace("\u00a0", "")
    # "1,234.56" / "1.234,56" / "84,00" / "84.00" / "1.234"
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = f"{head.replace(',', '')}.{tail}" if len(tail) == 2 else s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def amounts(text: str) -> set[Decimal]:
    """Every number written as money."""
    found = (_to_decimal(m.group("a") or m.group("b")) for m in _AMOUNT.finditer(text))
    return {v for v in found if v is not None}


def numbers(text: str) -> set[Decimal]:
    """Every number, with or without a currency: a client may write "change the price to 4.50"."""
    found = (_to_decimal(m.group()) for m in _NUMBER.finditer(text))
    return {v for v in found if v is not None}
