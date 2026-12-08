from datetime import timedelta

import pytest
from admin_fakes import AUTH, TOKEN, FakeD1, call
from usage_support import NOW, iso, usage_app

from unitropico_api.core.settings import Settings
from unitropico_api.domain.faq import FaqPolicy, PrivacyInfo
from unitropico_api.services.faq import FaqService

ADMIN = Settings(admin_token=TOKEN)
SEED_IDS = [
    "seed-bienestar-1",
    "seed-requisitos-1",
    "seed-convocatorias-1",
    "seed-renta-joven-1",
    "seed-renta-joven-2",
    "seed-renta-joven-3",
    "seed-bienestar-2",
    "seed-requisitos-2",
]


def add_auto(db, n, *, status="approved", asked_days=1, rate=0.9, asks=5, **extra):
    """Insert an auto entry with stats."""
    values = {
        "id": f"faq_{n}",
        "source": "auto",
        "signature": f"sig {n}",
        "question": f"¿Pregunta frecuente número {n}?",
        "category": "apoyos",
        "status": status,
        "ask_count": asks,
        "answered_rate": rate,
        "last_asked_at": iso(NOW - timedelta(days=asked_days)),
    } | extra
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    db.sql(f"INSERT INTO faq_entries ({columns}) VALUES ({marks})", *values.values())


def public(app, headers=None):
    """GET /faq."""
    return call(app, "GET", "/faq", headers=headers)


def ids(payload):
    """Question ids in display order (categories flattened)."""
    return [q["id"] for c in payload["categories"] for q in c["questions"]]


def test_seed_only_payload_shape():
    """Fresh database: 8 seeds, catalog order, 4 suggestions, privacy object."""
    status, headers, payload = public(usage_app(FakeD1()))
    assert status == 200
    assert payload["source"] == "seed"
    assert [c["id"] for c in payload["categories"]] == [
        "convocatorias",
        "requisitos",
        "renta_joven",
        "bienestar",
    ]
    assert sorted(ids(payload)) == sorted(SEED_IDS)
    assert [s["id"] for s in payload["suggestions"]] == SEED_IDS[:4]
    assert payload["privacy"] == {
        "controller": "Unitrópico – Bienestar Universitario",
        "contact_email": None,
        "policy_url": None,
        "retention_days": 180,
    }
    assert payload["generated_at"].endswith("Z")
    assert headers["cache-control"] == (
        "public, max-age=300, stale-while-revalidate=86400"
    )
    assert len(headers["etag"]) == 18 and headers["etag"].startswith('"')


def test_privacy_settings_are_exposed():
    """Configured contact and policy URL appear; empty ones are null."""
    settings = Settings(
        privacy_contact_email=" datos@unitropico.edu.co ",
        privacy_policy_url="https://unitropico.edu.co/datos",
        retention_days=90,
    )
    payload = public(usage_app(FakeD1(), settings))[2]
    assert payload["privacy"]["contact_email"] == "datos@unitropico.edu.co"
    assert payload["privacy"]["policy_url"] == "https://unitropico.edu.co/datos"
    assert payload["privacy"]["retention_days"] == 90


def test_etag_and_304():
    """Same content -> same ETag and 304; a change -> new ETag."""
    db = FakeD1()
    app = usage_app(db)
    _, headers, _ = public(app)
    etag = headers["etag"]
    status, headers304, body = public(app, {"if-none-match": etag})
    assert (status, body, headers304["etag"]) == (304, None, etag)
    assert public(app, {"if-none-match": f'W/{etag}, "x"'})[0] == 304
    assert public(app, {"if-none-match": '"other"'})[0] == 200
    add_auto(db, 1)
    assert public(app)[1]["etag"] != etag


def test_head_is_supported():
    """HEAD /faq answers 200 with the cache headers."""
    status, headers, _ = call(usage_app(FakeD1()), "HEAD", "/faq")
    assert status == 200 and "etag" in headers


def test_mixed_then_usage_with_seed_fill_rule():
    """Seeds fill while fewer than 6 real entries; pinned seeds always stay."""
    db = FakeD1()
    app = usage_app(db)
    for n in range(3):
        add_auto(db, n, asks=10 - n)
    payload = public(app)[2]
    assert payload["source"] == "mixed"
    assert ids(payload)[:0] == []
    assert [s["id"] for s in payload["suggestions"]] == ["faq_0", "faq_1", "faq_2"] + [
        SEED_IDS[0]
    ]
    assert len(ids(payload)) == 11  # 3 real + 8 seeds, capped at 12
    for n in range(3, 6):
        add_auto(db, n, asks=1)
    payload = public(app)[2]
    assert payload["source"] == "usage"
    assert len(ids(payload)) == 6
    db.sql("UPDATE faq_entries SET pinned = 1 WHERE id = 'seed-renta-joven-2'")
    payload = public(app)[2]
    assert payload["source"] == "mixed"
    assert payload["suggestions"][0]["id"] == "seed-renta-joven-2"


def test_public_filters_and_order():
    """Stale, poorly answered, hidden and candidate entries are excluded."""
    db = FakeD1()
    add_auto(db, "stale", asked_days=120)
    add_auto(db, "bad", rate=0.3)
    add_auto(db, "hidden", status="hidden")
    add_auto(db, "cand", status="candidate")
    add_auto(db, "low", asks=2)
    add_auto(db, "high", asks=50)
    add_auto(db, "pos", asks=1, position=0)
    db.sql(
        "INSERT INTO faq_entries (id, source, question, category, status) "
        "VALUES ('man_1', 'manual', '¿Pregunta manual?', 'tramites', 'approved')"
    )
    payload = public(usage_app(db))[2]
    real = [s["id"] for s in payload["suggestions"]]
    assert real == ["faq_pos", "faq_high", "faq_low", "man_1"]
    assert "faq_stale" not in ids(payload) and "faq_bad" not in ids(payload)
    assert "faq_hidden" not in ids(payload) and "faq_cand" not in ids(payload)


def test_select_public_caps_and_window():
    """Pure selection honours max_public and the window."""
    service = FaqService(
        None,
        FaqPolicy(min_public=2, max_public=3),
        PrivacyInfo("x", None, None, 180),
        now=lambda: NOW,
    )
    entry = {
        "source": "auto",
        "pinned": 0,
        "position": None,
        "answered_rate": 1.0,
        "last_asked_at": iso(NOW),
    }
    approved = [entry | {"id": f"a{i}", "ask_count": i} for i in range(5)]
    assert [e["id"] for e in service.select_public(approved)] == ["a4", "a3", "a2"]


def test_faq_storage_failure_is_503():
    """D1 missing or failing: 503 envelope so the web uses its fallback."""
    status, _, body = public(usage_app(None))
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")
    db = FakeD1()
    db.broken = True
    assert public(usage_app(db))[0] == 503


# -- admin curation ---------------------------------------------------------------
def admin(app, method, path, body=None, query=None):
    """Authenticated admin call."""
    return call(app, method, path, body=body, headers=AUTH, query=query)


def test_admin_list_shape():
    """Entries with booleans and aliases, plus catalog and mode."""
    db = FakeD1()
    add_auto(db, 1)
    db.sql(
        "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
        "VALUES ('otra sig', 'faq_1', 'cron')"
    )
    status, _, body = admin(usage_app(db, ADMIN), "GET", "/admin/faq")
    assert status == 200
    assert body["publish_mode"] == "auto"
    assert body["categories"][0] == {"id": "apoyos", "label": "Apoyos socioeconómicos"}
    assert body["entries"][0]["id"] == "seed-bienestar-1"  # position first
    first = next(e for e in body["entries"] if e["id"] == "faq_1")
    assert first["aliases"] == ["otra sig"]
    assert first["pinned"] is False and first["edited"] is False
    assert set(first) >= {
        "auto_question",
        "distinct_clients",
        "up_votes",
        "clicks",
        "stats_at",
        "reviewed_at",
    }
    status, _, body = admin(
        usage_app(db, ADMIN), "GET", "/admin/faq", query={"status": "candidate"}
    )
    assert body["entries"] == []
    assert (
        admin(usage_app(db, ADMIN), "GET", "/admin/faq", query={"status": "x"})[0]
        == 422
    )


def test_admin_create_patch_delete_manual():
    """Manual entries are approved, editable and deletable."""
    db = FakeD1()
    app = usage_app(db, ADMIN)
    status, _, entry = admin(
        app,
        "POST",
        "/admin/faq",
        {"question": "  ¿Dónde queda Bienestar?  ", "category": "tramites"},
    )
    assert status == 201
    assert (entry["source"], entry["status"], entry["question"]) == (
        "manual",
        "approved",
        "¿Dónde queda Bienestar?",
    )
    path = f"/admin/faq/{entry['id']}"
    status, _, patched = admin(
        app, "PATCH", path, {"question": "¿Dónde está Bienestar?", "pinned": True}
    )
    assert status == 200 and patched["edited"] is True and patched["pinned"] is True
    status, _, patched = admin(app, "PATCH", path, {"status": "hidden", "position": 3})
    assert patched["status"] == "hidden" and patched["reviewed_at"]
    assert patched["position"] == 3
    status, _, patched = admin(app, "PATCH", path, {"position": None})
    assert patched["position"] is None
    assert admin(app, "DELETE", path)[0] == 204
    assert admin(app, "DELETE", path)[0] == 404


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": "ab"},
        {"question": None},
        {"category": "inventada"},
        {"pinned": "yes"},
        {"position": 1000},
        {"status": "deleted"},
        {"extra": 1},
    ],
)
def test_admin_patch_validation(body):
    """Invalid patches answer the admin 422 envelope."""
    db = FakeD1()
    status, _, payload = admin(
        usage_app(db, ADMIN), "PATCH", "/admin/faq/seed-bienestar-1", body
    )
    assert status == 422 and payload["error"]["code"] == "invalid_request"


def test_seed_and_auto_cannot_be_deleted():
    """409 faq_not_deletable; they must be hidden instead."""
    db = FakeD1()
    add_auto(db, 1)
    app = usage_app(db, ADMIN)
    for faq_id in ("seed-bienestar-1", "faq_1"):
        status, _, body = admin(app, "DELETE", f"/admin/faq/{faq_id}")
        assert (status, body["error"]["code"]) == (409, "faq_not_deletable")
    assert admin(app, "PATCH", "/admin/faq/missing", {"pinned": True})[0] == 404


def test_merge_moves_signatures_and_hides_source():
    """Source signature and aliases point to the target, source hidden."""
    db = FakeD1()
    add_auto(db, 1)
    add_auto(db, 2)
    db.sql(
        "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
        "VALUES ('alias de 1', 'faq_1', 'cron')"
    )
    app = usage_app(db, ADMIN)
    status, _, target = admin(app, "POST", "/admin/faq/faq_1/merge", {"into": "faq_2"})
    assert status == 200
    assert target["id"] == "faq_2"
    assert target["aliases"] == ["alias de 1", "sig 1"]
    assert db.sql("SELECT status FROM faq_entries WHERE id = 'faq_1'") == [
        {"status": "hidden"}
    ]
    assert db.sql("SELECT DISTINCT origin FROM faq_signature_aliases") == [
        {"origin": "admin"}
    ]
    status, _, body = admin(app, "POST", "/admin/faq/faq_2/merge", {"into": "faq_2"})
    assert (status, body["error"]["code"]) == (409, "faq_merge_invalid")
    assert admin(app, "POST", "/admin/faq/faq_2/merge", {"into": "nope"})[0] == 404


def test_admin_faq_requires_token():
    """The insights routes sit behind the admin bearer token."""
    db = FakeD1()
    assert call(usage_app(db, ADMIN), "GET", "/admin/faq")[0] == 401
    assert call(usage_app(db), "GET", "/admin/faq", headers=AUTH)[0] == 503
