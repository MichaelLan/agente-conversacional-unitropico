import re

from fastapi import APIRouter

from unitropico_api.domain.admin import NotFound
from unitropico_api.services.sources import SourceService

_VERSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def create_sources_router(service: SourceService) -> APIRouter:
    """Bind GET /public/sources/{version_id} (internal, used by the web worker)."""
    router = APIRouter()

    @router.get(
        "/public/sources/{version_id}",
        responses={404: {"description": "Malformed, unknown or unpublished id"}},
    )
    async def published_source(version_id: str) -> dict[str, object]:
        """R2 key and download metadata of a published version, else 404."""
        if not _VERSION_ID.match(version_id):
            raise NotFound("not_found", "La fuente no existe o no está publicada.")
        return await service.published(version_id)

    return router
