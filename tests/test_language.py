from datetime import date
from decimal import Decimal

import pytest

from quote_agent.language import MESSAGES, detect_language, format_date, format_money, message


@pytest.mark.parametrize(
    ("texts", "lang"),
    [
        (["Hi! Please change the opening hours on my Contact page."], "en"),
        (["Bonjour, pouvez-vous remplacer le numéro de téléphone sur la page Contact ?"], "fr"),
        (["Oi, quero mudar o texto da página inicial do meu site, por favor."], "pt"),
        (["Bonjour, je voudrais changer la photo.", "Oui"], "fr"),  # a one-word "yes" keeps the chat's language
        (["Olá, pode trocar a foto?", "Sim"], "pt"),
        (["ok"], "en"),  # no signal: English
        ([""], "en"),
    ],
)
def test_detects_the_clients_language(texts, lang):
    assert detect_language(texts) == lang


def test_every_message_exists_in_every_language_with_the_same_placeholders():
    import string

    for key, templates in MESSAGES.items():
        assert set(templates) == {"en", "fr", "pt"}, key
        fields = {lang: {f for _, f, _, _ in string.Formatter().parse(t) if f} for lang, t in templates.items()}
        assert fields["fr"] == fields["en"] == fields["pt"], key


def test_unknown_language_falls_back_to_english():
    assert message("fallback", "de") == message("fallback", "en")


def test_no_word_votes_for_two_languages():
    from itertools import combinations

    from quote_agent.language import _WORDS

    for a, b in combinations(_WORDS, 2):
        assert not _WORDS[a] & _WORDS[b], (a, b, _WORDS[a] & _WORDS[b])


@pytest.mark.parametrize(
    ("lang", "small", "large"),
    [
        ("en", "$84.00 CAD", "$1,200.50 CAD"),
        ("fr", "84,00\u00a0$ CAD", "1\u202f200,50\u00a0$ CAD"),
        ("pt", "CA$ 84,00", "CA$ 1.200,50"),
        ("de", "$84.00 CAD", "$1,200.50 CAD"),  # unknown language: English
    ],
)
def test_money_is_written_the_way_the_language_writes_it(lang, small, large):
    assert format_money(Decimal("84"), lang) == small
    assert format_money(Decimal("1200.50"), lang) == large


def test_money_still_reads_as_the_quoted_amount():
    from quote_agent.money import amounts

    for lang in ("en", "fr", "pt"):
        assert amounts(format_money(Decimal("1200.50"), lang)) == {Decimal("1200.50")}, lang


@pytest.mark.parametrize(
    ("lang", "first", "other"),
    [
        ("en", "December 1, 2026", "March 15, 2027"),
        ("fr", "1er décembre 2026", "15 mars 2027"),
        ("pt", "1º de dezembro de 2026", "15 de março de 2027"),
        ("de", "December 1, 2026", "March 15, 2027"),
    ],
)
def test_dates_are_written_the_way_the_language_writes_them(lang, first, other):
    assert format_date(date(2026, 12, 1), lang) == first
    assert format_date(date(2027, 3, 15), lang) == other
