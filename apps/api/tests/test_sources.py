import pytest
from admin_fakes import FakeD1, call
from usage_support import usage_app

from unitropico_api.services.sources import source_filename

SHA = "b" * 64


def add_version(db, version_id, status):
    """Insert a document version in a given status (triggers bypassed)."""
    db.sql(
        "INSERT OR IGNORE INTO documents (id, title, document_type) "
        "VALUES ('doc-1', 'Política de Bienestar Ñandú', 'politica')"
    )
    db.sql(
        "INSERT INTO document_versions (id, document_id, version_label, "
        "source_r2_key, source_sha256, source_bytes) "
        "VALUES (?, 'doc-1', ?, ?, ?, 1234)",
        version_id,
        f"v{version_id[-1]}",
        f"raw/{version_id}.pdf",
        SHA[:-1] + version_id[-1],
    )
    if status == "published":
        db.simulate_workflow(version_id)
        db.sql(
            "UPDATE document_versions SET requires_review = 0 WHERE id = ?", version_id
        )
        db.sql(
            "UPDATE document_versions SET status = 'published', "
            "published_at = '2026-12-01T00:00:00.000Z' WHERE id = ?",
            version_id,
        )


def test_published_source_metadata():
    """Published versions expose the R2 key and an ASCII filename."""
    db = FakeD1()
    add_version(db, "ver-1", "published")
    status, _, body = call(usage_app(db), "GET", "/public/sources/ver-1")
    assert status == 200
    assert body == {
        "version_id": "ver-1",
        "r2_key": "raw/ver-1.pdf",
        "filename": "politica-de-bienestar-nandu-v1.pdf",
        "bytes": 1234,
        "sha256": SHA[:-1] + "1",
        "title": "Política de Bienestar Ñandú",
    }


@pytest.mark.parametrize("path", ["ver-2", "missing", "a.b", "x" * 65, "%2E%2E"])
def test_unpublished_unknown_and_malformed_are_404(path):
    """Anything but a published, well-formed id is 404 not_found."""
    db = FakeD1()
    add_version(db, "ver-2", "uploaded")
    status, _, body = call(usage_app(db), "GET", f"/public/sources/{path}")
    assert (status, body["error"]["code"]) == (404, "not_found")


def test_storage_failure_is_503():
    """D1 missing: 503."""
    status, _, body = call(usage_app(None), "GET", "/public/sources/ver-1")
    assert (status, body["error"]["code"]) == (503, "storage_unavailable")


@pytest.mark.parametrize(
    ("title", "label", "expected"),
    [
        ("Resolución 002 de 2024", None, "resolucion-002-de-2024.pdf"),
        ("¿¡!?", "", "documento.pdf"),
        ("A" * 100, "2026", "a" * 80 + ".pdf"),
        ("Guía / ingreso", "v2 final", "guia-ingreso-v2-final.pdf"),
    ],
)
def test_source_filename(title, label, expected):
    """Slug is lowercase ASCII, hyphenated and bounded."""
    assert source_filename(title, label) == expected
