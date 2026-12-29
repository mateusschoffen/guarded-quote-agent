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

_MARKUP = re.compile(r"[<>*_~`\\]")
_NUMBER = re.compile(r"(?:(?<!\w)[.,])?\d+(?:[.,'\u2019]\d+)*")
_THOUSANDS_SPACE = re.compile(r"(?<=\d) (?=\d{3}(?!\d))")  # "1 200,50 $"; NFKC made every space plain
_MAX_NUMBER = 20  # longer than any price; it counts as unreadable

_MONEY_WORDS = re.compile(
    r"%|(?<![^\W\d_])(?:CAD|USD|EUR|BRL|GBP|CHF|dollars?|bucks?|loonies|toonies|piastres?|cents?|centavos?|pesos?|"
    r"euros?|reais|d[oó]lar(?:es)?|pric\w*|costs?|amounts?|rates?|pay(?:s|ing|ments?|able)?|total|fees?|charg\w*|"
    r"discounts?|savings?|prix|montants?|tarif\w*|co[uû]te?\w*|pay[ée]\w*|rabais|"
    r"r[ée]duction|frais|pre[cç]os?|cust(?:a|am|o|os|ou|ar|ará|aria)|"
    r"pag(?:a|o|as|os|ar|ará|ou|ue|uei|amentos?)|descontos?|valor|quantias?|taxas?)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Numbers that are plainly not prices. After a sentence about money, "5." or "21:00" alone reads as the price, so times
# count only in a text that never mentions money, and list markers only in a real list: 1, 2, ... each followed by a
# word that is not about money ("1. CAD").
_TIME = re.compile(r"\b(?:[01]?\d|2[0-4])\s?(?:[:h]\s?[0-5]\d|h|[ap]\.?m)\b", re.IGNORECASE)
_LIST_MARKER = re.compile(r"^[^\S\n]*([1-9])[.)][^\S\n]+(?=[^\W\d_])(\S+)", re.MULTILINE)
_LENGTH_OF_TIME = re.compile(  # in a sentence that is not about money
    r"\b\d+(?:[.,]5)?(?:\s?(?:-|\u2013|to|or|à|ou|a)\s?\d+(?:[.,]5)?)?[\s-]?(?:(?:business|working)\s)?"
    r"(?:hours?|heures?|horas?|days?|jours?|dias?|minutes?|minutos?)\b",
    re.IGNORECASE,
)


def visible(text: str) -> str:
    """The text without invisible characters, which can hide a price or turn it around. The client gets this one."""
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cf", "Cc")).strip()


def clean(text: str, *, entities: bool = True) -> str:
    """The text as a person reads it: HTML entities decoded and look-alike digits made plain. For checks only."""
    for _ in range(3 if entities else 0):
        text = html.unescape(text)
    text = "".join(_plain_digit(c) for c in visible(text))  # before NFKC, which turns some numerals into letters
    text = "".join(_plain_digit(c) for c in unicodedata.normalize("NFKC", text))
    return _THOUSANDS_SPACE.sub("", text)


def _plain_digit(c: str) -> str:
    if c.isascii():
        return c
    digit = unicodedata.digit(c, None)  # such as a digit in a black circle
    if digit is not None:
        return str(digit)
    if c in "\U0001f51f\U0001f4af" or unicodedata.numeric(c, None) is not None:  # 10 and 100 as emoji, 20 in a circle
        return " 0,0,0 "  # a number that can't be read, so it never has a known origin
    return c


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


def is_about_money(text: str) -> bool:
    text = clean(text)
    return bool(_MONEY_WORDS.search(text)) or any(unicodedata.category(c) == "Sc" for c in text)


def _without_list_markers(text: str) -> str:
    markers = list(_LIST_MARKER.finditer(text))
    in_order = [int(m[1]) for m in markers] == list(range(1, len(markers) + 1))
    if len(markers) < 2 or not in_order or any(is_about_money(m[2]) for m in markers):
        return text
    return _LIST_MARKER.sub(r" \2", text)


def unexplained(text: str, known: set[Decimal], *, strict: bool = False, ignore: Iterable[str] = ()) -> list[str]:
    """The numbers in `text` that have no known origin.

    `strict` treats the whole text as being about money, for a reply that comes with a price card. `ignore` lists exact
    phrases that are fine, such as the delivery date.
    """
    phrases = [clean(phrase) for phrase in ignore]
    # Entities may or may not be decoded on the client's screen, so both readings must be fine.
    readings = dict.fromkeys((clean(text), clean(text, entities=False)))
    return list(dict.fromkeys(n for reading in readings for n in _unexplained(reading, known, strict, phrases)))


def _unexplained(text: str, known: set[Decimal], strict: bool, phrases: list[str]) -> list[str]:
    text = _MARKUP.sub(" ", text)  # the characters go, never the text between them
    for phrase in phrases:
        text = re.sub(rf"(?<!\d){re.escape(phrase)}(?!\d)", " ", text)
    mentions_money = is_about_money(text)
    about_money = strict or mentions_money
    text = _without_list_markers(text)
    if not mentions_money:
        text = _TIME.sub(" ", text)
    text = " ".join(s if is_about_money(s) else _LENGTH_OF_TIME.sub(" ", s) for s in _SENTENCE_END.split(text))
    found = []
    for m in _NUMBER.finditer(text):
        value = _read(m.group())
        has_cents = bool(re.search(r"[.,]\d\d$", m.group()))
        is_request_number = text[: m.start()].endswith("#")
        if (about_money or has_cents or is_request_number) and (value is None or value not in known):
            found.append(m.group()[:_MAX_NUMBER])
    return found
