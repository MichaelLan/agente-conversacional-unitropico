"""Sync the dataset with the admin panel's «Evaluación» view.

``import-admin`` sends the candidate items, the document map and an optional
chat snapshot to ``POST /admin/eval/import``; ``export-admin`` downloads the
reviewed dataset from ``GET /admin/eval/export`` and writes it only after it
passes the schema validation. The HTTP transport is a Protocol so tests run
without network. The admin token is read from a file and never printed.
"""

import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from unitropico_eval.dataset import validate_dataset
from unitropico_eval.docmap import DocumentMap

IMPORT_PATH = "/admin/eval/import"
EXPORT_PATH = "/admin/eval/export"
MAX_IMPORT_BYTES = 1024 * 1024
MAX_ITEMS = 500
CHAT_STATUSES = ("answered", "abstained", "unavailable")
_CITATION_KEYS = ("document_title", "section", "page_start", "page_end", "quote")


class AdminSyncError(ValueError):
    """Raised for local problems (token file, chat file, invalid dataset)."""


@dataclass(frozen=True)
class HttpResponse:
    """Status (``None`` on transport failure), raw body and optional error."""

    status: int | None
    body: bytes
    error: str | None = None


class Transport(Protocol):
    """Port to the HTTP layer (urllib in production, fakes in tests)."""

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        """Send one request and return its status and raw body; never raises."""
        ...


class UrllibTransport:
    """Standard-library transport that refuses redirects."""

    def __init__(self, timeout: float = 60.0) -> None:
        """Store the per-request timeout."""
        self.timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect())

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> HttpResponse:
        """Send one request; HTTP errors return their status and body."""
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return HttpResponse(response.status, response.read())
        except urllib.error.HTTPError as error:
            return HttpResponse(error.code, error.read())
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return HttpResponse(None, b"", type(error).__name__)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def read_token(path: Path) -> str:
    """Read and strip the admin token; errors mention only the path."""
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise AdminSyncError(f"no se pudo leer el token en {path}") from None
    if not token:
        raise AdminSyncError(f"el archivo de token {path} está vacío")
    return token


def endpoint(base_url: str, path: str) -> str:
    """Join the base URL and an admin path (https; http only for localhost)."""
    parts = urllib.parse.urlsplit(base_url)
    local = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
    if parts.scheme != "https" and not local:
        raise AdminSyncError(
            "base_url debe usar https:// (http:// solo para localhost o 127.0.0.1)"
        )
    return base_url.rstrip("/") + path


def documents_payload(raw_map: Mapping) -> dict[str, dict]:
    """``{key: {title, version_id, page_count}}`` from ``document_map.json``."""
    out: dict[str, dict] = {}
    for key, entry in raw_map["documents"].items():
        titles = entry.get("titles") or []
        versions = entry.get("version_ids") or []
        out[key] = {
            "title": titles[0] if titles else key,
            "version_id": versions[-1] if versions else None,
            "page_count": int(entry["page_count"]),
        }
    return out


def _citation(raw: object, docmap: DocumentMap) -> dict | None:
    """Normalize one citation; resolve its dataset key when it lacks one."""
    if not isinstance(raw, dict):
        return None
    document = raw.get("document")
    if not isinstance(document, str) or document not in docmap.page_counts:
        document = docmap.resolve(raw)
    out = {"document": document}
    for key in _CITATION_KEYS:
        out[key] = raw.get(key)
    return out


def _snapshot(raw: object, docmap: DocumentMap) -> dict | None:
    """Normalize any supported per-item chat shape to the import Snapshot."""
    if not isinstance(raw, dict):
        return None
    body = raw.get("body") if isinstance(raw.get("body"), dict) else None
    source = body if body is not None else raw
    if body is None and "body" in raw:  # chat_cache entry whose request failed
        source = {}
    status = source.get("status")
    if status not in CHAT_STATUSES:
        status = "unavailable" if raw.get("http") not in (None, 200) else None
    citations = [
        c
        for c in (_citation(item, docmap) for item in source.get("citations") or [])
        if c is not None
    ]
    http = raw.get("http")
    return {
        "status": status,
        "reason": source.get("reason"),
        "answer": source.get("answer"),
        "referral": source.get("referral"),
        "citations": citations,
        "captured_at": raw.get("captured_at") or raw.get("fetched_at"),
        "http": http if isinstance(http, int) and not isinstance(http, bool) else None,
    }


def load_chat(path: Path, ids: set[str], docmap: DocumentMap) -> dict[str, dict]:
    """Read a chat snapshot file and keep only the dataset's ids.

    Accepted shapes: the validator ``data.json`` (``{items: [{id, chat}]}``),
    ``chat_cache.json`` (``{id: {http, body, fetched_at}}``) and a plain
    ``{id: Snapshot}`` mapping.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AdminSyncError(
            f"no se pudo leer el chat {path} ({type(error).__name__})"
        ) from None
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        pairs = [
            (item.get("id"), item.get("chat"))
            for item in data["items"]
            if isinstance(item, dict)
        ]
    elif isinstance(data, dict):
        pairs = list(data.items())
    else:
        raise AdminSyncError(f"formato de chat no reconocido en {path}")
    chat: dict[str, dict] = {}
    for item_id, raw in pairs:
        if item_id in ids:
            snapshot = _snapshot(raw, docmap)
            if snapshot is not None:
                chat[item_id] = snapshot
    return chat


def build_import_payload(
    records: list[dict], raw_map: Mapping, chat: Mapping[str, dict] | None = None
) -> dict:
    """Validate the records locally and build the import body (file order)."""
    docmap = DocumentMap.from_dict(dict(raw_map))
    errors = validate_dataset(records, docmap.page_counts)
    if errors:
        raise AdminSyncError("dataset inválido:\n" + "\n".join(errors))
    if not 1 <= len(records) <= MAX_ITEMS:
        raise AdminSyncError(f"se admiten de 1 a {MAX_ITEMS} ítems")
    payload: dict = {"items": records, "documents": documents_payload(raw_map)}
    if chat:
        payload["chat"] = dict(chat)
    return payload


def encode(payload: dict) -> bytes:
    """Compact UTF-8 JSON body."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def _headers(token: str, content_type: str | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "unitropico-eval/0.1",
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def describe_failure(response: HttpResponse) -> str:
    """Status plus the admin error code/message only (never the body as is)."""
    if response.status is None:
        return f"sin respuesta ({response.error or 'error de red'})"
    code = message = None
    try:
        envelope = json.loads(response.body).get("error")
        code, message = envelope.get("code"), envelope.get("message")
    except AttributeError, ValueError, UnicodeDecodeError:
        pass
    detail = f" {code}: {message}" if code or message else ""
    return f"HTTP {response.status}{detail}"


def send_import(transport: Transport, url: str, token: str, body: bytes) -> dict:
    """POST the import body; return the server summary or raise."""
    if len(body) > MAX_IMPORT_BYTES:
        raise AdminSyncError(f"la carga supera {MAX_IMPORT_BYTES} bytes")
    response = transport.request("POST", url, _headers(token, "application/json"), body)
    if response.status != 200:
        raise AdminSyncError(f"importación rechazada: {describe_failure(response)}")
    try:
        summary = json.loads(response.body)
    except ValueError, UnicodeDecodeError:
        raise AdminSyncError("respuesta de importación no JSON") from None
    return summary if isinstance(summary, dict) else {"response": summary}


def fetch_export(transport: Transport, url: str, token: str) -> str:
    """GET the exported JSONL text or raise."""
    response = transport.request("GET", url, _headers(token), None)
    if response.status != 200:
        raise AdminSyncError(f"exportación rechazada: {describe_failure(response)}")
    try:
        return response.body.decode("utf-8")
    except UnicodeDecodeError:
        raise AdminSyncError("la exportación no es UTF-8") from None


def parse_jsonl(text: str) -> list[dict]:
    """Parse JSONL text, ignoring blank lines."""
    records = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            raise AdminSyncError(f"línea {number}: JSON inválido") from None
    return records


def check_export(text: str, page_counts: dict[str, int]) -> list[dict]:
    """Parse and validate the export; raise listing every schema error."""
    records = parse_jsonl(text)
    if not records:
        raise AdminSyncError("la exportación está vacía")
    errors = validate_dataset(records, page_counts)
    if errors:
        raise AdminSyncError("exportación inválida:\n" + "\n".join(errors))
    return records


def write_atomic(path: Path, records: list[dict]) -> None:
    """Write one JSON object per line via a temp file + rename."""
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
