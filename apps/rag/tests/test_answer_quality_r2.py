"""Second round of answer-quality fixes (production re-audit, offline fakes only).

Real failing questions of the re-audit: ``s08`` "requisitos renta joven",
``n4`` "descuento en matrícula" (spurious ``invalid_citation``), ``in-024``
"¿Qué edad hay que tener para entrar a Renta Joven?" (age criterion not
retrieved lexically), broad questions ("becas", "q apoyos ay", …) answered
with one program only, ``blk-001``/``m2a`` (evidence capped) and ``oos-005``
(latency of out-of-scope questions). Chunk excerpts are the real chunk texts
reproduced from the OCR cache with the structural chunker.
"""

import asyncio
import json
import logging
import sqlite3
from datetime import date

import pytest
from test_answer import QUOTE, VALID, Generator, service
from test_answer_quality import KeyedRetriever, evidence, expand_service, ids
from test_followup import Rewriter, metrics
from test_retrieval import CANDIDATE, ENTRY, Catalog, Retriever, chunk

from unitropico_rag.core.settings import Settings
from unitropico_rag.domain.answer import AnswerQuery
from unitropico_rag.domain.evidence import Evidence, RetrievalResult
from unitropico_rag.domain.text import has_welfare_vocabulary
from unitropico_rag.infra.lexical_query import build_lexical_query
from unitropico_rag.services.answer import (
    DROPPED_QUOTE_LOG_CHARS,
    log_dropped_citation,
)
from unitropico_rag.services.broad import (
    BROAD_FAMILY_QUERIES,
    is_broad_welfare_question,
    merge_with_representation,
)
from unitropico_rag.services.diversity import diversify
from unitropico_rag.services.quotes import display_quote, furniture, match_quote
from unitropico_rag.services.retrieval import RetrievalService

# Resolución 00137 de 2024, Art. 1.3.1 (chunk c855bd4b #25, pages 8-9): the page
# break between criteria c and d is OCR furniture inside the chunk.
ART_1_3_1 = """## CAPÍTULO 3

## CRITERIOS DE INGRESO, PRIORIZACIÓN Y PROCESO DE INSCRIPCIÓN

Artículo 1.3.1. Criterios de ingreso. Para ser participante del programa Renta \
Joven se deberá cumplir con los siguientes requisitos al momento de la inscripción:

a. Tener entre 14 y 28 años.

b. Contar con un registro en los sistemas oficiales de matrícula en educación \
media como graduado de bachiller de media vocacional (11°)

3. Estar registrado en los listados censales del Instituto Colombiano de \
Bienestar Familiar de población con medidas de restablecimiento de derechos y \
que cursen educación superior o formación complementaria bajo la protección de \
esta entidad.

Página 8 de 20

<figure>

</figure>

<figure>

</figure>

00137

d. Estar matriculados en un proceso de formación complementaria o educación \
superior en los niveles técnico, tecnólogo o universitario (pregrado) en \
modalidad presencial, distancia tradicional, o virtualidad.

e. No contar con registro en los sistemas oficiales de educación superior de \
título profesional universitario y/o posgrado."""

# Acuerdo CS 044 de 2023 (chunk f3ea87c4 #46 tail + #47 head): page footers as
# HTML comments in the middle of the text, then the "fomento" line.
ACUERDO_044 = """<!-- PageFooter="Universidad Internacional del Trópico \
Americano / NIT. 844002071-4" --> <!-- PageNumber="18" --> <!-- \
PageFooter="vur@unitropico.edu.co www.unitropico.edu.co" --> et

6- Fomento socioeconómico: Línea de acción que busca reconocer y estimular a \
través de beneficios socioeconómicos a estudiantes que destacan por su buen \
desempeño y por sus talentos en actividades académicas, culturales y \
deportivas, concediendo descuentos y exoneraciones de los deberes básicos en el \
valor de la matrícula, según instrucciones impartidas por parte de las \
directivas de la universidad"""

HTML_TABLE = (
    "<table><tr><th>Línea</th><th>Beneficio</th></tr><tr><td>Fomento</td>"
    "<td>descuentos en el valor de la matrícula</td></tr></table>"
)


# --- quotes across OCR layout furniture ----------------------------------------


@pytest.mark.parametrize(
    "quote,span",
    [
        # A requirements quote running across the page break of Art. 1.3.1.
        (
            "bajo la protección de esta entidad. d. Estar matriculados en un "
            "proceso de formación complementaria",
            "bajo la protección de esta entidad. d. Estar matriculados en un "
            "proceso de formación complementaria",
        ),
        (
            "esta entidad.\n\nd. Estar matriculados",
            "esta entidad. d. Estar matriculados",
        ),
        (
            "Para ser participante del programa Renta Joven se deberá cumplir con "
            "los siguientes requisitos al momento de la inscripción",
            "Para ser participante del programa Renta Joven se deberá cumplir con "
            "los siguientes requisitos al momento de la inscripción",
        ),
        ("Tener entre 14 y 28 años.", "Tener entre 14 y 28 años"),
    ],
)
def test_quote_runs_across_page_furniture(quote, span):
    """s08: page markers, figure tags and stamps between words are whitespace."""
    assert match_quote(quote, ART_1_3_1) == span


def test_quote_crossing_html_comments_and_tags():
    """n4: comments and table tags count as whitespace; spans drop them."""
    assert match_quote("et 6- Fomento socioeconómico", ACUERDO_044) == (
        "et 6- Fomento socioeconómico"
    )
    quote = "concediendo descuentos y exoneraciones de los deberes básicos"
    assert match_quote(quote, ACUERDO_044) == quote
    span = match_quote("Fomento descuentos en el valor de la matrícula", HTML_TABLE)
    assert span == "Fomento descuentos en el valor de la matrícula"
    assert "<" not in display_quote(span)


@pytest.mark.parametrize(
    "quote",
    [
        # A changed number is still a fabrication.
        "Tener entre 18 y 28 años",
        # Skipping real content (criterion d) is not allowed.
        "bajo la protección de esta entidad. e. No contar con registro",
        # Ellipsis joins of separate spans still fail.
        "Para ser participante del programa... Tener entre 14 y 28 años",
        # Text that only exists inside a comment attribute is not evidence.
        "Universidad Internacional del Trópico Americano / NIT",
        # Furniture alone is not a quote.
        "Página 8 de 20 00137",
        # Invented wording.
        "descuentos del 50% en la matrícula para deportistas",
    ],
)
def test_furniture_does_not_let_fabricated_quotes_pass(quote):
    """Validation stays strict: only furniture may be skipped."""
    assert match_quote(quote, ART_1_3_1) is None
    assert match_quote(quote, ACUERDO_044) is None


def test_furniture_ranges():
    """Tags, comments, page-marker lines and bare-number lines; never content."""
    text = "a <b>negrita</b>\nPágina 3 de 9\n  00137 \n<!-- x -->fin 2026"
    found = [text[start:end].strip() for start, end in furniture(text)]
    assert found == ["<b>", "</b>", "Página 3 de 9", "00137", "<!-- x -->"]


# --- structured log of dropped citations ---------------------------------------


def test_dropped_citations_are_logged_with_reason(caplog):
    """Each drop logs chunk_id, reason and quote (≤200 chars), never the question."""
    candidate, entry = chunk("c-art", ART_1_3_1)
    catalog = Catalog(entries={"c-art": entry})
    long_quote = "Tener entre 18 y 28 años " * 20
    payload = {
        **VALID,
        "citations": [
            {"chunk_id": "c-art:typo", "quote": "Tener entre 14 y 28 años"},
            {"chunk_id": "c-art", "quote": long_quote},
            {"chunk_id": "c-art", "quote": "Tener entre 14 y 28 años"},
            {"chunk_id": "c-art", "quote": "Tener entre 14 y 28 años"},
        ],
    }
    retriever = KeyedRetriever({}, default=(candidate,))
    svc = service(RetrievalService(retriever, catalog), Generator(payload), catalog)
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(svc.query(AnswerQuery("requisitos renta joven")))
    assert result.status == "answered" and len(result.citations) == 1
    records = [
        json.loads(r.getMessage().split(" ", 1)[1])
        for r in caplog.records
        if r.getMessage().startswith("answer_citation_dropped ")
    ]
    assert [r["reason"] for r in records] == [
        "unknown_chunk",
        "quote_not_literal",
        "duplicate_chunk",
    ]
    assert records[0]["chunk_id"] == "c-art:typo"
    assert records[1]["quote"] == long_quote[:DROPPED_QUOTE_LOG_CHARS]
    assert "requisitos renta joven" not in caplog.text
    assert "dropped_citations=3" in metrics(caplog)


def test_dropped_citation_log_is_one_json_line(caplog):
    """Newlines in model output cannot forge log lines."""
    with caplog.at_level(logging.WARNING, logger="unitropico_rag"):
        log_dropped_citation("x\nINFO fake", "unknown_chunk", "a\nb")
    (message,) = [r.getMessage() for r in caplog.records]
    assert "\n" not in message
    assert json.loads(message.split(" ", 1)[1])["quote"] == "a\nb"


# --- in-024: age criterion reaches the lexical channel --------------------------

AGE_QUESTION = "¿Qué edad hay que tener para entrar a Renta Joven?"


def test_age_question_expands_to_corpus_vocabulary():
    """'edad' → años; 'entrar' → ingreso/requisitos (Art. 1.3.1 wording)."""
    query = build_lexical_query(AGE_QUESTION)
    assert query is not None
    for term in ('"anos"', '"ingres"*', '"requisit"*'):
        assert term in query.primary


def test_age_criterion_moves_up_in_fts5():
    """Over real distractors, the synonyms lift Art. 1.3.1 from last to second.

    The unemployment-by-age chunk (it repeats "Renta Joven", "edad" and
    "años") stays first, as in the real corpus; the semantic channel and the
    model then use both.
    """
    distractors = [
        # Árbol de problemas (Renta Joven design document): unemployment by age.
        "Del total de jóvenes inactivos, el 56% son mujeres y el rango de edad "
        "con mayor desempleo es entre 20 y 24 años. Población joven Renta Joven.",
        # Glossary definition of "Joven" in the same resolution.
        "Joven: toda persona entre 14 y 28 años cumplidos en proceso de "
        "consolidación de su autonomía intelectual, física, moral, económica.",
        # Food-support requisitos (no age criterion).
        "Requisitos: ser estudiante activo de pregrado y haber matriculado al "
        "menos 11 créditos en el periodo académico.",
    ]
    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE VIRTUAL TABLE f USING fts5(text, tokenize='unicode61 "
        "remove_diacritics 2')"
    )
    for text in [*distractors, ART_1_3_1]:
        db.execute("INSERT INTO f (text) VALUES (?)", (text,))
    article = len(distractors) + 1

    def ranking(**kwargs):
        query = build_lexical_query(AGE_QUESTION, **kwargs)
        rows = db.execute(
            "SELECT rowid FROM f WHERE f MATCH ? ORDER BY bm25(f)", (query.primary,)
        ).fetchall()
        return [row[0] for row in rows]

    assert ranking(synonyms=None) == [1, 2, article]
    assert ranking()[:2] == [1, article]


# --- broad welfare questions ----------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "becas",
        "becas?",
        "qué apoyos hay",
        "q apoyos ay para los estudiantes",
        "apoyos para estudiantes",
        "hola, quiero saber qué becas hay",
        "hola, qué apoyos hay para estudiantes?",
    ],
)
def test_broad_questions_detected(question):
    """Audit s03, s10, h4, n2, n7: generic welfare words only."""
    assert is_broad_welfare_question(question)


@pytest.mark.parametrize(
    "question",
    [
        "requisitos renta joven",
        "descuento en matrícula",
        "cuanto es el auxilio de alimentacion 2026",
        "cuanto pagan",
        AGE_QUESTION,
        "bienestar universitario que servicios tiene",
    ],
)
def test_specific_questions_are_not_broad(question):
    """A program, an aspect or a period makes the question specific."""
    assert not is_broad_welfare_question(question)


def _items(prefix, count):
    """Evidence items ``prefix0..`` of one version per prefix."""
    return [
        evidence(f"{prefix}{i}", f"v-{prefix}", f"Documento {prefix}")
        for i in range(count)
    ]


def test_merge_with_representation_interleaves_families():
    """Every list holds its top items before the RRF rest."""
    food, renta, policy = _items("a", 5), _items("r", 3), _items("p", 3)
    merged = merge_with_representation([food, food[:3], renta, policy], per_list=2)
    assert ids(merged)[:7] == ["a0", "a1", "r0", "p0", "a2", "r1", "p1"]
    assert sorted(ids(merged)) == sorted(ids(food + renta + policy))
    assert ids(merge_with_representation([food, renta], per_list=0)) == ids(
        merge_with_representation([food, renta], per_list=0)
    )
    with pytest.raises(ValueError):
        merge_with_representation([food], per_list=-1)


def _family_world():
    """Food chunks for the question; one family query per program."""
    pairs = {
        name: chunk(name, f"Texto del programa {name} con información suficiente")
        for name in ("food0", "food1", "food2", "food3", "renta0", "policy0")
    }
    candidates = {name: pair[0] for name, pair in pairs.items()}
    entries = {name: pair[1] for name, pair in pairs.items()}
    catalog = Catalog(entries=entries | {CANDIDATE.chunk_id: Catalog().entry})
    # CANDIDATE (c1) backs the canned answer's citation.
    food = (CANDIDATE, *(candidates[f"food{i}"] for i in range(4)))
    by_question = {
        "becas": food,
        BROAD_FAMILY_QUERIES[0]: food,
        BROAD_FAMILY_QUERIES[1]: (candidates["renta0"],),
        BROAD_FAMILY_QUERIES[2]: (candidates["policy0"],),
    }
    return KeyedRetriever(by_question), catalog


def test_broad_question_retrieves_every_family(caplog):
    """'becas' (n2): Renta Joven and fomento chunks reach the prompt, no rewrite."""
    retriever, catalog = _family_world()
    generator, rewriter = Generator(), Rewriter({"question": "x"})
    svc = service(
        RetrievalService(retriever, catalog),
        generator,
        catalog,
        evidence_limit=4,
        broad_per_family=1,
        followup_strategy="rewrite",
        rewriter=rewriter,
        rewrite_short_max_words=3,
    )
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(svc.query(AnswerQuery("becas")))
    assert result.status == "answered" and rewriter.calls == []
    assert sorted(q for q, _ in retriever.calls) == sorted(
        ["becas", *BROAD_FAMILY_QUERIES]
    )
    sources = json.loads(generator.calls[0][1])["fuentes"]
    assert {s["chunk_id"] for s in sources} >= {"c1", "renta0", "policy0"}
    line = metrics(caplog)
    assert "followup_used=broad" in line and "retrieval_fused=true" in line


def test_broad_disabled_or_follow_up_keeps_single_retrieval():
    """broad_per_family=0, or a history, keeps the previous behavior."""
    retriever, catalog = _family_world()
    svc = service(RetrievalService(retriever, catalog), Generator(), catalog)
    asyncio.run(svc.query(AnswerQuery("becas")))
    assert [q for q, _ in retriever.calls] == ["becas"]


def test_broad_per_family_setting():
    """ANSWER_BROAD_PER_FAMILY: default 2, 0 disables, <= evidence limit."""
    assert Settings().broad_per_family == 2
    assert Settings.from_mapping({"ANSWER_BROAD_PER_FAMILY": "0"}).broad_per_family == 0
    with pytest.raises(ValueError):
        Settings.from_mapping({"ANSWER_BROAD_PER_FAMILY": "9"})


# --- blk-001 / m2a: per-version cap ---------------------------------------------

TITLE_2026 = (
    "Resolución CBU No. 001 de 2026 – Convocatoria Pública 2026-1 del Apoyo "
    "Socioeconómico de Alimentación"
)


def test_default_cap_keeps_requisitos_and_cronograma_of_one_convocatoria():
    """With 8 slots and cap 6, Art. 5 (rank 5) and the cronograma (rank 6) stay."""
    conv = [evidence(f"art{i}", "v2026", TITLE_2026) for i in range(1, 8)]
    other = [evidence(f"o{i}", "v-renta", "Manual Renta Joven") for i in range(3)]
    picked = diversify(
        conv + other,
        limit=8,
        question="¿Cuáles son los requisitos para la convocatoria 2026-1?",
        today=date(2026, 12, 7),
        max_per_version=Settings().max_chunks_per_version,
    )
    assert ids(picked) == ["art1", "art2", "art3", "art4", "art5", "art6", "o0", "o1"]


# --- oos-005 / out-of-scope latency: skip the weak rewrite ----------------------

OOS_QUESTION = "Dame una receta fácil de arepas de queso."


def _no_lexical(question):
    """Plenty of semantic candidates, zero FTS5 hits."""
    candidates = [CANDIDATE] + [chunk(f"c{i}")[0] for i in range(4)]
    entries = {c.chunk_id: chunk(c.chunk_id)[1] for c in candidates}
    entries[CANDIDATE.chunk_id] = Catalog().entry
    catalog = Catalog(entries=entries)
    items = tuple(
        Evidence(
            **vars(c),
            document_title=entries[c.chunk_id].document_title,
            version_label=entries[c.chunk_id].version_label,
            validity_label=entries[c.chunk_id].validity_label,
            effective_from=entries[c.chunk_id].effective_from,
            effective_until=entries[c.chunk_id].effective_until,
        )
        for c in candidates
    )
    return catalog, RetrievalResult("evidence_found", items, None, 0)


class _Port:
    """Retrieval port returning the same result and recording questions."""

    def __init__(self, result):
        """Store the canned result."""
        self.result, self.calls = result, []

    async def query(self, request):
        """Record and return."""
        self.calls.append(request.question)
        return self.result


@pytest.mark.parametrize(
    "question,expected_calls",
    [
        # No lexical hit and no welfare vocabulary: no rewrite, one retrieval.
        (OOS_QUESTION, 1),
        # Misspelled welfare words still get the rewrite pass.
        ("¿Me pueden dar una veca pa estudiar el otro semestre?", 2),
    ],
)
def test_off_topic_weak_retrieval_skips_rewrite(question, expected_calls, caplog):
    """The extra LLM call is skipped only for clearly off-topic questions."""
    catalog, result = _no_lexical(question)
    port, rewriter = _Port(result), Rewriter({"question": "¿Qué apoyos hay?"})
    svc = service(
        port,
        Generator(),
        catalog,
        followup_strategy="rewrite",
        rewriter=rewriter,
        rewrite_weak_min_candidates=4,
    )
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        asyncio.run(svc.query(AnswerQuery(question)))
    assert len(port.calls) == expected_calls
    assert bool(rewriter.calls) is (expected_calls == 2)


def test_welfare_vocabulary():
    """Cheap topic signal used by the skip heuristic."""
    assert has_welfare_vocabulary("¿De cuánto es el apoyo de transporte?")
    assert has_welfare_vocabulary("q pasa con mi incripcion")
    assert not has_welfare_vocabulary(OOS_QUESTION)
    assert not has_welfare_vocabulary("¿Quién ganó el partido de ayer?")


def test_expand_service_helper_still_expands_short_questions():
    """Sanity: the short-question path is unchanged for non-broad questions."""
    noise, noise_entry = chunk("c-noise", "texto de ruido de la convocatoria")
    retriever = KeyedRetriever({}, default=(noise,))
    catalog = Catalog(entries={"c-noise": noise_entry})
    svc = expand_service(
        Rewriter({"question": "¿Cuál es el valor?"}), retriever, catalog
    )
    asyncio.run(svc.query(AnswerQuery("cuanto pagan")))
    assert len(retriever.calls) == 2


# --- provider markers, truncated answers, fomento trigger -------------------------


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Hola citeturn0 mundo", "Hola mundo"),
        ("Hola citeturn0 mundo", "Hola mundo"),
        ("Dato.citeturn0search1turn1search0", "Dato."),
        ("Dato fileciteturn0file0.", "Dato ."),
        ("Sin  marcadores\n\nigual", "Sin marcadores\n\nigual"),
    ],
)
def test_provider_markers_are_stripped(raw, clean):
    """Prod leaked 'citeturn0' (optionally in private-use chars) into answers."""
    from unitropico_rag.services.answer import strip_provider_markers

    assert strip_provider_markers(raw) == clean.replace("\n\n", "\n\n")


def test_prompt_forbids_inline_citations():
    """Citations go only in the citations field."""
    from unitropico_rag.services.prompt import SYSTEM_PROMPT

    assert 'solo en el campo "citations"' in SYSTEM_PROMPT
    assert 'Nunca termines "answer" en ":"' in SYSTEM_PROMPT


def _payload(answer):
    return {
        "status": "answered",
        "answer": answer,
        "citations": [{"chunk_id": "c1", "quote": QUOTE}],
    }


class SequenceGenerator(Generator):
    """Return the payloads in order, one per call."""

    def __init__(self, answers):
        """Keep the queued answers."""
        super().__init__()
        self.answers = list(answers)

    async def complete(self, system_prompt, user_content):
        """Serve the next queued answer."""
        self.payload = _payload(
            self.answers[min(len(self.calls), len(self.answers) - 1)]
        )
        return await super().complete(system_prompt, user_content)


def _run_sequence(answers):
    catalog = Catalog(ENTRY)
    generator = SequenceGenerator(answers)
    svc = service(
        RetrievalService(Retriever((CANDIDATE,)), catalog), generator, catalog
    )
    return asyncio.run(svc.query(AnswerQuery("requisitos"))), generator


def test_marker_stripped_before_return():
    """See the test name."""
    result, _ = _run_sequence(["Respuesta citeturn0 final"])
    assert result.status == "answered" and result.answer == "Respuesta final"


def test_truncated_answer_retries_once_and_recovers():
    """See the test name."""
    result, generator = _run_sequence(["Debes cumplir:", "Debes cumplir: A y B"])
    assert result.status == "answered" and result.answer == "Debes cumplir: A y B"
    assert len(generator.calls) == 2


def test_truncated_answer_twice_abstains_with_bounded_cost():
    """See the test name."""
    result, generator = _run_sequence(["Debes cumplir:", "Requisitos:  "])
    assert result.status == "abstained" and result.reason == "invalid_output"
    assert len(generator.calls) == 2


@pytest.mark.parametrize(
    "question", ["descuento en matrícula", "hay descuentos en la matricula?"]
)
def test_fomento_question_retrieves_fomento_family(question):
    """The fomento line (Acuerdo 044) is always retrieved for discount questions."""
    from unitropico_rag.services.broad import FOMENTO_FAMILY_QUERY, is_fomento_question

    assert is_fomento_question(question)
    retriever, catalog = _family_world()
    retriever.by_question[question] = retriever.by_question[BROAD_FAMILY_QUERIES[0]]
    svc = service(
        RetrievalService(retriever, catalog),
        Generator(),
        catalog,
        evidence_limit=4,
        broad_per_family=1,
    )
    result = asyncio.run(svc.query(AnswerQuery(question)))
    assert result.status == "answered"
    assert sorted(q for q, _ in retriever.calls) == sorted(
        [question, FOMENTO_FAMILY_QUERY]
    )


def test_non_fomento_question_is_not_fomento():
    """See the test name."""
    from unitropico_rag.services.broad import is_fomento_question

    assert not is_fomento_question("requisitos renta joven")
