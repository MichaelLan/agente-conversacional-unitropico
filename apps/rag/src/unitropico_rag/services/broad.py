"""Broad welfare questions: one sub-query per program family, fused fairly.

Why: "becas", "¿qué apoyos hay?" or "apoyos para estudiantes" retrieved only
chunks of the food-support convocatoria (its chunks repeat "apoyo" many
times), so the model described one program and even claimed there were no
others. A broad question has no words that point to a specific program, so
retrieval itself must ask for each program family of the catalog.

``is_broad_welfare_question`` (pure): at most ``BROAD_MAX_CONTENT_WORDS``
content words (``domain.text.query_terms``), at least one generic welfare word
(beca, apoyo, auxilio, ayuda, beneficio, subsidio, estímulo, incentivo) and
every other content word generic (estudiantes, universidad, bienestar,
programas, tipos…). "cuanto es el auxilio de alimentacion" or "requisitos
renta joven" are therefore *not* broad: they name a program or an aspect.

``BROAD_FAMILY_QUERIES`` are fixed retrieval questions, one per program
family present in the published catalog (food-support convocatorias of
Bien-Estar Contigo, Renta Joven, and the Política Integral de Bienestar line
"fomento socioeconómico": tuition discounts and stimuli). They are literals
from this module, never user text, and must be updated when a new program
family is published.

``merge_with_representation`` (pure, deterministic): the first ``per_list``
rounds take, in turn, the best not-yet-taken item of each list (the student's
question first, then each family), so every family that retrieved something
holds a slot near the top; the rest follows in reciprocal-rank-fusion order.
"""

from collections.abc import Sequence

from unitropico_rag.domain.evidence import Evidence
from unitropico_rag.domain.text import query_terms
from unitropico_rag.services.fusion import reciprocal_rank_fusion

BROAD_MAX_CONTENT_WORDS = 3

# Folded generic welfare words (singular and plural).
WELFARE_WORDS = frozenset(
    {
        "beca", "becas", "apoyo", "apoyos", "auxilio", "auxilios", "ayuda",
        "ayudas", "beneficio", "beneficios", "subsidio", "subsidios",
        "estimulo", "estimulos", "incentivo", "incentivos",
    }
)  # fmt: skip
# Folded content words that keep a welfare question generic.
GENERIC_WORDS = frozenset(
    {
        "estudiante", "estudiantes", "universidad", "universitario",
        "universitarios", "unitropico", "bienestar", "programa", "programas",
        "tipo", "tipos", "clase", "clases", "disponible", "disponibles",
        "existe", "existen", "ofrece", "ofrecen", "brinda", "brindan",
        "otorga", "otorgan", "economico", "economicos", "socioeconomico",
        "socioeconomicos", "saber", "conocer", "pregrado", "alumnos", "alumno",
    }
)  # fmt: skip

FOMENTO_FAMILY_QUERY = (
    "Política de Bienestar Universitario, línea de fomento socioeconómico: "
    "descuentos en la matrícula y estímulos"
)
# Folded words that point to the fomento line (Acuerdo 044): a question that
# mentions them also retrieves the fomento family query, even when specific.
FOMENTO_WORDS = frozenset(
    {
        "descuento", "descuentos", "exoneracion", "exoneraciones",
        "matricula", "matriculas", "estimulo", "estimulos", "fomento",
        "exonerar", "exonerado", "exonerada",
    }
)  # fmt: skip

BROAD_FAMILY_QUERIES: tuple[str, ...] = (
    "Apoyo Socioeconómico de Alimentación del programa Bien-Estar Contigo: "
    "requisitos, valor y convocatoria",
    "Programa Renta Joven: requisitos y valor de las transferencias monetarias",
    FOMENTO_FAMILY_QUERY,
)


def is_broad_welfare_question(text: str) -> bool:
    """Whether ``text`` asks generically which supports exist."""
    content = query_terms(text)[0]
    if not content or len(content) > BROAD_MAX_CONTENT_WORDS:
        return False
    if not any(word in WELFARE_WORDS for word in content):
        return False
    return all(word in WELFARE_WORDS or word in GENERIC_WORDS for word in content)


def is_fomento_question(text: str) -> bool:
    """Whether ``text`` mentions discounts, exonerations, tuition or stimuli."""
    return any(word in FOMENTO_WORDS for word in query_terms(text)[0])


def merge_with_representation(
    lists: Sequence[Sequence[Evidence]], *, per_list: int, rrf_k: int = 60
) -> tuple[Evidence, ...]:
    """Interleave the top ``per_list`` of each list, then append the RRF rest."""
    if type(per_list) is not int or per_list < 0:
        raise ValueError("per_list must be a non-negative integer")
    by_id: dict[str, Evidence] = {}
    for evidence in lists:
        for item in evidence:
            by_id.setdefault(item.chunk_id, item)
    taken: list[str] = []
    seen: set[str] = set()
    cursors = [0] * len(lists)
    for _ in range(per_list):
        for index, evidence in enumerate(lists):
            while cursors[index] < len(evidence):
                chunk_id = evidence[cursors[index]].chunk_id
                cursors[index] += 1
                if chunk_id not in seen:
                    seen.add(chunk_id)
                    taken.append(chunk_id)
                    break
    rest = reciprocal_rank_fusion(
        [[item.chunk_id for item in evidence] for evidence in lists], k=rrf_k
    )
    order = taken + [chunk_id for chunk_id in rest if chunk_id not in seen]
    return tuple(by_id[chunk_id] for chunk_id in order)
