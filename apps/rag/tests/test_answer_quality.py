"""Answer-quality fixes from the 2026-12-07 production audit (offline, fakes only).

Covers: small-talk shortcut, short-question rewrite fused with RRF, evidence
diversity across convocatoria versions, display-clean quotes, diagnostics
headers (WP-R1) and the related settings. Questions are the real failing
ones from the audit (``s01`` "hola", ``s04`` "cuanto pagan", ``h4`` "hola,
quiero saber qué becas hay"...).
"""

import asyncio
import json
import logging
from dataclasses import replace
from datetime import date
from urllib.parse import unquote

import pytest
from d1_support import seeded
from pydantic import SecretStr
from test_answer import VALID, Generator, service
from test_answer_http import GatewayFetch
from test_d1_integration import Vectorize
from test_followup import (
    HISTORY,
    Fused,
    Rewriter,
    RewriteTransport,
    metrics,
    wrangler_vars,
)
from test_retrieval import CANDIDATE, Catalog, Retriever, chunk

from unitropico_rag.api.answer import diagnostic_headers
from unitropico_rag.core.settings import Settings, SettingsError
from unitropico_rag.domain.answer import AnswerDiagnostics, AnswerQuery
from unitropico_rag.domain.evidence import Evidence, RetrievalQuery, RetrievalResult
from unitropico_rag.main import Bindings, build_app
from unitropico_rag.services.answer import fuse_results
from unitropico_rag.services.broad import BROAD_FAMILY_QUERIES
from unitropico_rag.services.diversity import (
    diversify,
    family_key,
    preferred_versions,
)
from unitropico_rag.services.prompt import REWRITE_SYSTEM_PROMPT, SYSTEM_PROMPT
from unitropico_rag.services.quotes import display_quote, match_quote
from unitropico_rag.services.retrieval import RetrievalService
from unitropico_rag.services.small_talk import (
    is_conversation_small_talk,
    is_small_talk,
)

TODAY = date(2026, 12, 7)

# --- small talk ----------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "hola",
        "Hola!! 👋",
        "gracias",
        "muchas gracias, muy amable",
        "ok gracias",
        "Buenos días",
        "buenas tardes",
        "chao",
        "hasta luego",
        "¿Quién eres?",
        "qué puedes hacer?",
        "hola, ¿en qué me puedes ayudar?",
    ],
)
def test_small_talk_detected(question):
    """Greetings, thanks, goodbyes and identity questions are small talk."""
    assert is_small_talk(question)


@pytest.mark.parametrize(
    "question",
    [
        "hola, quiero saber qué becas hay",
        "gracias, y cuánto pagan?",
        "becas?",
        "cuanto pagan",
        "no",
        "ayuda",
        "hola " * 13,
    ],
)
def test_real_questions_are_not_small_talk(question):
    """A greeting plus a real question, or any real question, goes to RAG."""
    assert not is_small_talk(question)


def run_service(question, history=(), **kwargs):
    """Run AnswerService with fakes; return result, retriever and generator."""
    catalog, retriever, generator = Catalog(), Retriever((CANDIDATE,)), Generator()
    svc = service(RetrievalService(retriever, catalog), generator, catalog, **kwargs)
    result = asyncio.run(svc.query(AnswerQuery(question, tuple(history))))
    return result, retriever, generator


def test_small_talk_skips_retrieval_and_llm(caplog):
    """'hola' abstains with small_talk without retrieval or generation."""
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result, retriever, generator = run_service("hola")
    assert (result.status, result.reason) == ("abstained", "small_talk")
    assert result.answer is None and result.citations == ()
    assert result.referral and result.generation_attempted is False
    assert retriever.calls == [] and generator.calls == []
    assert "reason=small_talk" in metrics(caplog)


def test_greeting_with_question_goes_through_rag():
    """'hola, quiero saber qué becas hay' (audit h4) is answered normally."""
    result, retriever, generator = run_service("hola, quiero saber qué becas hay")
    assert result.status == "answered"
    assert retriever.calls and generator.calls


def test_small_talk_can_be_disabled():
    """small_talk=None sends greetings through RAG (old behavior)."""
    result, retriever, _ = run_service("hola", small_talk=None)
    assert result.status == "answered" and retriever.calls


# --- short-question rewrite fused with the original retrieval -----------------


class KeyedRetriever:
    """Return different candidates per question and record the calls."""

    def __init__(self, by_question, default=()):
        """Map question text to candidates."""
        self.by_question, self.default, self.calls = by_question, default, []

    async def retrieve(self, question, limit):
        """Record and return the configured candidates."""
        self.calls.append((question, limit))
        await asyncio.sleep(0)
        return self.by_question.get(question, self.default)


VALOR_TEXT = "El valor del apoyo es de $175.091 mensuales durante 4 meses."
NOISE_TEXT = "Son 1 de 1 páginas del documento de la convocatoria pública."
REWRITTEN = "¿Cuál es el valor o monto del apoyo socioeconómico?"


def expand_service(rewriter, retriever, catalog, **kwargs):
    """Service with rewrite strategy and the short-question rule enabled."""
    config = {
        "followup_strategy": "rewrite",
        "rewriter": rewriter,
        "rewrite_short_max_words": 6,
    } | kwargs
    return service(RetrievalService(retriever, catalog), Generator(), catalog, **config)


def test_short_question_is_rewritten_and_fused(caplog):
    """'cuanto pagan' (audit s04): original + rewrite retrieval, RRF-fused."""
    noise, noise_entry = chunk("c-noise", NOISE_TEXT)
    valor, valor_entry = chunk("c-valor", VALOR_TEXT)
    retriever = KeyedRetriever({"cuanto pagan": (noise,), REWRITTEN: (valor, noise)})
    catalog = Catalog(entries={"c-noise": noise_entry, "c-valor": valor_entry})
    rewriter = Rewriter({"question": REWRITTEN})
    svc = expand_service(rewriter, retriever, catalog)
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(svc.query(AnswerQuery("cuanto pagan")))
    assert sorted(q for q, _ in retriever.calls) == sorted(["cuanto pagan", REWRITTEN])
    # The rewrite sees an empty history and the student's words.
    assert json.loads(rewriter.calls[0][1]) == {
        "historial": [],
        "pregunta": "cuanto pagan",
    }
    line = metrics(caplog)
    assert "followup_used=expand" in line and "retrieval_fused=true" in line
    assert result.diagnostics.retrieval_question == REWRITTEN
    assert result.diagnostics.total_tokens == 7 + 5  # generation + rewrite


def test_fused_evidence_ranks_chunks_found_by_both():
    """RRF: a chunk in both lists outranks one found by a single list."""
    noise, noise_entry = chunk("c-noise", NOISE_TEXT)
    valor, valor_entry = chunk("c-valor", VALOR_TEXT)
    retriever = KeyedRetriever({"cuanto pagan": (noise,), REWRITTEN: (valor, noise)})
    catalog = Catalog(entries={"c-noise": noise_entry, "c-valor": valor_entry})
    generator = Generator()
    svc = service(
        RetrievalService(retriever, catalog),
        generator,
        catalog,
        followup_strategy="rewrite",
        rewriter=Rewriter({"question": REWRITTEN}),
        rewrite_short_max_words=6,
    )
    asyncio.run(svc.query(AnswerQuery("cuanto pagan")))
    sources = json.loads(generator.calls[0][1])["fuentes"]
    assert [s["chunk_id"] for s in sources] == ["c-noise", "c-valor"]
    # Generation still receives the student's own question.
    assert json.loads(generator.calls[0][1])["pregunta"] == "cuanto pagan"


def test_long_or_disabled_questions_are_not_expanded():
    """More than N content words, or N=0, keeps a single retrieval, no rewrite."""
    long = (
        "¿Cuáles son los requisitos, el promedio mínimo, los créditos y el valor "
        "del apoyo de alimentación en la convocatoria 2026-1?"
    )
    for question, words in ((long, 6), ("cuanto pagan", 0)):
        retriever = Retriever((CANDIDATE,))
        rewriter = Rewriter({"question": REWRITTEN})
        svc = expand_service(
            rewriter, retriever, Catalog(), rewrite_short_max_words=words
        )
        result = asyncio.run(svc.query(AnswerQuery(question)))
        assert result.status == "answered"
        assert retriever.calls == [(question, 15)] and rewriter.calls == []
        assert result.diagnostics.retrieval_question is None


def test_failed_or_identical_rewrite_keeps_original_retrieval(caplog):
    """A failed rewrite logs the fallback; an identical one adds no retrieval."""
    for payload, fallback in (
        ({"question": " "}, True),
        ({"question": "BECAS?"}, False),
    ):
        retriever = Retriever((CANDIDATE,))
        svc = expand_service(Rewriter(payload), retriever, Catalog())
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="unitropico_rag"):
            result = asyncio.run(svc.query(AnswerQuery("becas?")))
        assert result.status == "answered"
        assert retriever.calls == [("becas?", 15)]
        line = metrics(caplog)
        assert f"followup_fallback={str(fallback).lower()}" in line
        assert "retrieval_fused=false" in line


def test_fuse_results_keeps_status_and_best_relevance():
    """Fusion of evidence lists; abstained/unavailable lists are ignored."""
    a, a_entry = chunk("a")
    b, b_entry = chunk("b")
    ea = Evidence(**vars(a), **_meta(a_entry))
    eb = Evidence(**vars(b), **_meta(b_entry))
    first = RetrievalResult("evidence_found", (ea,), 0.4)
    second = RetrievalResult("evidence_found", (eb, ea), 0.7)
    fused = fuse_results(first, second)
    assert [e.chunk_id for e in fused.evidence] == ["a", "b"]
    assert fused.relevance == 0.7
    empty = RetrievalResult("abstained")
    assert fuse_results(empty, second).evidence == (eb, ea)
    assert fuse_results(empty, empty) == empty


def _meta(entry):
    """Catalog presentation fields of an entry, as Evidence keyword arguments."""
    return {
        "document_title": entry.document_title,
        "version_label": entry.version_label,
        "validity_label": entry.validity_label,
        "effective_from": entry.effective_from,
        "effective_until": entry.effective_until,
    }


# --- evidence diversity ---------------------------------------------------------

TITLE_2026 = (
    "Resolución CBU No. 001 de 2026 – Convocatoria Pública 2026-1 del Apoyo "
    "Socioeconómico de Alimentación"
)
TITLE_2025 = (
    "Resolución CBU No. 002 de 2025 – Convocatoria Pública 2025-2 del Apoyo "
    "Socioeconómico de Alimentación"
)
TITLE_RENTA = "Manual del Programa Renta Joven M-IP-36 (Prosperidad Social)"


def evidence(chunk_id, version_id, title, **dates):
    """Build one Evidence item of a given version and title."""
    return Evidence(
        document_id=f"doc-{version_id}",
        version_id=version_id,
        chunk_id=chunk_id,
        source_sha256="a" * 64,
        page_start=1,
        page_end=1,
        section=None,
        text="texto",
        document_title=title,
        version_label=None,
        validity_label=None,
        effective_from=dates.get("effective_from"),
        effective_until=dates.get("effective_until"),
    )


def ids(items):
    """Return chunk ids in order."""
    return [item.chunk_id for item in items]


def test_family_key_ignores_numbers():
    """Both convocatorias belong to the same family; Renta Joven does not."""
    assert family_key(TITLE_2025) == family_key(TITLE_2026)
    assert family_key(TITLE_RENTA) != family_key(TITLE_2026)


@pytest.mark.parametrize(
    "first,second",
    [
        ("Resolución No. 001 de 2026", "Resolución No. 014 de 2025"),
        ("Convocatoria 2026-1", "Convocatoria 2025-2"),
        ("Acuerdo 005", "Acuerdo 017"),
        ("2026-1", "2025-2"),
        ("Circular CBU 03 de 2026", "Circular CBU 07 de 2026"),
    ],
)
def test_generic_titles_are_not_one_family(first, second):
    """Titles that are empty or generic without digits keep their numbers."""
    assert family_key(first) != family_key(second)


def test_generic_title_versions_are_not_displaced():
    """Two unrelated generic resolutions both stay preferred."""
    items = [
        evidence("a1", "va", "Resolución No. 001 de 2026"),
        evidence("b1", "vb", "Resolución No. 014 de 2025"),
    ]
    assert preferred_versions(items, "requisitos", date(2026, 3, 1)) == {"va", "vb"}


def mixed():
    """Interleaved retrieval: 2025-2 chunks ranked first, like the audit."""
    return [
        evidence("old1", "v2025", TITLE_2025),
        evidence("new1", "v2026", TITLE_2026),
        evidence("old2", "v2025", TITLE_2025),
        evidence("renta1", "vrenta", TITLE_RENTA),
        evidence("new2", "v2026", TITLE_2026),
    ]


def test_newest_convocatoria_preferred_and_older_only_backfills():
    """2026-1 chunks and other programs first; 2025-2 fills remaining slots."""
    assert ids(diversify(mixed(), limit=3, question="cuanto pagan", today=TODAY)) == [
        "new1",
        "renta1",
        "new2",
    ]
    assert ids(diversify(mixed(), limit=8, question="x", today=TODAY))[-2:] == [
        "old1",
        "old2",
    ]


def test_question_naming_older_version_prefers_it():
    """'convocatoria 2025-2' (or year 2025) keeps the older version first."""
    for question in ("requisitos convocatoria 2025-2", "apoyo de 2025"):
        assert ids(diversify(mixed(), limit=3, question=question, today=TODAY)) == [
            "old1",
            "old2",
            "renta1",
        ]


def test_expired_version_loses_to_current_one():
    """Without periods in titles, a non-expired version wins over an expired one."""
    items = [
        evidence("a", "va", "Reglamento de apoyos", effective_until=date(2025, 1, 1)),
        evidence("b", "vb", "Reglamento de apoyos 2024"),
    ]
    assert ids(diversify(items, limit=1, question="x", today=TODAY)) == ["b"]


def test_per_version_cap_backfills_only_when_needed():
    """At most N chunks per version unless nothing else is left."""
    items = [evidence(f"n{i}", "v2026", TITLE_2026) for i in range(5)]
    items.append(evidence("r", "vrenta", TITLE_RENTA))
    capped = diversify(items, limit=4, question="x", today=TODAY, max_per_version=2)
    assert ids(capped) == ["n0", "n1", "r", "n2"]
    with pytest.raises(ValueError):
        diversify(items, limit=0, question="x", today=TODAY)
    with pytest.raises(ValueError):
        diversify(items, limit=1, question="x", today=TODAY, max_per_version=0)


def test_service_requests_candidate_pool_and_caps_versions():
    """candidate_limit widens retrieval; max_per_version shapes the prompt."""
    pairs = [
        chunk(f"c{i}", f"Texto de prueba sobre apoyos número {i}") for i in range(6)
    ]
    catalog = Catalog(entries={c.chunk_id: e for c, e in pairs})
    retriever = Retriever(tuple(c for c, _ in pairs))
    generator = Generator()
    svc = service(
        RetrievalService(retriever, catalog),
        generator,
        catalog,
        evidence_limit=3,
        candidate_limit=6,
        max_per_version=2,
    )
    asyncio.run(svc.query(AnswerQuery("pregunta")))
    assert retriever.calls == [("pregunta", 18)]
    sources = json.loads(generator.calls[0][1])["fuentes"]
    assert [s["chunk_id"] for s in sources] == ["c0", "c1", "c2"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"candidate_limit": 2},
        {"candidate_limit": 21},
        {"max_per_version": 0},
        {"rewrite_short_max_words": -1},
    ],
)
def test_service_rejects_invalid_quality_config(kwargs):
    """Bad pool, cap or word limits fail fast."""
    with pytest.raises(ValueError):
        service(None, None, None, evidence_limit=3, **kwargs)


# --- display quotes ---------------------------------------------------------------

ESCAPED = (
    "El apoyo se entregará mediante alguna de las siguientes modalidades: "
    "1\\. EN ESPECIE: La entrega se realizará a través de un bono redimible "
    "en un almacén de cadena."
)
TABLE = (
    "| Actividad | Inicio | Cierre |\n|---|:---:|---|\n"
    "| Divulgación e inscripciones | 04 de agosto de 2026 | "
    "14 de agosto de 2026 6:00 pm |"
)


def test_display_quote_strips_escapes_and_table_pipes():
    r"""'1\.' → '1.'; table pipes become separators; rule rows disappear."""
    assert display_quote("modalidades: 1\\. EN ESPECIE") == "modalidades: 1. EN ESPECIE"
    assert display_quote("04 de agosto de 2026 | 14 de agosto de 2026 6:00 pm") == (
        "04 de agosto de 2026 · 14 de agosto de 2026 6:00 pm"
    )
    assert display_quote(TABLE) == (
        "Actividad · Inicio · Cierre · Divulgación e inscripciones · "
        "04 de agosto de 2026 · 14 de agosto de 2026 6:00 pm"
    )
    assert display_quote("**Estar matriculado** en el periodo") == (
        "Estar matriculado en el periodo"
    )
    assert display_quote("|") == "|"
    with pytest.raises(TypeError):
        display_quote(None)  # type: ignore[arg-type]


def test_backslash_escapes_do_not_break_literal_validation():
    """The model may quote with or without the escape; both validate on raw text."""
    for quote in ("1\\. EN ESPECIE: La entrega", "1. EN ESPECIE: La entrega"):
        assert match_quote(quote, ESCAPED) == "1\\. EN ESPECIE: La entrega"


def test_answer_returns_cleaned_quote_validated_against_raw_chunk():
    """The citation quote shown to students has no escapes or pipes."""
    for text, quote, shown in (
        (
            ESCAPED,
            "1. EN ESPECIE: La entrega se realizará",
            "1. EN ESPECIE: La entrega se realizará",
        ),
        (
            TABLE,
            "04 de agosto de 2026 | 14 de agosto de 2026 6:00 pm",
            "04 de agosto de 2026 · 14 de agosto de 2026 6:00 pm",
        ),
    ):
        candidate, entry = chunk("c1", text)
        catalog, generator = (
            Catalog(entry),
            Generator({**VALID, "citations": [{"chunk_id": "c1", "quote": quote}]}),
        )
        svc = service(
            RetrievalService(Retriever((candidate,)), catalog), generator, catalog
        )
        result = asyncio.run(svc.query(AnswerQuery("fechas de inscripción")))
        assert result.status == "answered"
        assert result.citations[0].quote == shown


# --- diagnostics headers (WP-R1) -----------------------------------------------------


def test_diagnostic_headers_encoding():
    """Server-Timing in integer ms, tokens, percent-encoded UTF-8 question."""
    headers = diagnostic_headers(
        AnswerDiagnostics(
            rewrite_ms=12.4,
            retrieval_ms=340.6,
            generation_ms=2100.0,
            validation_ms=5.2,
            total_tokens=5321,
            retrieval_question="¿Cuál es el año de la inscripción? ñ",
        )
    )
    assert headers["Server-Timing"] == (
        "rewrite;dur=12, retrieval;dur=341, generation;dur=2100, validation;dur=5"
    )
    assert headers["X-Usage-Total-Tokens"] == "5321"
    encoded = headers["X-Retrieval-Question"]
    assert encoded.isascii() and " " not in encoded
    assert unquote(encoded) == "¿Cuál es el año de la inscripción? ñ"
    assert diagnostic_headers(None) == {}
    assert diagnostic_headers(AnswerDiagnostics()) == {}
    long = diagnostic_headers(AnswerDiagnostics(retrieval_question="á" * 600))
    assert unquote(long["X-Retrieval-Question"]) == "á" * 500


def asgi(app, payload):
    """POST /answer through ASGI; return status, headers dict and JSON body."""
    messages = []

    async def receive():
        return {"type": "http.request", "body": json.dumps(payload).encode()}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/answer",
        "raw_path": b"/answer",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "server": ("localhost", 80),
        "client": ("127.0.0.1", 1),
    }
    asyncio.run(app(scope, receive, send))
    headers = {k.decode().lower(): v.decode() for k, v in messages[0]["headers"]}
    body = json.loads(b"".join(m.get("body", b"") for m in messages[1:]))
    return messages[0]["status"], headers, body


def compose_app(fetch=None, retriever=None, **overrides):
    """Build the real app through the composition root with fakes."""
    settings = Settings(ai_gateway_api_key=SecretStr("k"), **overrides)
    return build_app(
        settings,
        fetch=fetch or GatewayFetch(),
        retriever=retriever or Retriever((CANDIDATE,)),
        catalog=Catalog(),
    )


def test_http_headers_on_answer_and_body_unchanged():
    """200 answered: Server-Timing present, no tokens/question when unknown."""
    status, headers, body = asgi(compose_app(), {"question": "¿Qué apoyos hay?"})
    assert status == 200 and body["status"] == "answered"
    assert set(body) == {"status", "answer", "reason", "citations", "referral"}
    assert "retrieval;dur=" in headers["server-timing"]
    assert "generation;dur=" in headers["server-timing"]
    assert "rewrite;dur=" not in headers["server-timing"]
    assert "x-usage-total-tokens" not in headers  # the fake reports no usage
    assert "x-retrieval-question" not in headers


def test_http_retrieval_question_header_absent_for_follow_up():
    """Follow-up (concat): history-derived retrieval text is never emitted."""
    payload = {
        "question": "¿Y cuándo?",
        "history": [
            {"role": "user", "content": "¿Cómo pido el apoyo de alimentación?"}
        ],
    }
    _, headers, body = asgi(compose_app(followup_strategy="concat"), payload)
    assert body["status"] == "answered"
    assert "x-retrieval-question" not in headers


def test_http_small_talk_and_unavailable():
    """small_talk has no diagnostics; a retrieval failure 503 keeps timings."""
    status, headers, body = asgi(compose_app(), {"question": "hola"})
    assert (status, body["status"], body["reason"]) == (200, "abstained", "small_talk")
    assert "server-timing" not in headers
    status, headers, body = asgi(
        compose_app(retriever=Retriever(fail=True)), {"question": "becas"}
    )
    assert status == 503 and body["status"] == "unavailable"
    assert "retrieval;dur=" in headers["server-timing"]


def test_http_out_of_scope_reason():
    """The model's out_of_scope status reaches the v1.1 body."""
    fetch = GatewayFetch({"status": "out_of_scope", "answer": None, "citations": []})
    _, _, body = asgi(compose_app(fetch), {"question": "Dame una receta de arepas"})
    assert (body["status"], body["reason"], body["citations"]) == (
        "abstained",
        "out_of_scope",
        [],
    )


# --- settings -----------------------------------------------------------------------


def test_quality_settings_defaults_and_env_names():
    """New vars, defaults and validation (names only, never values)."""
    defaults = Settings()
    assert defaults.rewrite_max_tokens == 512
    assert defaults.rewrite_short_max_words == 3
    assert defaults.rewrite_weak_min_candidates == 4
    deployed = Settings.from_mapping(wrangler_vars())
    assert deployed.rewrite_short_max_words == 3
    assert deployed.rewrite_weak_min_candidates == 4
    assert defaults.max_chunks_per_version == 6
    assert defaults.candidate_limit is None and defaults.retrieval_candidates == 16
    assert defaults.reasoning_effort == "low"
    custom = Settings.from_mapping(
        {
            "REWRITE_SHORT_MAX_WORDS": "0",
            "ANSWER_CANDIDATE_LIMIT": 12,
            "ANSWER_MAX_CHUNKS_PER_VERSION": "0",
            "GENERATION_REASONING_EFFORT": "medium",
        }
    )
    assert (custom.rewrite_short_max_words, custom.retrieval_candidates) == (0, 12)
    assert custom.max_chunks_per_version == 0
    assert custom.reasoning_effort == "medium"
    assert Settings(evidence_limit=15).retrieval_candidates == 20
    with pytest.raises(SettingsError, match="settings"):
        Settings.from_mapping({"ANSWER_CANDIDATE_LIMIT": "4"})
    with pytest.raises(SettingsError, match="rewrite_short_max_words"):
        Settings.from_mapping({"REWRITE_SHORT_MAX_WORDS": "-1"})
    assert (
        Settings.from_mapping(
            {"REWRITE_WEAK_MIN_CANDIDATES": "0"}
        ).rewrite_weak_min_candidates
        == 0
    )
    with pytest.raises(SettingsError, match="rewrite_weak_min_candidates"):
        Settings.from_mapping({"REWRITE_WEAK_MIN_CANDIDATES": "-1"})
    with pytest.raises(SettingsError, match="settings"):
        Settings.from_mapping(
            {
                "ANSWER_EVIDENCE_LIMIT": "2",
                "ANSWER_CANDIDATE_LIMIT": "2",
                "REWRITE_WEAK_MIN_CANDIDATES": "3",
            }
        )


def test_composition_with_wrangler_vars_expands_short_standalone_question():
    """Deployed vars: 'subsidio comida?' is rewritten (512 tokens), both retrieved."""
    rewritten = "¿Cuál es el apoyo socioeconómico de alimentación?"
    transport = RewriteTransport({"question": rewritten})
    settings = Settings.from_mapping(wrangler_vars()).model_copy(
        update={"ai_gateway_api_key": SecretStr("fake-key")}
    )
    assert settings.rewrite_max_tokens == 512
    app = build_app(
        settings,
        fetch=transport,
        bindings=Bindings(seeded(), Vectorize(["chunk-beca"])),
    )
    status, headers, body = asgi(app, {"question": "subsidio comida?"})
    assert status == 200 and body["status"] == "answered"
    urls = transport.urls()
    assert sorted(urls) == ["completions", "completions", "embeddings", "embeddings"]
    assert urls[-1] == "completions"  # generation runs last
    rewrite = next(
        b
        for _, b in transport.calls
        if "max_tokens" in b
        and b.get("response_format", {}).get("json_schema", {}).get("name")
        == "standalone_question"
    )
    assert rewrite["max_tokens"] == 512
    inputs = sorted(b["input"][0] for _, b in transport.calls if "input" in b)
    assert inputs == sorted(["subsidio comida?", rewritten])
    assert unquote(headers["x-retrieval-question"]) == rewritten
    assert "rewrite;dur=" in headers["server-timing"]


def test_composition_with_wrangler_vars_broad_question_uses_families():
    """Deployed vars: 'becas?' retrieves each family query, with no rewrite call."""
    transport = RewriteTransport({"question": "no se usa"})
    settings = Settings.from_mapping(wrangler_vars()).model_copy(
        update={"ai_gateway_api_key": SecretStr("fake-key")}
    )
    assert settings.broad_per_family == 2
    app = build_app(
        settings,
        fetch=transport,
        bindings=Bindings(seeded(), Vectorize(["chunk-beca"])),
    )
    status, headers, body = asgi(app, {"question": "becas?"})
    assert status == 200 and body["status"] == "answered"
    assert sorted(transport.urls()) == ["completions"] + ["embeddings"] * 4
    inputs = sorted(b["input"][0] for _, b in transport.calls if "input" in b)
    assert inputs == sorted(["becas?", *BROAD_FAMILY_QUERIES])
    assert "x-retrieval-question" not in headers


# --- review fixes: small talk in conversations ---------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "¿y qué más?",
        "¿cómo funciona esto?",
        "¿qué es esto?",
        "¿qué haces?",
        "ok, ¿y?",
        "¿qué tal?",
        "¿quién eres?",
    ],
)
def test_conversation_follow_ups_are_not_small_talk(question):
    """With history only greetings, thanks and goodbyes are small talk."""
    assert not is_conversation_small_talk(question)


@pytest.mark.parametrize(
    "question", ["gracias", "muchas gracias, muy amable", "chao", "hola", "ok"]
)
def test_conversation_greetings_thanks_goodbyes_are_small_talk(question):
    """Pure greetings/thanks/goodbyes still skip RAG inside a conversation."""
    assert is_conversation_small_talk(question)


def test_follow_up_phrases_go_through_rag_with_history():
    """'¿y qué más?' with history reaches retrieval; without history it does not."""
    for question in ("¿y qué más?", "¿cómo funciona esto?", "¿qué haces?"):
        result, retriever, generator = run_service(question, HISTORY)
        assert result.status == "answered" and retriever.calls and generator.calls
        result, retriever, _ = run_service(question)
        assert result.reason == "small_talk" and retriever.calls == []
    result, retriever, _ = run_service("gracias, chao", HISTORY)
    assert result.reason == "small_talk" and retriever.calls == []


# --- review fixes: weak-retrieval rewrite and deadline -------------------------

LONG_QUESTION = "¿Qué documentos debo entregar para inscribirme en la convocatoria?"


def pool(count):
    """Return ``count`` candidates and a catalog that admits all of them."""
    pairs = [chunk(f"c{index}") for index in range(count)]
    entries = {candidate.chunk_id: entry for candidate, entry in pairs}
    entries[CANDIDATE.chunk_id] = Catalog().entry
    return [CANDIDATE] + [c for c, _ in pairs], Catalog(entries=entries)


def weak_service(retriever, catalog, rewriter, **kwargs):
    """Rewrite strategy with only the weak-retrieval trigger enabled."""
    config = {"rewrite_short_max_words": 0, "rewrite_weak_min_candidates": 4}
    return expand_service(rewriter, retriever, catalog, **config | kwargs)


def test_strong_retrieval_skips_the_rewrite(caplog):
    """Enough candidates (no lexical trace): one retrieval, no LLM rewrite."""
    candidates, catalog = pool(4)
    retriever, rewriter = Retriever(tuple(candidates)), Rewriter({"question": "x"})
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(
            weak_service(retriever, catalog, rewriter).query(AnswerQuery(LONG_QUESTION))
        )
    assert result.status == "answered"
    assert [q for q, _ in retriever.calls] == [LONG_QUESTION]
    assert rewriter.calls == [] and "followup_used=none" in metrics(caplog)


def test_weak_retrieval_rewrites_after_the_original(caplog):
    """Few candidates: the rewrite runs after the original and both are fused."""
    retriever = KeyedRetriever({}, default=(CANDIDATE,))
    rewriter = Rewriter({"question": REWRITTEN})
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(
            weak_service(retriever, Catalog(), rewriter).query(
                AnswerQuery(LONG_QUESTION)
            )
        )
    assert [q for q, _ in retriever.calls] == [LONG_QUESTION, REWRITTEN]
    line = metrics(caplog)
    assert "followup_used=expand_weak" in line and "retrieval_fused=true" in line
    assert result.diagnostics.retrieval_question == REWRITTEN


def test_weak_retrieval_without_evidence_uses_the_rewrite():
    """No evidence at all for the student's words: the rewrite's evidence wins."""
    retriever = KeyedRetriever({REWRITTEN: (CANDIDATE,)})
    rewriter = Rewriter({"question": REWRITTEN})
    result = asyncio.run(
        weak_service(retriever, Catalog(), rewriter).query(AnswerQuery(LONG_QUESTION))
    )
    assert result.status == "answered"


class ResultPort:
    """Retrieval port returning canned results per question."""

    def __init__(self, by_question):
        """Map question text to a RetrievalResult."""
        self.by_question, self.calls = by_question, []

    async def query(self, request):
        """Record the question and return its result (abstained by default)."""
        self.calls.append(request.question)
        return self.by_question.get(request.question, RetrievalResult("abstained"))


def test_no_lexical_hit_counts_as_weak():
    """Plenty of semantic candidates but zero FTS5 hits triggers the rewrite."""
    candidates, catalog = pool(5)
    entries = catalog.entries
    evidence = tuple(
        Evidence(**vars(c), **_meta(entries[c.chunk_id])) for c in candidates
    )
    for hits, expected in ((0, [LONG_QUESTION, REWRITTEN]), (2, [LONG_QUESTION])):
        port = ResultPort(
            {LONG_QUESTION: RetrievalResult("evidence_found", evidence, None, hits)}
        )
        svc = service(
            port,
            Generator(),
            catalog,
            followup_strategy="rewrite",
            rewriter=Rewriter({"question": REWRITTEN}),
            rewrite_weak_min_candidates=4,
        )
        asyncio.run(svc.query(AnswerQuery(LONG_QUESTION)))
        assert port.calls == expected


def test_weak_rewrite_is_not_used_for_follow_ups():
    """Follow-ups keep the single follow-up rewrite (no extra retrieval)."""
    retriever = KeyedRetriever({}, default=(CANDIDATE,))
    rewriter = Rewriter({"question": REWRITTEN})
    asyncio.run(
        weak_service(retriever, Catalog(), rewriter).query(
            AnswerQuery("¿Y cuáles son los requisitos?", HISTORY)
        )
    )
    assert [q for q, _ in retriever.calls] == [REWRITTEN]
    assert len(rewriter.calls) == 1


@pytest.mark.parametrize("words,weak", [(6, 0), (0, 4)])
def test_late_rewrite_keeps_the_original_retrieval(words, weak, caplog):
    """Past the expansion deadline the rewrite is dropped, never awaited."""
    retriever = KeyedRetriever({}, default=(CANDIDATE,))
    rewriter = Rewriter({"question": REWRITTEN}, delay=0.5)
    svc = expand_service(
        rewriter,
        retriever,
        Catalog(),
        rewrite_short_max_words=words,
        rewrite_weak_min_candidates=weak,
        expansion_deadline=0.05,
    )
    with caplog.at_level(logging.INFO, logger="unitropico_rag"):
        result = asyncio.run(svc.query(AnswerQuery("cuanto pagan")))
    assert result.status == "answered"
    assert [q for q, _ in retriever.calls] == ["cuanto pagan"]
    assert result.diagnostics.retrieval_question is None
    line = metrics(caplog)
    assert "followup_fallback=true" in line and "retrieval_fused=false" in line
    assert any("answer_expand_deadline" in r.message for r in caplog.records)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rewrite_weak_min_candidates": -1},
        {"rewrite_weak_min_candidates": 6},
        {"rewrite_weak_min_candidates": 1.0},
        {"expansion_deadline": 0},
        {"expansion_deadline": 61},
        {"expansion_deadline": float("nan")},
    ],
)
def test_service_rejects_invalid_expansion_config(kwargs):
    """Weak minimum within the candidate pool; deadline in (0, 60] seconds."""
    with pytest.raises(ValueError, match="invalid answer service configuration"):
        service(None, None, None, **kwargs)


def test_retrieval_counts_lexical_hits():
    """RetrievalService reports FTS5 hits from the fusion trace (None if untraced)."""

    class NoLexical(Fused):
        async def retrieve_fused(self, question, limit):
            """Return the candidate found by the semantic channel only."""
            (item,) = await super().retrieve_fused(question, limit)
            return [replace_channels(item, {"semantic": item.channels["semantic"]})]

    request = RetrievalQuery(question="q")
    found = asyncio.run(RetrievalService(Fused(0.4), Catalog()).query(request))
    assert found.lexical_hits == 1
    missing = asyncio.run(RetrievalService(NoLexical(0.4), Catalog()).query(request))
    assert missing.lexical_hits == 0
    plain = asyncio.run(
        RetrievalService(Retriever((CANDIDATE,)), Catalog()).query(request)
    )
    assert plain.lexical_hits is None


def replace_channels(item, channels):
    """Copy a fused candidate with another channel trace."""
    return replace(item, channels=channels)


# --- review fixes: retrieval-question header -----------------------------------


def test_retrieval_question_only_without_history():
    """A follow-up rewrite (history-derived) never reaches the diagnostics."""
    result, _, _ = run_service(
        "¿Y cuáles son los requisitos?",
        HISTORY,
        followup_strategy="rewrite",
        rewriter=Rewriter(),
    )
    assert result.status == "answered"
    assert result.diagnostics.retrieval_question is None


# --- review fixes: prompts ------------------------------------------------------


def test_prompt_scope_and_examples_are_neutral():
    """Matrícula discounts stay in scope; examples name no specific program."""
    assert "matrícula de materias" not in SYSTEM_PROMPT
    assert "descuento en la matrícula" in SYSTEM_PROMPT
    assert "Renta Joven" not in SYSTEM_PROMPT
    assert "<programa A>" in SYSTEM_PROMPT


def test_rewrite_prompt_allows_generic_vocabulary_only():
    """Rule 2 mapping is allowed; specific program names are still forbidden."""
    assert "estas equivalencias sí están permitidas" in REWRITE_SYSTEM_PROMPT
    assert "no cuenta como nombre de programa" in REWRITE_SYSTEM_PROMPT
    assert "nombres propios" in REWRITE_SYSTEM_PROMPT
