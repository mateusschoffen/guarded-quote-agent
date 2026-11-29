import pytest

from quote_agent.language import MESSAGES, detect_language, message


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
