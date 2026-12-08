"""D1 adapter of public source metadata (published versions only)."""

from typing import Any

from unitropico_api.infra.d1_support import D1Access

# Same statement as published_source in infra/d1/queries.sql.
PUBLISHED_SOURCE = (
    "SELECT v.id AS version_id, v.source_r2_key AS r2_key, v.source_bytes AS bytes, "
    "v.source_sha256 AS sha256, v.version_label AS version_label, d.title AS title "
    "FROM document_versions v JOIN documents d ON d.id = v.document_id "
    "WHERE v.id = ?1 AND v.status = 'published'"
)


class D1SourceRepository:
    """Look up the source PDF of a published version."""

    def __init__(self, access: D1Access) -> None:
        """Receive the shared D1 access."""
        self._d1 = access

    async def published_source(self, version_id: str) -> dict[str, Any] | None:
        """Source metadata of a published version, else None."""
        return await self._d1.first(PUBLISHED_SOURCE, version_id)
