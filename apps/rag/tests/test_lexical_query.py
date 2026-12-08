"""Lexical (FTS5) query builder: stopwords, periods, stemming and synonyms.

Regression questions come from the 2026-12-07 production audit, where short
colloquial questions retrieved chunks by noise tokens ("son", "1", "paga").
"""

import sqlite3

import pytest

from unitropico_rag.domain.text import count_content_words, fold, query_terms
from unitropico_rag.infra.fts_synonyms import WELFARE_SYNONYMS, Expansion
from unitropico_rag.infra.lexical_query import (
    LexicalQuery,
    build_lexical_query,
    render,
    stem,
)


def terms(expression):
    """Split an OR expression into its terms."""
    return expression.split(" OR ")


def primary(question, **kwargs):
    """Return the main expression for a question."""
    return build_lexical_query(question, **kwargs).primary


@pytest.mark.parametrize(
    "question,expected",
    [
        ("cuanto pagan", ["pagan"]),
        (
            "¿Cuánto es el auxilio de alimentación 2026?",
            ["auxilio", "alimentacion", "2026"],
        ),
        ("q apoyos ay para los estudiantes", ["apoyos", "estudiantes"]),
        ("tengo 3.0 de promedio puedo aplicar", ["promedio", "aplicar"]),
        ("¿Cuáles son los requisitos?", ["requisitos"]),
        ("necesito saber cuándo hay que hacer eso", []),
        (
            "requisitos convocatoria 2026-1 y 2025 - 2",
            ["2026 1", "2025 2", "requisitos", "convocatoria"],
        ),
    ],
)
def test_content_terms_drop_stopwords_short_numbers_and_keep_periods(
    question, expected
):
    """Interrogatives, fillers, letters and 1–2 digit numbers are not content."""
    assert query_terms(question)[0] == expected
    assert count_content_words(question) == len(expected)


def test_stopwords_still_trigger_synonyms():
    """'cuánto' is a stopword but triggers the money vocabulary."""
    query = build_lexical_query("¿cuánto pagan?")
    assert terms(query.primary) == ['"pagan"*', '"valor"*', '"monto"*']
    for word in ('"peso"*', '"transferenci"*', '"tmc"'):
        assert word in terms(query.expanded)
    assert '"cuanto"' not in query.expanded


@pytest.mark.parametrize(
    "word,expected",
    [
        ("requisitos", ("requisit", True)),
        ("inscripciones", ("inscripcion", True)),
        ("valores", ("valor", True)),
        ("socioeconomico", ("socioeconomic", True)),
        ("apoyo", ("apoyo", True)),
        ("beca", ("beca", False)),
        ("pesos", ("peso", True)),
        ("becas", ("beca", True)),
        ("apoyos", ("apoyo", True)),
        ("fechas", ("fecha", True)),
        ("datos", ("dato", True)),
        ("tesis", ("tesi", True)),
        ("meses", ("mese", True)),
        ("tres", ("tres", False)),
        ("cupos", ("cupo", True)),
        ("2026", ("2026", False)),
        ("tmc", ("tmc", False)),
    ],
)
def test_light_stemming(word, expected):
    """Plurals and long gender vowels go; short stems stay exact."""
    assert stem(word) == expected


def test_render_quotes_and_prefixes():
    """Words become quoted (prefix) terms; phrases stay exact phrases."""
    assert render("requisitos") == '"requisit"*'
    assert render("2026 1") == '"2026 1"'
    assert render("beca") == '"beca"'
    assert render("becas") == '"beca"*'


@pytest.mark.parametrize(
    "question,expected",
    [
        ("auxilio de comida", {"apoyo", "alimentacion"}),
        ("becas?", {"apoyo"}),
        ("bono", {"apoyo"}),
        ("como me inscribo", {"inscripcion", "postulacion"}),
        ("quiero postularme", {"inscripcion", "postulacion"}),
        ("que piden", {"requisit"}),
        ("cuando abren", {"fecha", "cronogram"}),
    ],
)
def test_primary_synonyms_join_main_query(question, expected):
    """Corpus words for the student's words are in the main expression."""
    found = {t.strip('"*') for t in terms(primary(question))}
    assert expected <= found


def test_backfill_synonyms_only_in_expanded_query():
    """Broader words only reach the second (backfill) expression."""
    query = build_lexical_query("requisitos inscripcion")
    assert '"preregistr"*' not in query.primary
    assert '"preregistr"*' in query.expanded
    assert '"criteri"*' in query.expanded
    assert build_lexical_query("transporte").expanded is None


def test_nothing_searchable_and_disable():
    """No content and no trigger → None; synonyms=None keeps only content."""
    assert build_lexical_query("hola") is None
    assert build_lexical_query("¿?¡! ---") is None
    assert build_lexical_query("cuanto pagan", synonyms=None) == LexicalQuery(
        '"pagan"*'
    )


def test_bounds_and_types():
    """Term caps apply; invalid inputs raise."""
    many = " ".join(f"palabra{i}" for i in range(40))
    assert len(terms(primary(many, max_terms=3))) == 3
    assert len(terms(primary("beca comida inscribo", max_primary=1))) == 4
    with pytest.raises(ValueError):
        build_lexical_query("x", max_terms=0)
    with pytest.raises(ValueError):
        build_lexical_query("x", max_synonyms=-1)
    with pytest.raises(TypeError):
        build_lexical_query(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "question",
    [
        'beca" OR NEAR(x*, 2) ^col:q -z +w',
        "a'b; DROP TABLE chunks; --\x00 é",
        "requisitos* AND (apoyo OR beca) NOT 2026-1",
    ],
)
def test_output_is_quoted_terms_only(question):
    """Injection attempts yield only quoted letters/digits, optional '*'."""
    query = build_lexical_query(question)
    for expression in (query.primary, query.expanded or query.primary):
        for term in terms(expression):
            body = term[:-1] if term.endswith("*") else term
            assert body.startswith('"') and body.endswith('"')
            assert all(c.isalnum() or c == " " for c in body[1:-1]), term


def test_expressions_run_on_real_fts5():
    """Prefix, phrase and folded terms are valid FTS5 and match as intended."""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE VIRTUAL TABLE f USING fts5(t, tokenize='unicode61 remove_diacritics 2')"
    )
    rows = [
        "El valor del apoyo es de $175.091 mensuales (convocatoria 2026-1).",
        "Requisitos de la convocatoria 2025-2: matrícula vigente.",
        "Son 1 de 1 páginas.",
    ]
    conn.executemany("INSERT INTO f VALUES (?)", [(r,) for r in rows])

    def match(expression):
        sql = "SELECT rowid FROM f WHERE f MATCH ? ORDER BY bm25(f)"
        return [r[0] for r in conn.execute(sql, (expression,))]

    assert match(primary("cuanto pagan")) == [1]
    assert match(primary("requisito 2025-2"))[0] == 2
    assert build_lexical_query("son 1") is None  # noise tokens never match alone
    assert match(primary("convocatoria 2026-1"))[0] == 1


def test_table_is_folded_and_tokenizable():
    """Keys are folded single words; expansions are single tokenizer words."""
    for key, expansion in WELFARE_SYNONYMS.items():
        assert isinstance(expansion, Expansion)
        assert key == fold(key) and key.isalpha()
        for term in (*expansion.primary, *expansion.backfill):
            assert query_terms(term, stopwords=frozenset())[0] == [fold(term)]
