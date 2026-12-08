import pytest

from unitropico_api.domain.questions import (
    auto_category,
    blocked,
    display_text,
    normalize,
    scrub_pii,
    signature,
    similar,
)


def sig(text: str) -> str | None:
    """Signature of a raw question."""
    return signature(normalize(text))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("¿Cuándo abren la convocatoria?", "cuando abren la convocatoria"),
        ("Hola, buenas tardes: ¿REQUISITOS?", "requisitos"),
        ("por favor qué es renta joven gracias", "que es renta joven"),
        ("  Inscripción\t\n2026-1  ", "inscripcion 2026 1"),
        ("Buenos días, una pregunta, ¿dónde me inscribo? muchas gracias", None),
        ("hola", ""),
    ],
)
def test_normalize(text, expected):
    """Fold accents/case, drop punctuation and courtesy phrases."""
    result = normalize(text)
    if expected is None:
        assert result == "donde me inscribo"
    else:
        assert result == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("¿Cuáles son los requisitos de las becas?", "apoyo cual requisito"),
        ("requisitos para ayudas", "apoyo requisito"),
        ("¿Cuánto paga Renta Joven?", "cuanto joven monto renta"),
        ("¿Cómo me postulo a la beca?", "apoyo como inscripcion"),
        ("fechas de inscripcion", "cuando inscripcion"),
        ("almuerzo y comida", "alimentacion"),
        ("¿Dónde publican los resultados?", "donde publicar resultado"),
        ("gracias", None),
        ("de la y el", None),
        (" ".join(f"palabra{i}" for i in range(13)), None),
    ],
)
def test_signature(text, expected):
    """Stopwords, stemming, synonyms, interrogatives kept, >12 tokens -> None."""
    assert sig(text) == expected


def test_paraphrases_merge_and_intents_split():
    """Subset rule merges paraphrases; different interrogatives stay apart."""
    a = frozenset(sig("¿cuándo abren la convocatoria?").split())
    b = frozenset(sig("cuando abre convocatoria de alimentacion").split())
    assert similar(a, b)
    where = frozenset(sig("¿dónde publican resultados?").split())
    when = frozenset(sig("¿cuándo publican resultados?").split())
    assert not similar(where, when)


@pytest.mark.parametrize(
    ("a", "b", "merged"),
    [
        ("a b c d", "a b c d", True),
        ("a b c d", "a b c d e", True),  # subset, diff 1 (also Jaccard 0.8)
        ("a b", "a b c", False),  # |small| = 2 is too generic
        ("a b c", "a b c d", True),  # subset, |small| = 3, diff 1
        ("a b c", "a b c cuando", False),  # diff is an intent token
        ("joven renta", "joven renta requisito", False),
        ("a", "a b", False),  # |small| < 2
        ("a b", "a b c d", False),  # diff 2
        ("a b c", "a b d", False),  # Jaccard 0.5
        ("", "a", False),
    ],
)
def test_similar_rules(a, b, merged):
    """Jaccard >= 0.75 or near-subset."""
    assert similar(frozenset(a.split()), frozenset(b.split())) is merged


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mi correo es ana.perez@unitropico.edu.co", "mi correo es [correo]"),
        ("mira https://x.co/a?b=1 por favor", "mira [enlace] por favor"),
        ("mi cédula es 1.098.765.432", "mi cédula es [número]"),
        ("llámame al 310 555 1234", "llámame al [número]"),
        ("mi código 2026-00123", "mi código [número]"),
        ("me llamo Juan Pérez y quiero saber", "me llamo [nombre] y quiero saber"),
        ("Me llamo ana", "Me llamo [nombre]"),
        ("Soy María López, estudiante", "Soy [nombre], estudiante"),
        ("soy ana y quiero saber", "soy [nombre] y quiero saber"),
        ("hola soy ana", "hola soy [nombre]"),
        ("mi nombre es ana estudiante", "mi nombre es [nombre] estudiante"),
        ("llámame al +57 310 555 1234", "llámame al [número]"),
        ("cc 1098765432", "cc [número]"),
    ],
)
def test_scrub_pii_redacts(text, expected):
    """Emails, URLs, long digit runs and self-introduced names."""
    assert scrub_pii(text) == (expected, True)


@pytest.mark.parametrize(
    "text",
    [
        "soy estudiante de enfermería",
        "Soy Estudiante",
        "soy víctima del conflicto",
        "soy de primer semestre",
        "soy beneficiaria de renta joven",
        "Soy madre cabeza de familia",
        "convocatoria 2026-1 del 15 de enero",
        "el apoyo es de 250.000 pesos",
    ],
)
def test_scrub_pii_keeps(text):
    """Conditions after 'soy', dates and amounts are not personal data."""
    assert scrub_pii(text) == (text, False)


def test_display_text():
    """Most frequent clean text wins, ties go shortest, ¿…? added."""
    assert (
        display_text([("cuando abren la convocatoria", 3), ("otra pregunta", 1)])
        == "¿Cuando abren la convocatoria?"
    )
    assert display_text([("qué es renta joven?", 2)]) == "¿Qué es renta joven?"
    assert display_text([("requisitos de alimentación", 1)]) == (
        "Requisitos de alimentación"
    )
    tie = display_text([("requisitos beca larga", 2), ("requisitos beca", 2)])
    assert tie == "Requisitos beca"
    assert display_text([("corta", 9), ("x" * 161, 9)]) is None


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("que es renta joven joven renta", "renta_joven"),
        ("cuando abren la convocatoria abrir convocatoria cuando", "convocatorias"),
        ("documentos necesarios documento", "requisitos"),
        ("cuanto dan de alimentacion alimentacion cuanto", "apoyos"),
        ("politica de bienestar", "bienestar"),
        ("horario de la biblioteca", "otros"),
    ],
)
def test_auto_category(text, category):
    """First matching keyword rule wins."""
    assert auto_category(text) == category


def test_blocklist():
    """Offensive words keep an entry out of automatic publication."""
    assert blocked("esto es una mierda")
    assert not blocked("¿Qué es Renta Joven?")
