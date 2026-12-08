from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from unitropico_api.services.faq import FaqService

FAQ_CACHE_CONTROL = "public, max-age=300, stale-while-revalidate=86400"


def _matches(header: str | None, etag: str) -> bool:
    """Whether an If-None-Match header names the current ETag (or `*`)."""
    if not header:
        return False
    tags = {tag.strip().removeprefix("W/") for tag in header.split(",")}
    return "*" in tags or etag in tags


def create_faq_router(service: FaqService) -> APIRouter:
    """Bind the public GET /faq (cacheable, ETag + 304)."""
    router = APIRouter()

    @router.head("/faq", include_in_schema=False)
    @router.get(
        "/faq",
        responses={
            304: {"description": "Not modified"},
            503: {"description": "Storage unavailable; the web uses its fallback"},
        },
    )
    async def faq(request: Request) -> Response:
        """Public FAQ by category, suggestions and the privacy notice."""
        payload, etag = await service.public()
        headers = {"Cache-Control": FAQ_CACHE_CONTROL, "ETag": etag}
        if _matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return JSONResponse(payload, headers=headers)

    return router
