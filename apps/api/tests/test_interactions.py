import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from admin_fakes import FakeD1, call
from test_chat import ABSTAINED, ANSWERED, CITATION, Answers
from usage_support import usage_app

from unitropico_api.core.settings import Settings
from unitropico_api.domain.errors import MalformedUpstream, UpstreamUnavailable
from unitropico_api.domain.interactions import InteractionDraft, RagExtras
from unitropico_api.infra.service_binding import (
    RagServiceBindingClient,
    parse_rag_extras,
)
from unitropico_api.services.interactions import (
    InteractionRecorder,
    build_row,
    client_hash,
    session_hash,
)

SESSION = "3f2b8c1e-9d4a-4b7e-8f21-0a1b2c3d4e5f"
SALT = "test-salt"


def draft(**overrides) -> InteractionDraft:
    """A valid answered draft with overrides."""
    values = {
        "interaction_id": "a" * 32,
        "created_at": datetime(2026, 12, 7, 15, 30, 1, 250000, tzinfo=UTC),
        "question": "¿Qué es Renta Joven?",
        "history_turns": 0,
        "source": "typed",
        "log_mode": "full",
        "status": "answered",
        "reason": None,
        "latency_ms": 1234,
        "cited_document_ids": ("d1", "d1", "d2"),
        "cited_chunk_ids": ("c1", "c2", "c3"),
    }
    return InteractionDraft(**(values | overrides))


# -- pseudonyms ---------------------------------------------------------------
def test_client_hash_rotates_daily_and_collapses_ipv6():
    """Stable within a day, different across days, IPv6 /64 collapsed."""
    one = client_hash(SALT, "203.0.113.7", "2026-12-07")
    assert one == client_hash(SALT, "203.0.113.7", "2026-12-07")
    assert one != client_hash(SALT, "203.0.113.7", "2026-12-08")
    assert len(one) == 16 and int(one, 16) >= 0
    assert client_hash(SALT, "2001:db8::1", "2026-12-07") == client_hash(
        SALT, "2001:db8::ffff", "2026-12-07"
    )
    assert client_hash(SALT, None, "2026-12-07") is None
    assert client_hash(SALT, "not-an-ip", "2026-12-07") is None


def test_session_hash_requires_uuid4():
    """Only UUID v4 session ids are hashed."""
    assert len(session_hash(SALT, SESSION)) == 16
    assert session_hash(SALT, SESSION.upper()) == session_hash(SALT, SESSION)
    for bad in (None, "", "abc", "3f2b8c1e-9d4a-1b7e-8f21-0a1b2c3d4e5f"):
        assert session_hash(SALT, bad) is None


# -- row building ---------------------------------------------------------------
def test_build_row_answered():
    """Scrubbed text, signature, dedup ids, coherent counts and hashes."""
    row = build_row(
        draft(
            client_ip="203.0.113.7",
            session_id=SESSION,
            extras=RagExtras(None, 5, 9, 70),
        ),
        SALT,
    )
    assert row["created_at"] == "2026-12-07T15:30:01.250Z"
    assert row["question"] == "¿Qué es Renta Joven?"
    assert row["question_normalized"] == "que es renta joven"
    assert row["signature"] == "joven renta"
    assert row["citation_count"] == 3
    assert json.loads(row["cited_document_ids"]) == ["d1", "d2"]
    assert row["reason"] is None
    assert (row["retrieval_ms"], row["generation_ms"], row["total_tokens"]) == (
        5,
        9,
        70,
    )
    assert row["client_hash"] == client_hash(SALT, "203.0.113.7", "2026-12-07")
    assert row["session_hash"] == session_hash(SALT, SESSION)


def test_build_row_scrubs_and_flags_pii():
    """PII never reaches the row; the flag keeps it out of display texts."""
    row = build_row(
        draft(
            question="Soy Ana Ruiz, mi cédula es 1.098.765.432",
            extras=RagExtras(retrieval_question="correo ana@x.co"),
        ),
        SALT,
    )
    assert "1.098" not in row["question"] and "Ana" not in row["question"]
    assert row["retrieval_question"] == "correo [correo]"
    assert row["pii_redacted"] == 1


def test_build_row_metrics_only_and_followup():
    """Opt-out keeps no text; follow-ups and small talk get no signature."""
    row = build_row(draft(log_mode="metrics", history_turns=2), SALT)
    assert row["question"] is row["question_normalized"] is row["signature"] is None
    assert (row["is_followup"], row["history_turns"]) == (1, 2)
    followup = build_row(draft(history_turns=1), SALT)
    assert followup["question"] and followup["signature"] is None
    small_talk = build_row(
        draft(status="abstained", reason="small_talk", question="hola, ¿qué tal?"),
        SALT,
    )
    assert small_talk["signature"] is None
    assert (
        small_talk["citation_count"] == 0 and small_talk["cited_document_ids"] == "[]"
    )


def test_recorder_inserts_and_never_raises(caplog):
    """A row lands in D1; storage failures only log the error type."""
    db = FakeD1()
    from usage_support import repos

    recorder = InteractionRecorder(repos(db)["interactions"], salt=SALT)
    asyncio.run(recorder.record(draft()))
    assert db.sql("SELECT status, signature FROM chat_interactions") == [
        {"status": "answered", "signature": "joven renta"}
    ]
    db.broken = True
    with caplog.at_level(logging.WARNING, logger="unitropico_api"):
        asyncio.run(recorder.record(draft(interaction_id="b" * 32)))
    assert "interaction_log_failed error=StorageUnavailable" in caplog.text
    assert "Renta" not in caplog.text


def test_disabled_recorder_writes_nothing():
    """Kill switch: no insert at all."""
    db = FakeD1()
    from usage_support import repos

    recorder = InteractionRecorder(repos(db)["interactions"], salt=SALT, enabled=False)
    asyncio.run(recorder.record(draft()))
    assert db.sql("SELECT COUNT(*) AS n FROM chat_interactions") == [{"n": 0}]


# -- POST /chat logging -----------------------------------------------------------
def chat_call(app, payload=None, **headers):
    """POST /chat through the in-memory ASGI helper."""
    return call(
        app, "POST", "/chat", body=payload or {"question": "x"}, headers=headers
    )


def only_row(db):
    """The single logged interaction."""
    [row] = db.sql("SELECT * FROM chat_interactions")
    return row


@pytest.mark.parametrize(
    ("result", "status", "row_status", "reason"),
    [
        (ANSWERED, 200, "answered", None),
        (ABSTAINED, 200, "abstained", "no_evidence"),
        (UpstreamUnavailable("http_503"), 503, "unavailable", "http_503"),
        (UpstreamUnavailable("TimeoutError"), 503, "unavailable", "TimeoutError"),
        (MalformedUpstream(), 502, "upstream_invalid", "malformed"),
        ({"status": "answered"}, 502, "upstream_invalid", "malformed"),
    ],
)
def test_chat_logs_each_outcome(result, status, row_status, reason, caplog):
    """Every outcome gets an id header and a matching row; no text in logs."""
    db = FakeD1()
    app = usage_app(db, chat_client=Answers(result))
    code, headers, _ = chat_call(
        app,
        {"question": "pregunta privada sobre renta joven"},
        **{"cf-connecting-ip": "203.0.113.9", "x-chat-session": SESSION},
    )
    assert code == status
    row = only_row(db)
    assert headers["x-interaction-id"] == row["id"]
    assert (row["status"], row["reason"]) == (row_status, reason)
    assert row["client_hash"] and row["session_hash"]
    assert row["latency_ms"] >= 0
    assert "pregunta privada" not in caplog.text


@pytest.mark.parametrize("reason", ["out_of_scope", "small_talk"])
def test_contract_v11_reasons_pass_through(reason):
    """New abstain reasons are accepted, returned unchanged and logged."""
    db = FakeD1()
    body = ABSTAINED | {"reason": reason}
    code, _, payload = chat_call(usage_app(db, chat_client=Answers(body)))
    assert (code, payload) == (200, body)
    assert only_row(db)["reason"] == reason


def test_chat_headers_source_and_opt_out():
    """Valid source is stored, invalid ignored; X-Chat-Log: off keeps no text."""
    db = FakeD1()
    app = usage_app(db, chat_client=Answers(ANSWERED))
    chat_call(app, **{"x-chat-source": "faq", "x-chat-log": "OFF"})
    chat_call(app, **{"x-chat-source": "hack", "x-chat-session": "nope"})
    first, second = db.sql(
        "SELECT source, log_mode, question, session_hash FROM chat_interactions "
        "ORDER BY rowid"
    )
    assert first == {
        "source": "faq",
        "log_mode": "metrics",
        "question": None,
        "session_hash": None,
    }
    assert second["source"] == "typed" and second["log_mode"] == "full"
    assert second["session_hash"] is None


def test_followup_and_citations_are_recorded():
    """History turns mark a follow-up; cited ids come from the response."""
    db = FakeD1()
    app = usage_app(db, chat_client=Answers(ANSWERED))
    chat_call(app, {"question": "y?", "history": [{"role": "user", "content": "h"}]})
    row = only_row(db)
    assert (row["is_followup"], row["history_turns"]) == (1, 1)
    assert json.loads(row["cited_chunk_ids"]) == [CITATION["chunk_id"]]


def test_no_header_without_logging():
    """No repository, kill switch or rejected request: no X-Interaction-Id."""
    code, headers, _ = chat_call(usage_app(None, chat_client=Answers(ANSWERED)))
    assert code == 200  # D1 missing: the recorder logs and the chat still answers
    db = FakeD1()
    off = usage_app(
        db, Settings(interaction_log_enabled=False), chat_client=Answers(ANSWERED)
    )
    _, headers, _ = chat_call(off)
    assert "x-interaction-id" not in headers
    assert db.sql("SELECT COUNT(*) AS n FROM chat_interactions") == [{"n": 0}]
    app = usage_app(db, chat_client=Answers(ANSWERED))
    code, headers, _ = call(app, "POST", "/chat", body={"question": " "})
    assert code == 422 and "x-interaction-id" not in headers


def test_rate_limited_chat_is_not_logged():
    """429 happens before the handler: no row, no header."""

    class Deny:
        """Limiter that always refuses."""

        async def allow(self, key):
            """Refuse."""
            return False

    db = FakeD1()
    app = usage_app(db, chat_client=Answers(ANSWERED), chat_limiter=Deny())
    code, headers, _ = chat_call(app)
    assert code == 429 and "x-interaction-id" not in headers
    assert db.sql("SELECT COUNT(*) AS n FROM chat_interactions") == [{"n": 0}]


def test_logging_failure_does_not_change_response(caplog):
    """A broken D1 after the response leaves status and body intact."""
    db = FakeD1()
    db.broken = True
    code, headers, body = chat_call(usage_app(db, chat_client=Answers(ANSWERED)))
    assert (code, body) == (200, ANSWERED)
    assert "x-interaction-id" in headers
    assert "interaction_log_failed" in caplog.text


# -- RAG extras (WP-R1 headers) --------------------------------------------------
class HeaderBinding:
    """Binding double whose response carries headers."""

    def __init__(self, headers, body=ANSWERED, status=200):
        """Keep the response parts."""
        self.headers, self.body, self.status = headers, body, status

    async def fetch(self, url, **kwargs):
        """Return self as the response."""
        return self

    async def json(self):
        """Return the body."""
        return self.body


def test_parse_rag_extras():
    """Server-Timing, tokens and the percent-encoded retrieval question."""
    headers = {
        "server-timing": "rewrite;dur=12, retrieval;dur=340.4, generation;dur=2100",
        "x-usage-total-tokens": "5321",
        "x-retrieval-question": "%C2%BFCu%C3%A1nto%20paga%20Renta%20Joven%3F",
    }
    response = SimpleNamespace(headers=SimpleNamespace(get=headers.get))
    assert parse_rag_extras(response) == RagExtras(
        retrieval_question="¿Cuánto paga Renta Joven?",
        retrieval_ms=340,
        generation_ms=2100,
        total_tokens=5321,
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"server-timing": "retrieval", "x-usage-total-tokens": "-1"},
        {"server-timing": "garbage;;;", "x-usage-total-tokens": "1e9"},
        {"x-retrieval-question": "%FF%FE"},
    ],
)
def test_parse_rag_extras_ignores_malformed(headers):
    """Absent or malformed headers give empty extras."""
    response = SimpleNamespace(headers=SimpleNamespace(get=headers.get))
    assert parse_rag_extras(response) == RagExtras()
    assert parse_rag_extras(object()) == RagExtras()


def test_extras_reach_the_row():
    """The binding client's headers are stored (retrieval question scrubbed)."""
    db = FakeD1()
    binding = HeaderBinding(
        {
            "server-timing": "retrieval;dur=10, generation;dur=20",
            "x-usage-total-tokens": "99",
            "x-retrieval-question": "renta%20joven%20ana%40x.co",
        }
    )
    app = usage_app(db, chat_client=RagServiceBindingClient(binding))
    code, _, body = chat_call(app)
    assert (code, body) == (200, ANSWERED)
    row = only_row(db)
    assert (row["retrieval_ms"], row["generation_ms"], row["total_tokens"]) == (
        10,
        20,
        99,
    )
    assert row["retrieval_question"] == "renta joven [correo]"


def test_created_at_is_request_time():
    """The row timestamp is close to now (UTC, D1 format)."""
    db = FakeD1()
    chat_call(usage_app(db, chat_client=Answers(ANSWERED)))
    created = datetime.strptime(only_row(db)["created_at"], "%Y-%m-%dT%H:%M:%S.%fZ")
    assert abs(created.replace(tzinfo=UTC) - datetime.now(UTC)) < timedelta(minutes=1)
