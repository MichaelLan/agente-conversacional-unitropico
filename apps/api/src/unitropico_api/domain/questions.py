"""Pure question processing for the usage log and FAQ grouping (stdlib only).

Pipeline: ``clean`` -> ``scrub_pii`` (the only text ever stored) ->
``normalize`` -> ``signature``. A signature is the sorted set of content
tokens after stopwords, light stemming and a canonical synonym map; paraphrases
of the same intent share it or end up merged by ``similar``.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

MAX_SIGNATURE_TOKENS = 12
MAX_SIGNATURE_LENGTH = 300

_SPACES = re.compile(r"\s+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
# Seven or more digits, optionally separated by single spaces, dots or dashes
# (and an optional leading "+"): cédula, phone numbers and student codes.
_DIGITS = re.compile(r"(?<![\w+])\+?\d(?:[ .\-]?\d){6,}(?!\w)")
# Connectors that end a self-introduced name ("me llamo Ana y quiero...").
_NAME_STOP = (
    r"(?!(?i:y|e|o|u|que|quiero|quisiera|necesito|tengo|estudio|soy|de|del|la"
    r"|el|los|las|para|con|en|mi|por|me|no|si|pero|como|cuando)\b)"
)
_WORD = _NAME_STOP + r"[^\W\d_][^\W\d_'’-]*"
# "me llamo" / "mi nombre es" / "soy" introduce a name whatever its case.
_NAMED = re.compile(
    rf"\b((?i:me\s+llamo|mi\s+nombre\s+es|soy))\s+({_WORD}(?:\s+{_WORD}){{0,3}})"
    r"(?![^\W\d_])"
)
# Words after "soy" (or inside a would-be name) that describe a condition,
# role or origin, not a person's name. Compared folded (no accents, lower).
_NOT_A_NAME = frozenset(
    {
        "estudiante", "estudiantes", "victima", "beneficiario", "beneficiaria",
        "madre", "padre", "mama", "papa", "desplazado", "desplazada",
        "indigena", "egresado", "egresada", "docente", "profesor", "profesora",
        "aspirante", "nuevo", "nueva", "un", "una", "becario", "becaria",
        "afrodescendiente", "afro", "campesino", "campesina", "joven", "menor",
        "mayor", "admitido", "admitida", "graduado", "graduada", "primiparo",
        "primipara", "primer", "primera", "segundo", "ultimo", "bachiller",
        "tecnologo", "tecnico", "alumno", "alumna", "usuario", "usuaria",
        "colombiano", "colombiana", "venezolano", "venezolana", "extranjero",
        "extranjera", "hombre", "mujer", "casado", "casada", "soltero",
        "soltera", "trabajador", "trabajadora", "empleado", "empleada",
        "independiente", "discapacitado", "discapacitada", "huerfano",
        "huerfana", "cabeza", "candidato", "candidata", "elegible", "apto",
        "apta", "miembro", "parte", "yo", "muy", "bastante", "deportista",
        "artista", "lider", "reservista", "pilo", "pila", "regular",
        "transferido", "transferida", "reintegro", "acreedor", "acreedora",
        "consciente", "capaz", "nativo", "nativa", "residente", "habitante",
        "oriundo", "oriunda", "natural", "familiar", "acudiente", "tutor",
        "tutora", "investigador", "investigadora", "monitor", "monitora",
        "funcionario", "funcionaria", "contratista", "administrativo",
        "administrativa", "posgrado", "pregrado", "magister",
        "especialista", "ingeniero", "ingeniera", "licenciado", "licenciada",
        "enfermero", "enfermera", "estrato", "sisben", "lgbti", "lgbtiq",
        "embarazada", "gestante", "lactante", "rom", "raizal", "palenquero",
        "palenquera", "negro", "negra", "mestizo", "mestiza", "pobre",
        "vulnerable", "desempleado", "desempleada", "excombatiente",
        "firmante", "reinsertado", "reinsertada", "migrante", "retornado",
        "retornada", "de", "del", "el", "la",
    }
)  # fmt: skip
# Redaction placeholders written by ``scrub_pii``.
PLACEHOLDER = re.compile(r"\[(?:correo|enlace|número|nombre)\]")

_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")
_COURTESY_PREFIXES = (
    "hola",
    "holi",
    "buenas tardes",
    "buenas noches",
    "buenas",
    "buenos dias",
    "buen dia",
    "por favor",
    "disculpa",
    "disculpe",
    "una pregunta",
    "tengo una pregunta",
    "tengo una duda",
    "quisiera saber",
    "quiero saber",
)
_COURTESY_SUFFIXES = ("muchas gracias", "gracias", "por favor")

INTERROGATIVES = frozenset(
    {"cuando", "donde", "como", "cuanto", "cuanta", "cuantos", "cuantas", "quien"}
    | {"quienes", "cual", "cuales", "que"}
)
# RAG SPANISH_STOPWORDS (fts_query.py) minus interrogatives, plus spec extras.
_STOPWORDS = frozenset(
    {
        "a", "al", "con", "de", "del", "el", "en", "es", "la", "las", "lo",
        "los", "me", "mi", "o", "para", "por", "que", "se", "si", "su", "sus",
        "un", "una", "unos", "unas", "y", "yo", "le", "les", "hay", "puedo",
        "puede", "pueden", "debo", "tengo", "tiene", "son", "esta", "este",
        "estos", "esa", "ese", "eso", "esto", "ya", "muy", "mas", "sobre",
        "nos", "te", "tu", "mis",
    }
)  # fmt: skip
# Interrogatives that carry intent and must survive the stopword filter.
_KEPT_INTERROGATIVES = frozenset({"cuando", "donde", "como", "cuanto", "quien", "cual"})
_INTERROGATIVE_VARIANTS = {
    "cuanta": "cuanto",
    "cuantos": "cuanto",
    "cuantas": "cuanto",
    "quienes": "quien",
    "cuales": "cual",
}
# Canonical synonym map (both raw and stemmed forms are looked up).
_SYNONYMS = {
    **dict.fromkeys(
        ["beca", "becas", "auxilio", "auxilios", "subsidio", "subsidios", "ayuda"]
        + ["ayudas", "apoyo", "apoyos", "beneficio", "beneficios"],
        "apoyo",
    ),
    **dict.fromkeys(
        ["inscribo", "inscribir", "inscribirme", "inscribe", "inscripcion"]
        + ["inscripciones", "inscribirse", "postular", "postularme", "postulo"]
        + ["postulacion", "postulaciones", "aplicar", "aplico", "registro"]
        + ["registrarme", "registrar"],
        "inscripcion",
    ),
    **dict.fromkeys(
        ["almuerzo", "almuerzos", "comida", "comidas", "restaurante", "alimento"]
        + ["alimentos", "alimentacion", "alimentaria", "alimentario"],
        "alimentacion",
    ),
    **dict.fromkeys(
        ["requisito", "requisitos", "condicion", "condiciones", "requerimiento"]
        + ["requerimientos", "exigencias"],
        "requisito",
    ),
    **dict.fromkeys(
        ["plata", "dinero", "pago", "pagos", "paga", "pagan", "pagar", "valor"]
        + ["monto", "montos", "cuantia"],
        "monto",
    ),
    **dict.fromkeys(
        ["fecha", "fechas", "plazo", "plazos", "cuando", "cronograma"], "cuando"
    ),
    **dict.fromkeys(
        ["abre", "abren", "abrir", "abierta", "abiertas", "abierto", "apertura"],
        "abrir",
    ),
    **dict.fromkeys(
        ["publica", "publican", "publicar", "publicacion", "publicados"],
        "publicar",
    ),
    **dict.fromkeys(["documento", "documentos", "papeles", "soportes"], "documento"),
}

# Canonical tokens that name what is asked (not the topic): a difference in
# one of them means a different question.
INTENT_TOKENS = frozenset(
    {
        "cuando", "donde", "como", "cuanto", "quien", "cual", "requisito",
        "inscripcion", "monto", "abrir", "publicar", "documento", "resultado",
        "horario", "paso", "proceso",
    }
)  # fmt: skip

_CATEGORY_RULES = (
    (("renta joven", "jovenes en paz", "prosperidad"), "renta_joven"),
    (("convocatoria", "inscripcion", "cuando", "resultado"), "convocatorias"),
    (("requisito", "documento", "certificado", "sisben"), "requisitos"),
    (("alimentacion", "apoyo", "monto"), "apoyos"),
    (("politica", "bienestar"), "bienestar"),
)
_BLOCKLIST = frozenset(
    {
        "mierda", "puta", "puto", "putas", "hijueputa", "hp", "marica",
        "malparido", "malparida", "gonorrea", "pendejo", "pendeja", "verga",
        "culo", "idiota", "estupido", "estupida", "imbecil", "carajo", "joder",
        "sexo", "porno",
    }
)  # fmt: skip


def clean(text: str) -> str:
    """NFKC-normalize, trim and collapse whitespace."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", text)).strip()


def fold(text: str) -> str:
    """Casefold and strip combining marks (same as the RAG ``fold``)."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _redact_name(match: re.Match[str]) -> str:
    """Redact the self-introduced name, stopping at a condition word.

    "soy ana" -> "soy [nombre]"; "soy estudiante" is kept; "me llamo Ana
    estudiante" -> "me llamo [nombre] estudiante".
    """
    words = match.group(2).split()
    kept = 0
    while kept < len(words) and fold(words[kept]) not in _NOT_A_NAME:
        kept += 1
    if kept == 0:
        return match.group(0)
    rest = " ".join(words[kept:])
    return f"{match.group(1)} [nombre]" + (f" {rest}" if rest else "")


def scrub_pii(text: str) -> tuple[str, bool]:
    """Replace emails, URLs, long digit runs and self-introduced names.

    Digit runs of seven or more (cédula, phone, student code) become
    ``[número]``. Names after "me llamo", "mi nombre es" or "soy" become
    ``[nombre]`` whatever their case, unless the word after "soy" is a
    condition ("soy estudiante", "soy de primer semestre", "soy víctima").
    Returns the scrubbed text and whether anything was redacted. The scrubbed
    text is the only form of a question that may be stored.
    """
    scrubbed = _EMAIL.sub("[correo]", text)
    scrubbed = _URL.sub("[enlace]", scrubbed)
    scrubbed = _DIGITS.sub("[número]", scrubbed)
    scrubbed = _NAMED.sub(_redact_name, scrubbed)
    return scrubbed, scrubbed != text


def _strip_courtesy(text: str) -> str:
    """Drop leading and trailing courtesy phrases, repeatedly."""
    changed = True
    while changed and text:
        changed = False
        for phrase in _COURTESY_PREFIXES:
            if text == phrase or text.startswith(phrase + " "):
                text = text[len(phrase) :].strip()
                changed = True
        for phrase in _COURTESY_SUFFIXES:
            if text == phrase or text.endswith(" " + phrase):
                text = text[: len(text) - len(phrase)].strip()
                changed = True
    return text


def normalize(text: str) -> str:
    """Fold, keep letters/digits/spaces and strip courtesy phrases."""
    folded = _NON_ALNUM.sub(" ", fold(clean(text)))
    return _strip_courtesy(_SPACES.sub(" ", folded).strip())


def search_key(text: str) -> str:
    """Fold and keep letters/digits/spaces (admin search over normalized text)."""
    folded = _NON_ALNUM.sub(" ", fold(clean(text)))
    return _SPACES.sub(" ", folded).strip()


def _stem(token: str) -> str:
    """Strip a plural ``es``/``s`` when at least four letters remain."""
    if token.endswith("es") and len(token) - 2 >= 4:
        return token[:-2]
    if token.endswith("s") and len(token) - 1 >= 4:
        return token[:-1]
    return token


def _canonical(token: str) -> str:
    """Map a token to its canonical form (synonyms, plurals)."""
    token = _INTERROGATIVE_VARIANTS.get(token, token)
    if token in _SYNONYMS:
        return _SYNONYMS[token]
    if token in _KEPT_INTERROGATIVES:
        return token
    stemmed = _stem(token)
    return _SYNONYMS.get(stemmed, stemmed)


def signature_tokens(normalized: str) -> set[str]:
    """Content tokens of a normalized question (stopwords dropped)."""
    tokens = set()
    for token in normalized.split():
        mapped = _INTERROGATIVE_VARIANTS.get(token, token)
        if mapped in _STOPWORDS and mapped not in _KEPT_INTERROGATIVES:
            continue
        tokens.add(_canonical(token))
    return tokens


def signature(normalized: str) -> str | None:
    """Sorted unique tokens, or None when empty or longer than 12 tokens."""
    tokens = signature_tokens(normalized)
    if not tokens or len(tokens) > MAX_SIGNATURE_TOKENS:
        return None
    joined = " ".join(sorted(tokens))
    return joined if len(joined) <= MAX_SIGNATURE_LENGTH else None


def similar(a: frozenset[str], b: frozenset[str]) -> bool:
    """Merge rule between two signatures' token sets.

    Never when the tokens that differ include an intent token (interrogative,
    requisito, monto, inscripcion...): "requisitos renta joven" and "fechas
    renta joven" are different questions. Otherwise Jaccard >= 0.75, or a
    near-subset whose smaller set has >= 3 tokens and the larger one token
    more (two-token sets like "joven renta" are too generic to absorb others).
    """
    if not a or not b:
        return False
    if (a ^ b) & INTENT_TOKENS:
        return False
    if len(a & b) / len(a | b) >= 0.75:
        return True
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    return small <= large and len(small) >= 3 and len(large) - len(small) <= 1


def display_text(candidates: Iterable[tuple[str, int]]) -> str | None:
    """Pick the public wording of a group from (scrubbed question, count) pairs.

    Only redaction-free questions of 8..160 characters qualify (the caller
    passes those). The most frequent exact ``clean`` text wins, ties go to the
    shortest. The first letter is capitalized and a question that starts with
    an interrogative is wrapped as ``¿…?``.
    """
    counts: Counter[str] = Counter()
    for text, count in candidates:
        cleaned = clean(text)
        if 8 <= len(cleaned) <= 160:
            counts[cleaned] += count
    if not counts:
        return None
    best = min(counts, key=lambda t: (-counts[t], len(t), t))
    best = best[0].upper() + best[1:]
    first = fold(best.lstrip("¿¡").split(" ", 1)[0]).strip(",.:;")
    if first in INTERROGATIVES and not best.startswith("¿"):
        best = "¿" + best.rstrip("?.") + "?"
    elif best.endswith("?") and not best.startswith("¿"):
        best = "¿" + best
    return best[:200]


def auto_category(text: str) -> str:
    """Category id from keyword rules over normalized group text."""
    padded = f" {text} "
    for keywords, category in _CATEGORY_RULES:
        if any(f" {keyword} " in padded for keyword in keywords):
            return category
    return "otros"


def blocked(text: str) -> bool:
    """True when the text contains a word of the small Spanish blocklist."""
    return any(token in _BLOCKLIST for token in normalize(text).split())
