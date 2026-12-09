import json
from pathlib import Path

import pytest

from unitropico_eval import admin_sync, cli
from unitropico_eval.admin_sync import AdminSyncError, HttpResponse
from unitropico_eval.docmap import DocumentMap

TOKEN = "s3cr3t-token-value"
RAW_MAP = {
    "documents": {
        "doc-a": {
            "page_count": 5,
            "document_ids": ["d1"],
            "version_ids": ["v-old", "v1"],
            "titles": ["Documento A", "Alias A"],
        },
        "doc-b": {"page_count": 2, "titles": []},
    }
}


def record(item_id: str = "in-001", **extra) -> dict:
    base = {
        "id": item_id,
        "split": "dev",
        "category": "in_scope",
        "question": "¿Qué promedio necesito?",
        "expected_behavior": "answer",
        "gold": [{"document": "doc-a", "pages": [2], "section": None}],
        "source": "draft_from_corpus",
        "validated": False,
        "notes": "",
    }
    base.update(extra)
    return base


class FakeTransport:
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, str, dict, bytes | None]] = []

    def request(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        return self.response


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    dataset = tmp_path / "candidates.jsonl"
    dataset.write_text(
        "\n".join(json.dumps(r) for r in [record(), record("in-002")]) + "\n",
        encoding="utf-8",
    )
    docmap = tmp_path / "document_map.json"
    docmap.write_text(json.dumps(RAW_MAP), encoding="utf-8")
    token = tmp_path / "admin_token"
    token.write_text(TOKEN + "\n", encoding="utf-8")
    return {"dataset": dataset, "docmap": docmap, "token": token}


def test_documents_payload_uses_first_title_and_last_version():
    docs = admin_sync.documents_payload(RAW_MAP)
    assert docs["doc-a"] == {
        "title": "Documento A",
        "version_id": "v1",
        "page_count": 5,
    }
    assert docs["doc-b"] == {"title": "doc-b", "version_id": None, "page_count": 2}


def test_build_payload_keeps_order_and_rejects_invalid():
    records = [record("b-1"), record("a-1")]
    payload = admin_sync.build_import_payload(records, RAW_MAP)
    assert [r["id"] for r in payload["items"]] == ["b-1", "a-1"]
    assert "chat" not in payload
    bad = record(gold=[{"document": "doc-a", "pages": [9]}])
    with pytest.raises(AdminSyncError, match="fuera de rango"):
        admin_sync.build_import_payload([bad], RAW_MAP)


def test_load_chat_prototype_shape(tmp_path):
    path = tmp_path / "data.json"
    citation = {"document": "doc-a", "page_start": 2, "page_end": 2, "quote": "q"}
    chat = {
        "http": 200,
        "status": "answered",
        "reason": None,
        "answer": "Sí",
        "referral": None,
        "citations": [citation],
        "fetched_at": "2026-12-09T01:04:58+00:00",
    }
    data = {"items": [{"id": "in-001", "chat": chat}, {"id": "zz", "chat": chat}]}
    path.write_text(json.dumps(data), encoding="utf-8")
    out = admin_sync.load_chat(path, {"in-001"}, DocumentMap.from_dict(RAW_MAP))
    assert list(out) == ["in-001"]
    snap = out["in-001"]
    assert snap["captured_at"] == "2026-12-09T01:04:58+00:00"
    assert snap["status"] == "answered" and snap["http"] == 200
    assert snap["citations"][0]["document"] == "doc-a"
    assert snap["citations"][0]["page_start"] == 2


def test_load_chat_cache_shape_resolves_documents(tmp_path):
    path = tmp_path / "chat_cache.json"
    cache = {
        "in-001": {
            "http": 200,
            "body": {
                "status": "answered",
                "answer": "x",
                "reason": None,
                "citations": [
                    {"document_id": "D1", "page_start": 1, "page_end": 1},
                    {"version_id": "nope", "document_title": "alias a"},
                    {"document_title": "desconocido"},
                ],
            },
            "fetched_at": "t",
        },
        "in-002": {"http": 503, "body": None, "fetched_at": "t2"},
    }
    path.write_text(json.dumps(cache), encoding="utf-8")
    out = admin_sync.load_chat(
        path, {"in-001", "in-002"}, DocumentMap.from_dict(RAW_MAP)
    )
    docs = [c["document"] for c in out["in-001"]["citations"]]
    assert docs == ["doc-a", "doc-a", None]
    assert out["in-002"]["status"] == "unavailable"
    assert out["in-002"]["citations"] == []


def test_load_chat_plain_mapping_and_bad_file(tmp_path):
    path = tmp_path / "plain.json"
    snap = {"status": "abstained", "reason": "no_evidence", "citations": []}
    path.write_text(json.dumps({"in-001": {**snap, "captured_at": "c"}}), "utf-8")
    out = admin_sync.load_chat(path, {"in-001"}, DocumentMap.from_dict(RAW_MAP))
    assert out["in-001"]["reason"] == "no_evidence"
    assert out["in-001"]["captured_at"] == "c"
    path.write_text("[1]", encoding="utf-8")
    with pytest.raises(AdminSyncError, match="no reconocido"):
        admin_sync.load_chat(path, set(), DocumentMap.from_dict(RAW_MAP))


def test_read_token_errors_mention_path_only(tmp_path):
    missing = tmp_path / "nope"
    with pytest.raises(AdminSyncError, match=str(missing)):
        admin_sync.read_token(missing)
    empty = tmp_path / "empty"
    empty.write_text("  \n", encoding="utf-8")
    with pytest.raises(AdminSyncError, match="vacío"):
        admin_sync.read_token(empty)


def _import_args(files, *extra):
    return cli.build_parser().parse_args(
        [
            "import-admin",
            "--dataset",
            str(files["dataset"]),
            "--document-map",
            str(files["docmap"]),
            "--token-file",
            str(files["token"]),
            "--base-url",
            "https://example.test/api/",
            *extra,
        ]
    )


def test_import_dry_run_sends_nothing(files, capsys):
    transport = FakeTransport(HttpResponse(200, b"{}"))
    assert cli._cmd_import_admin(_import_args(files), transport) == 0
    assert transport.calls == []
    out = capsys.readouterr()
    summary = json.loads(out.out)
    assert summary["items"] == 2 and summary["mode"] == "dry-run"
    assert summary["endpoint"] == "https://example.test/api/admin/eval/import"
    assert TOKEN not in out.out + out.err


def test_import_apply_sends_bearer_json(files, capsys):
    reply = {"imported": 2, "created": 2, "updated": 0, "reviews_reset": []}
    transport = FakeTransport(HttpResponse(200, json.dumps(reply).encode()))
    assert cli._cmd_import_admin(_import_args(files, "--apply"), transport) == 0
    method, url, headers, body = transport.calls[0]
    assert method == "POST"
    assert url == "https://example.test/api/admin/eval/import"
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Content-Type"] == "application/json"
    sent = json.loads(body)
    assert [r["id"] for r in sent["items"]] == ["in-001", "in-002"]
    assert set(sent["documents"]) == {"doc-a", "doc-b"}
    out = capsys.readouterr()
    assert '"created": 2' in out.out
    assert TOKEN not in out.out + out.err


def test_import_apply_reports_error_envelope_only(files, capsys):
    error = {"error": {"code": "invalid_request", "message": "Solicitud inválida."}}
    transport = FakeTransport(HttpResponse(422, json.dumps(error).encode()))
    with pytest.raises(AdminSyncError, match="HTTP 422 invalid_request"):
        cli._cmd_import_admin(_import_args(files, "--apply"), transport)


def test_import_missing_token_file(files):
    files["token"].unlink()
    transport = FakeTransport(HttpResponse(200, b"{}"))
    with pytest.raises(AdminSyncError, match="no se pudo leer el token"):
        cli._cmd_import_admin(_import_args(files, "--apply"), transport)
    assert transport.calls == []


def test_send_import_rejects_oversized_body():
    transport = FakeTransport(HttpResponse(200, b"{}"))
    big = b"x" * (admin_sync.MAX_IMPORT_BYTES + 1)
    with pytest.raises(AdminSyncError, match="supera"):
        admin_sync.send_import(transport, "https://e.test/x", TOKEN, big)
    assert transport.calls == []


def _export_args(files, output, *extra):
    return cli.build_parser().parse_args(
        [
            "export-admin",
            "--document-map",
            str(files["docmap"]),
            "--token-file",
            str(files["token"]),
            "--base-url",
            "https://example.test/api",
            "--output",
            str(output),
            *extra,
        ]
    )


def test_export_writes_validated_jsonl(files, tmp_path, capsys):
    reviewed = record(source="validated_by_staff", validated=True)
    text = json.dumps(reviewed) + "\n\n" + json.dumps(record("in-002")) + "\n"
    transport = FakeTransport(HttpResponse(200, text.encode()))
    output = tmp_path / "out" / "candidates.jsonl"
    assert cli._cmd_export_admin(_export_args(files, output), transport) == 0
    method, url, headers, body = transport.calls[0]
    assert (method, url, body) == (
        "GET",
        "https://example.test/api/admin/eval/export",
        None,
    )
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    lines = output.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["id"] for line in lines] == ["in-001", "in-002"]
    assert "¿Qué" in lines[0]  # not ASCII-escaped
    assert list(output.parent.iterdir()) == [output]  # no temp file left
    out = capsys.readouterr()
    assert '"validated": 1' in out.out
    assert TOKEN not in out.out + out.err


def test_export_refuses_invalid_data(files, tmp_path):
    output = tmp_path / "candidates.jsonl"
    output.write_text("original\n", encoding="utf-8")
    bad = record(source="draft_from_corpus", validated=True)
    transport = FakeTransport(HttpResponse(200, (json.dumps(bad) + "\n").encode()))
    with pytest.raises(AdminSyncError, match="exportación inválida"):
        cli._cmd_export_admin(_export_args(files, output), transport)
    assert output.read_text(encoding="utf-8") == "original\n"
    transport.response = HttpResponse(200, b"{no json\n")
    with pytest.raises(AdminSyncError, match="JSON inválido"):
        cli._cmd_export_admin(_export_args(files, output), transport)
    transport.response = HttpResponse(401, b'{"error":{"code":"unauthorized"}}')
    with pytest.raises(AdminSyncError, match="HTTP 401 unauthorized"):
        cli._cmd_export_admin(_export_args(files, output), transport)
    assert output.read_text(encoding="utf-8") == "original\n"


def test_export_dry_run_does_not_write(files, tmp_path):
    output = tmp_path / "exported.jsonl"
    transport = FakeTransport(HttpResponse(200, (json.dumps(record()) + "\n").encode()))
    assert (
        cli._cmd_export_admin(_export_args(files, output, "--dry-run"), transport) == 0
    )
    assert not output.exists()


def test_main_maps_errors_to_exit_code(files, capsys):
    files["token"].unlink()
    code = cli.main(
        [
            "export-admin",
            "--document-map",
            str(files["docmap"]),
            "--token-file",
            str(files["token"]),
        ]
    )
    assert code == 1
    assert "no se pudo leer el token" in capsys.readouterr().err


def test_transport_failure_is_described():
    assert "sin respuesta" in admin_sync.describe_failure(
        HttpResponse(None, b"", "URLError")
    )
    assert admin_sync.describe_failure(HttpResponse(500, b"<html>")) == "HTTP 500"


@pytest.mark.parametrize(
    "base",
    [
        "https://example.test/api",
        "http://localhost:8790",
        "http://127.0.0.1:8790/api",
    ],
)
def test_endpoint_accepts_https_and_local_http(base):
    """Secure URLs anywhere; plain http only against the local dev server."""
    assert admin_sync.endpoint(base, "/x").endswith("/x")


@pytest.mark.parametrize(
    "base",
    ["http://example.test", "http://localhost.evil.test", "ftp://x", "example.test"],
)
def test_endpoint_rejects_remote_http(base):
    """Remote plain http would leak the admin token."""
    with pytest.raises(admin_sync.AdminSyncError):
        admin_sync.endpoint(base, "/x")
