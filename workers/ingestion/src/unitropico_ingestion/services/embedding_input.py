"""Contextual text sent to the embedding model (never stored as chunk text).

A structural chunk often loses the words that name its document: the chunk
holding a payment amount does not repeat the program name or the call
(``convocatoria 2026-1``). The embedding input therefore prefixes the chunk
text with the document title, version label, document type and the chunk
heading path::

    Documento: <title> (<version_label>). Tipo: <document_type>.
    Sección: <section>.

    <chunk text>

``chunks.text`` in D1 (FTS and literal citation checks) and the chunk ids stay
unchanged; only the vectors differ. ``EMBEDDING_INPUT_VERSION`` is part of the
R2 embeddings key, so changing this format never reuses vectors computed from
another input.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256

EMBEDDING_INPUT_VERSION = "ctx-v1"
"""Bump whenever ``embedding_input`` produces a different text."""

MAX_FIELD_CHARS = 300
"""Upper bound for each prefix field (a title or heading path is short)."""


@dataclass(frozen=True)
class EmbeddingContext:
    """Document metadata read from D1 (``documents`` + ``document_versions``)."""

    title: str | None = None
    version_label: str | None = None
    document_type: str | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> EmbeddingContext:
        """Build from a step result; missing or blank values become None."""
        return cls(
            title=_clean(data.get("title")),
            version_label=_clean(data.get("version_label")),
            document_type=_clean(data.get("document_type")),
        )

    def as_dict(self) -> dict[str, str | None]:
        """Return the JSON-serializable form used in step results."""
        return {
            "title": self.title,
            "version_label": self.version_label,
            "document_type": self.document_type,
        }


def _clean(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if len(text) > MAX_FIELD_CHARS:
        text = text[: MAX_FIELD_CHARS - 1].rstrip() + "…"
    return text or None


def _sentence(label: str, value: str) -> str:
    """Render ``Label: value.`` without doubling a final period."""
    return f"{label}: {value}" + ("" if value.endswith((".", "…")) else ".")


def embedding_prefix(context: EmbeddingContext, section: str | None) -> str:
    """Return the prefix line(s) for one chunk, or "" when nothing is known."""
    parts: list[str] = []
    if context.title:
        title = context.title
        if context.version_label:
            title = f"{title} ({context.version_label})"
        parts.append(_sentence("Documento", title))
    if context.document_type:
        parts.append(_sentence("Tipo", context.document_type))
    heading = _clean(section)
    if heading:
        parts.append(_sentence("Sección", heading))
    return " ".join(parts)


def embedding_input(text: str, section: str | None, context: EmbeddingContext) -> str:
    """Return the exact text embedded for a chunk: prefix, blank line, text."""
    prefix = embedding_prefix(context, section)
    return f"{prefix}\n\n{text}" if prefix else text


def inputs_digest(inputs: Sequence[str]) -> str:
    """Return a SHA-256 over the batch inputs (validates cached embeddings)."""
    digest = sha256()
    for item in inputs:
        encoded = item.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()
