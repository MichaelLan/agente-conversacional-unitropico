"""Admin evaluation dataset review: /admin/eval/* over FakeD1 (migration 0003)."""

import asyncio
import copy
import json

import pytest
from admin_fakes import AUTH, TOKEN, FakeD1, call

from unitropico_api.api.rate_limit import (
    MAX_ADMIN_BODY_BYTES,
    MAX_EVAL_IMPORT_BODY_BYTES,
    admin_body_limit,
    early_admin_rejection,
)
from unitropico_api.core.settings import Settings
from unitropico_api.domain.evaluation import (
    export_record,
    normalize_snapshot,
    summarize_errors,
    validate_record,
)
from unitropico_api.infra.d1_eval import D1EvalRepository
from unitropico_api.infra.d1_support import D1Access
from unitropico_api.main import create_app

ADMIN = Settings(admin_token=TOKEN)
DOCUMENTS = {
    "res-cbu-002-2025": {
        "title": "Res. CBU 002",
        "version_id": "ver-1",
        "page_count": 16,
    },
    "ps-boletin": {"title": "Boletín", "version_id": None, "page_count": 2},
}
PAGE_COUNTS = {key: doc["page_count"] for key, doc in DOCUMENTS.items()}


def record(item_id: str = "in-001", **overrides) -> dict:
    """A valid draft dataset record."""
    return {
        "id": item_id,
        "split": "test",
        "category": "in_scope",
        "question": "¿Qué promedio necesito?",
        "expected_behavior": "answer",
        "gold": [
            {
                "document": "res-cbu-002-2025",
                "pages": [5],
                "section": "Artículo 5",
                "note": "Promedio ≥ 3.2",
            }
        ],
        "reference_answer": "promedio igual o superior a 3.2",
        "source": "draft_from_corpus",
        "validated": False,
        "notes": "Convocatoria vencida.",
    } | overrides


def abstain(item_id: str) -> dict:
    """A valid out-of-scope record."""
    base = record(item_id, category="out_of_scope", expected_behavior="abstain")
    base["gold"] = []
    del base["reference_answer"]
    return base


SNAPSHOT = {
    "status": "answered",
    "reason": None,
    "answer": "Necesitas 3.2.",
    "referral": None,
    "citations": [
        {
            "document": "res-cbu-002-2025",
            "document_title": "Res. CBU 002",
            "section": "Artículo 5",
            "page_start": 5,
            "page_end": 6,
            "quote": "promedio igual o superior a 3.2",
            "chunk_id": "dropped",
        }
    ],
    "captured_at": "2026-12-09T01:04:58+00:00",
    "http": 200,
}


def eval_app(db: FakeD1 | None = None, settings: Settings = ADMIN):
    """App with the evaluation repository over FakeD1 (None = not wired)."""
    repo = None if db is None else D1EvalRepository(D1Access(lambda: db))
    return create_app(settings=settings, eval_repo=repo)


def admin(app, method, path, body=None):
    """Authenticated admin JSON call."""
    return call(app, method, path, body=body, headers=AUTH)


def raw_get(app, path: str, headers: dict[str, str]) -> tuple[int, dict, bytes]:
    """GET returning the raw body (the export is text, not JSON)."""
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "server": ("test", 80),
        "client": ("test", 1234),
    }
    asyncio.run(app(scope, receive, send))
    response_headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    body = b"".join(m.get("body", b"") for m in messages[1:])
    return messages[0]["status"], response_headers, body


def imported(db: FakeD1, items=None, chat=None) -> tuple:
    """Import the given items (default: three) and return (app, response)."""
    app = eval_app(db)
    body = {
        "items": items or [record("in-001"), record("in-002"), abstain("oos-001")],
        "documents": DOCUMENTS,
    }
    if chat is not None:
        body["chat"] = chat
    status, _, payload = admin(app, "POST", "/admin/eval/import", body)
    assert status == 200, payload
    return app, payload


def export_lines(app) -> list[dict]:
    """Decoded export lines."""
    status, headers, body = raw_get(app, "/admin/eval/export", AUTH)
    assert status == 200
    assert headers["content-type"].startswith("text/plain")
    assert headers["cache-control"] == "no-store"
    text = body.decode("utf-8")
    assert text == "" or text.endswith("\n")
    return [json.loads(line) for line in text.splitlines()]


# -- validation (ported from evaluations/rag) ---------------------------------------
def test_validate_record_accepts_valid_items():
    """Answer, abstain and follow-up items pass."""
    follow = record(
        "fu-001",
        category="follow_up",
        history=[{"role": "user", "content": "Hola"}],
    )
    for item in (record(), abstain("oos-1"), follow):
        assert validate_record(item, PAGE_COUNTS) == []


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"extra": 1}, "claves no permitidas"),
        ({"split": "train"}, "split inválido"),
        ({"category": "x"}, "category inválida"),
        ({"expected_behavior": "maybe"}, "expected_behavior inválido"),
        ({"source": "x"}, "source inválido"),
        ({"validated": "yes"}, "validated debe ser booleano"),
        ({"validated": True}, "borrador no puede"),
        ({"question": "   "}, "question debe tener"),
        ({"question": "x" * 501}, "question debe tener"),
        ({"flags": ["nope"]}, "flags inválidos"),
        ({"category": "follow_up"}, "follow_up requiere history"),
        ({"history": []}, "history debe ser lista"),
        ({"history": [{"role": "bot", "content": "x"}]}, "turno de history"),
        ({"expected_reason": "no_evidence"}, "expected_reason inválido"),
        ({"reference_answer": ""}, "reference_answer debe ser"),
        ({"gold": []}, "requiere evidencia de oro"),
        ({"gold": "x"}, "gold debe ser lista"),
        ({"gold": [{"document": "res-cbu-002-2025"}]}, "sin document/pages"),
        ({"gold": [{"document": "zzz", "pages": [1]}]}, "documento desconocido"),
        ({"gold": [{"document": "ps-boletin", "pages": [3]}]}, "fuera de rango"),
        ({"gold": [{"document": "ps-boletin", "pages": [0]}]}, "fuera de rango"),
        ({"gold": [{"document": "ps-boletin", "pages": [True]}]}, "lista de enteros"),
        ({"gold": [{"document": "ps-boletin", "pages": []}]}, "pages vacío"),
        ({"gold": [{"document": "ps-boletin", "pages": [1], "x": 1}]}, "claves de oro"),
        (
            {"gold": [{"document": "ps-boletin", "pages": [1], "section": 3}]},
            "section debe ser",
        ),
        ({"id": "bad id"}, "id vacío"),
    ],
)
def test_validate_record_rejects(change, fragment):
    """Each schema rule produces its Spanish message."""
    errors = validate_record(record() | change, PAGE_COUNTS)
    assert any(fragment in error for error in errors), errors


def test_validate_record_missing_keys_and_non_object():
    """Missing required keys stop the checks; non-objects are rejected."""
    item = record()
    del item["notes"]
    assert validate_record(item, PAGE_COUNTS) == ["in-001: faltan claves ['notes']"]
    assert validate_record([], PAGE_COUNTS) == ["el ítem no es un objeto JSON"]


def test_blocked_flag_allows_empty_pages():
    """blocked_by_missing_ocr permits a gold entry without pages."""
    item = record(
        flags=["blocked_by_missing_ocr"],
        gold=[{"document": "ps-boletin", "pages": []}],
    )
    assert validate_record(item, PAGE_COUNTS) == []


def test_summarize_errors_caps_the_list():
    """At most ten errors are spelled out."""
    message = summarize_errors([f"e{n}" for n in range(13)])
    assert message.endswith("e9; y 3 errores más")


def test_normalize_snapshot_keeps_known_fields():
    """Unknown keys are dropped, bad types become None."""
    snapshot = normalize_snapshot(SNAPSHOT | {"status": "weird", "extra": 1})
    assert snapshot["status"] is None
    assert "extra" not in snapshot
    assert "chunk_id" not in snapshot["citations"][0]
    assert snapshot["citations"][0]["page_end"] == 6
    assert normalize_snapshot("x") is None
    odd = normalize_snapshot({"citations": [1, {"page_start": True}]})
    assert odd["citations"] == [
        {
            "document": None,
            "document_title": None,
            "section": None,
            "page_start": None,
            "page_end": None,
            "quote": None,
        }
    ]


def test_export_record_rules():
    """correct/fix become validated, discard is omitted, pending unchanged."""
    item = record()
    edited = record(question="Nueva")
    assert export_record(item, None, None) == item
    assert export_record(item, "discard", None) is None
    correct = export_record(item, "correct", None)
    assert (correct["source"], correct["validated"]) == ("validated_by_staff", True)
    assert list(correct) == list(item)
    fixed = export_record(item, "fix", edited)
    assert fixed["question"] == "Nueva"
    assert fixed["validated"] is True


# -- import ---------------------------------------------------------------------------
def test_import_creates_items_documents_and_chat():
    """First import creates everything; listing returns file order."""
    db = FakeD1()
    app, summary = imported(db, chat={"in-002": SNAPSHOT})
    assert summary == {
        "imported": 3,
        "created": 3,
        "updated": 0,
        "unchanged": 0,
        "chat_updated": 1,
        "documents": 2,
        "reviews_reset": [],
        "removed": [],
    }
    status, _, body = admin(app, "GET", "/admin/eval/items")
    assert status == 200
    assert [item["id"] for item in body["items"]] == ["in-001", "in-002", "oos-001"]
    assert body["summary"] == {
        "total": 3,
        "pending": 3,
        "correct": 0,
        "fix": 0,
        "discard": 0,
    }
    first, second = body["items"][:2]
    assert first["item"] == record("in-001")
    assert first["chat"] is None
    assert first["review"] is None
    assert second["chat"]["citations"][0]["document"] == "res-cbu-002-2025"
    assert "chunk_id" not in second["chat"]["citations"][0]
    assert body["documents"] == DOCUMENTS
    assert admin(app, "GET", "/admin/eval/documents")[2] == {"documents": DOCUMENTS}


def test_reimport_replaces_items_and_resets_changed_reviews():
    """Changed reviewed items go back to pending; absent items are deleted."""
    db = FakeD1()
    app, _ = imported(db, chat={"in-002": SNAPSHOT})
    admin(app, "POST", "/admin/eval/reviews/in-001", {"decision": "correct"})
    admin(app, "POST", "/admin/eval/reviews/in-002", {"decision": "correct"})
    admin(app, "POST", "/admin/eval/reviews/oos-001", {"decision": "discard"})
    items = [record("in-002"), record("in-001", question="Cambiada"), record("new-1")]
    _, summary = imported(db, items=items)
    assert summary["created"] == 1
    assert summary["updated"] == 1
    assert summary["unchanged"] == 1
    assert summary["reviews_reset"] == ["in-001"]
    assert summary["removed"] == ["oos-001"]
    body = admin(app, "GET", "/admin/eval/items")[2]
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id["in-001"]["review"] is None
    assert by_id["in-002"]["review"]["decision"] == "correct"
    assert "oos-001" not in by_id
    assert b"oos-001" not in raw_get(app, "/admin/eval/export", AUTH)[2]
    assert by_id["in-001"]["item"]["question"] == "Cambiada"
    assert by_id["in-002"]["chat"]["answer"] == "Necesitas 3.2."
    assert [item["id"] for item in body["items"]][:3] == ["in-002", "in-001", "new-1"]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"items": [], "documents": DOCUMENTS}, "invalid_request"),
        ({"items": [record()]}, "invalid_request"),
        ({"items": [record()], "documents": DOCUMENTS, "x": 1}, "invalid_request"),
        (
            {
                "items": [record()],
                "documents": {"k": {"title": "t", "page_count": 0}},
            },
            "invalid_request",
        ),
        ({"items": [record(), record()], "documents": DOCUMENTS}, "invalid_dataset"),
        (
            {"items": [record(split="x")], "documents": DOCUMENTS},
            "invalid_dataset",
        ),
        (
            {"items": [record()], "documents": DOCUMENTS, "chat": {"zzz": SNAPSHOT}},
            "invalid_dataset",
        ),
    ],
)
def test_import_rejects_invalid_payloads(body, code):
    """Malformed bodies and invalid datasets are 422 and write nothing."""
    db = FakeD1()
    status, _, payload = admin(eval_app(db), "POST", "/admin/eval/import", body)
    assert status == 422
    assert payload["error"]["code"] == code
    assert db.sql("SELECT COUNT(*) AS n FROM eval_items")[0]["n"] == 0


def test_import_error_message_names_items():
    """The dataset error message lists item ids and rules."""
    body = {"items": [record(split="x")], "documents": DOCUMENTS}
    payload = admin(eval_app(FakeD1()), "POST", "/admin/eval/import", body)[2]
    assert payload["error"]["message"] == "in-001: split inválido"


# -- reviews --------------------------------------------------------------------------
def test_review_lifecycle_and_summary():
    """Review correct -> fix -> delete; reviewed_at keeps the first decision."""
    db = FakeD1()
    app, _ = imported(db)
    status, _, body = admin(
        app,
        "POST",
        "/admin/eval/reviews/in-001",
        {"decision": "correct", "comment": "  bien  "},
    )
    assert status == 200
    review = body["review"]
    assert review["decision"] == "correct"
    assert review["comment"] == "bien"
    assert review["edited_item"] is None
    first_time = review["reviewed_at"]
    edited = record("in-001", question="¿Qué promedio exige la convocatoria?")
    status, _, body = admin(
        app,
        "POST",  # alias accepted because the web proxy does not forward PUT
        "/admin/eval/reviews/in-001",
        {"decision": "fix", "edited_item": edited, "comment": ""},
    )
    assert status == 200
    assert body["review"]["edited_item"] == edited
    assert body["review"]["comment"] is None
    assert body["review"]["reviewed_at"] == first_time
    admin(app, "POST", "/admin/eval/reviews/oos-001", {"decision": "discard"})
    summary = admin(app, "GET", "/admin/eval/items")[2]["summary"]
    assert summary == {"total": 3, "pending": 1, "correct": 0, "fix": 1, "discard": 1}
    status, _, _ = admin(app, "DELETE", "/admin/eval/reviews/in-001")
    assert status == 204
    assert admin(app, "DELETE", "/admin/eval/reviews/in-001")[0] == 204
    summary = admin(app, "GET", "/admin/eval/items")[2]["summary"]
    assert summary["pending"] == 2


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"decision": "maybe"}, "invalid_request"),
        ({"decision": "fix"}, "invalid_request"),
        ({"decision": "correct", "edited_item": record()}, "invalid_request"),
        ({"decision": "correct", "comment": "x" * 2001}, "invalid_request"),
        ({"decision": "correct", "x": 1}, "invalid_request"),
        ({"decision": "fix", "edited_item": record("in-002")}, "invalid_item"),
        ({"decision": "fix", "edited_item": record(split="x")}, "invalid_item"),
        (
            {
                "decision": "fix",
                "edited_item": record(gold=[{"document": "ps-boletin", "pages": [9]}]),
            },
            "invalid_item",
        ),
    ],
)
def test_review_validation(body, code):
    """Bad decisions and invalid corrected items are 422 and store nothing."""
    db = FakeD1()
    app, _ = imported(db)
    status, _, payload = admin(app, "POST", "/admin/eval/reviews/in-001", body)
    assert status == 422, payload
    assert payload["error"]["code"] == code
    assert db.sql("SELECT COUNT(*) AS n FROM eval_reviews")[0]["n"] == 0


def test_unknown_item_is_404_and_bad_id_is_422():
    """Reviews need an imported item and a well-formed id."""
    app, _ = imported(FakeD1())
    status, _, body = admin(
        app, "POST", "/admin/eval/reviews/zzz-999", {"decision": "correct"}
    )
    assert (status, body["error"]["code"]) == (404, "eval_item_not_found")
    assert admin(app, "DELETE", "/admin/eval/reviews/zzz-999")[0] == 404
    status, _, body = admin(app, "DELETE", "/admin/eval/reviews/a.b")
    assert status == 422


# -- export ---------------------------------------------------------------------------
def test_export_applies_decisions_in_original_order():
    """correct/fix validated, discard omitted, pending unchanged, file order."""
    db = FakeD1()
    items = [record("in-001"), record("in-002"), abstain("oos-001"), record("in-003")]
    app, _ = imported(db, items=items)
    assert export_lines(app) == items
    edited = record("in-002", question="Corregida")
    admin(app, "POST", "/admin/eval/reviews/in-003", {"decision": "correct"})
    admin(
        app,
        "POST",
        "/admin/eval/reviews/in-002",
        {"decision": "fix", "edited_item": edited},
    )
    admin(app, "POST", "/admin/eval/reviews/oos-001", {"decision": "discard"})
    lines = export_lines(app)
    assert [line["id"] for line in lines] == ["in-001", "in-002", "in-003"]
    assert lines[0] == items[0]
    assert lines[1]["question"] == "Corregida"
    assert lines[1]["source"] == "validated_by_staff"
    assert lines[1]["validated"] is True
    assert lines[2] == items[3] | {"source": "validated_by_staff", "validated": True}
    for line in lines:
        assert validate_record(line, PAGE_COUNTS) == []


def test_export_matches_dataset_line_format():
    """Lines use the dataset's json.dumps(ensure_ascii=False) format."""
    item = record()
    app, _ = imported(FakeD1(), items=[item])
    _, _, body = raw_get(app, "/admin/eval/export", AUTH)
    assert body.decode() == json.dumps(item, ensure_ascii=False) + "\n"


def test_export_empty_dataset():
    """No items -> empty text."""
    app = eval_app(FakeD1())
    _, _, body = raw_get(app, "/admin/eval/export", AUTH)
    assert body == b""


# -- auth, storage, limits -------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/admin/eval/items"),
        ("GET", "/admin/eval/documents"),
        ("GET", "/admin/eval/export"),
        ("POST", "/admin/eval/import"),
        ("POST", "/admin/eval/reviews/in-001"),
        ("DELETE", "/admin/eval/reviews/in-001"),
    ],
)
def test_eval_routes_require_token(method, path):
    """401 without the bearer, 503 when admin is not configured."""
    db = FakeD1()
    assert call(eval_app(db), method, path, body={"x": 1})[0] == 401
    disabled = eval_app(db, Settings())
    status, _, body = call(disabled, method, path, headers=AUTH)
    assert (status, body["error"]["code"]) == (503, "admin_disabled")


def test_storage_missing_or_failing_is_503():
    """No repository or a failing D1 answer storage_unavailable."""
    status, _, body = admin(eval_app(None), "GET", "/admin/eval/items")
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")
    db = FakeD1()
    app, _ = imported(db)
    db.broken = True
    status, _, body = admin(app, "GET", "/admin/eval/items")
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")


def test_import_body_limit_is_one_mebibyte():
    """Only POST /admin/eval/import gets the larger limit."""
    assert admin_body_limit("POST", "/admin/eval/import") == MAX_EVAL_IMPORT_BODY_BYTES
    assert admin_body_limit("POST", "/admin/eval/reviews/x") == MAX_ADMIN_BODY_BYTES

    def headers(length: int):
        values = {"authorization": AUTH["authorization"], "content-length": str(length)}
        return values.get

    path = "/admin/eval/import"
    assert early_admin_rejection("POST", path, headers(200_000), TOKEN) is None
    rejected = early_admin_rejection(
        "POST", path, headers(MAX_EVAL_IMPORT_BODY_BYTES + 1), TOKEN
    )
    assert rejected is not None and rejected[0] == 413
    review = "/admin/eval/reviews/in-001"
    assert early_admin_rejection("PUT", review, headers(70_000), TOKEN)[0] == 413


def test_import_handles_a_realistic_dataset_size():
    """66 items with chat snapshots import in one batch."""
    items = [record(f"in-{n:03d}") for n in range(66)]
    chat = {item["id"]: copy.deepcopy(SNAPSHOT) for item in items}
    _, summary = imported(FakeD1(), items=items, chat=chat)
    assert summary["created"] == 66
    assert summary["chat_updated"] == 66
