"""Spanish welfare vocabulary for the FTS5 lexical channel.

Why: students write "becas", "cuánto pagan", "subsidio de comida" or "cómo me
inscribo", while the institutional corpus says "apoyo socioeconómico",
"valor", "monto", "TMC", "alimentación", "inscripción", "postulación" or
"preregistro". The lexical channel matches tokens (``unicode61``, no stemming),
so those questions miss the relevant chunks. The semantic channel needs no
expansion.

Each trigger (a folded token of the question, *including* stopwords such as
"cuánto" or "necesito") maps to an ``Expansion``:

- ``primary``: the few corpus words that name the same thing. They join the
  main query, so a chunk that says "valor del apoyo" competes on equal terms
  with one containing the student's own word.
- ``backfill``: broader related words. They only appear in the second,
  expanded query, whose hits are appended after the main query's hits.

Expansions are fixed literals from this table, never user text; the query
builder (``infra/lexical_query.py``) quotes them like every other term.
Accents: ``chunks_fts`` uses ``unicode61 remove_diacritics 2``, so
"alimentación" also matches "alimentacion"; keys are folded (lowercase, no
accents). The table is deliberately small and directional: generic student
words expand to corpus vocabulary, specific corpus words do not flood the query.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Expansion:
    """Corpus terms added for one trigger: main-query terms and backfill terms."""

    primary: tuple[str, ...] = ()
    backfill: tuple[str, ...] = ()


def _group(triggers: Iterable[str], expansion: Expansion) -> dict[str, Expansion]:
    """Map every folded trigger of a group to the same expansion."""
    return dict.fromkeys(triggers, expansion)


_MONEY = Expansion(
    primary=("valor", "monto"),
    backfill=("pesos", "transferencia", "TMC", "mensual"),
)
_FUNDING = Expansion(
    primary=("apoyo",),
    backfill=("auxilio", "estímulo", "subsidio", "beneficio", "socioeconómico"),
)
_FOOD = Expansion(primary=("alimentación",), backfill=("alimentario", "almuerzo"))
_ENROLMENT = Expansion(
    primary=("inscripción", "postulación"),
    backfill=("preregistro", "inscribirse", "postularse", "formulario"),
)
_REQUIREMENTS = Expansion(
    primary=("requisitos",), backfill=("condiciones", "criterios")
)
_DATES = Expansion(primary=("fechas", "cronograma"), backfill=("plazo", "plazos"))
# "¿Qué edad hay que tener…?": the corpus states ages as "entre 14 y 28 años"
# (Res. 00137 Art. 1.3.1) and never says "edad" there.
_AGE = Expansion(primary=("años",), backfill=("rango", "jóvenes", "cumplidos"))
# "para entrar a Renta Joven": the corpus says "criterios de ingreso" and
# "requisitos".
_ENTRY = Expansion(
    primary=("ingreso", "requisitos"), backfill=("criterios", "inscripción")
)

# "descuento en matrícula": the fomento line (Acuerdo 044) says "exoneración",
# "fomento" and "estímulos".
_DISCOUNT = Expansion(
    primary=("exoneración", "matrícula"), backfill=("fomento", "estímulos")
)

# Folded trigger -> expansion (natural spelling; matching is accent-insensitive).
WELFARE_SYNONYMS: Mapping[str, Expansion] = {
    **_group(
        (
            "cuanto", "cuanta", "paga", "pagan", "pago", "pagos", "pagar",
            "plata", "platica", "dinero", "giran", "giro",
        ),
        _MONEY,
    ),
    **_group(
        (
            "beca", "becas", "auxilio", "auxilios", "subsidio", "subsidios",
            "bono", "bonos", "ayuda", "ayudas", "ayudita",
        ),
        _FUNDING,
    ),
    **_group(
        (
            "comida", "comidas", "almuerzo", "almuerzos", "alimento",
            "alimentos", "refrigerio", "refrigerios", "mercado", "mercados",
        ),
        _FOOD,
    ),
    **_group(
        (
            "inscribir", "inscribo", "inscribe", "inscribirme", "inscribirse",
            "inscripcion", "inscripciones", "aplicar", "aplico", "aplicacion",
            "postular", "postulo", "postularme", "postularse", "postulacion",
            "postulaciones", "registrarme", "registrarse", "registro",
        ),
        _ENROLMENT,
    ),
    **_group(
        (
            "requisito", "requisitos", "necesito", "necesita", "piden",
            "pide", "exigen", "condicion", "condiciones",
        ),
        _REQUIREMENTS,
    ),
    **_group(("cuando", "fecha", "fechas", "plazo", "plazos"), _DATES),
    **_group(("edad", "edades"), _AGE),
    **_group(("descuento", "descuentos", "exoneracion", "exoneraciones"), _DISCOUNT),
    **_group(
        (
            "entrar", "entro", "ingresar", "ingreso", "acceder", "acceso",
            "pertenecer", "vincularme", "vincularse",
        ),
        _ENTRY,
    ),
}  # fmt: skip

# Bounds on top of the main query's ``max_terms`` content terms.
DEFAULT_MAX_PRIMARY = 6
DEFAULT_MAX_SYNONYMS = 12
