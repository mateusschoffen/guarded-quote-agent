"""The client's language for the replies the code writes itself (errors, limits), when the model can't,
with prices and dates written the way that language writes them.

A small word vote over everything the client wrote in the chat: English, French or Portuguese, English when unsure.
Words shared between the languages ("a", "de", "no", "do", "on") are left out so they can't tip the vote.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from .pricing import money

LANGUAGES = ("en", "fr", "pt")  # order breaks ties, so English wins when unsure

_WORDS = {
    "en": {
        "the", "and", "you", "your", "my", "is", "are", "it", "to", "for", "with", "this", "that", "of", "can",
        "please", "yes", "hi", "hello", "thanks", "change", "want", "would", "like", "go", "ahead",
    },
    "fr": {
        "le", "la", "les", "des", "du", "un", "une", "est", "et", "vous", "votre", "vos", "je", "mon", "ma", "mes",
        "nous", "pour", "avec", "sur", "oui", "merci", "bonjour", "pouvez", "voudrais", "il", "pas", "cette", "ce",
        "allez", "y", "plaît", "changer", "remplacer",
    },
    "pt": {
        "o", "os", "um", "uma", "é", "e", "você", "seu", "sua", "meu", "minha", "para", "com", "sim", "não",
        "obrigado", "obrigada", "olá", "oi", "por", "favor", "da", "das", "dos", "na", "nas", "pode", "quero",
        "gostaria", "mudar", "trocar", "isso", "pagina", "página",
    },
}  # fmt: skip

_TOKEN = re.compile(r"[a-zà-öø-ÿœ]+")


def detect_language(texts: Iterable[str]) -> str:
    words = _TOKEN.findall(" ".join(texts).casefold())
    scores = {lang: sum(w in _WORDS[lang] for w in words) for lang in LANGUAGES}
    best = max(LANGUAGES, key=scores.__getitem__)
    return best if scores[best] > 0 else "en"


# The replies the code writes. {placeholders} are filled with str.format.
MESSAGES: dict[str, dict[str, str]] = {
    "fallback": {
        "en": "Sorry, I couldn't process that right now. Please try again, or reply to the studio's last email.",
        "fr": "Désolé, je n'ai pas pu traiter votre message pour le moment. Veuillez réessayer, ou répondez au "
        "dernier courriel du studio.",
        "pt": "Desculpe, não consegui processar sua mensagem agora. Tente novamente ou responda ao último e-mail "
        "do estúdio.",
    },
    "created": {
        "en": "Your request #{number} was created: {price}, estimated delivery {delivery}. You can follow it under "
        '"My requests".',
        "fr": "Votre demande nº {number} a été créée : {price}, livraison estimée le {delivery}. Vous pouvez la "
        "suivre dans « Mes demandes ».",
        "pt": "Seu pedido nº {number} foi criado: {price}, entrega estimada em {delivery}. Você pode acompanhá-lo "
        'em "Meus pedidos".',
    },
    "empty": {
        "en": "Could you tell me what you would like to change on your website?",
        "fr": "Pourriez-vous me dire ce que vous aimeriez changer sur votre site web?",
        "pt": "Pode me dizer o que você gostaria de mudar no seu site?",
    },
    "too_long": {
        "en": "That message is a bit long. Could you summarise it in under {limit} characters?",
        "fr": "Ce message est un peu long. Pourriez-vous le résumer en moins de {limit} caractères?",
        "pt": "Essa mensagem está um pouco longa. Pode resumi-la em menos de {limit} caracteres?",
    },
    "session_limit": {
        "en": "This chat has reached its message limit. Please start a new chat.",
        "fr": "Cette conversation a atteint sa limite de messages. Veuillez en commencer une nouvelle.",
        "pt": "Esta conversa atingiu o limite de mensagens. Por favor, comece uma nova conversa.",
    },
    "token_limit": {
        "en": "This chat has reached its usage limit. Please start a new chat.",
        "fr": "Cette conversation a atteint sa limite d'utilisation. Veuillez en commencer une nouvelle.",
        "pt": "Esta conversa atingiu o limite de uso. Por favor, comece uma nova conversa.",
    },
}


def message(key: str, lang: str, **values: object) -> str:
    templates = MESSAGES[key]
    return templates.get(lang, templates["en"]).format(**values)


_MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"),
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre"),
    "pt": ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
           "novembro", "dezembro"),
}  # fmt: skip


def format_money(value: Decimal, lang: str) -> str:
    """$1,200.00 CAD / 1 200,00 $ CAD / CA$ 1.200,00."""
    digits = f"{value:,.2f}"
    if lang == "fr":  # narrow no-break space between thousands, no-break space before the symbol
        return digits.replace(",", "\u202f").replace(".", ",") + "\u00a0$ CAD"
    if lang == "pt":
        return "CA$ " + digits.translate(str.maketrans(",.", ".,"))
    return money(value)


def format_date(day: date, lang: str) -> str:
    """December 1, 2026 / 1er décembre 2026 / 1º de dezembro de 2026."""
    month = _MONTHS.get(lang, _MONTHS["en"])[day.month - 1]
    if lang == "fr":
        return f"{'1er' if day.day == 1 else day.day} {month} {day.year}"
    if lang == "pt":
        return f"{'1º' if day.day == 1 else day.day} de {month} de {day.year}"
    return f"{month} {day.day}, {day.year}"
