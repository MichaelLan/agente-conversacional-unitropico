"""Public metadata of published source PDFs (the web worker streams R2)."""

import re
from typing import Any, Protocol

from unitropico_api.domain.admin import NotFound, StorageUnavailable
from unitropico_api.domain.questions import fold

_NON_SLUG = re.compile(r"[^a-z0-9]+")
MAX_SLUG = 80


class SourceRepository(Protocol):
    """Port to the catalog lookup of a published version."""

    async def published_source(self, version_id: str) -> dict[str, Any] | None:
        """Source metadata of a published version, else None."""
        ...


def source_filename(title: str, version_label: str | None) -> str:
    """ASCII-safe ``<title>-<label>.pdf`` slug (``documento.pdf`` when empty)."""
    text = f"{title} {version_label or ''}"
    slug = _NON_SLUG.sub("-", fold(text)).strip("-")[:MAX_SLUG].strip("-")
    return f"{slug or 'documento'}.pdf"


class SourceService:
    """Expose only published sources; anything else is 404."""

    def __init__(self, repository: SourceRepository | None) -> None:
        """Receive the port (None when D1 is not configured)."""
        self._repository = repository

    async def published(self, version_id: str) -> dict[str, Any]:
        """Metadata of a published version or NotFound."""
        if self._repository is None:
            raise StorageUnavailable(
                "storage_unavailable", "El almacenamiento no está configurado."
            )
        row = await self._repository.published_source(version_id)
        if row is None:
            raise NotFound("not_found", "La fuente no existe o no está publicada.")
        return {
            "version_id": row["version_id"],
            "r2_key": row["r2_key"],
            "filename": source_filename(row["title"], row["version_label"]),
            "bytes": int(row["bytes"]),
            "sha256": row["sha256"],
            "title": row["title"],
        }
