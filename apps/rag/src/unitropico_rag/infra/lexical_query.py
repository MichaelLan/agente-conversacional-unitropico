r"""Student-question → FTS5 MATCH expressions for ``chunks_fts`` (lexical channel).

Replaces the reference builder (``infra/fts_query.py``, kept as a verbatim copy
of ``infra/d1/tests/fts_query.py`` for the drift test) in the RAG worker. The
reference ORs every token, so short colloquial questions ("cuanto pagan",
"cuanto es el auxilio de alimentacion 2026") ranked chunks by rare noise
tokens ("son", "1", "paga") and missed the corpus vocabulary.

Algorithm (pure, stdlib only):

1. NFKC-normalize. Academic periods such as ``2026-1`` or ``2025 - 2`` become
   one *phrase* term (``"2026 1"``: the tokenizer splits on ``-``, so the
   phrase matches exactly that period and not every "1" in the corpus).
2. Tokenize the rest on Unicode letters/digits (``[^\W_]+``): every FTS5
   operator, quote, parenthesis, asterisk, caret, colon or minus is dropped.
3. Fold case and accents (same as ``unicode61 remove_diacritics 2``) and drop
   Spanish stopwords (articles, prepositions, interrogatives like "cuánto",
   "cuándo", "qué", and fillers like "q", "hay", "puedo", "tengo",
   "necesito", "quiero", "son"), single letters and 1–2 digit numbers.
4. Light stemming with prefix matching where safe: plural ``-ciones`` →
   ``-cion``, ``-es`` after l/r/n/d/z (6+ letters) and vowel + ``-s`` (5+
   letters: "becas" → "beca", "apoyos" → "apoyo") are removed and, for long
   words, a final gender vowel. The stem becomes a prefix term
   (``"requisit"*``, ``"beca"*``) only when it keeps at least ``MIN_PREFIX``
   characters, or ``MIN_PLURAL_STEM`` when a plural ending was removed (a
   stripped plural proves the word is inflected), so short stems never match
   half the vocabulary. Other short words stay exact.
5. Synonyms (``fts_synonyms.WELFARE_SYNONYMS``): every folded token, stopwords
   included, may trigger corpus terms. ``primary`` terms join the main query;
   ``backfill`` terms go only to the expanded query.
6. Each term is a double-quoted string (inner quotes doubled, defensive),
   optionally followed by ``*``; terms are joined with `` OR ``. The result is
   always sent as a bound parameter, never interpolated into SQL.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from unitropico_rag.domain.text import QUERY_STOPWORDS, fold, query_terms
from unitropico_rag.infra.fts_synonyms import (
    DEFAULT_MAX_PRIMARY,
    DEFAULT_MAX_SYNONYMS,
    WELFARE_SYNONYMS,
    Expansion,
)

# Minimum stem length for a prefix term (``"stem"*``).
MIN_PREFIX = 5
# Minimum stem length for a prefix term after removing a plural ending.
MIN_PLURAL_STEM = 4
_VOWELS = "aeiou"


@dataclass(frozen=True)
class LexicalQuery:
    """Bound FTS5 expressions: the main query and the optional expanded one."""

    primary: str
    expanded: str | None = None


def quote_term(term: str) -> str:
    """Return an FTS5 string literal: double quotes, inner quotes doubled."""
    return '"' + term.replace('"', '""') + '"'


def stem(word: str) -> tuple[str, bool]:
    """Return ``(term, is_prefix)`` for a folded word (light Spanish stemming)."""
    if not word.isalpha() or len(word) < MIN_PLURAL_STEM + 1:
        return word, False
    base = word
    if base.endswith("ciones"):
        base = base[:-2]
    elif base.endswith("es") and len(base) >= 6 and base[-3] in "lrndz":
        base = base[:-2]
    elif base.endswith("s") and base[-2] in _VOWELS:
        base = base[:-1]
    plural = base != word
    if len(base) >= 7 and base[-1] in "ao":
        base = base[:-1]
    if len(base) < (MIN_PLURAL_STEM if plural else MIN_PREFIX):
        return word, False
    return base, True


def render(term: str) -> str:
    """Render one folded word or phrase as a quoted (prefix) FTS5 term."""
    if " " in term:
        return quote_term(term)
    text, prefix = stem(term)
    return quote_term(text) + ("*" if prefix else "")


def _extend(rendered: list[str], seen: set[str], terms: list[str], limit: int) -> None:
    """Append rendered terms not yet present, up to ``limit`` additions."""
    added = 0
    for term in terms:
        if added == limit:
            return
        item = render(fold(term))
        if item not in seen:
            seen.add(item)
            rendered.append(item)
            added += 1


def build_lexical_query(
    text: str,
    *,
    max_terms: int = 16,
    max_primary: int = DEFAULT_MAX_PRIMARY,
    max_synonyms: int = DEFAULT_MAX_SYNONYMS,
    synonyms: Mapping[str, Expansion] | None = WELFARE_SYNONYMS,
    stopwords: frozenset[str] = QUERY_STOPWORDS,
) -> LexicalQuery | None:
    """Build the main and expanded MATCH expressions, or None if nothing is searchable.

    ``expanded`` is None when the backfill adds nothing to the main query.
    """
    if type(max_terms) is not int or max_terms < 1:
        raise ValueError("max_terms must be a positive integer")
    for bound in (max_primary, max_synonyms):
        if type(bound) is not int or bound < 0:
            raise ValueError("synonym bounds must be non-negative integers")
    content, triggers = query_terms(text, stopwords=stopwords)
    primary_extra: list[str] = []
    backfill: list[str] = []
    for key in triggers if synonyms else ():
        expansion = synonyms.get(key)  # type: ignore[union-attr]
        if expansion is not None:
            primary_extra.extend(expansion.primary)
            backfill.extend(expansion.backfill)
    rendered: list[str] = []
    seen: set[str] = set()
    _extend(rendered, seen, content, max_terms)
    _extend(rendered, seen, primary_extra, max_primary)
    if not rendered:
        return None
    main = " OR ".join(rendered)
    before = len(rendered)
    _extend(rendered, seen, backfill, max_synonyms)
    expanded = " OR ".join(rendered) if len(rendered) > before else None
    return LexicalQuery(main, expanded)
