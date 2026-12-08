"""Evidence diversity: cap chunks per version and prefer the current convocatoria.

Why: the corpus holds near-duplicate versions of the same kind of document
(e.g. "Convocatoria Pública 2025-2" and "2026-1" of the food support). Both
are published, so retrieval split the evidence slots between them and the
model mixed or doubted their data; one long document could also fill every
slot and hide other programs from broad questions.

``diversify`` (pure, deterministic, keeps retrieval order inside each tier):

1. **Families.** Evidence whose titles are equal after folding and removing
   every token that contains a digit ("Resolución CBU No. 001 de 2026 –
   Convocatoria Pública 2026-1 del Apoyo…") belongs to the same document
   family, but only when what remains still names something specific: at
   least ``MIN_FAMILY_WORDS`` distinctive words (not stopwords nor generic
   document words such as "resolución", "acuerdo", "convocatoria"). Generic
   titles ("Resolución No. 001 de 2026", "Convocatoria 2026-1") keep their
   digits, so unrelated documents with such titles are never collapsed.
   The RAG catalog exposes no ``document_type``, so the title is the only
   family signal. Within a family with more than one version, the *preferred*
   version is the one the question names (a period like ``2025-2`` or a year
   in its title), else the most recent: not expired at ``today``, then the
   latest period in the title, ``effective_from``, ``effective_until`` and the
   latest year in the title.
2. **Tiers.** Preferred-family and single-version evidence keeps its order;
   evidence of non-preferred competing versions only backfills the slots that
   remain.
3. **Cap.** At most ``max_per_version`` chunks per ``version_id`` (None: no
   cap); capped chunks are used only if fewer than ``limit`` items remain.
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date

from unitropico_rag.domain.evidence import Evidence
from unitropico_rag.domain.text import QUERY_STOPWORDS

_PERIOD = re.compile(r"(?<!\d)(20\d\d)\s*[-‐‑–—/]\s*([12])(?!\d)")
_YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")
_WORD = re.compile(r"[^\W_]+")

# Distinctive words a digit-free title must keep to define a family.
MIN_FAMILY_WORDS = 2
# Folded words that name a kind of document, not a specific one.
_GENERIC_TITLE_WORDS = frozenset(
    {
        "resolucion", "acuerdo", "circular", "convocatoria", "publica",
        "publico", "documento", "anexo", "formato", "acta", "oficio",
        "comunicado", "memorando", "decreto", "ley", "version", "numero",
        "nro", "num", "articulo", "capitulo", "parte", "tomo", "volumen",
    }
)  # fmt: skip


def _fold(text: str) -> str:
    """Casefold and strip accents."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def family_key(title: str) -> str:
    """Return the title without digit-bearing tokens (document family).

    When fewer than ``MIN_FAMILY_WORDS`` distinctive words survive, the whole
    folded title (digits included) is the key: the document is its own family.
    """
    words = _WORD.findall(_fold(title))
    kept = [word for word in words if not any(c.isdigit() for c in word)]
    distinctive = {
        word
        for word in kept
        if len(word) > 2
        and word not in QUERY_STOPWORDS
        and word not in _GENERIC_TITLE_WORDS
    }
    if len(distinctive) < MIN_FAMILY_WORDS:
        return " ".join(words)
    return " ".join(kept)


def _periods(text: str) -> set[tuple[int, int]]:
    """Return academic periods (year, term) mentioned in ``text``."""
    return {(int(year), int(term)) for year, term in _PERIOD.findall(text)}


def _years(text: str) -> set[int]:
    """Return four-digit years mentioned in ``text``."""
    return {int(year) for year in _YEAR.findall(text)}


def _recency(item: Evidence, today: date) -> tuple[object, ...]:
    """Sort key: higher means more recent/currently valid."""
    expired = item.effective_until is not None and item.effective_until < today
    periods = _periods(item.document_title)
    years = _years(item.document_title)
    return (
        not expired,
        max(periods) if periods else (0, 0),
        item.effective_from or date.min,
        item.effective_until or date.min,
        max(years) if years else 0,
        item.version_id,
    )


def _named(item: Evidence, periods: set[tuple[int, int]], years: set[int]) -> bool:
    """Whether the question names this version's period or year."""
    title = item.document_title
    if periods:
        return bool(periods & _periods(title))
    return bool(years & (_years(title) | {p[0] for p in _periods(title)}))


def preferred_versions(
    evidence: Sequence[Evidence], question: str, today: date
) -> set[str]:
    """Return the version ids that are not displaced by a competing version."""
    families: dict[str, dict[str, Evidence]] = {}
    for item in evidence:
        versions = families.setdefault(family_key(item.document_title), {})
        versions.setdefault(item.version_id, item)
    periods, years = _periods(question), _years(question)
    preferred: set[str] = set()
    for versions in families.values():
        if len(versions) == 1:
            preferred.update(versions)
            continue
        candidates = [
            item for item in versions.values() if _named(item, periods, years)
        ] or list(versions.values())
        best = max(candidates, key=lambda item: _recency(item, today))
        preferred.add(best.version_id)
    return preferred


def diversify(
    evidence: Sequence[Evidence],
    *,
    limit: int,
    question: str,
    today: date,
    max_per_version: int | None = None,
) -> tuple[Evidence, ...]:
    """Select up to ``limit`` items: preferred versions first, per-version cap."""
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if max_per_version is not None and (
        type(max_per_version) is not int or max_per_version < 1
    ):
        raise ValueError("max_per_version must be a positive integer or None")
    preferred = preferred_versions(evidence, question, today)
    tiers: tuple[list[Evidence], ...] = ([], [], [], [])
    counts: dict[str, int] = {}
    for item in evidence:
        within = (
            max_per_version is None or counts.get(item.version_id, 0) < max_per_version
        )
        if within:
            counts[item.version_id] = counts.get(item.version_id, 0) + 1
        main = item.version_id in preferred
        tiers[(0 if main else 1) if within else (2 if main else 3)].append(item)
    selected = [item for tier in tiers for item in tier][:limit]
    return tuple(selected)
