from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import ValidationError

from unitropico_api.api.admin import ADMIN_PREFIX, invalid_input, make_admin_auth
from unitropico_api.domain.faq import FaqCreate, FaqMerge, FaqPatch
from unitropico_api.services.analytics import AnalyticsService
from unitropico_api.services.faq import FaqService
from unitropico_api.services.maintenance import MaintenanceService

Days = Annotated[int, Query()]
Limit = Annotated[int, Query(ge=1, le=100)]
FaqId = Annotated[str, Path(min_length=1, max_length=64)]
InteractionId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class RagProbe(Protocol):
    """Port to the RAG health probe."""

    async def health(self) -> bool:
        """True when the RAG answers its /health."""
        ...


def create_insights_router(
    faq: FaqService,
    analytics: AnalyticsService,
    maintenance: MaintenanceService,
    token: str | None,
    rag: RagProbe | None = None,
) -> APIRouter:
    """Bind analytics, interaction browsing, FAQ curation and health to /admin."""
    router = APIRouter(
        prefix=ADMIN_PREFIX,
        tags=["admin-insights"],
        dependencies=[Depends(make_admin_auth(token))],
        responses={401: {"description": "Token ausente o inválido"}},
    )

    async def last_run_or_none() -> dict | None:
        """Latest run; a storage failure reads as no run."""
        try:
            return await maintenance.last_run()
        except Exception:  # The summary must not fail on the run lookup.
            return None

    @router.get("/analytics/summary")
    async def summary(days: Days = 30) -> dict:
        """KPIs, daily buckets, reasons, top documents and the last run."""
        return await analytics.summary(days, await last_run_or_none())

    @router.get("/analytics/questions")
    async def questions(
        days: Days = 30,
        status: Literal["all", "answered", "abstained"] = "all",
        sort: Literal["count", "recent"] = "count",
        limit: Limit = 50,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> dict:
        """Groups of typed questions by raw signature (abstained = gaps)."""
        return await analytics.questions(days, status, sort, limit, offset)

    @router.get("/interactions")
    async def interactions(
        days: Days = 30,
        status: Literal["all", "answered", "abstained", "unavailable"] = "all",
        rating: Literal["up", "down", "any", "none"] | None = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
        limit: Limit = 50,
        cursor: Annotated[str | None, Query(max_length=200)] = None,
    ) -> dict:
        """Logged interactions, newest first, with their feedback."""
        return await analytics.interactions(days, status, rating, q, limit, cursor)

    @router.delete("/interactions/{interaction_id}", status_code=204)
    async def delete_interaction(interaction_id: InteractionId) -> Response:
        """Delete one interaction and its feedback (data-subject request)."""
        await analytics.delete_interaction(interaction_id)
        return Response(status_code=204)

    @router.get("/faq")
    async def list_faq(
        status: Literal["candidate", "approved", "hidden", "all"] = "all",
    ) -> dict:
        """FAQ entries with stats and aliases, the category catalog and mode."""
        return await faq.list_entries(status)

    @router.post(
        "/faq",
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": FaqCreate.model_json_schema()}
                },
            }
        },
    )
    async def create_faq(request: Request) -> dict:
        """Create an approved manual entry; the body is parsed after auth."""
        try:
            body = FaqCreate.model_validate_json(await request.body())
        except ValidationError as error:
            raise invalid_input(error) from None
        return await faq.create(body)

    @router.post("/faq/recompute")
    async def recompute() -> dict:
        """Run purge + FAQ recompute now (also the manual cron fallback)."""
        return await maintenance.run("admin")

    @router.patch(
        "/faq/{faq_id}",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": FaqPatch.model_json_schema()}
                },
            }
        },
    )
    async def patch_faq(request: Request, faq_id: FaqId) -> dict:
        """Edit text, category, status, pin or position."""
        try:
            body = FaqPatch.model_validate_json(await request.body())
        except ValidationError as error:
            raise invalid_input(error) from None
        return await faq.update(faq_id, body)

    @router.delete("/faq/{faq_id}", status_code=204)
    async def delete_faq(faq_id: FaqId) -> Response:
        """Delete a manual entry (409 for auto and seed entries)."""
        await faq.delete(faq_id)
        return Response(status_code=204)

    @router.post(
        "/faq/{faq_id}/merge",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": FaqMerge.model_json_schema()}
                },
            }
        },
    )
    async def merge_faq(request: Request, faq_id: FaqId) -> dict:
        """Attribute an entry's signatures to another and hide it."""
        try:
            body = FaqMerge.model_validate_json(await request.body())
        except ValidationError as error:
            raise invalid_input(error) from None
        return await faq.merge(faq_id, body)

    @router.get("/health")
    async def health() -> dict:
        """D1 and RAG reachability plus the last maintenance run."""
        d1_ok = await analytics.storage_ok()
        rag_ok = bool(rag is not None and await rag.health())
        return {
            "d1": "ok" if d1_ok else "error",
            "rag": "ok" if rag_ok else "error",
            "last_run": await last_run_or_none() if d1_ok else None,
        }

    return router
