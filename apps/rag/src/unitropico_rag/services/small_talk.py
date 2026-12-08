"""Detect pure small talk (greetings, thanks, goodbyes, "quién eres").

Contract v1.1: such messages abstain with reason ``small_talk`` **before** any
retrieval or LLM call (no cost, no "reformúlala" for "hola"). The rule is
conservative: the whole message, after folding case/accents and dropping
punctuation and emoji, must consist only of small-talk phrases and polite
fillers. Anything else ("hola, ¿qué becas hay?", "gracias, ¿y cuánto
pagan?") goes through RAG as usual.

Inside a conversation (non-empty history) ``is_conversation_small_talk``
applies a stricter rule: only greetings, thanks and goodbyes count. Identity
and capability phrases ("¿qué es esto?", "¿cómo funciona esto?", "¿qué
haces?"), openers that also introduce follow-ups ("¿y qué más?", "¿qué tal…?")
and the connector "y" are not small talk there, so follow-ups reach RAG.
"""

import re
import unicodedata

# Longer messages are never treated as small talk.
MAX_SMALL_TALK_WORDS = 12

_WORD = re.compile(r"[^\W_]+")

# Greetings, thanks and goodbyes (folded): small talk in any context.
_SOCIAL_PHRASES = frozenset(
    {
        # greetings
        "buenos dias", "buen dia", "buenas tardes", "buenas noches",
        "como estas", "como esta", "como vas",
        "como te va", "como le va", "que hubo", "que onda",
        # thanks
        "muchas gracias", "mil gracias", "muy amable", "te agradezco",
        "le agradezco", "muy bien", "todo bien", "todo claro",
        "me sirvio", "me ayudo", "me quedo claro", "ya entendi",
        "de acuerdo",
        # goodbyes
        "hasta luego", "hasta pronto", "hasta manana", "nos vemos",
        "que estes bien", "feliz dia", "buen fin de semana",
    }
)  # fmt: skip

# Phrases that are small talk only without history: identity, capabilities
# and greetings that also open follow-ups ("y que mas", "que tal el de...").
_STANDALONE_PHRASES = frozenset(
    {
        "que tal", "que mas",
        # identity and capabilities
        "quien eres", "quien es usted", "quien sos", "que eres",
        "que es esto", "como te llamas", "como se llama",
        "eres un bot", "eres una ia", "eres humano", "eres real",
        "que puedes hacer", "que sabes hacer", "que haces",
        "que puede hacer", "en que me puedes ayudar",
        "en que puedes ayudarme", "en que me ayudas",
        "en que me puede ayudar", "en que puede ayudarme",
        "para que sirves", "para que sirve esto", "como funcionas",
        "como funciona esto", "de que puedo preguntarte",
        "que te puedo preguntar", "que puedo preguntar",
        "con que me ayudas", "como me puedes ayudar",
    }
)  # fmt: skip


def _by_length(phrases: frozenset[str]) -> tuple[tuple[str, ...], ...]:
    """Split phrases into words, longest first (greedy matching)."""
    return tuple(
        tuple(phrase.split())
        for phrase in sorted(phrases, key=lambda p: (-len(p.split()), p))
    )


# Multi-word phrases, matched greedily before single words.
_PHRASES = _by_length(_SOCIAL_PHRASES | _STANDALONE_PHRASES)
_CONVERSATION_PHRASES = _by_length(_SOCIAL_PHRASES)

_WORDS = frozenset(
    {
        # greetings
        "hola", "holi", "holis", "hello", "hi", "hey", "buenas", "buenos",
        "saludos", "saludo", "ey", "alo",
        # thanks and acknowledgements
        "gracias", "graciass", "grax", "thanks", "ok", "okay", "okey", "vale",
        "listo", "perfecto", "genial", "excelente", "entendido", "entiendo",
        "chevere", "bacano", "super", "dale", "claro", "bien", "bueno",
        # goodbyes
        "adios", "chao", "chau", "bye", "hasta",
        # polite fillers and address terms
        "por", "favor", "porfa", "y", "tu", "usted", "bot", "asistente",
        "amigo", "amiga", "senor", "senora", "oye", "eh", "pues", "si", "no",
        "jaja", "jajaja", "jeje", "muy", "mucho", "muchas", "todo",
    }
)  # fmt: skip


# "y" chains follow-ups ("ok, ¿y?", "¿y qué más?"): not a filler in history.
_CONVERSATION_WORDS = _WORDS - {"y"}

_CORE = frozenset(
    {
        "hola", "holi", "holis", "hello", "hi", "hey", "buenas", "buenos",
        "saludos", "saludo", "gracias", "graciass", "grax", "thanks", "ok",
        "okay", "okey", "vale", "listo", "perfecto", "genial", "excelente",
        "entendido", "chevere", "bacano", "super", "dale", "adios", "chao",
        "chau", "bye", "alo", "ey",
    }
)  # fmt: skip


def _fold(text: str) -> str:
    """Casefold and strip accents (``ñ`` → ``n``)."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _matches(
    question: str, phrases: tuple[tuple[str, ...], ...], words_ok: frozenset[str]
) -> bool:
    """Whether the whole message is made of ``phrases`` and ``words_ok``."""
    if not isinstance(question, str):
        raise TypeError("question must be str")
    words = _WORD.findall(_fold(unicodedata.normalize("NFKC", question)))
    if not words or len(words) > MAX_SMALL_TALK_WORDS:
        return False
    matched_phrase = False
    index = 0
    while index < len(words):
        for phrase in phrases:
            if tuple(words[index : index + len(phrase)]) == phrase:
                index += len(phrase)
                matched_phrase = True
                break
        else:
            if words[index] not in words_ok:
                return False
            index += 1
    # Only fillers ("no", "si", "por favor") without a greeting/thanks/goodbye
    # word or phrase are not small talk.
    return matched_phrase or any(word in _CORE for word in words)


def is_small_talk(question: str) -> bool:
    """Return True only if the message is made entirely of small talk."""
    return _matches(question, _PHRASES, _WORDS)


def is_conversation_small_talk(question: str) -> bool:
    """Stricter rule for messages with history: greetings, thanks, goodbyes only."""
    return _matches(question, _CONVERSATION_PHRASES, _CONVERSATION_WORDS)
