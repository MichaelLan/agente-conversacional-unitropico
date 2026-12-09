"""Admin routes of the evaluation dataset review (/admin/eval/*)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from unitropico_api.api.admin import ADMIN_PREFIX, invalid_input, make_admin_auth
from unitropico_api.domain.evaluation import ITEM_ID_PATTERN, EvalImport, ReviewPut
from unitropico_api.services.evaluation import EvalService

ItemId = Annotated[str, Path(pattern=ITEM_ID_PATTERN)]


def _json_body(model: type) -> dict:
    """OpenAPI request body for a model parsed manually after auth."""
    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": model.model_json_schema()}},
        }
    }


def create_eval_router(service: EvalService, token: str | None) -> APIRouter:
    """Bind import, listing, reviews and export to /admin/eval behind the token."""
    router = APIRouter(
        prefix=ADMIN_PREFIX + "/eval",
        tags=["admin-eval"],
        dependencies=[Depends(make_admin_auth(token))],
        responses={401: {"description": "Token ausente o inválido"}},
    )

    @router.post("/import", openapi_extra=_json_body(EvalImport))
    async def import_items(request: Request) -> dict:
        """Replace the dataset with the import (full replace of the item set).

        Items absent from the body are deleted together with their reviews;
        items whose content changed lose their review (listed in
        `reviews_reset`); reviews of unchanged items are kept.
        """
        try:
            body = EvalImport.model_validate_json(await request.body())
        except ValidationError as error:
            raise invalid_input(error) from None
        return await service.import_items(body)

    @router.get("/items")
    async def list_items() -> dict:
        """Items with chat snapshot and review, documents and summary counts."""
        return await service.list_items()

    @router.get("/documents")
    async def documents() -> dict:
        """Dataset document key -> title, version_id and page_count."""
        return await service.documents()

    @router.post(
        "/reviews/{item_id}",
        operation_id="post_eval_review",
        openapi_extra=_json_body(ReviewPut),
    )
    async def put_review(request: Request, item_id: ItemId) -> dict:
        """Record the decision (correct, fix with edited item, discard).

        Only POST: the web proxy does not forward PUT.
        """
        try:
            body = ReviewPut.model_validate_json(await request.body())
        except ValidationError as error:
            raise invalid_input(error) from None
        return await service.put_review(item_id, body)

    @router.delete("/reviews/{item_id}", status_code=204)
    async def delete_review(item_id: ItemId) -> Response:
        """Return the item to pending."""
        await service.delete_review(item_id)
        return Response(status_code=204)

    @router.get("/export", response_class=PlainTextResponse)
    async def export() -> PlainTextResponse:
        """Final candidates.jsonl (validated, corrected, pending; no discarded)."""
        return PlainTextResponse(
            await service.export_jsonl(),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    return router
