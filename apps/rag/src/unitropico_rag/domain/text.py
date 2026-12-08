"""Spanish question text helpers shared by retrieval and orchestration.

Pure and stdlib only, so both ``infra`` (the FTS5 query builder) and
``services`` (the short-question rewrite rule) use the same notion of
"content word": folded tokens that are not stopwords, single letters or 1–2
digit numbers, with academic periods such as ``2026-1`` kept as one phrase.
"""

import re
import unicodedata

TOKEN = re.compile(r"[^\W_]+")
# Academic period: four-digit year, dash/slash, one or two digits (2026-1).
PERIOD = re.compile(r"(?<![\w.])(\d{4})\s*[-‐‑–—/]\s*(\d{1,2})(?![\w.])")

QUERY_STOPWORDS = frozenset(
    {
        # articles, prepositions, conjunctions, pronouns
        "a", "al", "ante", "con", "contra", "de", "del", "desde", "durante",
        "e", "el", "ella", "ellos", "en", "entre", "hacia", "hasta", "la",
        "las", "le", "les", "lo", "los", "me", "mi", "mis", "ni", "no", "nos",
        "o", "os", "para", "pero", "por", "se", "si", "sin", "sobre", "su",
        "sus", "te", "ti", "tu", "tus", "u", "un", "una", "unas", "uno",
        "unos", "usted", "ustedes", "y", "ya", "yo", "mas", "muy", "otro",
        "otra", "otros", "otras", "este", "esta", "estos", "estas", "ese",
        "esa", "esos", "esas", "eso", "esto", "aqui", "ahi", "alla",
        # interrogatives
        "que", "q", "k", "ke", "cual", "cuales", "cuan", "cuanto", "cuanta",
        "cuantos", "cuantas", "cuando", "donde", "adonde", "como", "quien",
        "quienes", "porque", "pq", "xq",
        # fillers and light verbs
        "hay", "ay", "es", "son", "era", "fue", "ser", "sea", "estan",
        "estoy", "ha", "han", "he", "puedo", "puede", "pueden", "podria",
        "tengo", "tiene", "tienen", "tener", "necesito", "necesita", "quiero",
        "kiero", "quisiera", "saber", "hacer", "hago", "debo", "debe", "dan",
        "da", "dar", "favor", "porfa", "porfavor", "hola", "buenas", "gracias",
        "bueno", "pues", "entonces", "algo", "info", "informacion", "cosa",
        "cosas", "tambien", "todo", "todos", "toda", "todas",
    }
)  # fmt: skip


def fold(term: str) -> str:
    """Casefold and strip combining marks, approximating unicode61 folding."""
    decomposed = unicodedata.normalize("NFD", term.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def is_content(token: str, stopwords: frozenset[str] = QUERY_STOPWORDS) -> bool:
    """Whether a folded token is a content term."""
    if token in stopwords or len(token) < 2:
        return False
    return not (token.isdigit() and len(token) <= 2)


def query_terms(
    text: str, *, stopwords: frozenset[str] = QUERY_STOPWORDS
) -> tuple[list[str], list[str]]:
    """Return ``(content, triggers)``: folded content terms and every folded token.

    Content terms are period phrases (``"2026 1"``) first, then words, without
    duplicates; ``triggers`` keeps stopwords (for synonym lookup).
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")
    normalized = unicodedata.normalize("NFKC", text)
    content: list[str] = []
    for year, term in PERIOD.findall(normalized):
        phrase = f"{year} {int(term)}"
        if phrase not in content:
            content.append(phrase)
    triggers: list[str] = []
    for token in TOKEN.findall(PERIOD.sub(" ", normalized)):
        key = fold(token)
        if key in triggers:
            continue
        triggers.append(key)
        if is_content(key, stopwords):
            content.append(key)
    return content, triggers


def count_content_words(
    text: str, *, stopwords: frozenset[str] = QUERY_STOPWORDS
) -> int:
    """Count the content terms of ``text`` (a period counts as one word)."""
    return len(query_terms(text, stopwords=stopwords)[0])


# Folded word prefixes of the welfare domain (corpus and student vocabulary,
# including frequent misspellings such as "veca" or "incripcion"). Used only
# as a cheap "could this be about Bienestar?" signal, never for retrieval.
WELFARE_PREFIXES = (
    "beca", "veca", "apoy", "auxili", "ayud", "benefic", "subsid", "estimul",
    "incentiv", "bienestar", "fomento", "convocat", "renta", "joven", "juvent",
    "aliment", "comida", "almuerz", "refriger", "mercad", "bono", "transport",
    "alojamient", "matricul", "descuent", "exonera", "inscri", "incri",
    "postul", "requisit", "sisben", "unitropic", "universi", "estudiant",
    "pregrad", "semestr", "credito", "promedi", "pag", "plata", "diner",
    "monto", "valor", "cronogram", "plazo", "reclam", "permanenc", "deserc",
    "vulnerab", "prosperidad", "transferenc", "giro",
)  # fmt: skip


def has_welfare_vocabulary(text: str) -> bool:
    """Whether any folded token of ``text`` starts with a welfare prefix."""
    return any(token.startswith(WELFARE_PREFIXES) for token in query_terms(text)[1])
