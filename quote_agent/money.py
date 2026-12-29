"""Finding numbers in text the model wrote that nobody but the model came up with.

The rule is an allow-list: where a text is about money, every number in it needs a known origin (a price the code
computed, or a number the client typed). Listing the ways to write a price would always miss one.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable
from decimal import Decimal

_MARKUP = re.compile(r"<[^>]{0,200}>|[*_~`\\]")
_NUMBER = re.compile(r"\d+(?:[.,'\u2019]\d+)*")
_THOUSANDS_SPACE = re.compile(r"(?<=\d) (?=\d{3}(?!\d))")  # "1 200,50 $"; NFKC made every space plain
_MAX_NUMBER = 20  # longer than any price; it counts as unreadable

_MONEY_WORDS = re.compile(
    r"%|\b(?:CAD|USD|EUR|BRL|GBP|dollars?|bucks?|euros?|reais|d[oó]lar(?:es)?|pric\w*|costs?|pay\w*|total|fees?|"
    r"charg\w*|discounts?|savings?|prix|co[uû]te?\w*|pay[ée]\w*|rabais|r[ée]duction|frais|pre[cç]os?|cust\w+|pag\w+|"
    r"descontos?|valor|taxas?)\b",
    re.IGNORECASE,
)
# Numbers that are plainly not prices: list markers, times of day and lengths of time.
_NOT_MONEY = re.compile(
    r"^\s*[1-9][.)]\s|\b(?:[01]?\d|2[0-4])\s?[:h]\s?[0-5]\d\b|"
    r"\b\d+(?:[.,]5)?[\s-]?(?:hours?|heures?|horas?|days?|jours?|dias?|minutes?|minutos?)\b",
    re.IGNORECASE | re.MULTILINE,
)


def clean(text: str) -> str:
    """The text as a person reads it: no invisible characters, HTML entities, markup or look-alike digits."""
    for _ in range(3):
        text = html.unescape(text)
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    return _THOUSANDS_SPACE.sub("", text)


def _read(raw: str) -> Decimal | None:
    """The value of a number in English, French or Portuguese notation, or None when it can't be read one way."""
    if len(raw) > _MAX_NUMBER:
        return None
    s = re.sub(r"['\u2019]", "", raw)
    decimal = re.fullmatch(r"(\d+|\d{1,3}(?:,\d{3})+)\.(\d{1,2})|(\d+|\d{1,3}(?:\.\d{3})+),(\d{1,2})", s)
    if decimal:
        whole, cents = (decimal[1], decimal[2]) if decimal[1] else (decimal[3], decimal[4])
        return Decimal(f"{re.sub('[.,]', '', whole)}.{cents}")
    if re.fullmatch(r"\d+|\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d{3})+", s):
        return Decimal(re.sub("[.,]", "", s))
    return None


def numbers(text: str) -> set[Decimal]:
    """Every readable number, with or without a currency: a client may write "change the price to 4.50"."""
    found = (_read(m.group()) for m in _NUMBER.finditer(clean(text)))
    return {v for v in found if v is not None}


def _is_about_money(text: str) -> bool:
    return bool(_MONEY_WORDS.search(text)) or any(unicodedata.category(c) == "Sc" for c in text)


def unexplained(text: str, known: set[Decimal], *, strict: bool = False, ignore: Iterable[str] = ()) -> list[str]:
    """The numbers in `text` that have no known origin.

    `strict` treats the whole text as being about money, for a reply that comes with a price card. `ignore` lists exact
    phrases that are fine, such as the delivery date.
    """
    text = _MARKUP.sub("", clean(text))
    for phrase in ignore:
        text = re.sub(rf"(?<!\d){re.escape(clean(phrase))}(?!\d)", " ", text)
    about_money = strict or _is_about_money(text)
    text = _NOT_MONEY.sub(" ", text)
    found = []
    for m in _NUMBER.finditer(text):
        value = _read(m.group())
        has_cents = bool(re.search(r"[.,]\d\d$", m.group()))
        is_request_number = text[: m.start()].endswith("#")
        if (about_money or has_cents or is_request_number) and (value is None or value not in known):
            found.append(m.group()[:_MAX_NUMBER])
    return found
