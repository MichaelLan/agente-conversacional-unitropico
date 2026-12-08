from datetime import timedelta

import pytest
from admin_fakes import AUTH, TOKEN, FakeD1, call
from usage_support import NOW, add_feedback, add_interaction, usage_app

from unitropico_api.core.settings import Settings
from unitropico_api.services.analytics import (
    decode_cursor,
    encode_cursor,
    percentile_offset,
    rate,
)

ADMIN = Settings(admin_token=TOKEN)


def admin(db, path, query=None, method="GET", **kwargs):
    """Authenticated admin call."""
    return call(usage_app(db, ADMIN, **kwargs), method, path, headers=AUTH, query=query)


def test_rate_and_percentiles():
    """Zero denominators are null; nearest-rank offsets."""
    assert rate(0, 0) is None and rate(1, 3) == 0.3333
    assert percentile_offset(0, 0.5) is None
    assert percentile_offset(1, 0.95) == 0
    assert percentile_offset(10, 0.5) == 4 and percentile_offset(10, 0.95) == 9
    assert decode_cursor(encode_cursor("2026-12-07T00:00:00.000Z", "a" * 32)) == (
        "2026-12-07T00:00:00.000Z",
        "a" * 32,
    )


def test_empty_summary():
    """No data: zeros, null rates, null latency and tokens."""
    status, _, body = admin(FakeD1(), "/admin/analytics/summary")
    assert status == 200
    assert body["window_days"] == 30
    assert body["totals"]["questions"] == 0
    assert body["totals"]["abstention_rate"] is None
    assert body["totals"]["satisfaction_rate"] is None
    assert body["latency_ms"] == {"p50": None, "p95": None}
    assert body["tokens"] is None
    assert body["daily"] == body["reasons"] == body["top_documents"] == []
    assert body["last_run"] is None


def test_summary_math():
    """Totals, rates, percentiles, tokens, daily buckets, reasons, documents."""
    db = FakeD1()
    db.sql(
        "INSERT INTO documents (id, title, document_type) "
        "VALUES ('doc-1', 'Política de Bienestar', 'politica')"
    )
    a = add_interaction(db, latency=100, tokens=1000, documents=("doc-1", "doc-2"))
    b = add_interaction(db, latency=200, tokens=3000, history_turns=1, signature=None)
    add_interaction(db, status="abstained", latency=300)
    add_interaction(db, status="abstained", reason="small_talk", latency=50)
    add_interaction(db, status="abstained", reason="out_of_scope", latency=60)
    add_interaction(db, status="unavailable", latency=5000)
    add_interaction(db, status="upstream_invalid", reason="malformed", latency=10)
    add_interaction(db, log_mode="metrics", latency=400)
    add_interaction(db, created_at=NOW - timedelta(days=40))  # outside 30 days
    add_feedback(db, a, 1)
    add_feedback(db, b, -1, "incomplete")
    status, _, body = admin(db, "/admin/analytics/summary", {"days": "30"})
    assert status == 200
    totals = body["totals"]
    assert totals == {
        "questions": 8,
        "answered": 3,
        "abstained": 3,
        "unavailable": 2,
        "small_talk": 1,
        "out_of_scope": 1,
        "abstention_rate": 0.2857,  # (3 - 1) / (8 - 1)
        "unavailable_rate": 0.25,
        "followup_rate": 0.125,
        "opted_out": 1,
        "feedback_up": 1,
        "feedback_down": 1,
        "satisfaction_rate": 0.5,
    }
    # timed rows (answered + abstained): 50, 60, 100, 200, 300, 400
    assert body["latency_ms"] == {"p50": 100, "p95": 400}
    assert body["tokens"] == {"total": 4000, "per_answer_avg": 2000.0}
    assert sum(day["questions"] for day in body["daily"]) == 8
    assert {"reason": "no_evidence", "count": 1} in body["reasons"]
    assert body["top_documents"][0] == {
        "document_id": "doc-1",
        "title": "Política de Bienestar",
        "citations": 3,
    }
    assert {"document_id": "doc-2", "title": None, "citations": 1} in body[
        "top_documents"
    ]
    assert (
        admin(db, "/admin/analytics/summary", {"days": "90"})[2]["totals"]["questions"]
        == 9
    )


@pytest.mark.parametrize("days", ["0", "14", "abc", "365"])
def test_invalid_days_is_422(days):
    """Only 7, 30 and 90 days."""
    status, _, body = admin(FakeD1(), "/admin/analytics/summary", {"days": days})
    assert status == 422 and body["error"]["code"] == "invalid_request"


def test_question_groups_and_gaps():
    """Raw signature groups with example, top reason, votes and faq link."""
    db = FakeD1()
    for client in ("a", "b"):
        add_interaction(db, "¿Qué es Renta Joven?", client=client * 16)
    gap = add_interaction(
        db,
        "¿Hay apoyo de transporte?",
        signature="apoyo transporte",
        status="abstained",
    )
    add_interaction(
        db,
        "¿Hay apoyo de transporte? llamar al [número]",
        signature="apoyo transporte",
        status="abstained",
        pii=1,
    )
    add_feedback(db, gap, -1, "not_relevant")
    add_interaction(db, "hola", signature="x", source="faq")
    db.sql(
        "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
        "VALUES ('joven renta', 'seed-renta-joven-1', 'admin')"
    )
    status, _, body = admin(db, "/admin/analytics/questions")
    assert status == 200 and body["total"] == 2
    first, second = body["groups"]
    assert first["count"] == 2  # ties broken by recency, count first
    renta = next(g for g in body["groups"] if g["signature"] == "joven renta")
    assert renta == {
        "signature": "joven renta",
        "example": "¿Qué es Renta Joven?",
        "count": 2,
        "distinct_clients": 2,
        "answered": 2,
        "abstained": 0,
        "top_reason": None,
        "last_asked_at": renta["last_asked_at"],
        "up_votes": 0,
        "down_votes": 0,
        "faq_id": "seed-renta-joven-1",
    }
    status, _, gaps = admin(db, "/admin/analytics/questions", {"status": "abstained"})
    [transport] = gaps["groups"]
    assert transport["example"] == "¿Hay apoyo de transporte?"
    assert transport["top_reason"] == "no_evidence"
    assert transport["down_votes"] == 1 and transport["faq_id"] is None
    page = admin(db, "/admin/analytics/questions", {"limit": "1", "offset": "1"})[2]
    assert len(page["groups"]) == 1 and page["total"] == 2
    assert admin(db, "/admin/analytics/questions", {"limit": "101"})[0] == 422


def test_interactions_filters_and_cursor():
    """Newest first, filters, folded search and keyset pagination."""
    db = FakeD1()
    old = add_interaction(
        db,
        "¿Cuándo abre la convocatoria?",
        normalized="cuando abre la convocatoria",
        created_at=NOW - timedelta(hours=3),
    )
    mid = add_interaction(
        db, "Renta Joven", status="abstained", created_at=NOW - timedelta(hours=2)
    )
    new = add_interaction(
        db, None, log_mode="metrics", created_at=NOW - timedelta(hours=1)
    )
    add_feedback(db, mid, -1, "outdated")
    status, _, body = admin(db, "/admin/interactions", {"limit": "2"})
    assert status == 200
    assert [i["id"] for i in body["items"]] == [new, mid]
    assert body["items"][0]["question"] is None
    assert body["items"][1]["feedback"] == {"rating": -1, "reason": "outdated"}
    assert body["items"][1]["is_followup"] is False
    assert body["next_cursor"]
    rest = admin(
        db, "/admin/interactions", {"limit": "2", "cursor": body["next_cursor"]}
    )[2]
    assert [i["id"] for i in rest["items"]] == [old] and rest["next_cursor"] is None
    assert rest["items"][0]["cited_document_ids"] == ["doc-1"]

    def found(**query):
        """Ids for a filter."""
        return [i["id"] for i in admin(db, "/admin/interactions", query)[2]["items"]]

    assert found(rating="down") == [mid]
    assert found(rating="none") == [new, old]
    assert found(rating="any") == [mid]
    assert found(status="abstained") == [mid]
    assert found(q="CONVOCATÓRIA") == [old]
    assert admin(db, "/admin/interactions", {"cursor": "!!"})[0] == 422


def test_delete_interaction_removes_feedback():
    """Data-subject deletion: 204, then 404; feedback gone too."""
    db = FakeD1()
    interaction = add_interaction(db)
    add_feedback(db, interaction, 1)
    path = f"/admin/interactions/{interaction}"
    assert admin(db, path, method="DELETE")[0] == 204
    assert db.sql("SELECT COUNT(*) AS n FROM chat_feedback") == [{"n": 0}]
    status, _, body = admin(db, path, method="DELETE")
    assert (status, body["error"]["code"]) == (404, "not_found")
    assert admin(db, "/admin/interactions/xyz", method="DELETE")[0] == 422


class Probe:
    """RAG health double."""

    def __init__(self, ok):
        """Configure the answer."""
        self.ok = ok

    async def health(self):
        """Return the configured answer."""
        return self.ok


def test_admin_health():
    """D1 and RAG status plus the last run."""
    db = FakeD1()
    status, _, body = admin(db, "/admin/health", rag_probe=Probe(True))
    assert (status, body) == (200, {"d1": "ok", "rag": "ok", "last_run": None})
    broken = FakeD1()
    broken.broken = True
    body = admin(broken, "/admin/health", rag_probe=Probe(False))[2]
    assert body == {"d1": "error", "rag": "error", "last_run": None}
    assert admin(None, "/admin/health")[2]["d1"] == "error"


def test_storage_unavailable_is_503():
    """Analytics without D1 answer the 503 envelope."""
    status, _, body = admin(None, "/admin/analytics/summary")
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")
